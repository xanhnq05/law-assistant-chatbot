"""
Regression tests cho 4 bug + integration fixes.

Bug 1: context_grounded luôn False (verbatim match quá chặt) → B7 FAIL → B8 skip.
Bug 2: B2 không nhận history → follow-up không resolve được đại từ tham chiếu.
Bug 3: needs_summary "dính" → summarize lặp vô hạn mỗi lượt.
Bug 4: Memory summary không bao giờ được dùng (thiếu set_llm_for_summary /
        get_context_summary trong pipeline).
Integration: chat-service truyền session_id + trả verification/followups.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.core.models import VerificationStatus
from app.rag.memory import (
    MAX_MESSAGES_PER_SESSION,
    ConversationMemory,
    Session,
)
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.followup_generator import (
    _parse_followup_json,
    step_generate_followups,
)
from app.rag.steps.verification import step_verify_answer


# ============================================================
# FIXTURES
# ============================================================
@pytest.fixture
def grounded_block():
    """Context block có citation + body thật (không verbatim-match trong answer)."""
    return {
        "score": 0.91,
        "citation": "Nghị định 168/2024/NĐ-CP - Điều 6",
        "context_block": (
            "Nghị định 168/2024/NĐ-CP\n"
            "Điều 6. Xử phạt người điều khiển phương tiện giao thông đường bộ\n"
            "1. Điều khiển phương tiện giao thông đường bộ mà không chấp hành hiệu "
            "lệnh của đèn tín hiệu giao thông, tín hiệu báo giao thông màu đỏ thì "
            "bị phạt tiền từ 18 triệu đồng đến 20 triệu đồng."
        ),
        "article_number": "6",
        "article_title": "Xử phạt người điều khiển phương tiện giao thông đường bộ",
        "related_amendments": [],
    }


@pytest.fixture
def paraphrased_answer():
    """Answer LLM paraphrase — KHÔNG chứa nguyên văn article_title/body."""
    return (
        "Theo Nghị định 168/2024/NĐ-CP, Điều 6, người điều khiển phương tiện "
        "giao thông đường bộ không chấp hành hiệu lệnh của đèn tín hiệu giao thông, "
        "tín hiệu báo giao thông màu đỏ thì bị phạt tiền từ 18 triệu đồng đến "
        "20 triệu đồng."
    )


class _FakeLLM:
    """LLM giả trả về list response theo thứ tự."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.idx = 0

    def invoke(self, messages):
        out = self.responses[min(self.idx, len(self.responses) - 1)]
        self.idx += 1
        return SimpleNamespace(content=out)


# ============================================================
# BUG 1: context_grounded phải True với answer paraphrase
# ============================================================
class TestBug1ContextGrounded:
    def test_paraphrased_answer_is_grounded(self, grounded_block, paraphrased_answer):
        """Answer paraphrase (không verbatim) vẫn phải grounded.

        Trước fix: chỉ match được signal 1 ("điều 6") → signals=1 → FAIL.
        """
        result = step_verify_answer(
            verifier_llm=None,
            question="Mức phạt vượt đèn đỏ xe máy?",
            answer=paraphrased_answer,
            context_blocks=[grounded_block],
            use_llm_judge=False,
        )
        assert result.context_grounded is True, (
            f"context_grounded phải True, reasons={result.grounded_reasons}"
        )
        assert result.has_citation is True
        assert result.cites_valid_doc is True
        assert result.status == VerificationStatus.PASS

    def test_grounding_uses_citation_and_overlap(self, grounded_block, paraphrased_answer):
        """Grounding basis phải dựa trên citation↔evidence mapping + overlap."""
        result = step_verify_answer(
            verifier_llm=None,
            question="Mức phạt vượt đèn đỏ xe máy?",
            answer=paraphrased_answer,
            context_blocks=[grounded_block],
            use_llm_judge=False,
        )
        reasons = " ".join(result.grounded_reasons)
        assert "citation_match" in reasons
        assert "content_overlap" in reasons

    def test_hallucinated_answer_still_fails(self, grounded_block):
        """Answer không liên quan context → vẫn FAIL (không nới lỏng quá mức)."""
        result = step_verify_answer(
            verifier_llm=None,
            question="Mức phạt vượt đèn đỏ xe máy?",
            answer="Tôi nghĩ bạn nên đi du lịch Đà Lạt vào mùa xuân.",
            context_blocks=[grounded_block],
            use_llm_judge=False,
        )
        assert result.status == VerificationStatus.FAIL

    def test_llm_judge_rescue_when_overlap_weak(self, grounded_block):
        """Overlap yếu nhưng LLM judge xác nhận → rescue thành grounded."""
        answer = "Điều 6 quy định xử phạt hành vi giao thông màu đỏ."
        judge = _FakeLLM([
            json.dumps({
                "is_grounded": True,
                "has_citation": True,
                "citation_correct": True,
                "addresses_question": True,
                "confidence": 0.85,
                "issues": [],
                "reason": "Trích dẫn đúng Điều 6.",
            }),
        ])
        result = step_verify_answer(
            verifier_llm=judge,
            question="Mức phạt vượt đèn đỏ xe máy?",
            answer=answer,
            context_blocks=[grounded_block],
            use_llm_judge=True,
        )
        assert result.context_grounded is True
        assert result.grounding_basis in ("rule", "llm_judge_rescue")
        assert result.llm_judge_used is True


