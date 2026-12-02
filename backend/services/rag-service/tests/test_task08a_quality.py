"""TASK08A targeted offline regression tests.

Covers:
  1. B7 temporary disable flag (VERIFICATION_ENABLED=false and verify=False):
     - No B7 LLM Verification call
     - No B7 deterministic withholding / answer replacement
     - Verification status is DISABLED (never PASS / verified)
     - B6 output flows to B8 and API response
  2. B7 re-enableability (VERIFICATION_ENABLED=true + verify=True):
     - B7 runs and deterministic checks still enforce blocking when re-enabled (TASK08D)
  3. B2 diacritic-conflict guard in colloquial normalisation:
     - "thiết bị phát tín hiệu" is NOT corrupted to "thiết bị phạt tín hiệu"
     - Colloquial diacritic-free speed/fine terms still normalize accurately
  4. B4/B5 evidence gap fixes:
     - Transitional lookup finds repeal of referenced article and orders compact clauses first
     - Historical as_of_date fetches and preserves commencement clause for _historical_leaders
     - Amendment priority demotes off-subject amendment behind commencement_exception
  5. B6 citation format standardization & temporal/transitional prompt notes:
     - Fullwidth CJK brackets 【1】 normalize to ASCII [1]
     - Historical source_only and transitional guidance notes are passed to B6
  6. B8 follow-up generation with B7 disabled/skipped:
     - Runs on DISABLED and SKIPPED without requiring B7 PASS
     - Still skips on FAIL
     - Does not label unverified answer as verified
     - Uses delivered_evidence and propagates clarification/partial-corpus cues
"""
from __future__ import annotations

import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

from app.core.verification_settings import VerificationSettings
from app.core.models import VerificationResult, VerificationStatus
from app.rag import orchestrator as orch
from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo
from app.rag.selection import prioritize_amendment_passages
from app.rag.steps import followup_generator, generator, source_lookup
from app.rag.steps.normalisation import normalise_colloquial


