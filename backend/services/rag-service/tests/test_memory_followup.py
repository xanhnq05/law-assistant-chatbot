"""
Tests cho Memory Manager + Follow-up Generator.

Bao phủ:
  - In-process cache: get/create, FIFO trim, TTL, LRU eviction
  - MongoDB persistence: graceful fallback khi MongoDB down
  - Background summarizer: trigger khi đủ messages
  - Follow-up generator: chỉ chạy khi PASS, JSON parsing, dedupe
"""
from __future__ import annotations

import json
import threading
import time
from unittest.mock import MagicMock

import pytest

# ============================================================
# MEMORY TESTS
# ============================================================
from app.rag.memory import (
    ConversationMemory,
    Message,
    Session,
    _MongoPersistence,
    get_memory,
    shutdown_memory,
)
from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo


# ============================================================
# FIXTURES
# ============================================================
@pytest.fixture
def fresh_memory():
    """Memory mới không có MongoDB → pure in-process."""
    return ConversationMemory(mongo_uri=None)


@pytest.fixture
def sample_legal_context():
    """Mock LegalContext cho follow-up tests."""
    return LegalContext(
        request=RequestInfo(
            original_query="Phạt vượt đèn đỏ bao nhiêu?",
            normalized_query="phạt vượt đèn đỏ",
            retrieval_query="phạt vượt đèn đỏ",
            intent="penalty_lookup",
            legal_domain="xử phạt giao thông",
        ),
        evidence=[
            EvidenceItem(
                evidence_id="EV-001",
                context_block=(
                    "Nghị định 168/2024/NĐ-CP - Điều 9\n"
                    "  Điều 9: Xử phạt hành vi vượt đèn đỏ\n"
                    "    Khoản 2: Phạt tiền từ 4.000.000đ đến 6.000.000đ. "
                    "Đối với xe máy vi phạm vượt đèn đỏ, áp dụng mức phạt trên "
                    "theo quy định tại Nghị định 168/2024/NĐ-CP."
                ),
                hierarchy_path=["Nghị định 168/2024/NĐ-CP", "Điều 9", "Khoản 2"],
                metadata={"article_number": "9", "clause_number": "2"},
            ),
        ],
        citations=[],
    )


@pytest.fixture
def pass_verification():
    """Mock VerificationResult status=PASS."""
    from app.core.models import VerificationResult, VerificationStatus
    return VerificationResult(
        status=VerificationStatus.PASS,
        confidence=0.85,
        has_citation=True,
        citation_count=1,
        cites_valid_doc=True,
        context_grounded=True,
        issues=[],
        llm_judge_used=False,
        llm_judge_reason=None,
    )


@pytest.fixture
def fail_verification():
    """Mock VerificationResult status=FAIL."""
    from app.core.models import VerificationResult, VerificationStatus
    return VerificationResult(
        status=VerificationStatus.FAIL,
        confidence=0.3,
        has_citation=False,
        citation_count=0,
        cites_valid_doc=False,
        context_grounded=False,
        issues=["no_citation"],
    )


def make_llm(content: str) -> MagicMock:
    llm = MagicMock()
    resp = MagicMock()
    resp.content = content
    llm.invoke.return_value = resp
    return llm


