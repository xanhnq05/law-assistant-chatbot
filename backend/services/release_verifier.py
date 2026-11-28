"""Repository-local candidate verifier. Run with the RAG environment and backend/services on sys.path.

The operator constructs ReleaseVerifier with independent reservation and access sources.
"""
import hashlib
from contextlib import ExitStack
from dataclasses import dataclass
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from pydantic import ValidationError
from pymongo import ReadPreference
from pymongo.read_concern import ReadConcern

from app.rag.revision_preview import preview_revision
from app.rag.revision_preview_identity import PreviewError, digest, require
from app.rag.revision_preview_store import indexed_units
from app.rag.admission import GRANULAR_NOTICE, OMISSION_NOTICE
from release_verifier_access import AccessFactory, ReadHandles, lookup_reservation

# The two services share a package name. Document's services/__init__ also imports
# storage clients. Load only these two pure modules from the trusted checkout.
def _document_contract(name):
    path = Path(__file__).resolve().parent / "document-service" / "app" / "services" / (name + ".py")
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


contract = _document_contract("release_contract")
build_units = _document_contract("vector_units").build_units

BLOCKERS = {"READ_ONLY_ACCESS_UNVERIFIED", "MODEL_IDENTITY_UNVERIFIED", "ENCODER_RUNTIME_UNVERIFIED",
            "REVISION_NOT_READY_OR_NOT_OWNED", "PROOF_REVIEW_REQUIRED", "LEGAL_REVIEW_REQUIRED",
            "READBACK_UNAVAILABLE", "RESERVATION_MISSING", "PREVIEW_QUERY_EMPTY",
            "READ_RESOURCE_MISMATCH", "READ_SESSION_CHANGED", "RESERVATION_CHANGED",
            "MONGO_NETWORK_DISABLED", "MONGO_READER_CREDENTIALS_UNAVAILABLE",
            "MONGO_READ_TIMEOUT", "MONGO_READ_UNAVAILABLE", "MONGO_PRIMARY_UNVERIFIED",
            "MONGO_ACCESS_UNVERIFIED"}


def original_inventory(manifest, row, pin, session):
    require(row["bucket"] == pin.bucket and len(row["files"]) == len(manifest.originals), "ORIGINAL_INVENTORY")
    for ordinal, (entry, original) in enumerate(zip(row["files"], manifest.originals)):
        key = f"{pin.law_id}/revisions/{pin.revision_id}/original/{ordinal}"
        require(key == entry["supabase_path"] == original.storage_key and entry["sha256"] == original.sha256,
                "ORIGINAL_INVENTORY")
        payload = session.read_original(pin.bucket, key)
        require(isinstance(payload, bytes) and len(payload) == entry["size_bytes"]
                and hashlib.sha256(payload).hexdigest() == original.sha256, "ORIGINAL_HASH")


