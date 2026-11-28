"""TASK07G4K: Publication policy & reader capability isolation tests (Capabilities A vs B vs C)."""
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app.rag.publication_reader import RequestCatalog, explicit_quote
from app.rag.revision_preview import proof_edges
from app.rag.revision_preview_identity import digest


def _load_local_release(monkeypatch):
    services = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(services))
    monkeypatch.syspath_prepend(str(services / "release-runner"))
    import local_release
    return local_release


def test_pending_target_quotation_policy_requires_explicit_binding_and_blocks_ambiguous(monkeypatch):
    lr = _load_local_release(monkeypatch)
    pin = NS(owner_id="admin-1", law_id="D790-2034-ND-CP", revision_id="rev-790",
             release_id="rel-790", reviewed_proofs=set())
    row = {"metadata": {"document_type": "AMENDMENT"}}
    manifest = NS(document_sha256="doc-sha")
    pending = ["D618-2033-ND-CP"]
    pending_sha = digest(pending)
    legal = {
        "status": "UNKNOWN",
        "proofs_sha256": "proofs-sha",
        "all_scoped_verified": False,
        "quotation_only_eligible": True,
        "pending_target_documents": pending,
        "pending_targets_sha256": pending_sha,
    }
    # Without operator approval binding pending_targets_sha256 -> blocked!
    with pytest.raises(lr.ReviewRequired, match="PENDING_TARGET_QUOTATION_REVIEW_REQUIRED"):
        lr.local_read_policy(row, pin, manifest, legal)

    # Standard V1 approval (without pending targets) cannot authorize a release with missing targets!
    v1_token = digest(["LOCAL_TEST_QUOTATION_ONLY_V1", pin.owner_id, pin.law_id, pin.revision_id,
                       pin.release_id, manifest.document_sha256, legal["proofs_sha256"]])
    pin.reviewed_proofs.add(v1_token)
    with pytest.raises(lr.ReviewRequired, match="PENDING_TARGET_QUOTATION_REVIEW_REQUIRED"):
        lr.local_read_policy(row, pin, manifest, legal)

    # Explicit pending-target operator decision authorizes ONLY Capability A (QUOTATION_ONLY)
    pending_token = digest([
        "LOCAL_TEST_QUOTATION_ONLY_PENDING_TARGETS_V1",
        pin.owner_id, pin.law_id, pin.revision_id,
        pin.release_id, manifest.document_sha256,
        legal["proofs_sha256"], pending_sha,
    ])
    pin.reviewed_proofs.add(pending_token)
    policy = lr.local_read_policy(row, pin, manifest, legal)
    assert policy == {
        "amendment_use": "QUOTATION_ONLY",
        "capabilities": ["QUOTATION_ONLY"],
        "proofs_sha256": "proofs-sha",
        "pending_target_documents": ["D618-2033-ND-CP"],
        "pending_targets_sha256": pending_sha,
    }

    # Any invalid/ambiguous/unscoped blocker sets quotation_only_eligible=False -> strictly BLOCKED!
    with pytest.raises(lr.ReviewRequired, match="UNRESOLVED_OR_UNSCOPED_AMENDMENTS"):
        lr.local_read_policy(row, pin, manifest, {**legal, "quotation_only_eligible": False})


def test_proof_edges_supports_multi_target_pins_and_never_emits_pending_target_edges():
    rev_a = "09a51230-631f-4480-960b-85ad284df046"
    rev_b = "19b51230-631f-4480-960b-85ad284df047"
    valid_a = dict(
        profile="scoped-v1", kind="REPLACE_UNIT", source="D790-A-2-K1", target="D410-A-4-K2",
        status="valid", operation="AMENDS", target_revision=rev_a, target_document_sha256="a" * 64,
        codes=[], instruction="Sửa đổi khoản 2 Điều 4",
        target_endpoint=dict(document_id="D410-2031-ND-CP"),
        source_endpoint=dict(document_id="D790-2034-ND-CP"),
    )
    valid_b = dict(
        profile="scoped-v1", kind="REPEAL_UNIT", source="D790-A-3-K1", target="D512-A-6",
        status="valid", operation="REPEALS", target_revision=rev_b, target_document_sha256="b" * 64,
        codes=[], instruction="Bãi bỏ Điều 6",
        target_endpoint=dict(document_id="D512-2032-ND-CP"),
        source_endpoint=dict(document_id="D790-2034-ND-CP"),
    )
    pending_c = dict(
        profile="scoped-v1", kind="REPLACE_UNIT", source="D790-A-4-K1", target=None,
        status="unresolved", operation="AMENDS", target_revision=None, target_document_sha256=None,
        codes=["TARGET_DOCUMENT_NOT_AVAILABLE"], instruction="Sửa đổi khoản 1 Điều 9",
        target_endpoint=dict(document_id="D618-2033-ND-CP", article_id="9", clause_id="1"),
        source_endpoint=dict(document_id="D790-2034-ND-CP"),
    )
    root = dict(
        id="D790-2034-ND-CP",
        manifest_metadata=dict(
            document_type="AMENDMENT",
            amends_document_id="D410-2031-ND-CP",
            amends_revision_id=rev_a,
            target_revisions={"D410-2031-ND-CP": rev_a, "D512-2032-ND-CP": rev_b},
        ),
        amendment_proofs=[valid_a, valid_b, pending_c],
    )
    edges = proof_edges(root, "rev-790")
    assert set(edges) == {"D790-A-2-K1", "D790-A-3-K1"}
    assert "D790-A-4-K1" not in edges


