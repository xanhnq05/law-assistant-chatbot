"""Release verification against a real writer fixture with independent read-only fake handles."""
from contextlib import nullcontext
from dataclasses import replace
from importlib import import_module
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app.rag.revision_preview_identity import digest
from test_revision_preview07g3s import produced, probe


@pytest.fixture
def candidate(probe, monkeypatch, request):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    gate = import_module("release_verifier")
    trust = import_module("release_verifier_access")
    c = gate.contract
    def prepare(key="long"):
        row = probe.data["records"][key]
        preview = probe.run(key)
        rev = row["_id"]
        graph = [r for r in probe.data["rows"].values() if r["revision_id"] == rev]
        vectors = list(probe.data["namespaces"]["revision-" + rev].values())
        fields = dict(schema_version="1", law_id=row["law_id"], revision_id=rev, owner_id=row["user_id"],
                      corpus_id="offline-corpus", graph=dict(database_id="db-stage", partition_id=rev),
                      pinecone=dict(index_id="stage", namespace="revision-"+rev, dimension=384, metric="cosine"),
                      inventory=dict(graph_count=len(graph), graph_sha256=digest(graph),
                                     vector_count=len(vectors), vector_sha256=digest(vectors)),
                      originals=[dict(storage_key=f["supabase_path"], sha256=f["sha256"]) for f in row["files"]],
                      document_sha256=digest(preview["reconstructed"]), writer=preview["embedding"]["writer"],
                      writer_plan_sha256=row["writer_plan"], legal_provenance=dict(status="UNVERIFIED",
                      legal_status={"unknown":"UNKNOWN", "partial_expired":"PARTIAL"}[preview["reconstructed"]["document"]["status"]],
                      evidence_sha256=None))
        def original(bucket, key):
            assert bucket == row["bucket"]
            return bytes.fromhex(probe.data["original_hex"][key])
        def resource(provider, name):
            return trust.Resource(provider, provider + "-fixture", name)
        scope = trust.Scope(resource("mongo", "documents/document_revisions"), resource("neo4j", "stage"),
                            resource("neo4j", "active"), resource("pinecone", "stage"),
                            resource("pinecone", "serving"), resource("storage", row["bucket"]))
        readers = tuple(trust.ReaderIdentity(p, p+"-fixture", "reader", p+"-key", p+"-session")
                        for p in ("mongo","neo4j","pinecone","storage"))
        binding = trust.Binding(scope, readers)
        reads = trust.ReadHandles(probe.collection, probe.driver, probe.pc, original)
        def run(*, change=None, access=reads, pin_change=None, wire_change=None, receipt_change=None,
                trust_case=None, candidate_ref="operator-ticket"):
            # The fake operator approves a fixture manifest before any wire mutations.
            manifest = c.build_manifest(**{**fields, **(change or {})})
            receipt = c.VerificationReceipt(schema_version="1", release_id=manifest.release_id,
                       manifest_sha256=c.fingerprint(manifest), writer_plan_sha256=manifest.writer_plan_sha256,
                       state="CANDIDATE", verifier_id="independent-reservation-fixture",
                       readback_evidence_sha256=None, seal_evidence_sha256=None)
            approved = trust.Reservation(manifest.release_id, c.fingerprint(receipt), row["law_id"], rev,
                                         row["user_id"], "offline-corpus", row["bucket"], scope)
            pin = replace(approved, **(pin_change or {}))
            tickets = {"operator-ticket": pin}
            proof = trust.GrantEvidence(binding, scope.required_grants(approved),
                        frozenset((r.provider,r.authority,"writer") for r in readers),
                        "PROVIDER_INTROSPECTION", "offline-proof")
            def open_handles(requested):
                assert requested == scope
                return nullcontext(access)
            def observe(handles):
                assert handles is access
                return binding
            def review(handles):
                assert handles is access
                return proof
            factory = trust.AccessFactory(open_handles, observe, review)
            verifier = gate.ReleaseVerifier(tickets.get, factory)
            raw = manifest.model_dump(mode="json")
            raw.update(wire_change or {})
            wire_receipt = receipt.model_dump(mode="json")
            wire_receipt.update(receipt_change or {})
            if trust_case:
                verifier, raw, wire_receipt, candidate_ref = trust_case(
                    verifier, proof, tickets, raw, wire_receipt, candidate_ref)
            result = verifier.verify_candidate(json.dumps(raw), json.dumps(wire_receipt), reservation_ref=candidate_ref)
            assert result["checksum_sha256"] == digest({k:v for k,v in result.items() if k!="checksum_sha256"})
            assert result["candidate_state"] in (None, "VERIFIED_CANDIDATE")
            request.node.user_properties.append(("verification", result))
            return result
        probe.calls.clear()
        return NS(run=run, graph=graph, vectors=vectors, row=row, reads=reads, fields=fields, preview=preview)
    return prepare