# ============================================================
# MEMORY: SESSION OPS
# ============================================================
class TestMemorySessionOps:
    def test_get_or_create_new_session(self, fresh_memory):
        """Session mới → tạo mới."""
        sess = fresh_memory.get_or_create("sess-001")
        assert sess.session_id == "sess-001"
        assert sess.messages == []

    def test_get_existing_session(self, fresh_memory):
        """Get session đã tồn tại."""
        s1 = fresh_memory.get_or_create("sess-001")
        s1.messages.append(Message("user", "hi"))
        s2 = fresh_memory.get("sess-001")
        assert s2 is not None
        assert len(s2.messages) == 1

    def test_get_nonexistent_returns_none(self, fresh_memory):
        """Get session không tồn tại → None."""
        assert fresh_memory.get("nope") is None

    def test_delete_session(self, fresh_memory):
        """Delete session xóa khỏi cache."""
        fresh_memory.get_or_create("sess-001")
        assert fresh_memory.delete("sess-001") is True
        assert fresh_memory.delete("sess-001") is False  # already deleted

    def test_clear_all(self, fresh_memory):
        """clear_all xóa mọi session."""
        fresh_memory.get_or_create("a")
        fresh_memory.get_or_create("b")
        fresh_memory.clear_all()
        assert fresh_memory.stats()["active_sessions"] == 0

    def test_stats(self, fresh_memory):
        """stats() trả dict đúng format."""
        fresh_memory.get_or_create("a")
        stats = fresh_memory.stats()
        assert "active_sessions" in stats
        assert "mongo_enabled" in stats
        assert stats["active_sessions"] == 1


# ============================================================
# MEMORY: MESSAGE OPS
# ============================================================
class TestMemoryMessageOps:
    def test_add_message(self, fresh_memory):
        """Add message mới → session có message."""
        fresh_memory.add_message("s1", "user", "hello")
        sess = fresh_memory.get("s1")
        assert sess is not None
        assert len(sess.messages) == 1
        assert sess.messages[0].role == "user"
        assert sess.messages[0].content == "hello"

    def test_add_exchange(self, fresh_memory):
        """add_exchange add cả user + assistant."""
        fresh_memory.add_exchange("s1", "Q?", "A.")
        sess = fresh_memory.get("s1")
        assert len(sess.messages) == 2
        assert sess.messages[0].role == "user"
        assert sess.messages[1].role == "assistant"

    def test_fifo_trim(self, fresh_memory):
        """Vượt MAX_MESSAGES_PER_SESSION → FIFO trim."""
        from app.rag.memory import MAX_MESSAGES_PER_SESSION
        for i in range(MAX_MESSAGES_PER_SESSION + 5):
            fresh_memory.add_message("s1", "user", f"msg-{i}")
        sess = fresh_memory.get("s1")
        assert len(sess.messages) == MAX_MESSAGES_PER_SESSION
        # Tin nhắn đầu tiên bị drop
        assert "msg-0" not in [m.content for m in sess.messages]

    def test_get_history_for_query(self, fresh_memory):
        """get_history_for_query trả list {role, content}."""
        fresh_memory.add_exchange("s1", "Q1", "A1")
        fresh_memory.add_exchange("s1", "Q2", "A2")
        history = fresh_memory.get_history_for_query("s1", max_msgs=6)
        assert len(history) == 4
        assert history[0] == {"role": "user", "content": "Q1"}
        assert history[3] == {"role": "assistant", "content": "A2"}

    def test_get_context_summary(self, fresh_memory):
        """get_context_summary trả summary text."""
        fresh_memory.get_or_create("s1").summary = "test summary"
        assert fresh_memory.get_context_summary("s1") == "test summary"


# ============================================================
# MEMORY: TTL + LRU
# ============================================================
class TestMemoryTTL:
    def test_session_touch_updates_last_active(self, fresh_memory):
        """get_or_create → touch → last_active cập nhật."""
        sess = fresh_memory.get_or_create("s1")
        old_active = sess.last_active
        time.sleep(0.05)
        fresh_memory.get_or_create("s1")
        assert sess.last_active > old_active

    def test_expired_session_resets(self, fresh_memory):
        """Session expired (TTL=2h) → get_or_create tạo mới."""
        from app.rag.memory import SESSION_IDLE_TTL_SECONDS

        sess = fresh_memory.get_or_create("s1")
        sess.last_active = time.time() - SESSION_IDLE_TTL_SECONDS - 1
        fresh_memory._sessions.move_to_end("s1")  # LRU touch

        new_sess = fresh_memory.get_or_create("s1")
        # New session phải rỗng
        assert len(new_sess.messages) == 0


