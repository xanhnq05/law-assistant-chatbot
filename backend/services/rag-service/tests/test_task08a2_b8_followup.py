"""TASK08A2 comprehensive offline & mocked tests for 4-layer B8 Follow-up Generation."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.models import VerificationResult, VerificationStatus
from app.rag.prompts.followup import SYSTEM_FOLLOWUP_GENERATION
from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo
from app.rag.steps import followup_generator as b8


def _ev(
    ev_id: str,
    citation: str,
    text: str,
    *,
    doc_num: str = "168/2024/NĐ-CP",
    art_num: str = "6",
    eff: str = "2025-01-01",
    source_only: bool = False,
    as_of: str | None = None,
) -> EvidenceItem:
    meta = {
        "citation": citation,
        "law_document_number": doc_num,
        "article_number": art_num,
        "law_date_effective": eff,
    }
    if source_only or as_of:
        meta["applicability"] = {
            "conclusion_allowed": not source_only,
            **({"as_of_date": as_of} if as_of else {}),
        }
    return EvidenceItem(
        evidence_id=ev_id,
        context_block=f"[Chưa xác minh phiên bản của nguồn trích dẫn.]\n{citation}\nCơ quan ban hành: CHÍNH PHỦ\n{text}",
        content=text,
        hierarchy_path=[doc_num, f"Điều {art_num}"],
        effective_from=eff,
        metadata=meta,
    )


def _lc(
    query: str,
    items: list[EvidenceItem],
    *,
    resolved: str = "",
    grounding: dict | None = None,
    stats: dict | None = None,
) -> LegalContext:
    req = RequestInfo(
        original_query=query,
        normalized_query=query,
        retrieval_query=resolved or query,
        resolved_query=resolved or query,
        grounding=grounding or {},
    )
    lc = LegalContext(request=req, evidence=items)
    if stats:
        lc.stats.update(stats)
    return lc


# ============================================================
# B8.1 — CONTEXT PREPARATION
# ============================================================
def test_b8_e01_long_answer_preserves_tail_limitation_and_missing_facts():
    long_middle = "Nội dung chi tiết quy định về cơ sở dữ liệu giao thông. " * 60
    tail_caveat = "\n**Lưu ý giới hạn:** Kho dữ liệu chưa đủ căn cứ hợp nhất đầy đủ tại mốc 15/08/2026; cần làm rõ văn bản chuyển giao."
    answer = "Mở đầu đối chiếu từng phần [1].\n" + long_middle + tail_caveat
    assert len(answer) > 2500

    ctx = b8.prepare_followup_context(
        question="Cho tôi bản hợp nhất quy định dữ liệu giao thông?",
        answer=answer,
        legal_context=_lc("Cho tôi bản hợp nhất?", [_ev("EV-001", "NĐ 151/2024 - Điều 10", "Điều 10 quy định dữ liệu.")]),
        answer_budget=1000,
    )
    assert len(ctx.answer_digest) <= 1000
    assert "Mở đầu đối chiếu" in ctx.answer_digest
    assert "Lưu ý giới hạn" in ctx.answer_digest
    assert "văn bản chuyển giao" in ctx.answer_digest


def test_b8_e02_important_evidence_beyond_top6_is_included():
    items = [
        _ev(f"EV-{i:03d}", f"Nghị định 151/2024/NĐ-CP - Điều {i}", f"Quy định chung điều {i} không liên quan.", doc_num="151/2024/NĐ-CP", art_num=str(i))
        for i in range(1, 7)
    ]
    # Important repeal & delayed commencement sit at #7, #8, #9
    items.append(_ev("EV-007", "Nghị định 236/2026/NĐ-CP - Điều 16, Khoản 5", "Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định 184/2025.", doc_num="236/2026/NĐ-CP", art_num="16", eff="2026-07-01"))
    items.append(_ev("EV-008", "Nghị định 236/2026/NĐ-CP - Điều 18, Khoản 1", "Nghị định này có hiệu lực thi hành từ ngày 01/07/2026.", doc_num="236/2026/NĐ-CP", art_num="18", eff="2026-07-01"))
    items.append(_ev("EV-009", "Nghị định 236/2026/NĐ-CP - Điều 18, Khoản 2", "Quy định xây dựng CSDL xe cơ giới nước ngoài có hiệu lực từ ngày 01/07/2027.", doc_num="236/2026/NĐ-CP", art_num="18", eff="2027-07-01"))

    ctx = b8.prepare_followup_context(
        question="Đối chiếu chuỗi sửa đổi và mốc hiệu lực?",
        answer="Theo [7], NĐ 236 bãi bỏ Đ27 K3; hiệu lực chung [8] và lùi 2027 tại [9].",
        legal_context=_lc("Đối chiếu chuỗi sửa đổi?", items),
        context_budget=2400,
    )
    assert "[7]" in ctx.evidence_text
    assert "[9]" in ctx.evidence_text
    assert "16" in ctx.allowed_articles
    assert "18" in ctx.allowed_articles


def test_b8_e06_no_fallback_to_unadmitted_evidence_when_receipt_exists():
    unadmitted = [_ev("EV-001", "NĐ 168/2024 - Điều 6", "Nội dung bị loại khỏi B6.")]
    lc = _lc(
        "Câu hỏi test?",
        unadmitted,
        stats={"b6_admission": {"invoked": True, "items": [{"evidence_id": "EV-001", "state": "omitted", "sent": False}]}},
    )
    llm = MagicMock()
    debug_out: dict = {}
    out = b8.step_generate_followups(llm, "Câu hỏi test?", "Không có căn cứ phù hợp.", legal_context=lc, debug_out=debug_out)
    assert out == []
    llm.invoke.assert_not_called()
    assert debug_out["status"] == "skipped"
    assert debug_out["reason"] == "no_admitted_evidence"


# ============================================================
# B8.2 — PROMPT CONSISTENCY & BALANCED JSON PARSING
# ============================================================
def test_prompt_has_no_exact_3_contradiction_and_uses_single_llm_call():
    assert "đúng 3 câu" not in SYSTEM_FOLLOWUP_GENERATION.lower()
    assert "0 đến tối đa 3" in SYSTEM_FOLLOWUP_GENERATION
    lc = _lc("Đi xe đạp vượt đèn đỏ phạt bao nhiêu?", [_ev("EV-001", "Nghị định 168/2024/NĐ-CP - Điều 9, Khoản 2", "Phạt tiền từ 150.000 đến 250.000 đồng.", art_num="9")])
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content='Đây là gợi ý JSON:\n{"followups": [{"question": "Nếu đi xe đạp vượt đèn đỏ gây tai nạn thì mức phạt thay đổi thế nào?", "rationale": "Kiểm tra tình tiết tăng nặng", "related_article": "Điều 9", "kind": "conditional", "interaction_mode": "send"}]}\nCảm ơn!'
    )
    out = b8.step_generate_followups(llm, lc.request.original_query, "Phạt 150-250 nghìn [1].", legal_context=lc, num=3)
    assert llm.invoke.call_count == 1
    assert len(out) == 1  # No filler padding to 3!
    sent_user_prompt = llm.invoke.call_args.args[0][-1].content
    assert "0 đến tối đa 3" in sent_user_prompt
    assert "gợi ý đúng 3" not in sent_user_prompt


# ============================================================
# B8.3 — DETERMINISTIC CANDIDATE VALIDATION
# ============================================================
def test_b8_e03_confirmed_facts_are_not_reasked():
    lc = _lc("Tôi lái ô tô vượt đèn đỏ ngày 15/06/2025, chạy quá tốc độ 12 km/h bị phạt thế nào?", [_ev("EV-001", "NĐ 168/2024 - Điều 6", "Phạt tiền từ 18-20 triệu đồng.")])
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Bạn đang lái loại xe nào?", "rationale": "Hỏi loại xe", "related_article": "Điều 6", "kind": "clarification", "interaction_mode": "prefill"},
                {"question": "Vi phạm xảy ra vào ngày nào?", "rationale": "Hỏi ngày", "related_article": "Điều 6", "kind": "clarification", "interaction_mode": "prefill"},
                {"question": "Bạn chạy quá tốc độ bao nhiêu km/h?", "rationale": "Hỏi tốc độ", "related_article": "Điều 6", "kind": "clarification", "interaction_mode": "prefill"},
                {"question": "Nếu vi phạm này gây tai nạn giao thông thì áp dụng khung phạt nào?", "rationale": "Ngoại lệ tăng nặng", "related_article": "Điều 6", "kind": "conditional", "interaction_mode": "send"},
            ]
        }, ensure_ascii=False)
    )
    dbg: dict = {}
    out = b8.step_generate_followups(
        llm,
        lc.request.original_query,
        "Phạt 18-20 triệu [1].",
        legal_context=lc,
        cleaned={"confirmed_facts": ["vehicle: ô tô", "date: 15/06/2025", "speed_excess: 12 km/h"]},
        debug_out=dbg,
    )
    assert len(out) == 1
    assert "tai nạn" in out[0]["question"]
    assert dbg["candidates_rejected"] == 3


def test_b8_e04_filters_duplicates_history_and_invalid_article_refs():
    lc = _lc("Điều 17 Nghị định 236/2026 quy định gì?", [_ev("EV-001", "Nghị định 236/2026/NĐ-CP - Điều 17", "Điều khoản chuyển tiếp hồ sơ đã tiếp nhận.", doc_num="236/2026/NĐ-CP", art_num="17")])
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Điều 17 Nghị định 236/2026 quy định gì?", "rationale": "Dup orig", "related_article": "Điều 17"},
                {"question": "Thủ tục trả hồ sơ cắt giảm được thực hiện ra sao?", "rationale": "Chi tiết K2", "related_article": "Điều 99, Khoản 5"},
                {"question": "Thủ tục trả hồ sơ cắt giảm thực hiện ra sao?", "rationale": "Near-dup", "related_article": "Điều 17"},
                {"question": "Theo Điều 88 thì hồ sơ xử lý thế nào?", "rationale": "Fabricated art in question", "related_article": "Điều 88"},
                {"question": "Hồ sơ đã đóng dấu bưu chính trước ngày hiệu lực cần giấy tờ gì?", "rationale": "Hỏi trước rồi", "related_article": "Điều 17"},
            ]
        }, ensure_ascii=False)
    )
    out = b8.step_generate_followups(
        llm,
        lc.request.original_query,
        "Điều 17 quy định 3 nhóm [1].",
        legal_context=lc,
        history=[{"role": "user", "content": "Hồ sơ đã đóng dấu bưu chính trước ngày hiệu lực cần giấy tờ gì?"}],
    )
    assert len(out) == 1
    assert "trả hồ sơ cắt giảm" in out[0]["question"]
    # Invalid related_article "Điều 99, Khoản 5" must be sanitized to ""
    assert out[0]["related_article"] == ""


def test_b8_e05_blocks_unsupported_premises_inherited_from_b6_but_allows_neutral():
    # Evidence ONLY states money fine (4-6 triệu) — NO point deduction, NO vehicle confiscation!
    lc = _lc(
        "Ô tô chạy quá tốc độ 12 km/h bị phạt bao nhiêu?",
        [_ev("EV-001", "Nghị định 168/2024/NĐ-CP - Điều 6, Khoản 5, điểm đ", "Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng.")],
    )
    # B6 answer contains an unsupported claim about point deduction
    b6_answer = "Phạt 4-6 triệu đồng [1] (có thể kèm trừ điểm GPLX theo quy định)."
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Mức điểm trừ giấy phép lái xe cho lỗi vượt 12 km/h là bao nhiêu?", "rationale": "Presupposes points", "related_article": "Điều 6", "kind": "exploration", "interaction_mode": "send"},
                {"question": "Thời hạn tước giấy phép lái xe là bao lâu?", "rationale": "Presupposes revocation", "related_article": "Điều 6", "kind": "exploration", "interaction_mode": "send"},
                {"question": "Hành vi chạy quá tốc độ 10-20 km/h có bị trừ điểm giấy phép lái xe theo quy định khác không?", "rationale": "Neutral existence check", "related_article": "", "kind": "exploration", "interaction_mode": "send"},
            ]
        }, ensure_ascii=False)
    )
    dbg: dict = {}
    out = b8.step_generate_followups(llm, lc.request.original_query, b6_answer, legal_context=lc, debug_out=dbg)
    assert len(out) == 1
    assert "có bị trừ điểm" in out[0]["question"]
    assert "unsupported_point_deduction_premise" in dbg["rejected_reasons"]
    assert "unsupported_license_revocation_premise" in dbg["rejected_reasons"]


def test_b8_source_only_blocks_unverified_agency_duty_premise():
    lc = _lc(
        "Ngày 01/03/2025 cơ quan nào quản lý CSDL đăng kiểm?",
        [_ev("EV-001", "Nghị định 151/2024/NĐ-CP - Điều 10, Khoản 3, điểm b", "Bộ GTVT xây dựng, quản lý CSDL đăng kiểm.", doc_num="151/2024/NĐ-CP", art_num="10", source_only=True, as_of="2025-03-01")],
    )
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Bộ Giao thông vận tải cụ thể phải thực hiện những công việc nào trong quản lý CSDL đăng kiểm?", "rationale": "Unsafe premise", "related_article": "Điều 10"},
                {"question": "Có văn bản chuyển giao thẩm quyền nào ngoài Nghị định 151/2024 áp dụng tại ngày 01/03/2025 không?", "rationale": "Neutral transfer check", "related_article": "Điều 10", "kind": "temporal", "interaction_mode": "send"},
            ]
        }, ensure_ascii=False)
    )
    out = b8.step_generate_followups(llm, lc.request.original_query, "Giới hạn dữ liệu: chỉ có nguyên văn [1].", legal_context=lc)
    assert len(out) == 1
    assert "văn bản chuyển giao" in out[0]["question"]


# ============================================================
# B8.4 + PROVIDER FAILURE HANDLING + B7 COMPATIBILITY
# ============================================================
def test_b8_e07_provider_429_timeout_malformed_json_graceful_fallback():
    ev = _ev("EV-001", "NĐ 151/2024 - Điều 37", "Giấy phép xe ưu tiên cấp trước ngày hiệu lực.", doc_num="151/2024/NĐ-CP", art_num="37")

    # Case 1: No blocking facts + 429 -> returns [] cleanly (never generic filler!)
    lc_no_bf = _lc("Điều 37 quy định gì?", [ev])
    llm_429 = MagicMock()
    llm_429.invoke.side_effect = RuntimeError("Error code: 429 - rate_limit_exceeded TPM")
    dbg1: dict = {}
    out1 = b8.step_generate_followups(llm_429, "Điều 37 quy định gì?", "Nội dung [1].", legal_context=lc_no_bf, debug_out=dbg1)
    assert out1 == []
    assert dbg1["status"] == "error"
    assert dbg1["reason"] == "rate_limited"
    assert llm_429.invoke.call_count == 1  # Zero repair calls!

    # Case 2: Reliable blocking_facts + timeout -> deterministic prefill clarification (humanized labels, no raw snake_case)
    lc_bf = _lc(
        "Giấy phép cấp trước có phải đổi ngay không?",
        [ev],
        grounding={"blocking_facts": ["permit_issue_date", "document_scope"]},
    )
    llm_timeout = MagicMock()
    llm_timeout.invoke.side_effect = TimeoutError("Request timed out")
    dbg2: dict = {}
    out2 = b8.step_generate_followups(llm_timeout, lc_bf.request.original_query, "Phân nhánh theo điều kiện [1].", legal_context=lc_bf, debug_out=dbg2)
    assert len(out2) == 1
    assert out2[0]["kind"] == "clarification"
    assert out2[0]["interaction_mode"] == "prefill"
    assert "..." in out2[0]["prefill_template"]
    assert "document_scope" not in out2[0]["question"]
    assert "ngày cấp giấy phép" in out2[0]["question"]
    assert dbg2["status"] == "fallback"
    assert dbg2["fallback_used"] == "deterministic_clarification"

    # Case 3: Malformed JSON without blocking facts -> returns []
    llm_bad = MagicMock()
    llm_bad.invoke.return_value = SimpleNamespace(content="không phải json gì cả {{{")
    dbg3: dict = {}
    out3 = b8.step_generate_followups(llm_bad, "Điều 37 quy định gì?", "Nội dung [1].", legal_context=lc_no_bf, debug_out=dbg3)
    assert out3 == []
    assert dbg3["reason"] == "malformed_json"


@pytest.mark.parametrize(
    "status,should_run",
    [
        (VerificationStatus.PASS, True),
        (VerificationStatus.DISABLED, True),
        (VerificationStatus.SKIPPED, True),
        (VerificationStatus.WARN, False),
        (VerificationStatus.FAIL, False),
    ],
)
def test_b8_e08_b7_status_compatibility_and_clarification_prefill_contract(status, should_run):
    lc = _lc(
        "Giấy phép xe ưu tiên còn hạn có phải đổi ngay không?",
        [_ev("EV-001", "NĐ 151/2024 - Điều 37", "Giấy phép cấp trước.", doc_num="151/2024/NĐ-CP", art_num="37")],
        grounding={"blocking_facts": ["ngày cấp"]},
    )
    ver = VerificationResult(status=status, confidence=0.9 if status == VerificationStatus.PASS else 0.0)
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Giấy phép được cấp ngày nào?", "rationale": "Làm rõ ngày cấp", "related_article": "Điều 37", "kind": "clarification", "interaction_mode": "send"},
                {"question": "Nghị định 151/2024 có ngoại lệ nào cho xe lực lượng vũ trang không?", "rationale": "Xem ngoại lệ", "related_article": "Điều 37", "kind": "conditional", "interaction_mode": "send"},
            ]
        }, ensure_ascii=False)
    )
    dbg: dict = {}
    out = b8.step_generate_followups(llm, lc.request.original_query, "Câu trả lời hiển thị [1].", legal_context=lc, verification=ver, debug_out=dbg)
    if should_run:
        assert len(out) == 2
        # Clarification MUST be ranked #1 (blocking_facts) AND forced to interaction_mode="prefill" with blank template!
        assert out[0]["kind"] == "clarification"
        assert out[0]["interaction_mode"] == "prefill"
        assert "..." in out[0]["prefill_template"]
        assert out[1]["interaction_mode"] == "send"
        assert dbg["score_semantics"] == "heuristic_ranking_not_calibrated_probability"
    else:
        assert out == []
        llm.invoke.assert_not_called()


def test_b8_skips_when_answer_withheld_by_b7():
    lc = _lc(
        "Câu hỏi?",
        [_ev("EV-001", "NĐ 168/2024 - Điều 6", "Phạt tiền.")],
        stats={"b6_admission": {"invoked": True, "withheld_by_verification": ["UNSUPPORTED_AMOUNT"]}},
    )
    llm = MagicMock()
    dbg: dict = {}
    out = b8.step_generate_followups(
        llm,
        "Câu hỏi?",
        "Câu trả lời chưa qua bước kiểm chứng căn cứ pháp lý.",
        legal_context=lc,
        verification=VerificationResult(status=VerificationStatus.PASS, confidence=0.8),
        debug_out=dbg,
    )
    assert out == []
    assert dbg["reason"] == "answer_withheld_by_verification"
    llm.invoke.assert_not_called()


def test_b8_bot_offer_wrapper_rewritten_to_send_and_muc_phat_diem_tru_blocked():
    lc = _lc(
        "Ô tô chạy quá tốc độ 12 km/h bị phạt bao nhiêu?",
        [_ev("EV-001", "Nghị định 168/2024/NĐ-CP - Điều 6, Khoản 5, điểm đ", "Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng.")],
    )
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Bạn có muốn biết mức phạt điểm trừ giấy phép lái xe khi vượt tốc độ 12 km/h?", "rationale": "Unsafe premise", "related_article": "Điều 6", "kind": "exploration", "interaction_mode": "send"},
                {"question": "Bạn có muốn biết quy trình khiếu nại quyết định xử phạt vi phạm tốc độ không?", "rationale": "Thủ tục khiếu nại", "related_article": "", "kind": "next_action", "interaction_mode": "send"},
            ]
        }, ensure_ascii=False)
    )
    dbg: dict = {}
    out = b8.step_generate_followups(llm, lc.request.original_query, "Phạt 4-6 triệu [1].", legal_context=lc, debug_out=dbg)
    assert len(out) == 1
    assert "unsupported_point_deduction_premise" in dbg["rejected_reasons"]
    # Bot-offer wrapper MUST be rewritten to clean user-perspective 'send' (NOT 'prefill'!)
    assert out[0]["interaction_mode"] == "send"
    assert out[0]["kind"] == "next_action"
    assert "prefill_template" not in out[0]
    assert not out[0]["question"].lower().startswith("bạn có muốn biết")


# ============================================================
# TASK08B — MINIMAL B8 CLOSURE REGRESSION TESTS
# ============================================================
def test_task08b_rejects_partial_repeal_overstated_as_full_decree_repeal():
    lc = _lc(
        "Nghị định B bãi bỏ quy định nào của Nghị định A?",
        [_ev("EV-001", "Nghị định 999/2025/NĐ-CP - Điều 20, Khoản 7", "Bãi bỏ khoản 3 Điều 6 Nghị định 100/2024/NĐ-CP.", doc_num="999/2025/NĐ-CP", art_num="20")],
    )
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Có quy định chuyển tiếp nào áp dụng khi Nghị định 100/2024/NĐ-CP bị bãi bỏ?", "rationale": "Overstates full repeal", "related_article": "", "kind": "conditional", "interaction_mode": "send"},
                {"question": "Có quy định chuyển tiếp nào cho các hồ sơ liên quan đến khoản 3 Điều 6 bị bãi bỏ không?", "rationale": "Scoped partial repeal", "related_article": "Điều 20, Khoản 7", "kind": "conditional", "interaction_mode": "send"},
            ]
        }, ensure_ascii=False)
    )
    dbg: dict = {}
    out = b8.step_generate_followups(llm, lc.request.original_query, "Chỉ bãi bỏ khoản 3 Điều 6 [1].", legal_context=lc, debug_out=dbg)
    assert len(out) == 1
    assert "khoản 3 Điều 6" in out[0]["question"]
    assert "partial_repeal_overstated_as_full" in dbg["rejected_reasons"]


def test_task08b_clears_unsupported_related_article_on_procedural_questions_and_invalid_clause():
    lc = _lc(
        "Đi xe đạp vượt đèn đỏ phạt bao nhiêu?",
        [_ev("EV-001", "Nghị định 168/2024/NĐ-CP - Điều 9, Khoản 2", "Khoản 2: Phạt tiền từ 150.000 đồng đến 250.000 đồng đối với hành vi vượt đèn đỏ.", art_num="9")],
    )
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Có thể kháng cáo quyết định xử phạt này không?", "rationale": "Thủ tục khiếu nại", "related_article": "Điều 9, Khoản 2", "kind": "next_action", "interaction_mode": "send"},
                {"question": "Thời hạn thanh toán tiền phạt là bao nhiêu ngày?", "rationale": "Thủ tục nộp phạt", "related_article": "Điều 9, Khoản 2", "kind": "exploration", "interaction_mode": "send"},
                {"question": "Nếu vi phạm gây tai nạn giao thông thì mức phạt thay đổi thế nào?", "rationale": "Tăng nặng", "related_article": "Điều 9, Khoản 9", "kind": "conditional", "interaction_mode": "send"},
            ]
        }, ensure_ascii=False)
    )
    out = b8.step_generate_followups(llm, lc.request.original_query, "Phạt 150-250 nghìn [1].", legal_context=lc)
    assert len(out) == 3
    # Neither appeal nor payment deadline is supported by Điều 9 K2 fine text, and Khoản 9 doesn't exist in delivered evidence
    assert all(fu["related_article"] == "" for fu in out)


def test_task08b_downgrades_mislabeled_exploration_clarification_to_send():
    lc = _lc(
        "So sánh các thay đổi về cơ sở dữ liệu giao thông?",
        [_ev("EV-001", "Nghị định 236/2026/NĐ-CP - Điều 2, Khoản 2", "Bổ sung cơ sở dữ liệu đăng ký phương tiện.", doc_num="236/2026/NĐ-CP", art_num="2")],
    )
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Các cơ quan quản lý mới được bổ sung trong Nghị định 236/2026 liên quan đến cơ sở dữ liệu xe?", "rationale": "Tra cứu cơ quan", "related_article": "Điều 2, Khoản 2", "kind": "clarification", "interaction_mode": "prefill", "prefill_template": ""},
            ]
        }, ensure_ascii=False)
    )
    out = b8.step_generate_followups(llm, lc.request.original_query, "Tóm tắt sửa đổi [1].", legal_context=lc)
    assert len(out) == 1
    assert out[0]["kind"] == "exploration"
    assert out[0]["interaction_mode"] == "send"
    assert "prefill_template" not in out[0]


def test_task08b_generic_delayed_commencement_and_source_only_guards_not_hardcoded():
    lc = _lc(
        "Tại ngày 10/05/2029 quy định nào áp dụng?",
        [_ev("EV-001", "Nghị định 500/2028/NĐ-CP - Điều 12", "Bộ Năng lượng quản lý dữ liệu. Quy định này có hiệu lực từ ngày 01/07/2030.", doc_num="500/2028/NĐ-CP", art_num="12", source_only=True, as_of="2029-05-10")],
    )
    llm = MagicMock()
    llm.invoke.return_value = SimpleNamespace(
        content=json.dumps({
            "followups": [
                {"question": "Bộ Năng lượng cụ thể phải thực hiện công việc gì từ năm 2029?", "rationale": "Unsafe source_only agency", "related_article": "Điều 12"},
                {"question": "Quy định mới đã áp dụng ngay trong năm 2029 như thế nào?", "rationale": "Temporal conflict 2030 vs 2029", "related_article": "Điều 12"},
                {"question": "Có văn bản chuyển giao nào ngoài Nghị định 500/2028 không?", "rationale": "Neutral", "related_article": "Điều 12", "kind": "temporal", "interaction_mode": "send"},
            ]
        }, ensure_ascii=False)
    )
    dbg: dict = {}
    out = b8.step_generate_followups(llm, lc.request.original_query, "Giới hạn source_only [1].", legal_context=lc, debug_out=dbg)
    assert len(out) == 1
    assert "văn bản chuyển giao" in out[0]["question"]
    assert "source_only_unverified_agency_premise" in dbg["rejected_reasons"]
    assert "temporal_delayed_commencement_conflict" in dbg["rejected_reasons"]
