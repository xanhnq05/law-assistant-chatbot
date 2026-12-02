"""Replay the D2 C1 answer and exercise the actual B2/B5/B6 handoff."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag.prompts.cleaner import SYSTEM_FOLLOWUP_RESOLVER
from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo, StableId
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import _build_grounding, build_sources_from_legal_context
from app.rag.steps.generator import step_generate_answer
from tests.test_bugfix04d1_grounded_answer import FIXTURE
from tests.test_bugfix04d1r_controlled_grounding import _source


D2 = json.loads((Path(__file__).parent / "fixtures/bugfix04d3_d2_c1.json").read_text(encoding="utf-8"))
QUESTION = D2["question"]
PARAPHRASE = "Tôi chạy vượt tốc độ mà không rõ mức vượt, bị xử phạt ra sao?"
KNOWN = "Tôi lái ô tô vượt quá tốc độ quy định 12 km/h thì bị phạt thế nào?"
CAR_UNKNOWN = "Tôi lái ô tô chạy quá tốc độ nhưng không nhớ vượt bao nhiêu thì bị phạt thế nào?"


def _clean(question, *, prior="", resolution=None, **overrides):
    result = {"request_scope": "legal", "intent": "penalty_lookup", "answer_request": "personal_penalty",
              "missing_facts": [], **overrides}

    def invoke(messages):
        raw = resolution if messages[0].content == SYSTEM_FOLLOWUP_RESOLVER else result
        return SimpleNamespace(content=json.dumps(raw or {"history_dependent": False}))

    return step_clean_query(SimpleNamespace(invoke=invoke), question,
                            history=[{"role": "user", "content": prior}] if prior else [])


def _recorded_sources(indices, recorded=D2):
    evidence = []
    for source in recorded["sources"]:
        index = source["citation_index"]
        if index not in indices:
            continue
        article, clause, point = source["article_number"], source["clause_number"], source["point_number"]
        clause_text, line = source["context_block"].split("\n")[-2:]
        clause_text = clause_text.split(": ", 1)[1]
        address = f"A-{article}-K{clause}"
        identifier = f"{address}-{point}"
        evidence.append(EvidenceItem(
            evidence_id=f"D2-{index}",
            stable_id=StableId(document_id="D168-2024-ND-CP", article_id=f"A-{article}", clause_id=address, point_id=identifier),
            context_block=f"{clause_text}\n{line}",
            metadata={
                "citation": identifier, "article_number": article, "clause_number": clause, "point_number": point,
                "article_title": source["article_title"], "text_source": "neo4j",
                "effective_date": "2025-01-01", "is_active": True,
                "source_version": FIXTURE["source_version"], "source_json_sha256": FIXTURE["canonical_sha256"],
                "source_artifact": FIXTURE["artifact"], "evidence_role": source["evidence_role"],
                "raw_legal_segments": [
                    {"kind": "Clause", "node_id": address, "text": clause_text},
                    {"kind": "Point", "node_id": identifier, "text": line},
                ],
            },
        ))
    return evidence


def _answer(cleaned, evidence, raw=None):
    question = cleaned["original"]
    context = LegalContext(
        request=RequestInfo(original_query=question, normalized_query=question, retrieval_query=question,
                            resolved_query=cleaned["resolved_query"], intent=cleaned["intent"],
                            vehicle_scope=cleaned["vehicle_scope"], grounding=_build_grounding(cleaned),
                            missing_fact_classification=cleaned["missing_fact_classification"]),
        evidence=evidence, stats={"b4_count": len(evidence)},
    )
    model = Mock()
    model.invoke.return_value = SimpleNamespace(content=raw or D2["answer"])
    answer = step_generate_answer(model, question, "", legal_context=context)
    return context, model, answer


@pytest.mark.parametrize("question", [QUESTION, PARAPHRASE])
@pytest.mark.parametrize("overrides", [
    {},
    {"intent": "missing_fact_query", "answer_request": ""},
    {"answer_request": "list_or_compare", "expansion_hint": "list_view"},
    {"cleaned_query": "Tôi lái ô tô chạy quá tốc độ, mức phạt thế nào?"},
    {"missing_facts": ["speed_excess"],
     "fact_availability": [{"fact": "speed_excess", "state": "confirmed", "quote": "vượt bao nhiêu"}]},
])
def test_c1_replay_with_b2_variants_never_guesses_vehicle_or_reasks_excess(question, overrides):
    cleaned = _clean(question, **overrides)
    handoff = _build_grounding(cleaned)
    assert handoff["blocking_facts"] == ["vehicle_type", "speed_excess"]
    assert handoff["unavailable_facts"] == ["speed_excess"]
    assert cleaned["vehicle_scope"]["status"] == "absent"
    assert "ô tô" not in cleaned["cleaned_query"]
    evidence = _recorded_sources([2, 3, 4, 5, 7, 9])
    context, model, answer = _answer(cleaned, evidence)
    model.invoke.assert_not_called()
    assert context.stats["answer_strategy"] == "clarification_only"
    assert answer.count("?") == 1 and "loại phương tiện" in answer
    assert "mức vượt" not in answer and "đồng" not in answer


def test_confirmed_range_uses_recorded_dependency_and_preserves_sparse_indices():
    evidence = _recorded_sources([2, 3, 4, 5, 7, 9])
    context, model, answer = _answer(_clean(KNOWN), evidence)
    model.invoke.assert_not_called()
    assert context.stats["answer_strategy"] == "direct"
    assert "4.000.000 đồng đến 6.000.000 đồng" in answer and "[3]" in answer
    assert "Trừ điểm giấy phép lái xe 02 điểm [6]" in answer
    assert "800.000" not in answer and "chạy tốc độ thấp hơn" not in answer
    assert [s["citation_index"] for s in build_sources_from_legal_context(context)] == [3, 6]
    assert not context.stats["b6_admission"]["invoked"]


def test_unknown_range_uses_only_matching_branches_and_limits_missing_sanctions():
    evidence = _recorded_sources([2, 3, 4, 9]) + [_source("6/6/c"), _source("7/6/a")]
    result = _clean(CAR_UNKNOWN)
    context, model, answer = _answer(result, evidence)
    model.invoke.assert_not_called()
    assert context.stats["answer_strategy"] == "conditional"
    branches = [line for line in answer.splitlines() if line.startswith("- ")]
    assert len(branches) == 2
    assert "02 điểm" in branches[1] and "02 điểm" not in branches[0]
    assert "chưa đủ căn cứ" in answer
    assert not any(word in answer for word in ("nồng độ cồn", "làn đường", "?"))


@pytest.mark.parametrize("change", ["absent", "different_revision", "mismatch"])
def test_without_usable_support_does_not_deny_or_invent_a_sanction(change):
    evidence = _recorded_sources([4, 9] if change != "absent" else [4])
    if change == "different_revision":
        evidence[-1].metadata["source_json_sha256"] = "older"
    elif change == "mismatch":
        evidence[-1].metadata["artifact_verification"] = {"status": "MISMATCH", "reason": "SEGMENT_TEXT_MISMATCH"}
    context, model, answer = _answer(_clean(KNOWN), evidence)
    model.invoke.assert_not_called()
    assert "chưa đủ căn cứ" in answer
    assert "02 điểm" not in answer and "chỉ có hình phạt tiền" not in answer
    assert [s["citation_index"] for s in build_sources_from_legal_context(context)] == [1]


def test_unavailable_with_only_unrelated_evidence_limits_claims_and_skips_generation():
    context, model, answer = _answer(_clean(CAR_UNKNOWN), [_source("6/6/c")])
    model.invoke.assert_not_called()
    assert context.stats["answer_strategy"] == "insufficient"
    assert "Chưa đủ căn cứ" in answer and "?" not in answer
    assert not build_sources_from_legal_context(context)


@pytest.mark.parametrize("question", [
    "Quy định chung về nồng độ cồn khi lái xe là gì?",
    "Các khung phạt khi chạy quá tốc độ theo quy định chung gồm những gì?",
])
def test_general_overview_does_not_inherit_hallucinated_personal_missing_facts(question):
    cleaned = _clean(question, missing_facts=["vehicle_type", "speed_excess", "measured_alcohol_level"])
    assert not cleaned["missing_fact_classification"]["blocking"]
    assert cleaned["answer_request"] != "personal_penalty"


def test_quoted_unknown_fact_cannot_be_claimed_for_another_driver():
    question = "Tôi lái ô tô chạy quá tốc độ. Bạn tôi không nhớ mức vượt thì bị phạt thế nào?"
    cleaned = _clean(question, fact_availability=[
        {"fact": "speed_excess", "state": "unavailable", "quote": "không nhớ mức vượt"},
    ])
    assert "speed_excess" in cleaned["missing_facts"]
    assert "speed_excess" not in _build_grounding(cleaned)["unavailable_facts"]


def test_literal_current_reading_replaces_prior_unavailable_even_when_resolver_denies_followup():
    update = "12 km/h cao hơn mức cho phép."
    cleaned = _clean(update, prior=CAR_UNKNOWN,
                     resolution={"resolved_query": update, "history_dependent": False},
                     fact_availability=[
                         {"fact": "speed_excess", "state": "unavailable", "quote": "không nhớ vượt bao nhiêu"},
                     ])
    assert cleaned["history_dependent"]
    assert "speed_excess" in cleaned["confirmed_facts"]
    handoff = _build_grounding(cleaned)
    assert handoff["measurement"] == "12 km/h"
    assert not handoff["unavailable_facts"]
    assert cleaned["vehicle_scope"]["groups"] == ["ô tô"]


def test_previous_confirmed_relative_speed_survives_vehicle_followup():
    original = "Tôi đi xe máy chạy quá tốc độ quy định 12 km/h thì bị phạt thế nào?"
    cleaned = _clean("Còn ô tô thì sao?", prior=original)
    assert cleaned["history_dependent"]
    assert _build_grounding(cleaned)["measurement"] == "12 km/h"
    assert cleaned["vehicle_scope"]["groups"] == ["ô tô"]
    assert "speed_excess" not in cleaned["missing_facts"]


@pytest.mark.parametrize("query,intent", [
    ("Nồng độ cồn cho phép khi điều khiển ô tô là bao nhiêu?", "permission"),
    ("Quy định về hành vi bị cấm khi lái xe có nồng độ cồn là gì?", "prohibition"),
])
def test_penalty_only_corpus_never_supplies_a_permission_or_direct_prohibition(query, intent):
    cleaned = _clean(query, intent="rule_lookup", answer_request="")
    assert cleaned["answer_request"] == intent
    context, model, answer = _answer(cleaned, [_source("6/6/c")], raw="Bạn được phép có 0,25 mg/l.")
    model.invoke.assert_not_called()
    assert context.stats["answer_strategy"] == "partial"
    assert "Chưa có căn cứ trực tiếp" in answer and "[1]" in answer
    assert "được phép có" not in answer


def test_direct_rule_passage_keeps_standard_generation():
    query = "Quy định về hành vi bị cấm khi lái xe có nồng độ cồn là gì?"
    evidence = _source("6/6/c")
    # Synthetic direct rule used only to check ordinary generation remains available.
    rule = "Nghiêm cấm điều khiển xe khi trong hơi thở có nồng độ cồn."
    evidence.metadata["raw_legal_segments"] = [{"node_id": evidence.stable_id.point_id, "kind": "Point", "text": rule}]
    evidence.context_block = rule
    cleaned = _clean(query, intent="rule_lookup", answer_request="prohibition")
    ctx, model, answer = _answer(cleaned, [evidence], raw=f"{rule} [1]")
    model.invoke.assert_called_once()
    assert answer == f"{rule} [1]" and ctx.stats["b6_admission"]["items"][0]["sent"]


@pytest.mark.parametrize("case,amount,vehicle", [
    ("D1", "4.000.000 đồng đến 6.000.000 đồng", "mô tô"),
    ("D2", "18.000.000 đồng đến 20.000.000 đồng", "ô tô"),
])
def test_linked_nonnumeric_penalty_does_not_use_live_denial(case, amount, vehicle):
    recorded = D2["live_standard_generation"][case]
    original = D2["live_standard_generation"]["D1"]["question"]
    prior = original if case == "D2" else ""
    cleaned = _clean(recorded["question"], prior=prior, answer_request="")
    assert cleaned["vehicle_scope"]["groups"] == [vehicle]
    evidence = _recorded_sources([1, 2, 3], recorded)
    ctx, model, answer = _answer(cleaned, evidence, raw=recorded["answer"])
    model.invoke.assert_not_called()
    assert ctx.stats["answer_strategy"] == "direct"
    assert f"{amount}** [1]" in answer and "Trừ điểm giấy phép lái xe 04 điểm [3]" in answer
    assert [src["citation_index"] for src in build_sources_from_legal_context(ctx)] == [1, 3]


def test_nonnumeric_penalty_keeps_standard_generation_with_no_proven_link():
    recorded = D2["live_standard_generation"]["D1"]
    question = recorded["question"]
    evidence = _recorded_sources([1, 2], recorded)
    cleaned = _clean(question, answer_request="")
    raw = "Mức phạt tiền theo nguồn là 4.000.000–6.000.000 đồng [1]."
    context, model, answer = _answer(cleaned, evidence, raw=raw)
    model.invoke.assert_called_once()
    assert answer == raw and context.stats["b6_admission"]["invoked"]