# ============================================================
# MEMORY: MONGODB PERSISTENCE
# ============================================================
class TestMongoPersistence:
    def test_mongo_disabled_when_no_uri(self):
        """Không có URI → disabled, không crash."""
        mongo = _MongoPersistence(None)
        assert mongo.enabled is False

    def test_mongo_disabled_when_unreachable(self):
        """URI không hợp lệ → fallback in-process."""
        mongo = _MongoPersistence("mongodb://invalid-host:99999/?serverSelectionTimeoutMS=100")
        assert mongo.enabled is False

    def test_load_returns_none_when_disabled(self):
        """MongoDB disabled → load returns None (no crash)."""
        mongo = _MongoPersistence(None)
        assert mongo.load_session("any") is None


# ============================================================
# MEMORY: BACKGROUND SUMMARIZER
# ============================================================
class TestBackgroundSummarizer:
    def test_heuristic_summary(self, fresh_memory):
        """Khi không có LLM provider → dùng heuristic."""
        sess = fresh_memory.get_or_create("s1")
        sess.messages = [
            Message("user", "Phạt vượt đèn đỏ bao nhiêu?"),
            Message("assistant", "Phạt 4-6 triệu theo Điều 9 Nghị định 168."),
        ]
        from app.rag.memory import _BackgroundSummarizer
        summary = _BackgroundSummarizer._heuristic_summarize(sess)
        assert "Phạt vượt đèn đỏ" in summary
        assert "Điều 9" in summary

    def test_needs_summary_flag_set(self, fresh_memory):
        """Khi đủ message → needs_summary=True."""
        from app.rag.memory import SUMMARY_TRIGGER_MESSAGES
        for i in range(SUMMARY_TRIGGER_MESSAGES):
            fresh_memory.add_message("s1", "user", f"msg-{i}")
        assert fresh_memory.needs_summary("s1") is True

    def test_set_llm_for_summary(self, fresh_memory):
        """set_llm_for_summary inject provider."""
        # Dùng mock — để không block test
        fresh_memory.set_llm_for_summary(lambda text: "mock summary")
        # Verify không crash khi enqueue
        fresh_memory.add_message("s1", "user", "test")
        # Background thread có thể đã chạy → không assert


# ============================================================
# MEMORY: SHUTDOWN
# ============================================================
class TestMemoryShutdown:
    def test_shutdown_stops_thread(self, fresh_memory):
        """shutdown() stop background thread."""
        fresh_memory.shutdown()
        # Không crash nếu gọi lại
        fresh_memory.shutdown()

    def test_singleton_get_memory(self):
        """get_memory() trả về cùng instance."""
        # Reset singleton
        from app.rag import memory as mem_mod
        mem_mod._memory_singleton = None
        m1 = get_memory()
        m2 = get_memory()
        assert m1 is m2


# ============================================================
# FOLLOW-UP GENERATOR TESTS
# ============================================================
from app.rag.steps.followup_generator import (
    DEFAULT_NUM_FOLLOWUPS,
    _compute_confidence,
    _parse_followup_json,
    _validate_and_dedupe,
    step_generate_followups,
)


class TestFollowupJSONParser:
    def test_parse_plain_json(self):
        """JSON plain → parse OK."""
        result = _parse_followup_json(json.dumps({
            "followups": [{"question": "Q1?"}]
        }))
        assert result is not None
        assert len(result) == 1

    def test_parse_markdown_fenced(self):
        """Markdown fence → parse OK."""
        content = "```json\n" + json.dumps({"followups": [{"question": "Q1?"}]}) + "\n```"
        result = _parse_followup_json(content)
        assert result is not None

    def test_parse_trailing_comma(self):
        """Trailing comma → parse OK."""
        result = _parse_followup_json('{"followups": [{"question": "Q1?"},]}')
        assert result is not None

    def test_parse_invalid_returns_none(self):
        """Invalid → None."""
        assert _parse_followup_json("not json") is None
        assert _parse_followup_json("") is None

    def test_parse_wrong_shape_returns_none(self):
        """Shape không đúng → None."""
        assert _parse_followup_json('{"foo": "bar"}') is None
        assert _parse_followup_json('"just a string"') is None