def check_preview(out, manifest, *, application):
    evidence = {e["evidence_id"]: e for e in out["legal_context"]["evidence"]}
    units = indexed_units(out["reconstructed"])
    receipt = out["receipt"]
    items = receipt["items"]
    require([i["evidence_id"] for i in items] == list(evidence), "ADMISSION_INVENTORY")
    sent = [i for i in items if i["sent"]]
    require(bool(sent) == receipt["invoked"] == bool(out["messages"])
            and len(sent) == len(out["sources"]), "CITATION_MAPPING")
    require(all(i["citation_index"] is None and not i["text"] for i in items if not i["sent"]),
            "OMITTED_CITATION")
    if application or manifest.legal_provenance.legal_status != "PARTIAL":
        require(not sent, "UNSUPPORTED_LEGAL_CONCLUSION")
    parts = []
    for n, (item, src) in enumerate(zip(sent, out["sources"]), 1):
        ev = evidence[item["evidence_id"]]
        meta = ev["metadata"]
        p = src["source_provenance"]
        require(not ev["is_active"] and meta["applicability"]["conclusion_allowed"] is False
                and meta["verification_state"] == "partial", "UNSUPPORTED_LEGAL_CONCLUSION")
        require(ev["stable_id"]["document_id"] == manifest.law_id and p["source_version"] == str(manifest.revision_id)
                and p["source_json_sha256"] == manifest.document_sha256
                and p["raw_node_id"] == meta["pinecone_meta"]["raw_node_id"]
                and p["raw_node_id"] in out["readback"]["unit_hashes"], "CITATION_OWNER")
        chapter, article, clause = units[p["raw_node_id"]]
        require(ev["stable_id"]["article_id"] == article["id"]
                and ev["stable_id"]["clause_id"] == (clause["id"] if clause else None)
                and ev["stable_id"]["chapter_id"] == chapter["id"]
                and str(src["chapter_number"]) == str(chapter["number"])
                and str(src["article_number"]) == str(article["number"])
                and str(src["clause_number"]) == (str(clause["number"]) if clause else ""),
                "CITATION_OWNER")
        require(item["citation_index"] == n and item["state"] == "full" and item["omitted_chars"] == 0
                and item["text"] == src["context_block"] == ev["context_block"]
                and src["citation"] == meta["citation"], "CITATION_MAPPING")
        passages = {} if clause else {article["id"]: article["text"]}
        for c in [clause] if clause else article["clauses"]:
            passages[c["id"]] = c["text"]
            passages.update({point["id"]: point["text"] for point in c["points"]})
        segments = meta["raw_legal_segments"]
        require(all(passages.get(s["node_id"]) == s["text"] for s in segments)
                and any(s["text"].strip() and s["text"].strip() in item["text"] for s in segments),
                "STRUCTURAL_CITATION")
        parts.append(f"[{n}] {item['text']}")
    rendered = "\n\n---\n\n".join(parts)
    allowed = {rendered}
    if sent:
        allowed.update(notice + "\n\n" + rendered for notice in (OMISSION_NOTICE, GRANULAR_NOTICE))
    require(receipt["context_text"] in allowed, "CITATION_MAPPING")
    if sent:
        _, marker, body = out["messages"][-1]["content"].partition("\n\nCác điều luật liên quan:\n")
        require(marker and body == receipt["context_text"], "MESSAGE_MAPPING")
    return dict(admitted=len(sent), receipt_sha256=digest(receipt), messages_sha256=digest(out["messages"]),
                sources_sha256=digest(out["sources"]))


def check_legal(out, manifest, pin):
    status = {"unknown": "UNKNOWN", "partial_expired": "PARTIAL", "expired": "INACTIVE"}
    observed = status[out["reconstructed"]["document"]["status"]]
    provenance = manifest.legal_provenance
    require(provenance.legal_status == observed and provenance.status != "MISMATCH", "LEGAL_STATUS_MISMATCH")
    require(provenance.status == "UNVERIFIED" and provenance.evidence_sha256 is None, "LEGAL_REVIEW_REQUIRED")
    allowed = set()
    for proof in out["proofs"]:
        require(proof["status"] in {"valid", "invalid", "ambiguous", "unresolved"}, "AMENDMENT_PROOF")
        if proof["status"] == "valid":
            require(digest([pin.law_id, pin.revision_id, proof]) in pin.reviewed_proofs, "PROOF_REVIEW_REQUIRED")
            allowed.add((proof["source"], proof["target"], proof["operation"], proof["target_endpoint"]["document_id"],
                         proof["target_revision"], proof["target_document_sha256"]))
    for item in [*out["blocks"], *out["sources"]]:
        for edge in item["related_amendments"]:
            require(edge["source_document_id"] == pin.law_id and edge["source_revision"] == pin.revision_id
                    and (edge["source_id"], edge["target_id"], edge["type"], edge["target_document_id"],
                         edge["target_revision"], edge["target_document_sha256"]) in allowed, "UNVERIFIED_AMENDMENT")


@dataclass(frozen=True)
class ReleaseVerifier:
    """Operator-wired verifier. Requests supply candidate bytes and an opaque reservation reference."""
    reservation_source: object
    access: AccessFactory

    def verify_candidate(self, manifest_json, receipt_json, *, reservation_ref):
        return _verify_candidate(self, manifest_json, receipt_json, reservation_ref)


