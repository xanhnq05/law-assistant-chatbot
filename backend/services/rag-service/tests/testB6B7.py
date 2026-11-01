"""
TestB6B7.py - 15 contract test cases cho B6 (Generator) + B7 (Verification).

Mỗi test case là 1 "bản hợp đồng" (contract) mô tả:
  - Input (mock LLM + context + history + amendments)
  - Expected Output (status, message, score, citations extracted)

Chạy:
    cd backend/services/rag-service
    pytest tests/testB6B7.py -v
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

# ============================================================
# Imports từ source code
# ============================================================
from app.core.models import VerificationResult, VerificationStatus
from app.rag.steps.generator import (
    HARD_CONTEXT_LIMIT,
    MAX_HISTORY_PAIRS,
    NO_CONTEXT_MSG,
    SOFT_CONTEXT_LIMIT,
    _build_context_from_evidence,
    _build_history_text,
    _classify_llm_error,
    step_generate_answer,
)
from app.rag.steps.verification import (
    _check_amendments_compliance,
    _context_has_citation,
    _extract_citations,
    _llm_judge,
    _parse_llm_json,
    _rule_based_score,
    step_verify_answer,
)


# ============================================================
# HELPERS - tạo mock LLM
# ============================================================
def make_llm(content: str = "OK") -> MagicMock:
    """Mock LLM trả content bất kỳ (B6/B7 dùng chung shape)."""
    llm = MagicMock()
    resp = MagicMock()
    resp.content = content
    llm.invoke.return_value = resp
    return llm


def make_verifier_llm(
    is_grounded=True,
    has_citation=True,
    citation_correct=True,
    addresses_question=True,
    confidence=0.85,
    issues=None,
    reason="OK",
    raise_error=False,
    bad_json=False,
    empty_content=False,
) -> MagicMock:
    """Mock verifier LLM cho B7 (LLM-as-Judge)."""
    llm = MagicMock()
    if raise_error:
        llm.invoke.side_effect = Exception("API timeout")
        return llm
    resp = MagicMock()
    if bad_json:
        resp.content = "Đây không phải JSON, chỉ là text thuần."
    elif empty_content:
        resp.content = ""
    else:
        resp.content = json.dumps(
            {
                "is_grounded": is_grounded,
                "has_citation": has_citation,
                "citation_correct": citation_correct,
                "addresses_question": addresses_question,
                "confidence": confidence,
                "issues": issues or [],
                "reason": reason,
            },
            ensure_ascii=False,
        )
    llm.invoke.return_value = resp
    return llm


# ============================================================
# SAMPLE DATA - context blocks (dùng cho cả B6 & B7)
# ============================================================
SAMPLE_CONTEXT = [
    {
        "score": 0.91,
        "citation": "Nghị định 168/2024/NĐ-CP - Điều 6, Khoản 4",
        "context_block": (
            "Nghị định 168/2024/NĐ-CP - Xử phạt hành vi không nhường đường\n"
            "  Cơ quan ban hành: Chính phủ | Ngày ban hành: 2024-12-26\n"
            "  Điều 6: Xử phạt hành vi không nhường đường\n"
            "    Khoản 4: Phạt tiền từ 4.000.000đ đến 6.000.000đ. "
            "Đây là quy định về xử phạt hành vi không nhường đường đối với "
            "phương tiện tham gia giao thông đường bộ tại Việt Nam."
        ),
        "article_number": "6",
        "article_title": "Xử phạt hành vi không nhường đường",
        "clause_number": "4",
        "point_number": "",
        "related_amendments": [],
    },
]


# ============================================================
# B6 - CONTRACT TEST CASES (B6-C01 → B6-C09)
# ============================================================
class TestB6Contracts:
    """9 contract test cases cho B6 - LLM Generation."""

    # ----- B6-C01: Question rỗng → yêu cầu nhập câu hỏi -----
    def test_B6_C01_empty_question(self):
        """B6-C01: Question rỗng → trả message yêu cầu nhập."""
        llm = make_llm()
        result = step_generate_answer(llm, "", "Có context đầy đủ")
        assert result == "Vui lòng nhập câu hỏi.", f"Got: {result!r}"
        llm.invoke.assert_not_called()  # LLM không được gọi khi input invalid

    # ----- B6-C02: Context rỗng + no legal_context → NO_CONTEXT_MSG -----
    def test_B6_C02_no_context(self):
        """B6-C02: Context rỗng → NO_CONTEXT_MSG, không gọi LLM."""
        llm = make_llm()
        result = step_generate_answer(llm, "Phạt bao nhiêu?", "")
        assert result == NO_CONTEXT_MSG, f"Got: {result!r}"
        llm.invoke.assert_not_called()

    # ----- B6-C03: llm=None → RuntimeError -----
    def test_B6_C03_no_llm_raises(self):
        """B6-C03: llm=None → RuntimeError rõ ràng."""
        with pytest.raises(RuntimeError, match="LLM chưa được khởi tạo"):
            step_generate_answer(None, "Phạt bao nhiêu?", "Context Điều 6")

    # ----- B6-C04: LLM rate-limit → message thân thiện -----
    def test_B6_C04_llm_rate_limit(self):
        """B6-C04: LLM throw rate-limit (429) → message user-friendly."""
        llm = MagicMock()
        llm.invoke.side_effect = Exception("Rate limit exceeded (429)")
        result = step_generate_answer(llm, "Phạt bao nhiêu?", "Context Điều 6")
        # Expected: message có "30 giây" hoặc "bận" + level warning
        assert ("30 giây" in result) or ("bận" in result), f"Got: {result!r}"

    # ----- B6-C05: LLM timeout → message thân thiện -----
    def test_B6_C05_llm_timeout(self):
        """B6-C05: LLM throw timeout → message yêu cầu thử lại."""
        llm = MagicMock()
        llm.invoke.side_effect = Exception("Request timed out after 30s")
        result = step_generate_answer(llm, "Phạt bao nhiêu?", "Context Điều 6")
        assert ("lâu" in result) or ("thử lại" in result), f"Got: {result!r}"

    # ----- B6-C06: LLM trả content rỗng → NO_CONTEXT_MSG -----
    def test_B6_C06_llm_empty_content(self):
        """B6-C06: LLM trả content rỗng → NO_CONTEXT_MSG."""
        llm = MagicMock()
        resp = MagicMock()
        resp.content = ""
        llm.invoke.return_value = resp
        result = step_generate_answer(llm, "Phạt bao nhiêu?", "Context Điều 6")
        assert result == NO_CONTEXT_MSG, f"Got: {result!r}"

    # ----- B6-C07: History chronological (fix bug P0) -----
    def test_B6_C07_history_chronological_order(self):
        """B6-C07: History phải giữ đúng thứ tự thời gian (chronological)."""
        history = [
            {"role": "user", "content": "Câu hỏi đầu tiên"},
            {"role": "assistant", "content": "Trả lời đầu tiên"},
            {"role": "user", "content": "Câu hỏi thứ hai"},
            {"role": "assistant", "content": "Trả lời thứ hai"},
            {"role": "user", "content": "Câu hỏi thứ ba"},
            {"role": "assistant", "content": "Trả lời thứ ba"},
        ]
        text = _build_history_text(history)
        # Expected: thứ tự Câu 1 → 2 → 3 (chronological, không bị reverse)
        pos_1 = text.find("Câu hỏi đầu tiên")
        pos_2 = text.find("Câu hỏi thứ hai")
        pos_3 = text.find("Câu hỏi thứ ba")
        assert pos_1 < pos_2 < pos_3, (
            f"History NOT chronological: pos1={pos_1}, pos2={pos_2}, pos3={pos_3}"
        )

    # ----- B6-C08: History > MAX_HISTORY_PAIRS → chỉ giữ 3 cặp cuối -----
    def test_B6_C08_history_caps_to_last_n_pairs(self):
        """B6-C08: History chỉ giữ MAX_HISTORY_PAIRS (3) cặp cuối."""
        history = []
        # Tạo 5 cặp (10 msg) → chỉ giữ 3 cặp cuối (cặp 2, 3, 4)
        for i in range(5):
            history.append({"role": "user", "content": f"USER_{i}"})
            history.append({"role": "assistant", "content": f"ASSISTANT_{i}"})

        text = _build_history_text(history)

        # Expected: USER_2, 3, 4 còn; USER_0, 1 bị drop
        assert "USER_0" not in text, "USER_0 (quá cũ) phải bị drop"
        assert "USER_1" not in text, "USER_1 (quá cũ) phải bị drop"
        assert "USER_2" in text, "USER_2 (trong 3 cặp cuối) phải còn"
        assert "USER_4" in text, "USER_4 (cặp cuối) phải còn"
        # Đếm số user message còn lại = 3 (= MAX_HISTORY_PAIRS)
        assert text.count("Người dùng") == MAX_HISTORY_PAIRS

    # ----- B6-C09: Context > SOFT_LIMIT → drop evidence, không cắt giữa điều -----
    def test_B6_C09_smart_truncation_by_evidence(self):
        """B6-C09: Truncate theo evidence boundary (không cắt giữa điều luật)."""
        evidence = [
            {"evidence_id": "EV-001", "context_block": "x" * 5000},  # vừa khít
            {"evidence_id": "EV-002", "context_block": "x" * 5000},  # vượt soft limit
            {"evidence_id": "EV-003", "context_block": "x" * 5000},  # vượt nữa
        ]
        ctx, dropped = _build_context_from_evidence(evidence, max_chars=SOFT_CONTEXT_LIMIT)

        # Expected: EV-001 được giữ, EV-002/003 phải bị drop
        assert "EV-001" not in dropped, "EV-001 (~5000 chars) phải được giữ"
        assert len(dropped) >= 1, "Ít nhất EV-002 hoặc EV-003 phải bị drop"
        assert "EV-002" in dropped or "EV-003" in dropped


# ============================================================
# B7 - CONTRACT TEST CASES (B7-C01 → B7-C06)
# ============================================================
class TestB7Contracts:
    """6 contract test cases cho B7 - Symbolic Verification."""

    # ----- B7-C01: Citation chuẩn "Điều X, Khoản Y, Điểm Z" -----
    def test_B7_C01_standard_citation_full(self):
        """B7-C01: Citation đầy đủ 'Điều 6, Khoản 4, Điểm a' → match cả 3 levels."""
        cits = _extract_citations("Theo Điều 6, Khoản 4, Điểm a của Nghị định 168")
        assert len(cits) >= 1, f"Phải có ít nhất 1 citation, got: {cits}"

        matched = next(
            (c for c in cits if c["article"] == "6" and c["clause"] == "4" and c["point"] == "a"),
            None,
        )
        assert matched is not None, (
            f"Không tìm thấy citation (article=6, clause=4, point=a). Got: {cits}"
        )

    # ----- B7-C02: Citation đảo "Khoản Y Điều X" -----
    def test_B7_C02_reverse_citation_order(self):
        """B7-C02: Citation đảo thứ tự 'Khoản 4 Điều 6' → match (article=6, clause=4)."""
        cits = _extract_citations("Theo Khoản 4 Điều 6 Nghị định 168")
        matched = next(
            (c for c in cits if c["article"] == "6" and c["clause"] == "4"),
            None,
        )
        assert matched is not None, (
            f"Citation ngược phải match (article=6, clause=4). Got: {cits}"
        )

    # ----- B7-C03: Citation viết tắt "Điều X.Y" -----
    def test_B7_C03_abbreviated_citation(self):
        """B7-C03: Citation viết tắt 'Điều 6.4' → match (article=6, clause=4)."""
        cits = _extract_citations("Theo Điều 6.4 Nghị định 168 thì phạt 4-6 triệu")
        matched = next(
            (c for c in cits if c["article"] == "6" and c["clause"] == "4"),
            None,
        )
        assert matched is not None, (
            f"Citation viết tắt phải match (article=6, clause=4). Got: {cits}"
        )

    # ----- B7-C04: Trích dẫn văn bản REPEALS không acknowledge -----
    def test_B7_C04_repealed_doc_without_ack(self):
        """B7-C04: Trích dẫn văn bản REPEALS mà không acknowledge → warning."""
        answer = "Theo Nghị định 123, Điều 4 thì phạt 1 triệu đồng."
        ctx = [
            {
                "article_number": "4",
                "related_amendments": [
                    {
                        "type": "REPEALS",
                        "target_document_type": "Nghị định",
                        "target_number": "123",
                        "target_label": "Nghị định 123",
                    }
                ],
            }
        ]
        result = _check_amendments_compliance(answer, ctx)

        # Expected: is_compliant=False, có warning chứa tên văn bản
        assert result["is_compliant"] is False, "Phải detect được vi phạm amendments"
        assert len(result["warnings"]) >= 1, "Phải có ít nhất 1 warning"
        assert any("123" in w for w in result["warnings"]), (
            f"Warning phải đề cập tên văn bản REPEALS. Got: {result['warnings']}"
        )

    # ----- B7-C05: Answer đầy đủ + grounded + không amendments → PASS -----
    def test_B7_C05_full_answer_pass(self):
        """B7-C05: Answer đầy đủ citation + grounded + no violations → status PASS."""
        # Build context có content đủ dài để content_match với answer
        ctx = [
            {
                "article_number": "6",
                "article_title": "Xử phạt hành vi không nhường đường",
                "clause_number": "4",
                "point_number": "",
                "context_block": (
                    "Điều 6 Nghị định 168 - Xử phạt hành vi không nhường đường. "
                    "Khoản 4 quy định mức phạt tiền từ 4.000.000đ đến 6.000.000đ "
                    "đối với hành vi không nhường đường của phương tiện. " * 2
                ),
                "related_amendments": [],
            }
        ]
        good_answer = (
            "Theo Điều 6, Khoản 4 Nghị định 168/2024/NĐ-CP, hành vi không nhường "
            "đường bị phạt tiền từ 4.000.000đ đến 6.000.000đ. Đây là quy định về "
            "xử phạt hành vi không nhường đường đối với phương tiện tham gia giao thông."
        )
        llm = make_verifier_llm(confidence=0.85)

        result = step_verify_answer(llm, "Phạt bao nhiêu?", good_answer, ctx)

        # Expected: PASS
        assert result.status == VerificationStatus.PASS, (
            f"Answer tốt phải PASS, got: {result.status.value}, "
            f"issues: {result.issues}"
        )
        assert result.has_citation is True
        assert result.cites_valid_doc is True
        assert result.context_grounded is True
        assert result.confidence >= 0.6

    # ----- B7-C06: Answer fallback "không tìm thấy" → FAIL -----
    def test_B7_C06_fallback_answer_fail(self):
        """B6-C06: Answer fallback → score capped ≤ 0.4 → status FAIL.

        Lưu ý: rule_score bị cap 0.4, nhưng nếu LLM judge bật thì
        final_score = 0.6 * rule_score + 0.4 * llm_conf → có thể > 0.4.
        Test này tắt LLM judge để verify đúng cơ chế cap của rule_score.
        """
        ctx = SAMPLE_CONTEXT
        fallback_answer = "Xin lỗi, tôi không tìm thấy thông tin phù hợp để trả lời."

        result = step_verify_answer(
            verifier_llm=None,
            question="Phạt bao nhiêu?",
            answer=fallback_answer,
            context_blocks=ctx,
            use_llm_judge=False,
        )

        # Expected: FAIL, score rule-based bị cap ≤ 0.4
        assert result.status == VerificationStatus.FAIL, (
            f"Fallback answer phải FAIL, got: {result.status.value}"
        )
        assert result.confidence <= 0.4, (
            f"Rule-based score phải capped ≤ 0.4 (no LLM judge), got: {result.confidence}"
        )
        assert any("fallback" in i.lower() for i in result.issues), (
            f"Issues phải có 'fallback'. Got: {result.issues}"
        )


# ============================================================
# EXTRA: Helper assertions cho các edge case
# ============================================================
class TestB6B7Helpers:
    """Test các helper function + edge cases dùng chung."""

    def test_context_has_citation_match(self):
        """Citation (article=6, clause=4) match context (article=6, clause=4) → True."""
        ctx = [{"article_number": "6", "clause_number": "4", "point_number": ""}]
        cit = {"article": "6", "clause": "4", "point": ""}
        assert _context_has_citation(ctx, cit) is True

    def test_context_has_citation_article_mismatch(self):
        """Citation article=99 không có trong context → False."""
        ctx = [{"article_number": "6", "clause_number": "4"}]
        cit = {"article": "99", "clause": "", "point": ""}
        assert _context_has_citation(ctx, cit) is False

    def test_parse_llm_json_plain(self):
        """Parser JSON: plain JSON → parse OK."""
        result = _parse_llm_json('{"is_grounded": true, "confidence": 0.7}')
        assert result == {"is_grounded": True, "confidence": 0.7}

    def test_parse_llm_json_markdown_fenced(self):
        """Parser JSON: trong markdown fence → parse OK."""
        result = _parse_llm_json('```json\n{"is_grounded": true}\n```')
        assert result == {"is_grounded": True}

    def test_parse_llm_json_invalid(self):
        """Parser JSON: text thuần không phải JSON → None."""
        assert _parse_llm_json("Just plain text") is None

    def test_llm_judge_success(self):
        """LLM judge: mock trả JSON hợp lệ → judge thành công."""
        llm = make_verifier_llm(confidence=0.9)
        result = _llm_judge(llm, "Q?", "A", [{"citation": "X", "context_block": "ctx"}])
        assert result["is_grounded"] is True
        assert result["confidence"] == 0.9

    def test_llm_judge_exception(self):
        """LLM judge: throw exception → trả default failed."""
        llm = make_verifier_llm(raise_error=True)
        result = _llm_judge(llm, "Q?", "A", [])
        assert result["is_grounded"] is False
        assert result["issues"] == ["llm_judge_failed"]

    def test_llm_judge_bad_json(self):
        """LLM judge: trả text không phải JSON → default failed."""
        llm = make_verifier_llm(bad_json=True)
        result = _llm_judge(llm, "Q?", "A", [])
        assert result["is_grounded"] is False
        assert result["issues"] == ["llm_judge_failed"]


# ============================================================
# Run summary (in ra console khi chạy trực tiếp)
# ============================================================
if __name__ == "__main__":
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-m", "pytest", __file__, "-v", "--tb=short"],
        cwd=".",
    )
    sys.exit(result.returncode)
