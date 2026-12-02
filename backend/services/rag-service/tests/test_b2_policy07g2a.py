"""Offline counterexamples for B2 facts and the retrieval policy handed to B5."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import build_legal_context
from tests.b2_b5_test._support import make_block


VEHICLE_KNOWN = "Ô tô vượt đèn đỏ bị phạt bao nhiêu?"
VEHICLE_UNKNOWN = "Phạt bao nhiêu khi vượt đèn đỏ?"


def mock_cleaner(**fields):
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content=json.dumps(fields, ensure_ascii=False))
    return llm


@pytest.mark.parametrize(
    "question, expected_facts, expected_expansion",
    [
        (VEHICLE_KNOWN, [], "siblings"),
        ("Phạt bao nhiêu khi không chấp hành hiệu lệnh của đèn tín hiệu?", ["vehicle_type"], "neighbors"),
        ("Không mang giấy tờ tùy thân bị phạt bao nhiêu?", [], "siblings"),
    ],
)
def test_vehicle_hint_depends_on_question(question, expected_facts, expected_expansion):
    result = step_clean_query(None, question)
    assert result["missing_facts"] == expected_facts
    assert result["retrieval_policy"]["missing_facts"] == expected_facts
    assert result["retrieval_policy"]["expansion"] == expected_expansion


def test_known_vehicle_survives_a_contradictory_cleaner_hint():
    llm = mock_cleaner(cleaned_query=VEHICLE_UNKNOWN, intent="penalty_lookup",
                       missing_facts=["vehicle_type", "time_period"])
    result = step_clean_query(llm, VEHICLE_KNOWN)
    assert result["resolved_query"] == VEHICLE_KNOWN
    assert result["missing_facts"] == result["retrieval_policy"]["missing_facts"] == ["time_period"]


def test_paraphrase_cannot_supply_vehicle_for_heuristic():
    llm = mock_cleaner(cleaned_query=VEHICLE_KNOWN, intent="penalty_lookup")
    result = step_clean_query(llm, VEHICLE_UNKNOWN)
    assert result["resolved_query"] == VEHICLE_UNKNOWN
    assert result["missing_facts"] == result["retrieval_policy"]["missing_facts"] == ["vehicle_type"]


def test_empty_model_hints_do_not_erase_reliable_application_gap():
    result = step_clean_query(mock_cleaner(missing_facts=[]), VEHICLE_UNKNOWN)
    assert result["missing_facts"] == ["vehicle_type"]
    assert result["retrieval_policy"]["expansion"] == "neighbors"


def test_followup_resolves_vehicle_without_marking_it_missing():
    result = step_clean_query(None, "Còn ô tô thì sao?", history=[
        {"role": "user", "content": "Xe máy vượt đèn đỏ bị phạt bao nhiêu?"},
    ])
    assert result["history_dependent"]
    assert "ô tô" in result["resolved_query"]
    assert result["missing_facts"] == []


@pytest.mark.parametrize(
    "question, expansion_hint, intent, expansion, intensity",
    [
        ("Giải thích tình huống X.", "list_view", "general_info", "neighbors", "default"),
        ("Điều X có những khoản nào?", "default", "list_clauses", "none", "list"),
    ],
)
def test_unknown_model_intent_falls_back_consistently_through_b5(question, expansion_hint, intent, expansion, intensity):
    b2 = step_clean_query(mock_cleaner(intent="unrecognized", expansion_hint=expansion_hint), question)
    policy = b2["retrieval_policy"]
    b5 = build_legal_context(question=question, cleaned=b2, retrieved_blocks=[make_block()])
    assert b2["intent"] == policy["source_intent"] == b5.request.intent == intent
    assert policy["expansion"] == expansion and policy["intensity"] == intensity
    assert policy == b5.request.retrieval_policy == b5.stats["retrieval_policy"]
