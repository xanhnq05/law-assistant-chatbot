"""Tests cho full 7-step pipeline orchestrator."""
from __future__ import annotations

from unittest.mock import Mock

from app.rag.orchestrator import run_pipeline


def test_run_pipeline_full(mock_engine):
    """End-to-end: câu hỏi → answer + verification."""
    # Use the operative mock passage and its receipt number. The older mock
    # answered with an unlinked paraphrase that claim verification must reject.
    mock_engine.get_llm.return_value = Mock()
    mock_engine.get_llm.return_value.invoke.return_value.content = (
        "Theo Nghị định 168/2024/NĐ-CP, Điều 6 khoản 4: "
        "Phạt tiền từ 4.000.000đ đến 6.000.000đ [1]"
    )
    response = run_pipeline(
        engine=mock_engine,
        question="Phạt bao nhiêu khi đi xe máy không nhường đường?",
        top_k=5,
        verify=True,
    )
    assert response.answer
    assert "Điều 6" in response.answer or "phạt" in response.answer.lower()
    assert len(response.sources) >= 1
    assert response.verification is not None
    assert response.verification.has_citation is True
    assert response.debug["cleaned_query"]
    assert response.debug["intent"] == "penalty_lookup"


def test_run_pipeline_verify_disabled(mock_engine):
    response = run_pipeline(
        engine=mock_engine,
        question="test",
        top_k=5,
        verify=False,
    )
    # Verification disabled → DISABLED + flag (TASK08A)
    assert response.verification.status.value == "disabled"
    assert "verification_disabled" in response.verification.issues


def test_run_pipeline_top_k_respected(mock_engine):
    response = run_pipeline(
        engine=mock_engine,
        question="test",
        top_k=1,
    )
    assert len(response.sources) <= 1


def test_run_pipeline_engine_not_initialized(mock_llm):
    """Engine chưa init → raise."""
    from app.rag.engine import RagEngine
    import pytest

    engine = RagEngine()
    engine._neo_client = None  # chưa init
    # Mock llm is None
    engine.llm = None
    engine.verifier_llm = None

    with pytest.raises(RuntimeError):
        run_pipeline(engine, "test")
