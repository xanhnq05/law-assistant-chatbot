import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag import orchestrator
from app.rag.grounding import availability_from_user
from app.rag.prompts.cleaner import SYSTEM_FOLLOWUP_RESOLVER
from app.rag.schemas.legal_context import LegalContext, RequestInfo
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import _build_grounding, build_sources_from_legal_context
from app.rag.steps.generator import step_generate_answer
from app.rag.verification_inputs import from_context
from tests.test_bugfix04d1_grounded_answer import PASSAGES, _evidence


ACTUAL = json.loads((Path(__file__).parent / "fixtures/bugfix04d1r_actual.json").read_text(encoding="utf-8"))


def _source(address, role="direct", **kwargs):
    evidence = _evidence(address, role, **kwargs)
    ids = evidence.stable_id
    if not kwargs.get("omitted"):
        evidence.metadata["raw_legal_segments"].append(
            {"node_id": ids.clause_id, "kind": "Clause", "text": PASSAGES[address]["clause_text"]},
        )
    evidence.metadata.update(
        text_source="neo4j", article_number=address[0],
        article_title=("Xử phạt người điều khiển xe mô tô, xe gắn máy" if address.startswith("7/")
                       else "Xử phạt người điều khiển xe ô tô"),
    )
    return evidence


MOTORCYCLE = ["7/6/a", "7/8/b", "7/9/d", "7/9/đ", "7/13/b", "7/13/d", "7/12/c"]
CAR = ["6/6/c", "6/9/a", "6/11/a", "6/11/b", "6/16/b", "6/16/d", "6/15/c"]


def _sources(addresses):
    return [_source(a, "direct" if idx < 4 else "supporting") for idx, a in enumerate(addresses)]


def _run(case, evidence=(), *, group=None, blocking=(), availability=None, measurement="",
         request="personal_penalty", intent="penalty_lookup", scope=None):
    item = ACTUAL[case]
    query = item["question"]
    classification = {"blocking": list(blocking), "confirmed": ["vehicle_type"] if group else []}
    cleaned = {
        "answer_request": request, "retrieval_measurement": measurement,
        "resolved_query": query, "fact_availability": availability,
        "missing_fact_classification": classification, "query_understanding": scope,
    }
    context = LegalContext(request=RequestInfo(
        original_query=query, normalized_query=query, retrieval_query=query, resolved_query=query,
        intent=intent, grounding=_build_grounding(cleaned), missing_fact_classification=classification,
        vehicle_scope={"status": "single", "groups": [group]} if group else {"status": "absent"},
    ), evidence=list(evidence), stats={"b4_count": len(evidence)})
    provider = Mock()
    provider.invoke.return_value = SimpleNamespace(content=item["answer"])
    return step_generate_answer(provider, query, "", legal_context=context), provider, context


@pytest.mark.parametrize("case,fact,availability", [
    ("A1", "measured_alcohol_level", None),
    ("E1", "speed_excess", {"speed_excess": "unavailable"}),
])
def test_actual_adversarial_tables_cannot_run_on_clarification_only(case, fact, availability):
    answer, provider, ctx = _run(case, _sources(CAR), blocking=["vehicle_type", fact], availability=availability)
    provider.invoke.assert_not_called()
    assert ctx.stats["answer_strategy"] == "clarification_only"
    assert answer.count("?") == 1 and "loại phương tiện" in answer
    assert "|" not in answer and "đồng" not in answer
    assert ("mức vượt quá tốc độ" in answer) is False
    if case == "A1":
        assert "kết quả đo nồng độ cồn" in answer


@pytest.mark.parametrize("case,group,provisions,unavailable", [
    ("A2", "mô tô", MOTORCYCLE, False),
    ("A3", "mô tô", MOTORCYCLE, True),
    ("A4", "ô tô", CAR, True),
])
def test_actual_adversarial_conditions_and_sanctions_stay_with_their_cited_branch(case, group, provisions, unavailable):
    answer, provider, ctx = _run(case, _sources(provisions), group=group,
                                 blocking=["measured_alcohol_level"],
                                 availability={"measured_alcohol_level": "unavailable"} if unavailable else None)
    provider.invoke.assert_not_called()
    assert ctx.stats["answer_strategy"] == "conditional"
    lines = [line for line in answer.splitlines() if line.startswith("- ")]
    assert len(lines) == 3
    for idx, line in enumerate(lines):
        assert PASSAGES[provisions[idx]]["point_text"].rstrip(".;") in line
        assert f"[{idx+1}]" in line and f"[{idx+5}]" in line
    assert "04 điểm" in lines[0] and "10 điểm" in lines[1] and "22 tháng đến 24 tháng" in lines[2]
    assert "10 điểm" not in lines[2] and "04 điểm" not in lines[1]
    assert "không chấp hành" not in answer.lower() and "đồng thời" not in answer
    assert answer.count("?") == (0 if unavailable else 1)
    receipt = ctx.stats["b6_admission"]
    assert not receipt["invoked"] and not any(i["sent"] for i in receipt["items"])
    assert [s["citation_index"] for s in build_sources_from_legal_context(ctx)] == [1, 2, 3, 5, 6, 7]
    assert [s.index for s in from_context(ACTUAL[case]["question"], answer, ctx).evidence] == [1, 2, 3, 5, 6, 7]