class TestFollowupValidation:
    def test_validate_filters_empty(self):
        """Câu rỗng → bị loại."""
        raw = [
            {"question": ""},
            {"question": "Câu hợp lệ có nội dung đầy đủ?"},
            {"question": "??"},  # too short
        ]
        out = _validate_and_dedupe(raw, original_question="gốc")
        assert len(out) == 1
        assert out[0]["question"] == "Câu hợp lệ có nội dung đầy đủ?"

    def test_validate_dedupes(self):
        """Câu trùng → giữ 1."""
        raw = [
            {"question": "Câu A nội dung đầy đủ?"},
            {"question": "CÂU A NỘI DUNG ĐẦY ĐỦ?"},  # uppercase
            {"question": "Câu B nội dung đầy đủ?"},
        ]
        out = _validate_and_dedupe(raw, original_question="gốc")
        assert len(out) == 2

    def test_validate_skips_dup_with_original(self):
        """Câu trùng câu gốc → bị loại."""
        raw = [
            {"question": "Câu hỏi gốc đầy đủ?"},
            {"question": "Câu khác nội dung đầy đủ?"},
        ]
        out = _validate_and_dedupe(raw, original_question="Câu hỏi gốc đầy đủ?")
        assert len(out) == 1
        assert out[0]["question"] == "Câu khác nội dung đầy đủ?"

    def test_validate_caps_num(self):
        """Vượt num → cap."""
        raw = [{"question": f"Câu hỏi {i} nội dung đầy đủ?"} for i in range(10)]
        out = _validate_and_dedupe(raw, num=3)
        assert len(out) == 3


class TestFollowupConfidence:
    def test_high_confidence_when_has_article(self):
        """Có rationale với Điều → confidence cao."""
        conf = _compute_confidence(
            "Câu hỏi?",
            "Điều 9, Khoản 2",
            ["Điều 9"],
        )
        assert conf >= 0.7

    def test_low_confidence_with_hints(self):
        """Có low-quality hint → confidence giảm."""
        conf = _compute_confidence(
            "Có thể phạt bao nhiêu?",
            "",
            [],
        )
        assert conf <= 0.5


