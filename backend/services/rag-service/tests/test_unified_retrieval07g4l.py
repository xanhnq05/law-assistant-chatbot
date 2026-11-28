"""TASK07G4L: Unit tests for B2 multi-document understanding, Capability B policy, unified B4 reader, and B5 provenance."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from app.rag.publication_reader import PublicationReader, RequestCatalog, covers, documentary_quotation_allowed
from app.rag.revision_preview_identity import PreviewError, digest
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import build_legal_context, build_sources_from_legal_context
from app.rag.steps.generator import step_generate_answer
from app.rag.steps.scope import normalize_query_scope


def _load_local_release(monkeypatch):
    services = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(services))
    monkeypatch.syspath_prepend(str(services / "release-runner"))
    import local_release
    return local_release


def test_b2_multi_document_shorthand_coordinated_provisions_and_temporal_scope():
    # Coordinated provisions sharing trailing document + bare-number pair ("của 151 từ 184 và 236")
    u1 = normalize_query_scope(
        "Đối chiếu hai thay đổi riêng đối với khoản 2 Điều 7 và khoản 1 Điều 9 của 151 từ 184 và 236."
    )
    assert [r["number"] for r in u1["document_references"]] == ["151", "184", "236"]
    provs = u1["source_provisions"] + u1["target_provisions"]
    assert [(p["article_number"], p["clause_number"], p["document_reference_index"]) for p in provs] == [
        ("7", "2", 0),
        ("9", "1", 0),
    ]
    assert u1["requested_capability"] == "SCOPED_AMENDMENT_COMPARISON"

    # Multi-aspect query ("ngày hiệu lực của 184 và nội dung mới của khoản 2 Điều 27 văn bản 151")
    u2 = normalize_query_scope(
        "Cho biết ngày hiệu lực của 184 và nội dung mới của khoản 2 Điều 27 văn bản 151."
    )
    assert [r["number"] for r in u2["document_references"]] == ["184", "151"]
    assert len(u2["query_aspects"]) == 2
    assert u2["asks_written_effective_date"] is True
    assert u2["as_of_date"] is None

    # Point-in-time applicability query -> Capability C with ISO as_of_date
    u3 = normalize_query_scope(
        "Ngày 30/06/2025, có thể áp dụng nội dung khoản 2 Điều 27 Nghị định 184 không?"
    )
    assert u3["as_of_date"] == "2025-06-30"
    assert u3["requested_capability"] == "TEMPORAL_OR_CURRENT_APPLICABILITY"

    # Unrelated speed/money/malformed year numbers never become document references
    assert normalize_query_scope("Chạy quá tốc độ 14 km/h bị phạt từ 4 đến 6 triệu đồng?")["document_references"] == []
    assert normalize_query_scope("Nghị định 45/20 quy định gì?")["document_references"] == []


def test_b2_followup_inherits_amending_provision_without_switching_owner():
    history = [
        {"role": "user", "content": "Khoản 2 Điều 27 của Nghị định 184/2025/NĐ-CP sửa khoản nào của Nghị định 151/2024/NĐ-CP?"},
        {"role": "assistant", "content": "Sửa khoản 2 Điều 7 của Nghị định 151/2024/NĐ-CP."},
    ]
    cleaned = step_clean_query(None, "Vậy điều khoản sửa đổi ấy có hiệu lực từ ngày nào?", history=history)
    assert cleaned["history_dependent"] is True
    refs = cleaned["query_understanding"]["document_references"]
    assert [r["number"] for r in refs] == ["184", "151"]
    assert refs[0]["role"] == "source" and refs[1]["role"] == "target"
    assert cleaned["query_understanding"]["asks_written_effective_date"] is True


def test_scoped_comparison_policy_requires_separate_approval_and_detects_tampering(monkeypatch):
    lr = _load_local_release(monkeypatch)
    rev_target = "09a51230-631f-4480-960b-85ad284df046"
    valid_proof = {
        "profile": "scoped-v1",
        "kind": "REPLACE_UNIT",
        "source": "D790-A-2-K1",
        "target": "D410-A-4-K2",
        "status": "valid",
        "operation": "AMENDS",
        "target_revision": rev_target,
        "target_document_sha256": "a" * 64,
        "codes": [],
        "instruction": "Sửa đổi khoản 2 Điều 4",
        "before": "2. Nội dung cũ.",
        "after": "2. Nội dung mới.",
        "after_origin": "QUOTED_REPLACEMENT",
        "scope": {"article": "4", "clause": "2"},
        "target_endpoint": {"document_id": "D410-2031-ND-CP", "article_id": "4", "clause_id": "2"},
        "source_endpoint": {"document_id": "D790-2034-ND-CP"},
    }
    pending_proof = {
        "profile": "scoped-v1",
        "kind": "REPLACE_UNIT",
        "source": "D790-A-3-K1",
        "target": None,
        "status": "unresolved",
        "operation": "AMENDS",
        "target_revision": None,
        "target_document_sha256": None,
        "codes": ["TARGET_DOCUMENT_NOT_AVAILABLE"],
        "instruction": "Sửa đổi khoản 1 Điều 5",
        "target_endpoint": {"document_id": "D618-2033-ND-CP"},
        "source_endpoint": {"document_id": "D790-2034-ND-CP"},
    }
    proofs = [valid_proof, pending_proof]
    pending = ["D618-2033-ND-CP"]
    pending_sha = digest(pending)
    proofs_sha = digest(proofs)
    comp_targets = lr.summarize_verified_comparison_targets("D790-2034-ND-CP", "rev-790", proofs)
    assert list(comp_targets.keys()) == ["D410-2031-ND-CP"]
    comp_sha = digest(comp_targets)

    pin = NS(
        owner_id="admin-1", law_id="D790-2034-ND-CP", revision_id="rev-790",
        release_id="rel-790", reviewed_proofs=set(),
    )
    row = {"metadata": {"document_type": "AMENDMENT"}}
    manifest = NS(document_sha256="doc-sha")
    legal = {
        "status": "UNKNOWN",
        "proofs_sha256": proofs_sha,
        "all_scoped_verified": False,
        "quotation_only_eligible": True,
        "pending_target_documents": pending,
        "pending_targets_sha256": pending_sha,
    }

    quote_tok = digest([
        "LOCAL_TEST_QUOTATION_ONLY_PENDING_TARGETS_V1",
        pin.owner_id, pin.law_id, pin.revision_id,
        pin.release_id, manifest.document_sha256,
        proofs_sha, pending_sha,
    ])
    pin.reviewed_proofs.add(quote_tok)
    # Without separate comparison token -> stays QUOTATION_ONLY
    p_quote = lr.local_read_policy(row, pin, manifest, legal, proofs=proofs)
    assert p_quote["capabilities"] == ["QUOTATION_ONLY"]

    # With separate LOCAL_TEST_SCOPED_COMPARISON_V1 token -> grants Capability B for verified target only
    comp_tok = digest([
        "LOCAL_TEST_SCOPED_COMPARISON_V1",
        pin.owner_id, pin.law_id, pin.revision_id,
        pin.release_id, manifest.document_sha256,
        proofs_sha, pending_sha, comp_sha,
    ])
    pin.reviewed_proofs.add(comp_tok)
    p_comp = lr.local_read_policy(row, pin, manifest, legal, proofs=proofs)
    assert p_comp["capabilities"] == ["QUOTATION_ONLY", "SCOPED_AMENDMENT_COMPARISON"]
    assert p_comp["verified_comparison_targets"] == comp_targets
    assert p_comp["conclusion_allowed"] is False


def test_request_catalog_isolates_backend_failure_and_detects_capability_tampering(monkeypatch):
    import app.rag.publication_reader as pr

    route = dict(
        environment="LOCAL_TEST", state="VERIFIED_CANDIDATE", law="D790-2034-ND-CP",
        revision="09a51230-631f-4480-960b-85ad284df046", owner="admin", database="neo4j", index="stage",
        plan="plan-1", inventory={"graph_count": 1}, revision_sha256="rev-sha",
        type="Nghị định", number="790/2034/NĐ-CP",
        amendment_use="SCOPED_COMPARISON",
        capabilities=["QUOTATION_ONLY", "SCOPED_AMENDMENT_COMPARISON"],
        comparison_policy="LOCAL_TEST_SCOPED_COMPARISON_V1",
        conclusion_allowed=False,
        proofs_sha256=digest([{"profile": "scoped-v1", "status": "unresolved", "codes": ["TARGET_DOCUMENT_NOT_AVAILABLE"], "target_endpoint": {"document_id": "D618-2033-ND-CP"}}]),
        pending_target_documents=["D618-2033-ND-CP"],
        pending_targets_sha256=digest(["D618-2033-ND-CP"]),
        verified_comparison_targets={"D999-TAMPERED": {"target_revision": "x", "target_document_sha256": "y", "proof_digests": []}},
        verified_comparison_sha256="tampered",
    )
    proofs = [{"profile": "scoped-v1", "status": "unresolved", "codes": ["TARGET_DOCUMENT_NOT_AVAILABLE"], "target_endpoint": {"document_id": "D618-2033-ND-CP"}}]
    monkeypatch.setattr(pr, "read_revision", lambda *a, **kw: {
        "writer_plan": "plan-1",
        "readback": {"inventory": {"graph_count": 1}, "revision_sha256": "rev-sha"},
        "root": {"manifest_metadata": {"document_type": "AMENDMENT"}, "amendment_proofs": proofs},
    })
    cat = RequestCatalog("snap-tamper", {"generation": 2, "routes": {"D790-2034-ND-CP": route}},
                         lambda r: nullcontext(NS(collection=None, driver=None, pc=None)))
    cleaned = step_clean_query(None, "Trích nguyên văn khoản 1 Điều 2 Nghị định số 790/2034/NĐ-CP.")
    with pytest.raises(PreviewError, match="CAPABILITY_OR_PROOF_TAMPERED"):
        cat.retrieve(engine=None, cleaned=cleaned, query_vector=[0.0] * 384, top_k=5, query_text=cleaned["resolved_query"])

    # Now simulate a runtime backend failure on open_reads -> fails closed cleanly with RETRIEVAL_BACKEND_UNAVAILABLE
    def broken_open(_r):
        raise ConnectionError("broker unreachable")

    cat_broken = RequestCatalog("snap-err", {"generation": 2, "routes": {"D790-2034-ND-CP": route}}, broken_open)
    cleaned2 = step_clean_query(None, "Trích nguyên văn khoản 1 Điều 2 Nghị định số 790/2034/NĐ-CP.")
    blocks = cat_broken.retrieve(engine=None, cleaned=cleaned2, query_vector=[0.0] * 384, top_k=5, query_text=cleaned2["resolved_query"])
    assert blocks == []
    assert cleaned2["retrieval_trace"]["backend_failure"] is True
    assert cleaned2["retrieval_trace"]["dropped"][0]["reason"] == "RETRIEVAL_BACKEND_UNAVAILABLE"


def test_b5_multi_aspect_partial_missing_evidence_marks_incomplete_and_warns_b6():
    q = "Cho biết ngày hiệu lực của Nghị định 790/2034/NĐ-CP và trích nguyên văn Điều 99 của Nghị định 790/2034/NĐ-CP."
    cleaned = step_clean_query(None, q)
    cleaned["retrieval_trace"] = {
        "catalog_snapshot": "snap-1",
        "unified_resolved_by_ref": {0: ["D790-2034-ND-CP"], 1: ["D790-2034-ND-CP"]},
    }
    # Only Article 5 Clause 1 (effective date) was found; Article 99 does not exist
    block_date = {
        "vector_id": "rev:D790-A-5-K1",
        "type": "clause",
        "score": 0.95,
        "pinecone_score": 0.95,
        "citation": "Nghị định 790/2034/NĐ-CP - Điều 5, Khoản 1",
        "context_block": (
            "[Chỉ trích nguyên văn. Chưa xác minh hiệu lực điều khoản; không kết luận quy định đang áp dụng.]\n"
            "Nghị định 790/2034/NĐ-CP\n  Điều 5: Hiệu lực thi hành\n    Khoản 1: Nghị định này có hiệu lực thi hành từ ngày 01 tháng 8 năm 2034."
        ),
        "law_document_id": "D790-2034-ND-CP",
        "law_document_type": "Nghị định",
        "law_document_number": "790/2034/NĐ-CP",
        "law_title": "Nghị định thử nghiệm",
        "chapter_number": "I",
        "article_number": "5",
        "article_title": "Hiệu lực thi hành",
        "clause_number": "1",
        "clause_text": "Nghị định này có hiệu lực thi hành từ ngày 01 tháng 8 năm 2034.",
        "clause_points": [],
        "related_amendments": [],
        "text_source": "neo4j",
        "is_active": False,
        "verification_state": "unknown",
        "applicability": {"document_state": "unknown", "provision_state": "unverified", "as_of_date": None, "use": "source_only", "conclusion_allowed": False},
        "source_version": "09a51230-631f-4480-960b-85ad284df046",
        "source_json_sha256": "b" * 64,
        "catalog_snapshot": "snap-1",
        "source_role": "quotation_only",
        "capability_restriction": "QUOTATION_ONLY",
        "written_effective_date_only": True,
        "query_reference_match": True,
        "pinecone_meta": {
            "document_id": "D790-2034-ND-CP",
            "chapter_id": "D790-CH-1",
            "article_id": "D790-A-5",
            "clause_id": "D790-A-5-K1",
            "type": "clause",
            "source_version": "09a51230-631f-4480-960b-85ad284df046",
            "source_json_sha256": "b" * 64,
        },
    }
    ctx = build_legal_context(question=q, cleaned=cleaned, retrieved_blocks=[block_date])
    assert ctx.stats["aspect_coverage"]["state"] == "PARTIAL_MISSING_EVIDENCE"
    assert len(ctx.stats["aspect_coverage"]["missing_aspects"]) == 1
    assert ctx.stats["unified_provenance"][0]["source_role"] == "quotation_only"
    assert ctx.stats["unified_provenance"][0]["catalog_snapshot"] == "snap-1"

    llm = Mock()
    llm.invoke.return_value = NS(content="Ngày hiệu lực theo [1]; Điều 99 chưa có căn cứ.")
    step_generate_answer(llm, q, ctx.formatted_context, legal_context=ctx)
    assert ctx.stats["b6_admission"]["required_coverage"]["state"] == "INCOMPLETE"
    human_prompt = llm.invoke.call_args.args[0][-1].content
    assert "Thiếu căn cứ cho ý hỏi" in human_prompt
    assert "Điều 99" in human_prompt
    sources = build_sources_from_legal_context(ctx)
    assert len(sources) == 1



def test_abbreviated_catalog_number_preserves_first_digit_and_owner():
    route = {"number": "784/2031/NĐ-CP", "type": "Nghị định"}
    for literal in ("784", "Nghị định 784", "784/2031/NĐ-CP"):
        assert covers(route, {"document_type": "văn bản", "literal": literal})
    for literal in ("84", "784/2032/NĐ-CP", ""):
        assert not covers(route, {"document_type": "văn bản", "literal": literal})
    assert not covers(route, {"document_type": "Luật", "literal": "784"})


def test_shorthand_requires_legacy_identity_check_even_if_catalog_has_one_match():
    route = {"law": "synthetic", "number": "784/2031/NĐ-CP", "type": "Nghị định"}
    cat = RequestCatalog("pin", {"generation": 1, "routes": {"synthetic": route}}, None)
    scope = normalize_query_scope("Trích nguyên văn Điều 2 Nghị định 784.")
    assert cat._resolve_unified_scope(None, scope)["backend_error"] == "ConnectionError"