@pytest.mark.parametrize("key,has_citations", [("long",True), ("short",True), ("unknown",False),
                                               ("heading",False), ("unverified",True)])
def test_candidate_without_seal(candidate, key, has_citations):
    case = candidate(key)
    out = case.run()
    assert (out["status"], out["candidate_state"]) == ("PASS","VERIFIED_CANDIDATE"), out
    assert bool(out["evidence"]["quotation"]["admitted"]) == has_citations
    assert out["evidence"]["application"]["admitted"] == 0
    assert out["evidence"]["revision"] == out["evidence"]["final_revision"]


@pytest.mark.parametrize("fault,expected,code", [
    ("wire","FAIL","INVALID_MANIFEST"), ("candidate_receipt","FAIL","CANDIDATE_RECEIPT_MISMATCH"),
    ("graph","FAIL","GRAPH_COUNT"), ("vector","FAIL","VECTOR_INVENTORY"),
    ("mixed","FAIL","VECTOR_IDENTITY"), ("owner_hidden","FAIL","GRAPH_IDENTITY"),
    ("document_digest","FAIL","DOCUMENT_HASH"), ("graph_digest","FAIL","RELEASE_INVENTORY"),
    ("original","FAIL","ORIGINAL_HASH"), ("encoder","FAIL","EMBEDDING_MISMATCH"),
    ("forged_binding","FAIL","EMBEDDING_RECEIPT_MISMATCH"), ("legacy","BLOCKED","MODEL_IDENTITY_UNVERIFIED"),
    ("pending","BLOCKED","REVISION_NOT_READY_OR_NOT_OWNED"), ("status","FAIL","LEGAL_STATUS_MISMATCH"),
    ("forged_provenance","BLOCKED","LEGAL_REVIEW_REQUIRED"), ("race","FAIL","RECEIPT_CHANGED"),
    ("writer","BLOCKED","READ_ONLY_ACCESS_UNVERIFIED"), ("write_grant","BLOCKED","READ_ONLY_ACCESS_UNVERIFIED"),
    ("offline","BLOCKED","READBACK_UNAVAILABLE"), ("wrong_corpus","FAIL","RESERVATION_MISMATCH"),
    ("wrong_destination","FAIL","RELEASE_DESTINATION"),
    ("missing_reservation","BLOCKED","RESERVATION_MISSING"), ("writer_seal","FAIL","CANDIDATE_RECEIPT_MISMATCH"),
    ("extra_vector_metadata","FAIL","VECTOR_METADATA_SCHEMA"), ("original_race","FAIL","ORIGINAL_HASH"),
])
def test_rejects_or_blocks(candidate, probe, fault, expected, code):
    case = candidate()
    row = case.row
    args = {}
    if fault == "wire":
        args["wire_change"] = {"owner_id":"other"}
    elif fault == "candidate_receipt":
        args["receipt_change"] = {"verifier_id":"forged"}
    elif fault == "graph":
        del probe.data["rows"][case.graph[-1]["stage_id"]]
    elif fault == "vector":
        del probe.data["namespaces"]["revision-"+row["_id"]][case.vectors[0]["id"]]
    elif fault == "mixed":
        case.vectors[0]["metadata"]["revision_id"] = probe.data["records"]["short"]["_id"]
    elif fault == "owner_hidden":
        case.graph[-1]["law_id"] = "OTHER"
    elif fault == "document_digest":
        args["change"] = {"document_sha256":"0"*64}
    elif fault == "graph_digest":
        args["change"] = {"inventory":dict(case.fields["inventory"],graph_sha256="0"*64)}
    elif fault == "original":
        args["access"] = replace(case.reads, read_original=lambda *_: b"wrong")
    elif fault == "encoder":
        probe.configure("b", b"another artifact")
    elif fault == "forged_binding":
        row["embedding_binding"]["vector_sha256"] = "1"*64
        row["embedding_binding_sha256"] = digest(row["embedding_binding"])
    elif fault == "legacy":
        del row["embedding_binding"], row["embedding_binding_sha256"]
    elif fault == "pending":
        row["writer_step"] = "graph"
    elif fault == "status":
        args["change"] = {"legal_provenance":dict(case.fields["legal_provenance"],legal_status="ACTIVE")}
    elif fault == "forged_provenance":
        args["change"] = {"legal_provenance":dict(case.fields["legal_provenance"],status="VERIFIED",evidence_sha256="1"*64)}
    elif fault == "race":
        probe.faults.add("race")
    elif fault == "writer":
        def writer(verifier, proof, tickets, raw, receipt, ref):
            first, *rest = proof.binding.readers
            actual = replace(proof.binding, readers=(replace(first, principal="writer"), *rest))
            factory = replace(verifier.access, observe=lambda _: actual, review=lambda _: replace(proof, binding=actual))
            return replace(verifier, access=factory), raw, receipt, ref
        args["trust_case"] = writer
    elif fault == "write_grant":
        def writer_grant(verifier, proof, tickets, raw, receipt, ref):
            extra = (proof.binding.scope.index, "upsert", "")
            factory = replace(verifier.access, review=lambda _: replace(proof, grants=proof.grants | {extra}))
            return replace(verifier, access=factory), raw, receipt, ref
        args["trust_case"] = writer_grant
    elif fault == "offline":
        def timeout(*_):
            raise TimeoutError("must never echo backend diagnostics")
        args["access"] = replace(case.reads, read_original=timeout)
    elif fault == "wrong_corpus":
        args["pin_change"] = {"corpus_id":"other"}
    elif fault == "wrong_destination":
        args["change"] = {"graph":dict(case.fields["graph"],partition_id="other")}
    elif fault == "missing_reservation":
        args["pin_change"] = {"receipt_sha256":""}
    elif fault == "writer_seal":
        args["receipt_change"] = dict(state="SEALED_VERIFIED", seal_evidence_sha256="1"*64,
                                      readback_evidence_sha256="2"*64)
    elif fault == "extra_vector_metadata":
        case.vectors[0]["metadata"]["alternate_text"] = "unverified external payload"
    elif fault == "original_race":
        read = case.reads.read_original
        calls = []
        def changing_original(bucket, key):
            calls.append(key)
            return read(bucket, key) if len(calls) == 1 else b"changed"
        args["access"] = replace(case.reads, read_original=changing_original)
    result = case.run(**args)
    assert (result["status"],result["reason_codes"],result["candidate_state"]) == (expected,[code],None), result


