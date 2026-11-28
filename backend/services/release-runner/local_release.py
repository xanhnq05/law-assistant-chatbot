"""Local-only release approval. Run in the independent verifier process, with read handles."""
from hashlib import sha256
import json

from app.rag.revision_preview_store import PARTITION_QUERY
from release_verifier import contract, digest
from release_verifier_access import lookup_reservation


class ReviewRequired(ValueError):
    pass


def summarize_verified_comparison_targets(law_id, revision_id, proofs):
    targets = {}
    for p in proofs or []:
        if p.get("profile") == "scoped-v1" and p.get("status") == "valid":
            target_doc = (p.get("target_endpoint") or {}).get("document_id")
            if not target_doc:
                continue
            entry = targets.setdefault(target_doc, {
                "target_revision": p["target_revision"],
                "target_document_sha256": p["target_document_sha256"],
                "proof_digests": [],
            })
            if (entry["target_revision"] != p["target_revision"]
                    or entry["target_document_sha256"] != p["target_document_sha256"]):
                raise ValueError("CONFLICTING_TARGET_REVISION_PIN")
            entry["proof_digests"].append(digest([law_id, revision_id, p]))
    for entry in targets.values():
        entry["proof_digests"] = sorted(entry["proof_digests"])
    return dict(sorted(targets.items()))


def _attach_optional_comparison_capability(base_policy, pin, manifest, legal, proofs):
    comparison_targets = legal.get("verified_comparison_targets")
    if comparison_targets is None and proofs is not None:
        comparison_targets = summarize_verified_comparison_targets(pin.law_id, pin.revision_id, proofs)
    if not comparison_targets:
        return base_policy
    comparison_sha = legal.get("verified_comparison_sha256") or digest(comparison_targets)
    comparison_decision = digest([
        "LOCAL_TEST_SCOPED_COMPARISON_V1",
        pin.owner_id, pin.law_id, pin.revision_id,
        pin.release_id, manifest.document_sha256,
        legal["proofs_sha256"], base_policy["pending_targets_sha256"], comparison_sha,
    ])
    if comparison_decision not in pin.reviewed_proofs:
        return base_policy
    return {
        **base_policy,
        "amendment_use": "SCOPED_COMPARISON",
        "capabilities": ["QUOTATION_ONLY", "SCOPED_AMENDMENT_COMPARISON"],
        "comparison_policy": "LOCAL_TEST_SCOPED_COMPARISON_V1",
        "verified_comparison_targets": comparison_targets,
        "verified_comparison_sha256": comparison_sha,
        "conclusion_allowed": False,
    }


def local_read_policy(row, pin, manifest, legal, *, proofs=None):
    role = row["metadata"]["document_type"]
    if role == "ORIGINAL":
        return {}
    if role != "AMENDMENT":
        raise ReviewRequired("UNRESOLVED_OR_UNSCOPED_AMENDMENTS")
    if legal.get("all_scoped_verified"):
        # Separate operator decision covers the entire instrument, including omitted operations,
        # transitional provisions and exceptions. Per-edge reviews alone cannot authorize release.
        decision = digest(["LOCAL_TEST_QUOTATION_ONLY_V1", pin.owner_id, pin.law_id, pin.revision_id,
                           pin.release_id, manifest.document_sha256, legal["proofs_sha256"]])
        if decision not in pin.reviewed_proofs:
            raise ReviewRequired("WHOLE_INSTRUMENT_REVIEW_REQUIRED")
        base = {
            "amendment_use": "QUOTATION_ONLY",
            "capabilities": ["QUOTATION_ONLY"],
            "proofs_sha256": legal["proofs_sha256"],
            "pending_target_documents": [],
            "pending_targets_sha256": digest([]),
        }
        return _attach_optional_comparison_capability(base, pin, manifest, legal, proofs)
    if legal.get("quotation_only_eligible"):
        # Capability A only (verbatim reading of integrity-verified source text) when every
        # instruction's target document scope is resolved with zero invalid/ambiguous/unscoped
        # blockers, all existing targets' valid proofs are individually reviewed, and a distinct
        # operator approval explicitly binds the pending target inventory. Never grants C;
        # Capability B requires an additional separate LOCAL_TEST_SCOPED_COMPARISON_V1 decision.
        pending = list(legal.get("pending_target_documents") or [])
        pending_sha = legal.get("pending_targets_sha256") or digest(pending)
        decision = digest([
            "LOCAL_TEST_QUOTATION_ONLY_PENDING_TARGETS_V1",
            pin.owner_id, pin.law_id, pin.revision_id,
            pin.release_id, manifest.document_sha256,
            legal["proofs_sha256"], pending_sha,
        ])
        if decision not in pin.reviewed_proofs:
            raise ReviewRequired("PENDING_TARGET_QUOTATION_REVIEW_REQUIRED")
        base = {
            "amendment_use": "QUOTATION_ONLY",
            "capabilities": ["QUOTATION_ONLY"],
            "proofs_sha256": legal["proofs_sha256"],
            "pending_target_documents": pending,
            "pending_targets_sha256": pending_sha,
        }
        return _attach_optional_comparison_capability(base, pin, manifest, legal, proofs)
    raise ReviewRequired("UNRESOLVED_OR_UNSCOPED_AMENDMENTS")


