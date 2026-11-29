"""Capture synthetic B6 messages through the orchestrator, with B5/admission intact."""
import json
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag import orchestrator
from tests.b2_b5_test._support import make_block, make_engine


@dataclass(frozen=True)
class Turn:
    question: str
    resolved: str = ""
    history: tuple = ()
    summary: str = ""
    dependent: bool = False
    verify: bool = False
    has_evidence: bool = True


FOLLOWUP = "Trường hợp đó thì sao?"
EARLIER = "Tôi đi xe máy vào buổi tối."
WRONG_ANSWER = "Trợ lý đoán tôi lái ô tô và đã bị phạt 99 triệu."
STALE_SUMMARY = "Tóm tắt cũ ghi ô tô và mức phạt 88 triệu."
EVIDENCE = "Nguồn giả lập của lượt này ghi mức 2 triệu trong điều kiện X."
OLD_LONG = "CHI_TIET_CU " * 210
CASES = {
    "standalone": Turn("Tôi cần đối chiếu điều kiện nào?"),
    "followup": Turn(FOLLOWUP, "Trường hợp đi xe thì sao?", (("user", EARLIER),), dependent=True),
    "negation": Turn("Tôi không vượt đèn đỏ.", "Tôi vượt đèn đỏ."),
    "vehicle": Turn("Tôi đi xe máy, không phải ô tô.", "Tôi lái ô tô."),
    "two_dates": Turn("Đối chiếu ngày 01/03/2025 và ngày 02/04/2026.", "Đối chiếu ngày 02/04/2026."),
    "conflict": Turn("Lúc đó tôi dắt xe.", "Lúc đó tôi lái xe.", (("user", EARLIER),), dependent=True),
    "summary": Turn("Tôi đi xe máy. Điều kiện X là gì?", summary=STALE_SUMMARY),
    "assistant_error": Turn(FOLLOWUP, "Hỏi về điều kiện X.", (("user", EARLIER), ("assistant", WRONG_ANSWER)), dependent=True),
    "long_history": Turn("Cần biết thêm gì?", history=(("user", OLD_LONG), ("assistant", "Đã ghi nhận."), ("user", EARLIER))),
    "duplicate": Turn(FOLLOWUP, history=(("user", EARLIER), ("assistant", "Cần làm rõ."), ("user", FOLLOWUP))),
    "verify_on": Turn(FOLLOWUP, "Trường hợp xe máy thì sao?", (("user", EARLIER),), dependent=True, verify=True),
    "verify_off": Turn(FOLLOWUP, "Trường hợp xe máy thì sao?", (("user", EARLIER),), dependent=True),
    "no_evidence": Turn("Chưa có nguồn nào cho tình huống này?", summary=STALE_SUMMARY, has_evidence=False),
}


@pytest.mark.parametrize("case_id", CASES)
def test_current_turn_messages(case_id, monkeypatch, record_property):
    case = CASES[case_id]
    history = [dict(role=role, content=body) for role, body in case.history]
    resolved = case.resolved or case.question
    memory = Mock()
    memory.stats.return_value = {}
    memory.get_context_summary.return_value = case.summary
    memory.get_history_for_query.return_value = history
    monkeypatch.setattr(orchestrator, "get_memory", lambda: memory)
    monkeypatch.delenv("RAG_SOURCE_ARTIFACT_MANIFEST", raising=False)
    monkeypatch.setattr(orchestrator, "step_clean_query", Mock(return_value={
        "resolved_query": resolved, "history_dependent": case.dependent,
    }))
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", Mock(return_value=[]))
    block = make_block(1)
    block.update(clause_points=[], clause_text=EVIDENCE, context_block=EVIDENCE)
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", Mock(return_value=[block] if case.has_evidence else []))
    engine = make_engine()
    engine.get_verifier_llm = Mock(return_value=None)
    llm = engine.get_llm.return_value
    answer = f"{EVIDENCE} [1]" if case.verify else "Trả lời giả lập [1]."
    llm.invoke.return_value = SimpleNamespace(content=answer)
    response = orchestrator.run_pipeline(engine, case.question, session_id="fixture",
                                         verify=case.verify, generate_followups=False)
    messages = llm.invoke.call_args.args[0] if llm.invoke.called else []
    record_property("capture", json.dumps({
        "messages": [dict(role=m.type, content=m.content) for m in messages],
        "sources": [s.context_block for s in response.sources],
        "answer": response.answer, "verification": response.verification.status.value,
    }, ensure_ascii=False))
    if not case.has_evidence:
        assert not messages and not response.sources
        return

    system, human = (m.content for m in messages)
    context, sources = human.rsplit("Các điều luật liên quan:\n", 1)
    assert len(response.sources) == 1 and sources == "[1] " + response.sources[0].context_block
    assert EVIDENCE in sources and EVIDENCE not in context
    assert response.answer == llm.invoke.return_value.content
    assert ("verification_disabled" in response.verification.issues) != case.verify
    assert context.count(case.question) == 1
    if resolved != case.question:
        assert resolved in context and "Diễn giải của B2" in context
    else:
        assert "Diễn giải của B2" not in context
    if history:
        assert EARLIER in context
    if case_id == "long_history":
        assert "CHI_TIET_CU" not in context
        assert context.index("Đã ghi nhận.") < context.index(EARLIER)
    if case_id == "assistant_error":
        assert context.index(EARLIER) < context.index(WRONG_ANSWER)
        assert WRONG_ANSWER not in sources
    if case.summary:
        assert case.summary in context and case.summary not in sources
    if case.resolved or case.summary or case_id == "assistant_error":
        assert "ưu tiên nguyên văn" in system.casefold()
        assert "chưa được người dùng xác nhận" in system.casefold()
        assert "mức phạt" in system.casefold() and "tóm tắt" in system.casefold()
