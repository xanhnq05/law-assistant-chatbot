import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.core.models import VerificationResult, VerificationStatus
from app.rag import memory
from app.rag.groq_rate_limit import LLMRateLimited
from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo
from app.rag.steps.context_builder import _build_grounding
from app.rag.steps.followup_generator import prepare_followup_context, step_generate_followups
from tests.test_bugfix04d1_grounded_answer import PASSAGES


ACTUAL = json.loads((Path(__file__).parent / "fixtures/bugfix04d2_d1r.json").read_text(encoding="utf-8"))


def _context(case, *, group=None, blocking=(), confirmed=(), unavailable=(), resolved=None, strategy=None):
    fixture = ACTUAL[case]
    b2 = fixture.get("b2", {})
    query = fixture["question"]
    resolved = resolved or b2.get("resolved_query", query)
    classification = b2.get("missing_fact_classification") or {"blocking": list(blocking), "confirmed": list(confirmed)}
    cleaned = {"resolved_query": resolved, "missing_fact_classification": classification,
               "fact_availability": {fact: "unavailable" for fact in unavailable}}
    evidence, receipt = [], []
    for source in fixture["sources"]:
        index = source["citation_index"]
        address = "/".join(str(source.get(key)) for key in ("article_number", "clause_number", "point_number"))
        body = source["context_block"]
        raw = [{"text": text} for text in PASSAGES.get(address, {}).values()
               if isinstance(text, str) and text in body]
        evidence.append(EvidenceItem(evidence_id=str(index), context_block=body,
                                     metadata={**source, "raw_legal_segments": raw}))
        receipt.append({"evidence_id": str(index), "citation_index": index, "text": body,
                        "state": "full", "sent": True})
    scope = {"status": "single", "groups": [group]} if group else b2.get("vehicle_scope", {})
    return LegalContext(
        request=RequestInfo(original_query=query, normalized_query=query, retrieval_query=query,
                            intent=b2.get("intent", "penalty_lookup"), resolved_query=resolved, vehicle_scope=scope,
                            missing_fact_classification=classification, grounding=_build_grounding(cleaned)),
        evidence=evidence,
        stats={"answer_strategy": strategy or fixture.get("strategy", ""),
               "b6_admission": {"invoked": True, "items": receipt}},
    )


def _candidate(question, kind="exploration", article=""):
    return {"question": question, "kind": kind, "related_article": article, "rationale": "Chi tiết tiếp theo",
            "interaction_mode": "prefill" if kind == "clarification" else "send"}


def _run(case, context, candidates, *, answer=None, cleaned=None, verify=VerificationStatus.DISABLED):
    fixture = ACTUAL[case]
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content=json.dumps(
        {"followups": candidates}, ensure_ascii=False,
    ))
    debug = {}
    result = step_generate_followups(
        llm, fixture["question"], fixture["answer"] if answer is None else answer, legal_context=context,
        verification=VerificationResult(status=verify, confidence=0),
        cleaned=cleaned, debug_out=debug,
    )
    return result, llm, debug


@pytest.mark.parametrize("case,unavailable", [("A2", ()), ("A3", ("measured_alcohol_level",))])
def test_d1r_bad_suggestions_and_paraphrased_reasks_are_rejected(case, unavailable):
    ctx = _context(case, group="mô tô", blocking=("measured_alcohol_level",),
                   resolved="Tôi đi xe máy sau khi uống hai lon bia.", strategy="conditional", unavailable=unavailable)
    wrong = ACTUAL[case]["followups"] + [
        _candidate("Bạn đi phương tiện gì?", "clarification"),
        _candidate("Bạn có thể xác nhận số đo của mình?", "clarification"),
    ]
    out, llm, debug = _run(case, ctx, wrong)
    assert out == []
    llm.invoke.assert_called_once()
    reasons = debug["rejected_reasons"]
    assert "reasks_confirmed_fact" in reasons
    assert ("reasks_unavailable_fact" if unavailable else "duplicates_answer_clarification") in reasons


def test_correction_uses_actual_b2_scope_and_sparse_receipt_indices():
    ctx = _context("A4")
    extra = [_candidate("Mức phạt khi đi xe máy có nồng độ cồn là bao nhiêu?"),
             _candidate("Quy trình khiếu nại quyết định xử phạt đối với ô tô?", article="Điều 6, Khoản 99")]
    result, _, debug = _run("A4", ctx, ACTUAL["A4"]["followups"] + extra)
    assert [f["question"] for f in result] == [extra[1]["question"]]
    assert result[0]["related_article"] == ""
    assert {"different_vehicle", "reasks_unavailable_fact"} <= set(debug["rejected_reasons"])
    prepared = prepare_followup_context(question=ACTUAL["A4"]["question"], answer=ACTUAL["A4"]["answer"], legal_context=ctx)
    assert "[5]" in prepared.evidence_text and "[4]" not in prepared.evidence_text


def test_corrected_measurement_takes_precedence_over_stale_unavailable():
    ctx = _context("A5", group="ô tô", confirmed=("vehicle_type", "measured_alcohol_level"),
                   unavailable=("measured_alcohol_level",), strategy="direct")
    result, _, debug = _run("A5", ctx, [_candidate("Bạn có thể cho biết kết quả đo nồng độ cồn?", "clarification")])
    assert result == []
    assert debug["rejected_reasons"] == ["reasks_confirmed_fact"]