# ============================================================
# BUG 2: B2 phải nhận history để resolve follow-up
# ============================================================
class TestBug2FollowupResolution:
    def test_clean_query_resolves_with_history(self):
        """Có history + câu chứa đại từ tham chiếu → phải resolve."""
        llm = _FakeLLM([
            json.dumps({
                "resolved_query": "Mức phạt vượt đèn đỏ với ô tô là bao nhiêu?",
                "history_dependent": True,
                "context_summary": "",
            }, ensure_ascii=False),
            json.dumps({
                "cleaned_query": "Mức phạt vượt đèn đỏ ô tô",
                "legal_domain": "giao thông đường bộ",
                "key_legal_terms": ["vượt đèn đỏ", "ô tô"],
                "intent": "penalty_lookup",
                "expansion_hint": "default",
                "missing_facts": [],
            }, ensure_ascii=False),
        ])
        out = step_clean_query(
            llm,
            "Còn ô tô thì sao?",
            history=[
                {"role": "user", "content": "Mức phạt vượt đèn đỏ xe máy?"},
                {"role": "assistant", "content": "Phạt 18-20 triệu đồng."},
            ],
        )
        assert out["history_dependent"] is True
        assert "ô tô" in out["resolved_query"].lower()

    def test_clean_query_without_history_not_dependent(self):
        """Không có history → không resolve (fallback rule-based)."""
        llm = _FakeLLM([
            json.dumps({
                "cleaned_query": "Mức phạt vượt đèn đỏ",
                "legal_domain": "giao thông đường bộ",
                "key_legal_terms": [],
                "intent": "penalty_lookup",
                "expansion_hint": "default",
                "missing_facts": [],
            }, ensure_ascii=False),
        ])
        out = step_clean_query(llm, "Mức phạt vượt đèn đỏ xe máy?", history=[])
        assert out["history_dependent"] is False