# ============================================================
# FOLLOW-UP: MAIN STEP
# ============================================================
class TestFollowupMainStep:
    def test_skip_when_not_pass(self, sample_legal_context, fail_verification):
        """verification != PASS → trả []."""
        llm = make_llm("ignored")
        result = step_generate_followups(
            llm=llm, question="Q?", answer="A.",
            legal_context=sample_legal_context,
            verification=fail_verification,
        )
        assert result == []
        llm.invoke.assert_not_called()

    def test_generate_when_pass(self, sample_legal_context, pass_verification):
        """PASS → gọi LLM và trả list câu hỏi."""
        valid_response = json.dumps({
            "followups": [
                {
                    "question": "Có bị tước GPLX không?",
                    "rationale": "Điều 9 Khoản 2 quy định kèm tước GPLX",
                    "related_article": "Điều 9, Khoản 2",
                },
                {
                    "question": "Mức phạt với ô tô là bao nhiêu?",
                    "rationale": "Điều 9 còn quy định cho ô tô ở Khoản 5",
                    "related_article": "Điều 9, Khoản 5",
                },
                {
                    "question": "Có ngoại lệ nào cho xe ưu tiên không?",
                    "rationale": "Liên quan đến Điều 3 về đối tượng áp dụng",
                    "related_article": "Điều 3",
                },
            ]
        }, ensure_ascii=False)
        llm = make_llm(valid_response)

        out = step_generate_followups(
            llm=llm, question="Phạt vượt đèn đỏ bao nhiêu?",
            answer="Theo Điều 9 phạt 4-6 triệu.",
            legal_context=sample_legal_context,
            verification=pass_verification,
        )

        assert len(out) == 3
        assert all("question" in fu for fu in out)
        assert all("confidence" in fu for fu in out)
        assert out[0]["confidence"] >= 0.5

    def test_empty_legal_context_returns_empty(self, pass_verification):
        """Không có evidence → trả [] (không gọi LLM)."""
        from app.rag.schemas.legal_context import LegalContext, RequestInfo
        empty_lc = LegalContext(
            request=RequestInfo(
                original_query="q", normalized_query="q", retrieval_query="q"
            ),
            evidence=[],
        )
        llm = make_llm("ignored")
        out = step_generate_followups(
            llm=llm, question="Q?", answer="A.",
            legal_context=empty_lc,
            verification=pass_verification,
        )
        assert out == []

    def test_no_llm_returns_empty(self, sample_legal_context, pass_verification):
        """llm=None → trả []."""
        out = step_generate_followups(
            llm=None, question="Q?", answer="A.",
            legal_context=sample_legal_context,
            verification=pass_verification,
        )
        assert out == []

    def test_llm_exception_returns_empty(self, sample_legal_context, pass_verification):
        """LLM throw exception → trả [] (graceful)."""
        llm = MagicMock()
        llm.invoke.side_effect = Exception("API timeout")
        out = step_generate_followups(
            llm=llm, question="Q?", answer="A.",
            legal_context=sample_legal_context,
            verification=pass_verification,
        )
        assert out == []

    def test_llm_bad_json_returns_empty(self, sample_legal_context, pass_verification):
        """LLM trả text không phải JSON → trả []."""
        llm = make_llm("Đây không phải JSON, chỉ là text thuần.")
        out = step_generate_followups(
            llm=llm, question="Q?", answer="A.",
            legal_context=sample_legal_context,
            verification=pass_verification,
        )
        assert out == []

    def test_force_bypass_pass_check(self, sample_legal_context, fail_verification):
        """force=True → bypass PASS check (cho debug/test)."""
        valid = json.dumps({
            "followups": [
                {"question": "Câu hỏi thứ nhất?", "rationale": "R1", "related_article": "Điều 1"},
                {"question": "Câu hỏi thứ hai?", "rationale": "R2", "related_article": "Điều 2"},
                {"question": "Câu hỏi thứ ba?", "rationale": "R3", "related_article": "Điều 3"},
            ]
        })
        llm = make_llm(valid)
        out = step_generate_followups(
            llm=llm, question="Q?", answer="A.",
            legal_context=sample_legal_context,
            verification=fail_verification,
            force=True,
        )
        assert len(out) == 3

    def test_dedup_against_original_question(self, sample_legal_context, pass_verification):
        """Follow-up trùng câu gốc → bị loại."""
        original = "Phạt vượt đèn đỏ bao nhiêu?"
        valid = json.dumps({
            "followups": [
                {"question": original, "rationale": "", "related_article": ""},  # dup
                {"question": "Mức phạt với ô tô?", "rationale": "", "related_article": ""},
                {"question": "Có bị tước GPLX không?", "rationale": "", "related_article": ""},
            ]
        }, ensure_ascii=False)
        llm = make_llm(valid)
        out = step_generate_followups(
            llm=llm, question=original, answer="A.",
            legal_context=sample_legal_context,
            verification=pass_verification,
        )
        # Original phải bị loại
        assert len(out) == 2
        assert original not in [fu["question"] for fu in out]


# ============================================================
# Cleanup
# ============================================================
def teardown_module(module):
    """Cleanup singletons sau test."""
    shutdown_memory()