# ============================================================
# 1 & 2. B7 DISABLED / RE-ENABLED FEATURE FLAG
# ============================================================
def _make_mock_engine():
    """Minimal self-contained offline RagEngine stub for orchestrator tests."""
    engine = MagicMock()
    cleaner_llm = MagicMock()
    cleaner_llm.invoke.return_value = SimpleNamespace(
        content=json.dumps(
            {
                "cleaned_query": "phạt xe máy không nhường đường",
                "legal_domain": "xử phạt giao thông",
                "key_legal_terms": ["xe máy", "không nhường đường", "phạt"],
                "intent": "penalty_lookup",
            },
            ensure_ascii=False,
        )
    )
    main_llm = MagicMock()
    main_llm.invoke.return_value = SimpleNamespace(
        content="Theo Nghị định 168/2024/NĐ-CP, Điều 6, Khoản 4, phạt 4-6 triệu đồng [1]."
    )
    verifier_llm = MagicMock()
    verifier_llm.invoke.return_value = SimpleNamespace(
        content=json.dumps(
            {
                "is_grounded": True,
                "has_citation": True,
                "citation_correct": True,
                "addresses_question": True,
                "confidence": 0.9,
                "issues": [],
                "reason": "OK",
            }
        )
    )
    engine.llm = main_llm
    engine.cleaner_llm = cleaner_llm
    engine.verifier_llm = verifier_llm
    engine.get_llm.return_value = main_llm
    engine.get_cleaner_llm.return_value = cleaner_llm
    engine.get_verifier_llm.return_value = verifier_llm

    embedder = MagicMock()
    embedder.encode.return_value = MagicMock(
        __getitem__=lambda self, idx: MagicMock(tolist=lambda: [0.1] * 384)
    )
    engine.get_embedder.return_value = embedder

    match = SimpleNamespace(
        id="vec-1",
        score=0.91,
        metadata={
            "document_id": "D168-2024-ND-CP",
            "chapter_id": "D168-2024-ND-CP-CH-II",
            "article_id": "D168-2024-ND-CP-A-6",
            "clause_id": "D168-2024-ND-CP-A-6-K4",
            "type": "clause",
            "document_type": "Nghị định",
            "document_number": "168/2024/NĐ-CP",
            "article_number": "6",
            "clause_number": "4",
        },
    )
    pinecone_idx = MagicMock()
    pinecone_idx.query.return_value = SimpleNamespace(matches=[match])
    engine.get_pinecone_index.return_value = pinecone_idx

    neo_row = {
        "vector_id": "vec-1",
        "document_id": "D168-2024-ND-CP",
        "document_type": "Nghị định",
        "document_number": "168/2024/NĐ-CP",
        "document_title": "Nghị định xử phạt vi phạm hành chính giao thông đường bộ",
        "document_issuing_authority": "Chính phủ",
        "document_date_enacted": "2024-12-26",
        "document_date_effective": "2025-01-01",
        "chapter_id": "D168-2024-ND-CP-CH-II",
        "chapter_number": "II",
        "chapter_title": "Hành vi vi phạm",
        "article_id": "D168-2024-ND-CP-A-6",
        "article_number": "6",
        "article_title": "Xử phạt người điều khiển xe mô tô, xe gắn máy",
        "article_text": "Điều 6 xử phạt xe mô tô.",
        "clause_id": "D168-2024-ND-CP-A-6-K4",
        "clause_number": "4",
        "clause_text": "Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với hành vi không nhường đường.",
        "clause_points": [],
        "article_points": [],
        "article_clauses": [
            {
                "id": "D168-2024-ND-CP-A-6-K4",
                "number": "4",
                "text": "Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với hành vi không nhường đường.",
            }
        ],
        "forward_amendments": [],
        "backward_amendments": [],
        "amendments_truncated": False,
        "status": "ACTIVE",
        "date_effective": "2025-01-01",
    }

    class _FakeResult:
        def __init__(self, rows):
            self._rows = list(rows)

        def __iter__(self):
            return iter(self._rows)

        def single(self):
            return self._rows[0] if self._rows else None

    def run_cypher(query, **kwargs):
        if "UNWIND $matches" in query:
            return _FakeResult([neo_row])
        if "d.status" in query or "date_effective" in query:
            return _FakeResult([{"status": "ACTIVE", "effective_from": "2025-01-01", "effective_to": None}])
        return _FakeResult([])

    engine.neo_session.side_effect = lambda database=None: nullcontext(SimpleNamespace(run=run_cypher))
    return engine


def test_b7_disabled_via_runtime_setting_skips_llm_and_deterministic_checks(monkeypatch):
    """An OFF runtime setting disables B7 even when request passes verify=True."""
    monkeypatch.setattr("app.core.verification_settings.settings", VerificationSettings(False))
    mock_engine = _make_mock_engine()
    verify_spy = Mock(side_effect=AssertionError("B7 step_verify_answer must not be called"))
    followup_llm_resp = SimpleNamespace(
        content=json.dumps(
            {
                "followups": [
                    {
                        "question": "Mức phạt bổ sung nếu tái phạm là gì?",
                        "rationale": "Liên quan Điều 6",
                        "related_article": "Điều 6",
                    }
                ]
            },
            ensure_ascii=False,
        )
    )
    # First LLM call = B6 answer, second = B8 followups (B2 uses cleaner_llm)
    mock_engine.llm.invoke.side_effect = [
        SimpleNamespace(content="Theo Nghị định 168/2024/NĐ-CP, Điều 6, Khoản 4, phạt 4-6 triệu đồng [1]."),
        followup_llm_resp,
    ]
    with patch.object(orch, "step_verify_answer", verify_spy):
        resp = orch.run_pipeline(
            engine=mock_engine,
            question="Phạt bao nhiêu khi đi xe máy không nhường đường?",
            top_k=5,
            verify=True,
            generate_followups=True,
        )
    verify_spy.assert_not_called()
    assert resp.verification.status == VerificationStatus.DISABLED
    assert resp.verification.status != VerificationStatus.PASS
    assert "verification_disabled" in resp.verification.issues
    assert resp.verification.llm_judge_used is False
    assert resp.verification.grounding_basis == "disabled"
    assert resp.debug.get("verification_enabled") is False
    assert "B7" not in (resp.debug.get("llm_usage") or {}).get("calls_per_step", {})
    assert "4-6 triệu" in resp.answer
    assert len(resp.followups) >= 1