# ============================================================
# BUG 3: needs_summary không được "dính"
# ============================================================
class TestBug3SummaryTrigger:
    def test_summary_triggered_only_once_per_threshold(self):
        """Vượt threshold → chỉ enqueue 1 lần, không lặp mỗi message."""
        mem = ConversationMemory(mongo_uri=None)
        mem.clear_all()
        with patch.object(mem._summarizer, "enqueue") as enq:
            for i in range(20):
                mem.add_message("s1", "user", f"msg-{i}")
            assert enq.call_count == 1, (
                f"phải enqueue đúng 1 lần, thực tế={enq.call_count}"
            )

    def test_needs_summary_becomes_false_after_summary(self):
        """Sau khi summarize → needs_summary=False (không dính)."""
        mem = ConversationMemory(mongo_uri=None)
        mem.clear_all()
        for i in range(10):
            mem.add_message("s1", "user", f"msg-{i}")
        assert mem.needs_summary("s1") is True
        mem.set_summary("s1", "summary")
        assert mem.needs_summary("s1") is False

    def test_fifo_trim_does_not_keep_needs_summary_true(self):
        """FIFO trim giữ 20 msg (>= threshold) → không re-trigger liên tục."""
        from app.core.config import SUMMARY_TRIGGER_MESSAGES

        mem = ConversationMemory(mongo_uri=None)
        mem.clear_all()
        with patch.object(mem._summarizer, "enqueue") as enq:
            for i in range(MAX_MESSAGES_PER_SESSION + 10):
                mem.add_message("s1", "user", f"msg-{i}")
            # Threshold đạt 1 lần; các message sau không re-enqueue liên tục
            assert enq.call_count == 1
        # Sau trim, len vẫn >= threshold nhưng cờ đã được reset khi summarize
        sess = mem.get("s1")
        assert sess is not None
        assert len(sess.messages) <= MAX_MESSAGES_PER_SESSION
        assert SUMMARY_TRIGGER_MESSAGES <= MAX_MESSAGES_PER_SESSION

    def test_summary_resets_counter(self):
        """Summary reset messages_since_summary → không summarize lặp."""
        mem = ConversationMemory(mongo_uri=None)
        mem.clear_all()
        for i in range(6):
            mem.add_message("s1", "user", f"msg-{i}")
        mem.set_summary("s1", "abc")
        sess = mem.get("s1")
        assert sess is not None
        assert sess.messages_since_summary == 0


# ============================================================
# BUG 4: Memory summary phải được dùng trong pipeline
# ============================================================
class TestBug4SummaryUsage:
    def test_get_context_summary_returns_stored_summary(self):
        mem = ConversationMemory(mongo_uri=None)
        mem.clear_all()
        mem.set_summary("s1", "Đã hỏi về phạt xe máy.")
        assert mem.get_context_summary("s1") == "Đã hỏi về phạt xe máy."

    def test_orchestrator_passes_context_summary_to_b6(self):
        """Orchestrator phải truyền summary của session vào B6."""
        from app.rag import orchestrator as orch

        captured = {}

        def fake_generate(llm, question, context_text, history=None, **kwargs):
            captured["context_summary"] = kwargs.get("context_summary", "")
            return "answer"

        fake_engine = MagicMock()
        fake_engine.get_llm.return_value = object()
        fake_engine.get_verifier_llm.return_value = None

        with patch.object(orch, "step_generate_answer", side_effect=fake_generate), \
             patch.object(orch, "step_embed_cleaned_query", return_value=[0.0]), \
             patch.object(orch, "step_retrieve_hybrid", return_value=[]), \
             patch.object(orch, "build_legal_context") as mock_lc, \
             patch.object(orch, "step_verify_answer") as mock_verify, \
             patch.object(orch, "get_memory") as mock_mem:
            lc = SimpleNamespace(
                evidence=[],
                citations=[],
                hierarchy=SimpleNamespace(documents=[]),
                formatted_context="",
                stats={},
            )
            mock_lc.return_value = lc
            mock_verify.return_value = SimpleNamespace(
                status=VerificationStatus.WARN,
                confidence=0.5,
                value="warn",
            )
            fake_mem = MagicMock()
            fake_mem.get_history_for_query.return_value = []
            fake_mem.get_context_summary.return_value = "SUMMARY-ABC"
            fake_mem.stats.return_value = {}
            mock_mem.return_value = fake_mem

            orch.run_pipeline(
                engine=fake_engine,
                question="Câu hỏi?",
                session_id="sess-1",
                verify=False,
            )

        assert captured.get("context_summary") == "SUMMARY-ABC", (
            "B6 phải nhận context_summary từ Memory Manager"
        )

    def test_summary_llm_provider_wired(self):
        """_ensure_summary_llm phải gọi set_llm_for_summary (nối LLM cho summarizer)."""
        from app.rag import orchestrator as orch

        fake_engine = MagicMock()
        fake_engine.get_llm.return_value = object()
        fake_mem = MagicMock()

        orch._ensure_summary_llm(fake_engine, fake_mem)

        assert fake_mem.set_llm_for_summary.called, (
            "phải nối LLM cho Memory summarizer"
        )

    def test_summary_llm_rewired_for_new_memory_instance(self):
        """Memory instance mới (singleton bị tạo lại) → phải nối LLM lại."""
        from app.rag import orchestrator as orch

        fake_engine = MagicMock()
        fake_engine.get_llm.return_value = object()

        mem_a = MagicMock()
        mem_b = MagicMock()
        orch._ensure_summary_llm(fake_engine, mem_a)
        orch._ensure_summary_llm(fake_engine, mem_b)

        assert mem_a.set_llm_for_summary.called
        assert mem_b.set_llm_for_summary.called, (
            "memory instance mới phải được nối LLM lại (idempotent theo instance)"
        )