def test_self_consistent_receipt_with_wrong_vector_content(candidate):
    case = candidate()
    case.vectors[0]["metadata"]["content_sha256"] = "a"*64
    vector_sha = digest(case.vectors)
    plan = digest([{"graph_id":"db-stage","vector_host":"stage.example"},case.graph,case.vectors])
    row = case.row
    row["writer_plan"] = plan
    row["embedding_binding"].update(writer_plan_sha256=plan, vector_sha256=vector_sha)
    row["embedding_binding_sha256"] = digest(row["embedding_binding"])
    out = case.run(change={"writer_plan_sha256":plan,"inventory":dict(case.fields["inventory"],vector_sha256=vector_sha)})
    assert out["reason_codes"] == ["VECTOR_LEGAL_CONTENT"]


def test_claimed_valid_edge_needs_independent_review(candidate):
    case = candidate("verified")
    assert case.run()["reason_codes"] == ["PROOF_REVIEW_REQUIRED"]
    proof, = case.preview["proofs"]
    reviewed = digest([case.row["law_id"],case.row["_id"],proof])
    assert case.run(pin_change={"reviewed_proofs":frozenset({reviewed})})["status"] == "PASS"


def test_change_after_last_preview_fails(candidate, monkeypatch):
    case = candidate()
    find = case.reads.collection.find_one
    reads = []
    def changed(key):
        row = find(key)
        reads.append(key)
        if len(reads) == 8:
            return dict(row, job_id="new-fence")
        return row
    monkeypatch.setattr(case.reads.collection, "find_one", changed)
    result = case.run()
    assert result["stopped_at"] == "final_revision" and result["reason_codes"] == ["RECEIPT_CHANGED"]


@pytest.mark.parametrize("fault,reason", [("source","CITATION_OWNER"),("message","MESSAGE_MAPPING"),
                                          ("edge","UNVERIFIED_AMENDMENT")])
def test_unsafe_preview_cannot_pass(candidate, monkeypatch, fault, reason):
    case = candidate("unverified")
    gate = import_module("release_verifier")
    run = gate.preview_revision
    def damaged(**kw):
        result = run(**kw)
        src = result["sources"][0]
        if fault == "source":
            src["source_provenance"]["source_version"] = "wrong"
        elif fault == "message":
            result["messages"][-1]["content"] = "wrong"
        else:
            proof, = result["proofs"]
            src["related_amendments"].append(dict(source_document_id=result["law_id"],source_revision=result["revision_id"],
                source_id=proof["source"],target_id=proof["target"],type=proof["operation"],target_document_id="other",
                target_revision=None,target_document_sha256=None))
        return result
    monkeypatch.setattr(gate, "preview_revision", damaged)
    assert case.run()["reason_codes"] == [reason]