def verify_local_release(verifier, manifest_json, receipt_json, *, ticket, sequence, read_structured):
    """Return G3X evidence and an optional local approval to persist in verifier-owned storage."""
    verdict = verifier.verify_candidate(manifest_json, receipt_json, reservation_ref=ticket)
    if verdict["status"] != "PASS":
        return verdict, None
    try:
        pin = lookup_reservation(verifier.reservation_source,ticket)
        m = contract.ReleaseManifest.model_validate_json(manifest_json)
        r = contract.VerificationReceipt.model_validate_json(receipt_json)
        if (pin.corpus_id != "isolated-g4i" or pin.release_id != m.release_id
                or pin.receipt_sha256 != digest(r.model_dump(mode="json")) or type(sequence) is not int or sequence < 1):
            raise ValueError("LOCAL_RESERVATION_REQUIRED")
        with verifier.access.open_for(pin) as handles:
            binding, _ = verifier.access.attest(handles,pin)
            key = {"_id":pin.revision_id,"law_id":pin.law_id,"user_id":pin.owner_id,"writer_state":"INDEX_STAGED"}
            row = handles.collection.find_one(key)
            if not row or digest(row) != verdict["evidence"]["final_revision"]:
                raise ValueError("REVISION_CHANGED")
            staged_proofs = None
            if row["metadata"]["document_type"] == "AMENDMENT":
                with handles.driver.session(database=pin.scope.graph.name, default_access_mode="READ") as stage:
                    grows = stage.execute_read(
                        lambda tx: [r["row"] for r in tx.run(
                            PARTITION_QUERY, revision=pin.revision_id,
                            prefix=pin.revision_id + ":", limit=m.inventory.graph_count + 1,
                        )]
                    )
                doc_rows = [r for r in grows if r.get("kind") == "document" and r.get("legal_unit_id") == pin.law_id]
                if len(doc_rows) != 1:
                    raise ValueError("GRAPH_IDENTITY")
                staged_proofs = json.loads(doc_rows[0]["payload"]).get("amendment_proofs") or []
                if digest(staged_proofs) != verdict["evidence"]["legal"].get("proofs_sha256"):
                    raise ValueError("REVISION_CHANGED")
            policy = local_read_policy(row, pin, m, verdict["evidence"]["legal"], proofs=staged_proofs)
            if len(row["files"]) != 1:
                raise ValueError("ADDITIONAL_LEGAL_REVIEW_REQUIRED")
            ref = row["structured"]
            path = f"{pin.law_id}/revisions/{pin.revision_id}/structured/law.json"
            raw = read_structured(pin,path)
            if (ref["key"] != path or len(raw) != ref["size_bytes"] or sha256(raw).hexdigest() != ref["sha256"]
                    or digest(json.loads(raw)) != m.document_sha256):
                raise ValueError("STRUCTURED_HASH_MISMATCH")
            doc = json.loads(raw)["document"]
            if digest(handles.collection.find_one(key)) != digest(row) or lookup_reservation(verifier.reservation_source,ticket) != pin:
                raise ValueError("REVISION_CHANGED")
            verifier.access.attest(handles,pin,expected=binding)
        route = dict(environment="LOCAL_TEST",state="VERIFIED_CANDIDATE",release=m.release_id,
                law=pin.law_id,revision=pin.revision_id,owner=pin.owner_id,sequence=sequence,
                database=pin.scope.graph.name,index=pin.scope.index.name,number=doc["number"],type=doc["type"],
                original=row["files"][0],structured=ref,inventory=m.inventory.model_dump(),
                revision_sha256=digest(row),plan=m.writer_plan_sha256,document_sha256=m.document_sha256,
                verification_sha256=verdict["checksum_sha256"], **policy)
        route["approval_id"] = digest(route)
        return verdict, route
    except ReviewRequired as exc:
        return {**verdict, "local_approval": "BLOCKED", "local_reason": str(exc)}, None
    except Exception:
        return {**verdict,"local_approval":"BLOCKED","local_reason":"LOCAL_RELEASE_READBACK_OR_POLICY"}, None