# ============================================================
# B8: parser phải chấp nhận list trần (LLM hay trả về dạng này)
# ============================================================
class TestFollowupParserShapes:
    def test_parse_bare_list(self):
        content = json.dumps([
            {"question": "Câu 1?"},
            {"question": "Câu 2?"},
        ], ensure_ascii=False)
        out = _parse_followup_json(content)
        assert out is not None
        assert len(out) == 2

    def test_parse_object_with_followups_key(self):
        content = json.dumps({"followups": [{"question": "Câu 1?"}]}, ensure_ascii=False)
        out = _parse_followup_json(content)
        assert out is not None
        assert len(out) == 1

    def test_parse_markdown_fenced_bare_list(self):
        content = "```json\n" + json.dumps([{"question": "Câu 1?"}]) + "\n```"
        out = _parse_followup_json(content)
        assert out is not None
        assert len(out) == 1


# ============================================================
# B8 chạy được khi B7 PASS (integration B7 → B8)
# ============================================================
class TestB8RunsAfterB7Pass:
    def test_followups_generated_when_verification_passes(
        self, grounded_block, paraphrased_answer
    ):
        from app.rag.schemas.legal_context import (
            EvidenceItem,
            LegalContext,
            RequestInfo,
        )

        lc = LegalContext(
            request=RequestInfo(
                original_query="q", normalized_query="q", retrieval_query="q"
            ),
            evidence=[
                EvidenceItem(
                    evidence_id="EV-001",
                    context_block=grounded_block["context_block"],
                    hierarchy_path=["Điều 6"],
                )
            ],
        )
        ver = step_verify_answer(
            verifier_llm=None,
            question="Mức phạt vượt đèn đỏ xe máy?",
            answer=paraphrased_answer,
            context_blocks=[grounded_block],
            use_llm_judge=False,
        )
        assert ver.status == VerificationStatus.PASS

        fu_llm = _FakeLLM([
            json.dumps([
                {
                    "question": "Mức phạt vượt đèn đỏ với ô tô là bao nhiêu?",
                    "rationale": "So sánh với xe máy.",
                    "related_article": "Điều 6",
                },
                {
                    "question": "Giấy phép lái xe có bị trừ điểm không?",
                    "rationale": "Hậu quả với GPLX.",
                    "related_article": "Điều 6",
                },
            ], ensure_ascii=False),
        ])
        out = step_generate_followups(
            llm=fu_llm,
            question="Mức phạt vượt đèn đỏ xe máy?",
            answer=paraphrased_answer,
            legal_context=lc,
            verification=ver,
            num=3,
        )
        assert [item["question"] for item in out] == ["Giấy phép lái xe có bị trừ điểm không?"]
        assert "confidence" in out[0]

    def test_followups_skipped_when_verification_fails(self, grounded_block):
        from app.rag.schemas.legal_context import (
            EvidenceItem,
            LegalContext,
            RequestInfo,
        )

        lc = LegalContext(
            request=RequestInfo(
                original_query="q", normalized_query="q", retrieval_query="q"
            ),
            evidence=[
                EvidenceItem(
                    evidence_id="EV-001",
                    context_block=grounded_block["context_block"],
                    hierarchy_path=["Điều 6"],
                )
            ],
        )
        ver = step_verify_answer(
            verifier_llm=None,
            question="Q?",
            answer="Trả lời không liên quan gì cả.",
            context_blocks=[grounded_block],
            use_llm_judge=False,
        )
        assert ver.status == VerificationStatus.FAIL
        out = step_generate_followups(
            llm=_FakeLLM(["[]"]),
            question="Q?",
            answer="A.",
            legal_context=lc,
            verification=ver,
        )
        assert out == []