@pytest.mark.parametrize(("fact", "ask"), [
    ("speed_excess", "Bạn có thể cho biết mức vượt tốc độ?"),
    ("time_period", "Bạn có thể cung cấp ngày vi phạm?"),
])
def test_semantic_unavailability_blocks_generation_and_error_fallback_for_same_fact(fact, ask):
    ctx = _context("B1", group="mô tô", blocking=(fact,), unavailable=(fact,))
    out, _, debug = _run("B1", ctx, [_candidate(ask, "clarification")])
    assert out == [] and debug["rejected_reasons"] == ["reasks_unavailable_fact"]
    assert step_generate_followups(None, ACTUAL["B1"]["question"], ACTUAL["B1"]["answer"], legal_context=ctx) == []


def test_answered_amount_and_new_condition_relevance():
    ctx = _context("B2", group="ô tô", resolved="Đi ô tô vượt đèn đỏ bị phạt bao nhiêu?")
    useful = _candidate("Nếu vi phạm này gây tai nạn thì mức phạt thay đổi thế nào?", "conditional", "Điều 6")
    result, _, debug = _run("B2", ctx, ACTUAL["B2"]["followups"][:1] + [
        _candidate("Mức tiền phạt cho hành vi này là bao nhiêu?"),
        _candidate("Đi xe máy vượt đèn đỏ thì mức phạt thế nào?"),
        _candidate("Ô tô chạy quá tốc độ bị xử phạt thế nào?"),
        useful,
    ])
    assert [f["question"] for f in result] == [useful["question"]]
    assert result[0]["related_article"] == ""
    assert {"already_answered", "different_vehicle", "different_conduct"} <= set(debug["rejected_reasons"])


def test_partial_answer_guard_does_not_inherit_unproven_rule_or_wrong_sanction():
    ctx = _context("C1")
    neutral = _candidate("Quy trình kiểm tra nồng độ cồn khi điều khiển ô tô là gì?", article="Điều 6, Khoản 99")
    out, _, _ = _run("C1", ctx, ACTUAL["C1"]["followups"] + [
        _candidate("Mức phạt sẽ tăng thế nào khi vượt giới hạn này?"), neutral,
    ])
    assert neutral["question"] in {f["question"] for f in out}
    assert all(not any(term in f["question"] for term in ("trừ điểm", "tịch thu", "giới hạn này")) for f in out)
    assert next(f for f in out if f["question"] == neutral["question"])["related_article"] == ""


def test_fallback_only_asks_still_missing_facts_not_asked_in_answer():
    ctx = _context("A2", group="mô tô", strategy="conditional", blocking=("measured_alcohol_level", "location_context"))
    out = step_generate_followups(None, ACTUAL["A2"]["question"], ACTUAL["A2"]["answer"], legal_context=ctx)
    assert len(out) == 1
    assert "địa điểm" in out[0]["question"] and "nồng độ cồn" not in out[0]["question"]
    assert out[0]["kind"] == "clarification"


@pytest.mark.parametrize("case,scope,none", [
    ("A1", "legal", False), ("E1", "legal", False), ("B1", "out_of_scope", False), ("B1", "legal", True),
])
def test_clarification_only_out_of_scope_and_absent_evidence_skip_calls(case, scope, none):
    ctx = _context(case, strategy="clarification_only" if case in {"A1", "E1"} else None)
    result, llm, _ = _run(case, None if none else ctx, [], cleaned={"request_scope": scope})
    assert result == []
    llm.invoke.assert_not_called()


def test_worker_survives_non_rate_exception_then_defers_rate_limit_and_processes_other_session(monkeypatch, caplog):
    worker = memory._BackgroundSummarizer(Mock())
    failed = threading.Event()
    deferred = threading.Event()
    completed = threading.Event()
    ids = []
    original_enqueue = worker.enqueue
    monkeypatch.setattr(memory, "time", SimpleNamespace(monotonic=lambda: 10))

    def summarize(session):
        ids.append(session.session_id)
        if session.session_id == "broken":
            failed.set()
            raise RuntimeError("synthetic persistence failure")
        if session.session_id == "limited":
            raise LLMRateLimited(8)
        completed.set()

    def enqueue(session, *, ready_at=0):
        original_enqueue(session, ready_at=ready_at)
        if ready_at:
            deferred.set()

    monkeypatch.setattr(worker, "_do_summarize", summarize)
    monkeypatch.setattr(worker, "enqueue", enqueue)
    worker.enqueue(memory.Session("broken"))
    worker.start()
    try:
        assert failed.wait(2)
        worker.enqueue(memory.Session("limited"))
        assert deferred.wait(2)
        worker.enqueue(memory.Session("next"))
        assert completed.wait(2)
        assert worker._thread.is_alive()
        assert ids == ["broken", "limited", "next"]
        assert worker._queue["limited"][1] == 18
    finally:
        worker.stop()
    assert "Summarization failed for broken" in caplog.text