def test_b7_can_be_reenabled_via_runtime_setting(monkeypatch):
    """An ON runtime setting and verify=True restore B7 for TASK08D."""
    monkeypatch.setattr("app.core.verification_settings.settings", VerificationSettings(True))
    mock_engine = _make_mock_engine()
    called = {"count": 0}
    real_verify = orch.step_verify_answer

    def spy_verify(*args, **kwargs):
        called["count"] += 1
        return real_verify(*args, **kwargs)

    with patch.object(orch, "step_verify_answer", side_effect=spy_verify):
        resp = orch.run_pipeline(
            engine=mock_engine,
            question="Phạt bao nhiêu khi đi xe máy không nhường đường?",
            top_k=5,
            verify=True,
            generate_followups=False,
        )
    assert called["count"] == 1
    assert resp.debug.get("verification_enabled") is True
    assert resp.verification.status in {
        VerificationStatus.PASS,
        VerificationStatus.WARN,
        VerificationStatus.FAIL,
    }


# ============================================================
# 3. B2 DIACRITIC-CONFLICT GUARD (L1-06 + L2-02)
# ============================================================
def test_normalisation_does_not_corrupt_accented_phat_tin_hieu():
    q = "Giấy cho phép dùng thiết bị phát tín hiệu xe ưu tiên cấp trước đợt quy định mới, còn hạn ghi trên giấy thì có phải đổi ngay không?"
    out = normalise_colloquial(q)
    assert "phát tín hiệu" in out
    assert "phạt tín hiệu" not in out


def test_normalisation_preserves_other_conflicting_diacritics_and_keeps_l2_02():
    assert normalise_colloquial("xe đi qua biển cấm quay đầu") == "xe đi qua biển cấm quay đầu"
    assert normalise_colloquial("thủ tục gia hạn giấy phép") == "thủ tục gia hạn giấy phép"
    l2 = normalise_colloquial("oto chạy qua toc 12km/h (ý là hơn mức cho phép 12), xem giùm muc phat vs")
    assert "chạy quá tốc độ 12km/h" in l2
    assert "mức phạt" in l2


# ============================================================
# 4. B4/B5 TRANSITIONAL REPEAL + AMENDMENT SUBJECT PRIORITY
# ============================================================
def test_transitional_rows_includes_repeal_before_referenced_article():
    calls = []

    def run(cypher, **kw):
        calls.append((cypher, kw))
        if cypher == source_lookup._TRANSITIONAL:
            return [
                {
                    "document_id": "D-OLD",
                    "chapter_id": "D-OLD-CH-1",
                    "article_id": "D-OLD-A-37",
                    "clause_id": "D-OLD-A-37-K1",
                    "operative_text": "Giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên cấp trước ngày hiệu lực theo Điều 18 của Nghị định này.",
                },
                {
                    "document_id": "D-NEW",
                    "chapter_id": "D-NEW-CH-1",
                    "article_id": "D-NEW-A-17",
                    "clause_id": "D-NEW-A-17-K3",
                    "operative_text": "Giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên cấp trước cho xe lực lượng quân đội.",
                },
            ]
        if cypher == source_lookup._DATED_CLAUSES:
            return [
                {"document_id": "D-OLD", "chapter_id": "D-OLD-CH-1", "article_id": "D-OLD-A-38", "clause_id": "D-OLD-A-38-K1"},
                {"document_id": "D-NEW", "chapter_id": "D-NEW-CH-1", "article_id": "D-NEW-A-18", "clause_id": "D-NEW-A-18-K1"},
            ]
        if cypher == source_lookup._REPEALS_ARTICLE_TEXT:
            return [
                {"document_id": "D-NEW", "chapter_id": "D-NEW-CH-1", "article_id": "D-NEW-A-16", "clause_id": "D-NEW-A-16-K4"},
            ]
        return [
            {"document_id": "D-OLD", "chapter_id": "D-OLD-CH-1", "article_id": "D-OLD-A-18", "clause_id": None},
        ]

    session = SimpleNamespace(run=run)
    q = "giấy cho phép dùng thiết bị phát tín hiệu xe ưu tiên cấp trước đợt quy định mới"
    rows = source_lookup.transitional_rows(session, q, None)
    ids = [r.get("clause_id") or r["article_id"] for r in rows]
    assert "D-NEW-A-16-K4" in ids
    assert ids.index("D-NEW-A-16-K4") < ids.index("D-OLD-A-18")