def _verify_candidate(verifier, manifest_json, receipt_json, ref):
    evidence = {}
    step = "reservation"
    completed = False
    result = dict(status="BLOCKED", candidate_state=None, release_id=None, evidence=evidence)
    try:
        with ExitStack() as stack:
            pin = lookup_reservation(verifier.reservation_source, ref)
            step = "manifest"
            m = contract.ReleaseManifest.model_validate_json(manifest_json)
            r = contract.VerificationReceipt.model_validate_json(receipt_json)
            require(m.release_id == pin.release_id and m.corpus_id == pin.corpus_id and m.owner_id == pin.owner_id
                    and str(m.revision_id) == pin.revision_id and m.law_id == pin.law_id, "RESERVATION_MISMATCH")
            require(r.state == "CANDIDATE" and r.seal_evidence_sha256 is None
                    and digest(r.model_dump(mode="json")) == pin.receipt_sha256
                    and r.release_id == m.release_id and r.writer_plan_sha256 == m.writer_plan_sha256
                    and r.manifest_sha256 == contract.fingerprint(m), "CANDIDATE_RECEIPT_MISMATCH")
            result["release_id"] = m.release_id
            evidence[step] = dict(manifest_sha256=r.manifest_sha256, receipt_sha256=pin.receipt_sha256)
            step = "access"
            require(isinstance(verifier.access, AccessFactory), "READ_ONLY_ACCESS_UNVERIFIED")
            require(m.pinecone.index_id == pin.scope.index.name, "READ_RESOURCE_MISMATCH")
            s = stack.enter_context(verifier.access.open_for(pin))
            require(isinstance(s, ReadHandles), "READ_ONLY_ACCESS_UNVERIFIED")
            binding, evidence[step] = verifier.access.attest(s, pin)

            def recheck():
                require(lookup_reservation(verifier.reservation_source, ref) == pin, "RESERVATION_CHANGED")
                verifier.access.attest(s, pin, expected=binding)

            step = "revision"
            coll = s.collection.with_options(read_concern=ReadConcern("majority"), read_preference=ReadPreference.PRIMARY)
            key = dict(_id=pin.revision_id, law_id=pin.law_id, doc_id=pin.law_id, user_id=pin.owner_id,
                       writer_state="INDEX_STAGED", writer_step="complete", state="STAGED")
            row = coll.find_one(key)
            require(row and all(row.get(k) == v for k, v in key.items()), "REVISION_NOT_READY_OR_NOT_OWNED")
            evidence[step] = digest(row)
            step = "originals"
            original_inventory(m, row, pin, s)
            evidence[step] = digest([v.model_dump() for v in m.originals])
            for mode, question in [("quotation", "Trích nguyên văn bản gốc."), ("application", "Quy định này hiện nay còn áp dụng không?")]:
                step = "staging_readback"
                recheck()
                out = preview_revision(question=question, law_id=pin.law_id, revision_id=pin.revision_id,
                                       principal=pin.owner_id, collection=s.collection, driver=s.driver, pc=s.pc,
                                       database=pin.scope.graph.name, index_name=pin.scope.index.name, top_k=32, release_readback=True)
                obs = out["readback"]
                require(obs["revision_sha256"] == evidence["revision"], "RECEIPT_CHANGED")
                require(out["matches"], "PREVIEW_QUERY_EMPTY")
                require(obs["graph"] == m.graph.model_dump() and obs["pinecone"] == m.pinecone.model_dump(),
                        "RELEASE_DESTINATION")
                require(obs["inventory"] == m.inventory.model_dump() and out["writer_plan"] == m.writer_plan_sha256,
                        "RELEASE_INVENTORY")
                require(digest(out["reconstructed"]) == m.document_sha256, "DOCUMENT_HASH")
                unit_hashes = {u["id"]: digest(u) for u in build_units([out["reconstructed"]])}
                require(unit_hashes == obs["unit_hashes"], "VECTOR_LEGAL_CONTENT")
                evidence[step] = {**obs["inventory"], "document_sha256": m.document_sha256,
                                  "vector_units_sha256": digest(unit_hashes), "writer_plan": out["writer_plan"]}
                step = "embedding"
                reader = dict(out["embedding"]["reader"])
                require(reader.pop("runtime_status") == "MATCHED" and out["embedding"]["writer"] == m.writer.model_dump(mode="json"),
                        "EMBEDDING_MISMATCH")
                gate = contract.check_compatibility(m, r, contract.EncoderObservation.model_validate(reader),
                                                    trusted_receipt_sha256=pin.receipt_sha256)
                require(gate == contract.GateResult.EMBEDDING_COMPATIBLE, gate.value)
                evidence[step] = reader["identity_sha256"]
                step = "legal"
                check_legal(out, m, pin)
                evidence[step] = dict(status=m.legal_provenance.legal_status, proofs_sha256=digest(out["proofs"]))
                if out["proofs"]:
                    evidence[step]["all_scoped_verified"] = all(
                        p.get("profile") == "scoped-v1" and p["status"] == "valid" for p in out["proofs"])
                    evidence[step]["proof_summary"] = {
                        "total": len(out["proofs"]),
                        "valid": sum(1 for p in out["proofs"] if p.get("profile") == "scoped-v1" and p["status"] == "valid"),
                        "missing_target": sum(1 for p in out["proofs"]
                                              if p.get("profile") == "scoped-v1" and p["status"] == "unresolved"
                                              and set(p.get("codes") or []) <= {"TARGET_DOCUMENT_NOT_AVAILABLE", "TARGET_REVISION_REQUIRED"}
                                              and bool(p.get("codes"))
                                              and bool((p.get("target_endpoint") or {}).get("document_id"))),
                        "non_provision_appendix_or_form": sum(1 for p in out["proofs"]
                                                              if p.get("profile") == "scoped-v1" and p["status"] == "unresolved"
                                                              and p.get("codes") == ["UNSUPPORTED_APPENDIX_OR_FORM_TARGET"]
                                                              and bool((p.get("target_endpoint") or {}).get("document_id"))),
                        "blocking": sum(1 for p in out["proofs"]
                                        if not (
                                            p.get("profile") == "scoped-v1" and (
                                                p["status"] == "valid"
                                                or (p["status"] == "unresolved"
                                                    and bool((p.get("target_endpoint") or {}).get("document_id"))
                                                    and (
                                                        (set(p.get("codes") or []) <= {"TARGET_DOCUMENT_NOT_AVAILABLE", "TARGET_REVISION_REQUIRED"}
                                                         and bool(p.get("codes")))
                                                        or p.get("codes") == ["UNSUPPORTED_APPENDIX_OR_FORM_TARGET"]
                                                    ))
                                            )
                                        )),
                    }
                    pending_targets = sorted({
                        (p.get("target_endpoint") or {}).get("document_id")
                        for p in out["proofs"]
                        if p.get("profile") == "scoped-v1" and p["status"] == "unresolved"
                        and (
                            (set(p.get("codes") or []) <= {"TARGET_DOCUMENT_NOT_AVAILABLE", "TARGET_REVISION_REQUIRED"}
                             and bool(p.get("codes")))
                            or p.get("codes") == ["UNSUPPORTED_APPENDIX_OR_FORM_TARGET"]
                        )
                        and (p.get("target_endpoint") or {}).get("document_id")
                    })
                    evidence[step]["pending_target_documents"] = pending_targets
                    evidence[step]["pending_targets_sha256"] = digest(pending_targets)
                    evidence[step]["quotation_only_eligible"] = (
                        evidence[step]["proof_summary"]["blocking"] == 0
                    )
                step = mode
                evidence[step] = check_preview(out, m, application=mode == "application")
            step = "final_originals"
            recheck()
            original_inventory(m, row, pin, s)
            evidence[step] = evidence["originals"]
            step = "final_revision"
            require(digest(coll.find_one(key)) == evidence["revision"], "RECEIPT_CHANGED")
            evidence[step] = evidence["revision"]
            step = "final_access"
            recheck()
            completed = True
        require(completed, "READBACK_UNAVAILABLE")
        result.update(status="PASS", candidate_state="VERIFIED_CANDIDATE", reason_codes=[])
    except PreviewError as exc:
        code = str(exc)
        result.update(status="BLOCKED" if code in BLOCKERS else "FAIL", reason_codes=[code], stopped_at=step)
    except (ValidationError, KeyError, ValueError, TypeError, AttributeError, OverflowError):
        result.update(status="FAIL", reason_codes=["INVALID_" + step.upper()], stopped_at=step)
    except Exception:
        # Do not emit provider errors, which may contain credentials.
        result.update(status="BLOCKED", reason_codes=["READBACK_UNAVAILABLE"], stopped_at=step)
    result["checksum_sha256"] = digest(result)
    return result