@pytest.mark.parametrize("reading,branch", [("0,3 mg/l", "6/9/a"), ("0,25 mg/l", "6/6/c"),
                                             ("0,4 mg/l", "6/9/a"), ("0,5 mg/l", "6/11/a")])
def test_direct_answer_uses_one_proven_range_without_the_adversarial_conversion(reading, branch):
    answer, provider, ctx = _run("A5", _sources(CAR), group="ô tô", measurement=reading)
    provider.invoke.assert_not_called()
    assert ctx.stats["answer_strategy"] == "direct"
    assert PASSAGES[branch]["point_text"].rstrip(".;") in answer
    assert "tương đương" not in answer and "không có quy định" not in answer
    assert len([line for line in answer.splitlines() if line.startswith("- ")]) == 1


def test_zero_is_not_included_in_a_positive_measurement_band():
    answer, model, ctx = _run("A5", _sources(CAR), group="ô tô", measurement="0 mg/l")
    model.invoke.assert_not_called()
    assert ctx.stats["answer_strategy"] == "insufficient"
    assert "6.000.000" not in answer and not build_sources_from_legal_context(ctx)


def test_c1_uses_the_admitted_sanction_only_to_show_what_is_penalized():
    answer, provider, ctx = _run("C1", _sources(CAR), group="ô tô", request="permission", intent="rule_lookup")
    provider.invoke.assert_not_called()
    assert ctx.stats["answer_strategy"] == "partial"
    assert "Chưa có căn cứ trực tiếp" in answer
    assert PASSAGES["6/6/c"]["point_text"].rstrip(".;") in answer
    assert "0,05" not in answer and "tối đa cho phép" not in answer
    assert build_sources_from_legal_context(ctx)[0]["citation_index"] == 1


def test_restricted_support_and_other_revision_cannot_be_rendered():
    evidence = [_source("6/6/c"), _source("6/16/b", "supporting", restriction=True),
                _source("6/16/d", "supporting", revision="older"),
                _source("6/9/a"), _source("6/11/a", omitted=True)]
    answer, model, ctx = _run("A4", evidence, group="ô tô", blocking=["measured_alcohol_level"],
                              availability={"measured_alcohol_level": "unavailable"})
    model.invoke.assert_not_called()
    assert "04 điểm" not in answer and "10 điểm" not in answer and "KHÔNG GỬI" not in answer
    assert [s["citation_index"] for s in build_sources_from_legal_context(ctx)] == [1, 4]


@pytest.mark.parametrize("protected", [
    {"comparison_query": True}, {"amendment_query": True},
    {"as_of_date": "2025-05-11"}, {"document_references": [{"literal": "văn bản"}]},
])
def test_protected_requests_continue_through_normal_generation(protected):
    answer, provider, ctx = _run("A5", _sources(CAR), group="ô tô", measurement="0,3 mg/l", scope=protected)
    provider.invoke.assert_called_once()
    assert "answer_strategy" not in ctx.stats
    assert answer == ACTUAL["A5"]["answer"]


def _cleaner_result(question, fact, state, quote, *, prior=None):
    def invoke(messages):
        if messages[0].content == SYSTEM_FOLLOWUP_RESOLVER:
            return SimpleNamespace(content=json.dumps({"history_dependent": bool(prior),
                                                      "resolved_query": f"{prior} {question}"}))
        return SimpleNamespace(content=json.dumps({
            "request_scope": "legal", "intent": "penalty_lookup",
            "answer_request": "personal_penalty", "missing_facts": [fact],
            "fact_availability": [{"fact": fact, "state": state, "quote": quote}],
        }))
    return step_clean_query(SimpleNamespace(invoke=invoke), question,
                            history=[{"role": "user", "content": prior}] if prior else [])