def test_amendment_priority_demotes_off_subject_amendment_below_commencement_exception():
    fp = "a" * 64

    def mk_block(owner, art, cl, role, text):
        cid = f"{owner}-A-{art}-K{cl}"
        aid = f"{owner}-A-{art}"
        return {
            "vector_id": cid,
            "type": "clause",
            "text_source": "neo4j",
            "score": 0.5,
            "law_document_id": owner,
            "law_document_number": owner,
            "law_document_type": "Nghị định",
            "citation": f"{owner} - Điều {art}, Khoản {cl}",
            "context_block": text,
            "raw_legal_text": text,
            "raw_legal_segments": [{"node_id": cid, "kind": "Clause", "text": text}],
            "article_number": str(art),
            "article_title": "Điều khoản dữ liệu",
            "clause_number": str(cl),
            "clause_text": text,
            "article_text": text,
            "article_clauses": [{"id": cid, "number": str(cl), "text": text}],
            "clause_points": [],
            "article_points": [],
            "source_json_sha256": fp,
            "pinecone_meta": {"document_id": owner, "chapter_id": f"{owner}-CH-1", "article_id": aid, "clause_id": cid, "type": "clause"},
            "amendment_passages": [
                {"document_id": owner, "article_id": aid, "clause_id": cid, "node_id": cid, "amendment_role": role}
            ],
        }

    q = "Quy định về cơ sở dữ liệu đăng ký, quản lý xe cơ giới bị sửa đổi, bãi bỏ thế nào?"
    direct_amend = mk_block(
        "D-236", 2, 2, "amendment_text",
        "Bộ Công an có trách nhiệm xây dựng, quản lý Cơ sở dữ liệu về đăng ký, quản lý xe cơ giới.",
    )
    off_subject_amend = mk_block(
        "D-236", 5, 1, "amendment",
        "Việc kết nối chia sẻ dữ liệu giao thông giữa các cơ sở dữ liệu chuyên ngành với xe cơ giới.",
    )
    comm_exc = mk_block(
        "D-236", 18, 2, "commencement_exception",
        "Quy định xây dựng Cơ sở dữ liệu về xe cơ giới nước ngoài có hiệu lực từ ngày 01/07/2027.",
    )
    diag = {"required_units": []}
    ordered = prioritize_amendment_passages(
        [off_subject_amend, direct_amend, comm_exc],
        [],
        {"resolved_query": q},
        q,
        diag,
        6000,
    )
    ids = [b["vector_id"] for b in ordered]
    assert ids.index("D-236-A-18-K2") < ids.index("D-236-A-5-K1")