# ============================================================
# Memory: session isolation (không dùng session "default" chung)
# ============================================================
class TestSessionIsolation:
    def test_different_sessions_do_not_share_history(self):
        mem = ConversationMemory(mongo_uri=None)
        mem.clear_all()
        mem.add_message("user-a", "user", "Câu của A")
        mem.add_message("user-b", "user", "Câu của B")
        hist_a = mem.get_history_for_query("user-a")
        hist_b = mem.get_history_for_query("user-b")
        assert len(hist_a) == 1 and hist_a[0]["content"] == "Câu của A"
        assert len(hist_b) == 1 and hist_b[0]["content"] == "Câu của B"

    def test_session_to_history_accepts_dicts(self):
        """to_history() phải chấp nhận dict thay vì Message object."""
        sess = Session(session_id="x")
        sess.messages = [
            {"role": "user", "content": "Q1"},
            {"role": "assistant", "content": "A1"},
        ]
        hist = sess.to_history(max_msgs=2)
        assert len(hist) == 2
        assert hist[0] == {"role": "user", "content": "Q1"}


# ============================================================
# Minh bạch: chỉ số [N] trong context phải khớp sources[]
# ============================================================
class TestInlineCitationIndexing:
    def test_context_blocks_are_numbered(self):
        """B6 context phải gắn header [1], [2]... theo thứ tự evidence."""
        from app.rag.steps.generator import _build_context_from_evidence

        evidence = [
            {"evidence_id": "EV-001", "context_block": "Nội dung điều 6."},
            {"evidence_id": "EV-002", "context_block": "Nội dung điều 7."},
        ]
        ctx, dropped = _build_context_from_evidence(evidence)
        assert ctx.startswith("[1] ")
        assert "[2] " in ctx
        assert dropped == []

    def test_numbering_skips_dropped_evidence(self):
        """Evidence bị drop → chỉ số vẫn liên tục theo thứ tự giữ lại."""
        from app.rag.steps.generator import (
            HARD_CONTEXT_LIMIT,
            _build_context_from_evidence,
        )

        big = "x" * (HARD_CONTEXT_LIMIT + 100)
        evidence = [
            {"evidence_id": "EV-001", "context_block": "Nội dung 1."},
            {"evidence_id": "EV-002", "context_block": big},
            {"evidence_id": "EV-003", "context_block": "Nội dung 3."},
        ]
        ctx, dropped = _build_context_from_evidence(evidence)
        # EV-002 bị drop → EV-003 vẫn giữ chỉ số [3] (theo vị trí gốc)
        assert "[3] " in ctx
        assert "EV-002" in dropped

    def test_sources_from_legal_context_match_evidence_order(self):
        """sources[] phải cùng thứ tự và cùng số lượng với evidence."""
        from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo, Scores
        from app.rag.steps.context_builder import build_sources_from_legal_context

        lc = LegalContext(
            request=RequestInfo(original_query="q", normalized_query="q", retrieval_query="q"),
            evidence=[
                EvidenceItem(
                    evidence_id="EV-001",
                    metadata={"citation": "C1", "law_title": "V1"},
                    scores=Scores(final_score=0.9),
                    context_block="b1",
                ),
                EvidenceItem(
                    evidence_id="EV-002",
                    metadata={"citation": "C2", "law_title": "V2"},
                    scores=Scores(final_score=0.8),
                    context_block="b2",
                ),
            ]
        )
        sources = build_sources_from_legal_context(lc)
        assert len(sources) == 2
        assert sources[0]["citation"] == "C1"
        assert sources[1]["citation"] == "C2"

    def test_prompt_requires_inline_citation(self):
        """Prompt B6 phải yêu cầu trích dẫn nội tuyến dạng [N]."""
        from app.rag.prompts.generator import SYSTEM_ANSWER_GENERATION

        assert "[N]" in SYSTEM_ANSWER_GENERATION or "[1]" in SYSTEM_ANSWER_GENERATION
        assert "TRÍCH DẪN NỘI TUYẾN" in SYSTEM_ANSWER_GENERATION