def test_speed_and_time_availability_and_correction_use_the_existing_b2_call():
    speed = _cleaner_result(ACTUAL["E1"]["question"], "speed_excess", "unavailable", "không biết vượt bao nhiêu")
    assert _build_grounding(speed)["unavailable_facts"] == ["speed_excess"]
    assert "mức vượt" not in _build_grounding(speed)["clarification_request"]
    time = _cleaner_result("Tôi không nhớ thời điểm vi phạm.", "time_period", "unavailable",
                           "không nhớ thời điểm vi phạm")
    assert _build_grounding(time)["unavailable_facts"] == ["time_period"]
    assert not time["missing_fact_classification"]["blocking"]
    affirmed = _cleaner_result("Tôi xác nhận đã vượt 12 km/h.", "speed_excess", "confirmed",
                               "đã vượt 12 km/h", prior=ACTUAL["E1"]["question"])
    assert "speed_excess" in affirmed["confirmed_facts"]
    assert "speed_excess" not in _build_grounding(affirmed)["unavailable_facts"]
    assert availability_from_user([{"fact": "speed_excess", "state": "ambiguous", "quote": "khoảng 12 km/h"}],
                                  "Tôi chỉ ước chừng khoảng 12 km/h.") == {"speed_excess": "ambiguous"}


def test_someone_elses_unavailable_fact_cannot_replace_the_users_measurement():
    query = "Tôi đo được 0,3 mg/l khí thở. Tôi không biết kết quả đo của bạn tôi."
    result = _cleaner_result(query, "measured_alcohol_level", "unavailable", "không biết kết quả đo")
    assert result["retrieval_measurement"] == "0,3 mg/l"
    assert "measured_alcohol_level" in result["confirmed_facts"]
    assert not _build_grounding(result)["unavailable_facts"]


@pytest.mark.parametrize("answer_request,question", [
    ("permission", "Ô tô được phép dừng xe trên cầu bao lâu?"),
    ("duty", "Ô tô có nghĩa vụ gì khi dừng xe trên cầu?"),
    ("prohibition", "Phạm vi cấm dừng xe trên cầu đối với ô tô là gì?"),
])
def test_other_rule_requests_do_not_turn_a_penalty_clause_into_a_general_rule(answer_request, question):
    ev = _source("6/6/c")
    point, clause = ev.metadata["raw_legal_segments"]
    point["text"] = "Điều khiển xe ô tô dừng xe trên cầu tại vị trí không được phép."
    ev.context_block = clause["text"] + "\n" + point["text"]
    request = RequestInfo(original_query=question, normalized_query=question, retrieval_query=question,
                          resolved_query=question, intent="rule_lookup",
                          grounding={"answer_request": answer_request})
    ctx = LegalContext(request=request, evidence=[ev], stats={"b4_count": 1})
    provider = Mock()
    answer = step_generate_answer(provider, question, "", legal_context=ctx)
    provider.invoke.assert_not_called()
    assert ctx.stats["answer_strategy"] == "partial"
    assert point["text"].rstrip(".") in answer and "[1]" in answer
    assert "Chưa có căn cứ trực tiếp" in answer

    request.intent = "penalty_lookup"
    request.grounding = {}
    provider.invoke.return_value = SimpleNamespace(content="Mức phạt là 6–8 triệu đồng [1].")
    assert step_generate_answer(provider, question, "", legal_context=ctx) == "Mức phạt là 6–8 triệu đồng [1]."
    provider.invoke.assert_called_once()


@pytest.mark.parametrize("verify", [True, False])
def test_pipeline_clarification_is_saved_without_b6_b7_or_b8_provider_call(verify, monkeypatch):
    memory = Mock()
    memory.get_history_for_query.return_value = []
    memory.get_context_summary.return_value = ""
    monkeypatch.setattr(orchestrator, "get_memory", lambda: memory)
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", Mock(return_value=[0.1]))
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", Mock(return_value=[]))
    b7, b8, generator = Mock(), Mock(), Mock()
    monkeypatch.setattr(orchestrator, "step_verify_answer", b7)
    monkeypatch.setattr(orchestrator, "step_generate_followups", b8)
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content=json.dumps({
        "request_scope": "legal", "intent": "penalty_lookup", "answer_request": "personal_penalty",
        "missing_facts": ["vehicle_type", "measured_alcohol_level"],
    }))
    engine = SimpleNamespace(get_llm=lambda: generator, get_cleaner_llm=lambda: llm)
    response = orchestrator.run_pipeline(engine, ACTUAL["A1"]["question"], session_id="fixture", verify=verify)
    assert response.verification.grounding_basis == "clarification_only"
    assert not response.sources and not response.followups
    for call in (b7, b8, generator.invoke):
        call.assert_not_called()
    assert memory.add_exchange.call_args.kwargs["assistant_message"] == response.answer