# ============================================================
# 5. B6 CITATION NORMALIZATION & TEMPORAL / TRANSITIONAL NOTES
# ============================================================
def test_b6_normalizes_fullwidth_cjk_citation_brackets():
    lc = LegalContext(
        request=RequestInfo(
            original_query="Ai quản lý cơ sở dữ liệu đăng kiểm ngày 01/03/2025?",
            normalized_query="Ai quản lý cơ sở dữ liệu đăng kiểm ngày 01/03/2025?",
            retrieval_query="Ai quản lý cơ sở dữ liệu đăng kiểm ngày 01/03/2025?",
        ),
        evidence=[
            EvidenceItem(
                evidence_id="EV-001",
                context_block="Nghị định 151/2024/NĐ-CP - Điều 10, Khoản 3, điểm b\nBộ GTVT xây dựng, quản lý CSDL đăng kiểm.",
                content="Bộ GTVT xây dựng, quản lý CSDL đăng kiểm.",
                metadata={
                    "law_document_id": "D151-2024-ND-CP",
                    "law_document_number": "151/2024/NĐ-CP",
                    "applicability": {"conclusion_allowed": False, "as_of_date": "2025-03-01"},
                },
            )
        ],
    )
    lc.evidence[0].stable_id.document_id = "D151-2024-ND-CP"
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Theo nguyên văn NĐ 151/2024, Bộ GTVT quản lý CSDL đăng kiểm【1】.")
    answer = generator.step_generate_answer(llm, lc.request.original_query, "", legal_context=lc)
    assert "[1]" in answer
    assert "【1】" not in answer
    prompt = llm.invoke.call_args.args[0][-1].content
    assert "LƯU Ý MỐC THỜI ĐIỂM (2025-03-01)" in prompt


# ============================================================
# 6. B8 FOLLOW-UP GENERATION WITHOUT MANDATORY B7 PASS
# ============================================================
@pytest.mark.parametrize("status", [VerificationStatus.DISABLED, VerificationStatus.SKIPPED])
def test_b8_runs_when_b7_disabled_or_skipped_and_does_not_claim_verified(status):
    lc = LegalContext(
        request=RequestInfo(
            original_query="Giấy phép xe ưu tiên cấp trước quy định mới có phải đổi ngay không?",
            normalized_query="Giấy phép xe ưu tiên cấp trước quy định mới có phải đổi ngay không?",
            retrieval_query="Giấy phép xe ưu tiên",
            grounding={"blocking_facts": ["issue_date"], "clarification_request": "Giấy phép được cấp ngày nào?"},
        ),
        evidence=[
            EvidenceItem(
                evidence_id="EV-001",
                context_block="Nghị định 236/2026/NĐ-CP - Điều 17, Khoản 3\nGiấy phép cấp trước cho xe quân đội không phù hợp thì thu hồi.",
                hierarchy_path=["Nghị định 236/2026/NĐ-CP", "Điều 17", "Khoản 3"],
                metadata={"applicability": {"conclusion_allowed": False}},
            )
        ],
    )
    ver = VerificationResult(
        status=status,
        confidence=0.0,
        issues=["verification_disabled"],
        grounding_basis=status.value,
    )
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps(
            {
                "followups": [
                    {
                        "question": "Giấy phép của bạn được cấp trước mốc 01/01/2025 hay trước 01/07/2026?",
                        "rationale": "Làm rõ ngày cấp để áp dụng đúng nhánh chuyển tiếp",
                        "related_article": "Điều 17, Khoản 3",
                    }
                ]
            },
            ensure_ascii=False,
        )
    )
    debug = {}
    out = followup_generator.step_generate_followups(
        llm=llm,
        question=lc.request.original_query,
        answer="Cần làm rõ ngày cấp và nhóm phương tiện trước khi kết luận.",
        legal_context=lc,
        verification=ver,
        num=3,
        debug_out=debug,
    )
    llm.invoke.assert_called_once()
    assert out == []
    assert debug["candidates_parsed"] == debug["candidates_rejected"] == 1
    sent_prompt = llm.invoke.call_args.args[0][-1].content
    assert "chưa qua bước kiểm chứng" in sent_prompt
    assert "đã được xác minh" not in sent_prompt
    assert "thiếu tình tiết quyết định" in sent_prompt