@pytest.mark.parametrize(("query", "provisions", "refs_count", "expected"), [
    ("Trích nguyên văn khoản 2 Điều 27 Nghị định số 790/2034/NĐ-CP.", [{"article_number": "27", "clause_number": "2"}], 1, True),
    ("Đọc nguyên văn Điều 28 của Nghị định 790/2034/NĐ-CP", [{"article_number": "28"}], 1, True),
    # Capability B (cross-document comparison) must be rejected under QUOTATION_ONLY!
    ("Đối chiếu khoản 2 Điều 27 Nghị định số 790/2034/NĐ-CP với Nghị định số 410/2031/NĐ-CP.", [{"article_number": "27", "clause_number": "2"}], 2, False),
    # Capability C (current legal effect / applicability conclusion) must be rejected under QUOTATION_ONLY!
    ("Hiện nay quy định tại khoản 2 Điều 27 Nghị định số 790/2034/NĐ-CP đã có hiệu lực áp dụng chưa?", [{"article_number": "27", "clause_number": "2"}], 1, False),
    ("Ngày 01/08/2034 áp dụng mức phạt nào theo Điều 27 Nghị định số 790/2034/NĐ-CP?", [{"article_number": "27"}], 1, False),
])
def test_quotation_only_enforces_capability_a_and_denies_b_and_c(query, provisions, refs_count, expected):
    cleaned = {"original": query, "query_understanding": {"source_provisions": provisions}}
    route = {"type": "Nghị định", "number": "790/2034/NĐ-CP"}
    allowed = (refs_count == 1) and explicit_quote(cleaned, route)
    assert allowed is expected


def test_request_catalog_rejects_pending_target_tampering_and_mixed_scope(monkeypatch):
    proofs = [{
        "profile": "scoped-v1",
        "status": "unresolved",
        "codes": ["TARGET_DOCUMENT_NOT_AVAILABLE"],
        "target_endpoint": {"document_id": "D618-2033-ND-CP"},
    }]
    route = dict(
        environment="LOCAL_TEST", state="VERIFIED_CANDIDATE", law="D790-2034-ND-CP",
        revision="rev-790", owner="admin", database="neo4j", index="stage",
        plan="plan-1", inventory={"graph_count": 1}, revision_sha256="rev-sha",
        type="Nghị định", number="790/2034/NĐ-CP",
        amendment_use="QUOTATION_ONLY", capabilities=["QUOTATION_ONLY"],
        proofs_sha256=digest(proofs),
        pending_target_documents=["D999-2033-ND-CP"],  # mismatched pending target list!
        pending_targets_sha256=digest(["D999-2033-ND-CP"]),
    )
    from contextlib import nullcontext
    import app.rag.publication_reader as pr
    monkeypatch.setattr(pr, "read_revision", lambda *a, **kw: {
        "writer_plan": "plan-1",
        "readback": {"inventory": {"graph_count": 1}, "revision_sha256": "rev-sha"},
        "root": {"manifest_metadata": {"document_type": "AMENDMENT"}, "amendment_proofs": proofs},
    })
    cat = RequestCatalog("snap-1", {"generation": 1, "routes": {"D790-2034-ND-CP": route}},
                         lambda r: nullcontext(NS(collection=None, driver=None, pc=None)))
    cleaned = {
        "original": "Trích nguyên văn khoản 1 Điều 4 Nghị định số 790/2034/NĐ-CP.",
        "query_understanding": {
            "document_references": [{"document_type": "nghị định", "literal": "Nghị định số 790/2034/NĐ-CP"}],
            "source_provisions": [{"article_number": "4", "clause_number": "1"}],
        },
    }
    with pytest.raises(Exception, match="PENDING_TARGET_SCOPE_CHANGED"):
        cat.retrieve(engine=None, cleaned=cleaned, query_vector=[0.0]*384, top_k=5, query_text="q")
