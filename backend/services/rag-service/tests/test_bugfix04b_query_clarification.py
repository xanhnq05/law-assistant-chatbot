"""Offline regressions for topic handoff, case facts and clarification rendering."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from app.core.verification_settings import VerificationSettings
from app.core.models import VerificationStatus
from app.rag import orchestrator
from app.rag.claim_verification import verify_claims
from app.rag.grounding import CLARIFICATION_SOURCE_LIMIT, OFF_TOPIC_SOURCE_LIMIT
from app.rag.prompts.cleaner import SYSTEM_FOLLOWUP_RESOLVER
from app.rag.steps import retrieval
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import build_legal_context
from app.rag.steps.embedding import step_embed_cleaned_query, build_embedding_text
from app.rag.steps.generator import step_generate_answer
from app.rag.steps.lexical import NEO4J_LEXICAL_SEARCH
from app.rag.steps.policy import _alcohol_measurement, alcohol_measurement_facts, alcohol_measurement_unavailable
from app.rag.verification_inputs import VerificationInput
from tests.b2_b5_test._support import make_block, make_engine

ALCOHOL_QUESTION = "Tôi uống hai lon bia rồi chạy xe thì sao?"
CAR_FOLLOWUP = "Còn ô tô thì sao?"
RED_LIGHT = "Đi xe máy vượt đèn đỏ bị phạt bao nhiêu?"
OLD_RESPONSE = "Trả lời pháp lý về xe máy vượt đèn đỏ."
ALCOHOL_PASSAGE = "Quy định thử nghiệm phân biệt trường hợp có nồng độ cồn theo kết quả đo và loại xe."
OFF_TOPIC_PASSAGE = "Quy định thử nghiệm về đào tạo và sát hạch lái xe."


def _classifier(*, scope="legal", resolution=None, dependent=True, missing=(), paraphrase=None):
    def invoke(messages):
        if messages[0].content == SYSTEM_FOLLOWUP_RESOLVER:
            assert resolution is not None
            result = {"resolved_query": resolution, "history_dependent": dependent}
        else:
            result = {"request_scope": scope, "missing_facts": list(missing)}
            if paraphrase is not None:
                result["cleaned_query"] = paraphrase
        return SimpleNamespace(content=json.dumps(result, ensure_ascii=False))

    return SimpleNamespace(invoke=Mock(side_effect=invoke))


def _history(*questions):
    return [
        message
        for question in questions
        for message in (
            {"role": "user", "content": question},
            {"role": "assistant", "content": OLD_RESPONSE},
        )
    ]


@pytest.mark.parametrize("question", [
    ALCOHOL_QUESTION,
    "Uống 2 lon bia rồi lái xe có sao không?",
    "Toi uong bia roi chay xe thi sao?",
    "Mức phạt vi phạm nồng độ cồn là bao nhiêu?",
    "Không uống bia nhưng lái ô tô ngày 01/11/2026, có cần kiểm tra nồng độ cồn không?",
])
def test_topic_reaches_actual_embedding_and_lexical_calls(question, monkeypatch, record_property):
    cleaned = step_clean_query(None, question)
    engine = make_engine()
    lexical = Mock(wraps=retrieval.lexical_search)
    monkeypatch.setattr(retrieval, "lexical_search", lexical)
    vector = step_embed_cleaned_query(engine, cleaned)
    retrieval.step_retrieve_hybrid(
        engine=engine, cleaned=cleaned, query_vector=vector,
        query_text=cleaned["resolved_query"], top_k=5,
    )

    assert cleaned["original"] == question
    embedded = engine.get_embedder.return_value.encode.call_args.args[0][0]
    lexical_input = lexical.call_args.args[1]
    assert embedded.startswith(cleaned["resolved_query"])
    assert lexical_input.startswith(cleaned["resolved_query"])
    assert "nồng độ cồn" in embedded and "nồng độ cồn" in lexical_input.casefold()
    calls = engine.neo_session.return_value.__enter__.return_value.run.call_args_list
    lex = next(call for call in calls if call.args[0] == NEO4J_LEXICAL_SEARCH)
    assert "nồng độ cồn" in lex.kwargs["phrases"]
    if question == ALCOHOL_QUESTION:
        record_property("trace", json.dumps({
            "case": "topic_handoff", "original": question, "resolved": cleaned["resolved_query"],
            "cleaned": cleaned["cleaned_query"], "embedding_text": embedded,
            "lexical_query": lexical_input, "lexical_phrases": lex.kwargs["phrases"],
            "vehicle_scope": cleaned["vehicle_scope"], "facts": cleaned["missing_fact_classification"],
            "grounding": cleaned["grounding"],
        }, ensure_ascii=False))
    if "01/11/2026" in question:
        assert "Không uống bia" in cleaned["resolved_query"] and "01/11/2026" in lexical_input


@pytest.mark.parametrize("question", [
    "Bia nào ngon?",
    "Tôi uống trà khi đi xe rồi mua bia.",
    "Người mới và người có kinh nghiệm khác nhau khi lái xe thế nào?",
])
def test_drink_word_alone_does_not_set_legal_topic(question):
    cleaned = step_clean_query(None, question)
    assert not cleaned["retrieval_topic"]


def test_bia_recommendation_keeps_existing_out_of_scope_route(monkeypatch):
    question = "Bia nào ngon?"
    cleaner = _classifier(scope="out_of_scope")
    engine = SimpleNamespace(get_llm=Mock(), get_cleaner_llm=Mock(return_value=cleaner))
    monkeypatch.setattr(orchestrator, "get_memory", Mock())
    with patch.object(orchestrator, "step_embed_cleaned_query") as embed:
        answer = orchestrator.run_pipeline(engine, question)
    assert answer.answer == orchestrator.OUT_OF_SCOPE_ANSWER
    assert not answer.sources and not answer.followups
    assert answer.verification.status == VerificationStatus.SKIPPED
    embed.assert_not_called()


@pytest.mark.parametrize(("question", "blocking", "confirmed"), [
    ("Uống bia rồi chạy xe bị phạt bao nhiêu?", ["vehicle_type", "measured_alcohol_level"], []),
    ("Tôi uống bia rồi đi xe máy.", ["measured_alcohol_level"], ["vehicle_type"]),
    ("Tôi đi xe máy, đo được 0,3 mg/l khí thở.", [], ["vehicle_type", "measured_alcohol_level", "alcohol_measurement_unit", "alcohol_measurement_medium"]),
    ("Tôi đi xe máy, nồng độ cồn đo được 0,3.", ["alcohol_measurement_unit", "alcohol_measurement_medium"], ["vehicle_type", "measured_alcohol_level"]),
    ("Tôi đi xe máy, nồng độ cồn đo được 0,3 mg/l.", ["alcohol_measurement_medium"], ["vehicle_type", "measured_alcohol_level", "alcohol_measurement_unit"]),
    ("Quy định chung về nồng độ cồn khi lái xe là gì?", [], []),
    ("Liệt kê các khung xử phạt nồng độ cồn đối với xe máy.", [], ["vehicle_type"]),
    ("Tôi chạy quá tốc độ thì bị phạt bao nhiêu?", ["vehicle_type", "speed_excess"], []),
    ("Tôi không có bằng lái thì sao?", ["vehicle_type"], []),
    ("Tôi đỗ xe sai quy định thì sao?", ["vehicle_type", "location_context"], []),
])
def test_application_gaps_survive_empty_model_array(question, blocking, confirmed):
    result = step_clean_query(_classifier(), question)
    facts = result["missing_fact_classification"]
    assert facts["blocking"] == blocking
    assert set(facts["confirmed"]) == set(confirmed)


def test_overview_ignores_unneeded_model_hints():
    llm = _classifier(missing=["measured_alcohol_level", "alcohol_measurement_unit", "vehicle_type"])
    cleaned = step_clean_query(llm, "Quy định chung về nồng độ cồn khi lái xe là gì?")
    assert cleaned["missing_facts"] == []
    assert cleaned["grounding"]["may_conclude"]


@pytest.mark.parametrize("dependent", [True, False])
def test_independent_alcohol_case_cannot_inherit_red_light_vehicle(dependent):
    history = _history(RED_LIGHT)
    llm = _classifier(resolution=f"{ALCOHOL_QUESTION} (xe máy)", dependent=dependent)
    result = step_clean_query(llm, ALCOHOL_QUESTION, history)
    assert not result["history_dependent"]
    assert result["resolved_query"] == ALCOHOL_QUESTION
    assert result["vehicle_scope"]["groups"] == []
    assert result["missing_facts"] == ["vehicle_type", "measured_alcohol_level"]
    assert "vehicle_type" not in result["confirmed_facts"]


@pytest.mark.parametrize("resolution", [RED_LIGHT, CAR_FOLLOWUP])
@pytest.mark.parametrize("dependent", [True, False])
def test_followup_recovers_conduct_from_wrong_or_incomplete_resolver(resolution, dependent):
    llm = _classifier(resolution=resolution, dependent=dependent)
    result = step_clean_query(llm, CAR_FOLLOWUP, _history(RED_LIGHT))
    assert result["vehicle_scope"]["groups"] == ["ô tô"]
    assert "vượt đèn đỏ" in result["resolved_query"]
    assert "xe máy" not in result["resolved_query"]


def test_vehicle_denial_and_multi_vehicle_comparison_are_preserved():
    history = _history(RED_LIGHT)
    llm = _classifier(resolution=RED_LIGHT)
    denial = "Không phải xe máy, tôi đi ô tô."
    result = step_clean_query(llm, denial, history)
    assert denial in result["resolved_query"] and "vượt đèn đỏ" in result["resolved_query"]
    assert result["vehicle_scope"]["groups"] == ["ô tô"]
    comparison = "So sánh mức phạt vượt đèn đỏ của ô tô và xe máy."
    result = step_clean_query(llm, comparison, history)
    assert result["vehicle_scope"]["status"] == "multi"
    assert "ô tô" in result["resolved_query"] and "xe máy" in result["resolved_query"]

    denied_only = "Tôi không đi xe máy."
    result = step_clean_query(None, denied_only)
    assert result["resolved_query"] == denied_only
    assert retrieval._vehicle_scope_of(result, denied_only)["groups"] == []


def test_vehicle_in_assistant_answer_is_not_a_user_fact():
    history = [{"role": "user", "content": "Tôi chạy quá tốc độ."},
               {"role": "assistant", "content": "Giả sử trường hợp ô tô."}]
    llm = _classifier(resolution="Phạt ô tô chạy quá tốc độ bao nhiêu?")
    result = step_clean_query(llm, "Vậy mức phạt là bao nhiêu?", history)
    assert "vehicle_type" not in result["confirmed_facts"]
    assert result["vehicle_scope"]["groups"] == []


def test_alcohol_facts_extend_the_same_case_across_updates():
    statements = [ALCOHOL_QUESTION, "Tôi đi xe máy.", "Tôi chưa có kết quả đo.", "Kết quả đo là 0,3 mg/l khí thở."]
    expected = [
        ["vehicle_type", "measured_alcohol_level"],
        ["measured_alcohol_level"], ["measured_alcohol_level"], [],
    ]
    for index, question in enumerate(statements):
        result = step_clean_query(None, question, _history(*statements[:index]))
        assert result["missing_facts"] == expected[index]
        assert result["history_dependent"] == bool(index)
        assert result["retrieval_topic"] == "nồng độ cồn"
        if index:
            assert "xe máy" in result["resolved_query"]
        if index == 2:
            lc = build_legal_context(question=question, cleaned=result, retrieved_blocks=[])
            answer = step_generate_answer(Mock(), question, "", legal_context=lc)
            assert "chỉ có thể đối chiếu" in answer and "bạn có thể cho biết" not in answer
    assert "0,3 mg/l khí thở" in result["resolved_query"]
    assert "alcohol_measurement_medium" in result["confirmed_facts"]


@pytest.mark.parametrize(("report", "expected"), [
    ("Kết quả đo là 0,3 mg/l khí thở, không phải 0,5 mg/l.", "0,3"),
    ("Tôi đo được 0,3 mg/l khí thở. Tôi không biết kết quả đo của bạn tôi.", "0,3"),
    ("Kết quả đo là 0,3 mg/l khí thở. Tôi đính chính: kết quả đo là 0,5 mg/l khí thở.", "0,5"),
    ("Không phải 0,3 mg/l; kết quả đúng là 0,5 mg/l khí thở.", "0,5"),
    ("Không phải 0,3 mg/l, mà là 0,5 mg/l khí thở.", "0,5"),
    ("Không phải 0,5 mg/l.", None),
    ("Bạn tôi đo được 0,5 mg/l khí thở.", None),
    ("Kết quả đo của Hùng là 0,5 mg/l khí thở.", None),
    ("Tôi không biết kết quả đo của bạn tôi.", None),
    ("Kết quả đo là 0,3 mg/l khí thở hoặc 0,5 mg/l khí thở.", None),
])
def test_alcohol_measurement_uses_only_unambiguous_user_readings(report, expected):
    measured = _alcohol_measurement(report)
    assert (measured["value"] if measured else None) == expected
    assert not alcohol_measurement_unavailable(report)
    assert set(alcohol_measurement_facts(report)) == (
        {"measured_alcohol_level", "alcohol_measurement_unit", "alcohol_measurement_medium"}
        if expected is not None else set()
    )


def test_alcohol_case_keeps_only_current_vehicle_and_measurement():
    first_measurement = "Kết quả đo là 0,3 mg/l khí thở."
    vehicle_correction = "Không phải xe máy, tôi đi ô tô."
    earlier = [ALCOHOL_QUESTION, "Tôi đi xe máy.", first_measurement]
    vehicle = step_clean_query(None, vehicle_correction, _history(*earlier))
    assert vehicle["history_dependent"] and vehicle["retrieval_topic"]
    assert vehicle["vehicle_scope"]["groups"] == ["ô tô"]
    assert "Tôi đi xe máy." not in vehicle["resolved_query"]
    assert vehicle["missing_facts"] == []

    # The model would wrongly reuse the old vehicle and measurement.
    measurement = "Tôi đính chính: kết quả đo là 0,5 mg/l khí thở."
    llm = _classifier(resolution=first_measurement, dependent=False)
    history = _history("Tôi uống hai lon bia rồi chạy xe máy thì sao?", first_measurement, vehicle_correction)
    measured = step_clean_query(llm, measurement, history)
    assert measured["history_dependent"]
    assert measured["vehicle_scope"]["groups"] == ["ô tô"]
    assert "0,5 mg/l khí thở" in measured["resolved_query"]
    assert "0,3 mg/l" not in measured["resolved_query"]
    assert measured["missing_facts"] == []


def test_measurement_correction_replaces_reading_in_original_case():
    first = "Tôi đi xe máy, đo được 0,3 mg/l khí thở."
    current = "Tôi đính chính: kết quả đo là 0,5 mg/l khí thở."
    measured = step_clean_query(None, current, _history(first))
    assert measured["history_dependent"] and measured["retrieval_topic"]
    assert measured["vehicle_scope"]["groups"] == ["mô tô"]
    assert current in measured["resolved_query"] and "0,3 mg/l" not in measured["resolved_query"]
    assert measured["missing_facts"] == []


def test_ambiguous_measurement_update_reopens_the_blocking_fact():
    history = _history(ALCOHOL_QUESTION, "Tôi đi ô tô.", "Tôi đo được 0,3 mg/l khí thở.")
    report = "Kết quả đo là 0,1 mg/l hoặc 0,5 mg/l khí thở."
    current = step_clean_query(None, report, history)
    assert current["missing_fact_classification"]["blocking"] == ["measured_alcohol_level"]
    assert "0,3 mg/l" not in current["resolved_query"]
    context = build_legal_context(question=report, cleaned=current, retrieved_blocks=[])
    assert "bạn có thể cho biết kết quả đo" in context.request.grounding["clarification_request"]


def test_alcohol_case_does_not_inherit_into_separate_parking_case():
    question = "Tôi đỗ xe sai quy định thì sao?"
    llm = _classifier(resolution=f"{question} (xe máy, nồng độ cồn 0,3 mg/l khí thở)")
    result = step_clean_query(llm, question, _history(ALCOHOL_QUESTION, "Tôi đi xe máy."))
    assert not result["history_dependent"]
    assert result["resolved_query"] == question
    assert not result["retrieval_topic"] and not result["confirmed_facts"]
    assert result["missing_fact_classification"]["blocking"] == ["vehicle_type", "location_context"]


def _evidence(text, *, restricted=False):
    block = make_block(1, document="DOC-FIXTURE", score=0.9)
    block.update(
        clause_text=text, clause_points=[], context_block=text, text_source="neo4j",
        applicability={"conclusion_allowed": not restricted},
    )
    return block


def test_empty_source_limit_and_clarification_are_distinct():
    cleaned = step_clean_query(None, ALCOHOL_QUESTION)
    context = build_legal_context(
        question=ALCOHOL_QUESTION, cleaned=cleaned, retrieved_blocks=[],
    )
    provider = Mock()
    answer = step_generate_answer(provider, ALCOHOL_QUESTION, "", legal_context=context)
    provider.invoke.assert_not_called()
    assert answer.startswith(CLARIFICATION_SOURCE_LIMIT)
    assert "loại phương tiện" in answer and "kết quả đo nồng độ cồn" in answer
    assert "không cho biết" in answer and "[1]" not in answer


def test_off_topic_evidence_receives_limits_in_prompt_and_no_mocked_penalty():
    cleaned = step_clean_query(None, ALCOHOL_QUESTION)
    off_topic = _evidence(OFF_TOPIC_PASSAGE)
    off_topic["law_title"] = "Nồng độ cồn — tiêu đề thử nghiệm"
    context = build_legal_context(
        question=ALCOHOL_QUESTION, cleaned=cleaned, retrieved_blocks=[off_topic],
    )
    provider = Mock()
    provider.invoke.return_value = SimpleNamespace(content=OFF_TOPIC_SOURCE_LIMIT)
    answer = step_generate_answer(provider, ALCOHOL_QUESTION, "", legal_context=context)
    prompt = provider.invoke.call_args.args[0][1].content
    assert OFF_TOPIC_PASSAGE in prompt
    assert "Tiêu đề chỉ giúp xác định phạm vi của đoạn nguồn, không tự chứng minh chế tài" in prompt
    assert "không suy ra mức phạt" in prompt
    assert answer.startswith(OFF_TOPIC_SOURCE_LIMIT)
    assert "kết quả đo nồng độ cồn" in answer and "[1]" not in answer


@pytest.mark.parametrize(("passage", "article_title"), [
    ("Điều khiển xe mà trong máu hoặc hơi thở có cồn.", "Trường hợp xử lý thử nghiệm"),
    ("Khoản này quy định trường hợp có kết quả đo không vượt quá ngưỡng đã nêu.", "Điều khiển xe có nồng độ cồn"),
])
def test_admitted_passages_need_no_literal_topic_in_operative_text(passage, article_title):
    cleaned = step_clean_query(None, ALCOHOL_QUESTION)
    source = _evidence(passage)
    source["article_title"] = article_title
    source["context_block"] = f"Điều {source['article_number']}. {article_title}\n{passage}"
    context = build_legal_context(
        question=ALCOHOL_QUESTION, cleaned=cleaned, retrieved_blocks=[source],
    )
    context.stats["aspect_coverage"] = {"missing_aspects": ["applicable_range"]}
    provider = Mock()
    raw = "Nguồn chỉ mô tả một trường hợp theo kết quả đo [1]. Chưa đủ căn cứ để nêu mức phạt."
    provider.invoke.return_value = SimpleNamespace(content=raw)
    answer = step_generate_answer(provider, ALCOHOL_QUESTION, "", legal_context=context)
    prompt = provider.invoke.call_args.args[0][1].content
    assert passage in prompt and article_title in prompt
    assert "Một số đoạn cần đối chiếu chưa có" in prompt
    assert answer.startswith(raw) and "kết quả đo nồng độ cồn" in answer
    assert context.stats["b6_admission"]["items"][0]["sent"] is True


@pytest.mark.parametrize("restricted", [False, True])
def test_relevant_evidence_is_sent_with_condition_and_scope_instructions(restricted):
    cleaned = step_clean_query(None, ALCOHOL_QUESTION)
    context = build_legal_context(
        question=ALCOHOL_QUESTION, cleaned=cleaned, retrieved_blocks=[_evidence(ALCOHOL_PASSAGE, restricted=restricted)],
        retrieval_query=build_embedding_text(cleaned),
    )
    provider = Mock()
    clarification = context.request.grounding["clarification_request"]
    raw = f"Nguồn thử đề cập các trường hợp theo kết quả đo [1]. {clarification}"
    provider.invoke.return_value = SimpleNamespace(content=raw)
    answer = step_generate_answer(provider, ALCOHOL_QUESTION, "", legal_context=context)
    assert answer == raw
    user_prompt = provider.invoke.call_args.args[0][1].content
    assert ALCOHOL_PASSAGE in user_prompt and "[1]" in user_prompt
    assert "trình bày quy định chung hoặc trường hợp có căn cứ trước" in user_prompt
    assert "loại phương tiện" in user_prompt and "kết quả đo nồng độ cồn" in user_prompt
    assert ("chưa thể kết luận áp dụng" in user_prompt) is restricted
    assert context.stats["b6_admission"]["items"][0]["sent"] is True


@pytest.mark.parametrize("verify", [False, True])
def test_b7_on_off_preserve_specific_clarification_with_same_raw_fixture(verify, monkeypatch, record_property):
    monkeypatch.setattr("app.core.verification_settings.settings", VerificationSettings(True))
    monkeypatch.setattr(orchestrator, "FOLLOWUP_ENABLED", True)
    monkeypatch.setattr(orchestrator, "get_memory", Mock())
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", Mock(return_value=[0.1]))
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", Mock(return_value=[_evidence(ALCOHOL_PASSAGE)]))
    b6 = Mock()
    cleaned = step_clean_query(None, ALCOHOL_QUESTION)
    grounding = build_legal_context(question=ALCOHOL_QUESTION, cleaned=cleaned, retrieved_blocks=[]).request.grounding
    clarification = grounding["clarification_request"]
    raw = "Chưa đủ dữ kiện để kết luận."
    b6.invoke.return_value = SimpleNamespace(content=raw)
    engine = SimpleNamespace(
        get_llm=lambda: b6, get_cleaner_llm=lambda: None, get_verifier_llm=lambda: None,
    )
    result = orchestrator.run_pipeline(engine, ALCOHOL_QUESTION, verify=verify)
    assert clarification in result.answer
    assert "loại phương tiện" in result.answer and "kết quả đo nồng độ cồn" in result.answer
    assert result.verification.status == (VerificationStatus.WARN if verify else VerificationStatus.DISABLED)
    if verify:
        assert result.debug["b7"]["action"] == "CLARIFY"
        assert result.debug["b8"]["reason"] == "verification_warn"
    record_property("trace", json.dumps({
        "case": "clarification", "verify_requested": verify, "original": ALCOHOL_QUESTION,
        "resolved": cleaned["resolved_query"], "cleaned": cleaned["cleaned_query"],
        "grounding": grounding, "facts": cleaned["missing_fact_classification"],
        "vehicle_scope": cleaned["vehicle_scope"], "raw_b6_provider_fixture": raw,
        "final": result.answer, "b7_status": result.verification.status.value,
        "b7_action": result.debug.get("b7", {}).get("action"), "b8": result.debug["b8"],
    }, ensure_ascii=False))


def test_b7_clarify_does_not_copy_an_unsupported_fine():
    request = VerificationInput(
        question=ALCOHOL_QUESTION, answer="Bạn bị phạt 123.456.789 đồng.",
        evidence=(), blocking_facts=("vehicle_type", "measured_alcohol_level"),
    )
    result = verify_claims(request, None)
    assert result.trace["action"] == "CLARIFY"
    assert result.verification.status == VerificationStatus.WARN
    assert "loại phương tiện" in result.final_answer
    assert "123.456.789" not in result.final_answer
