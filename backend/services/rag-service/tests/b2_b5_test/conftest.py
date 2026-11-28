"""Offline isolation for the B2-B5 regression tests only."""
from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

import pytest


SERVICE_ROOT = Path(__file__).resolve().parents[2]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    """No DB connections, model downloads, tracing, or shared memory sessions."""
    network_attempts = []

    def deny_network(*args, **kwargs):
        network_attempts.append(True)
        raise AssertionError("B2-B5 regression tests must not access the network")

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_network)
    monkeypatch.setattr(socket, "getaddrinfo", deny_network)
    for key, value in {
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
        "MONGODB_URI": "",
        "RERANKER_ENABLED": "false",
        "TODAY_OVERRIDE": "2026-11-15",
    }.items():
        monkeypatch.setenv(key, value)

    from app.core import config
    from app.rag.steps import retrieval

    monkeypatch.setattr(config, "MONGODB_URI", None)
    monkeypatch.setattr(retrieval, "RERANKER_ENABLED", False)
    monkeypatch.setattr(retrieval, "PINECONE_TOP_K", 8)
    yield
    # Application fallbacks may swallow exceptions; attempted I/O must still fail.
    assert not network_attempts, "Unexpected network attempt in offline regression test"


@pytest.fixture
def check(record_property):
    """Store small expected/actual observations in pytest/JUnit output."""
    def compare(actual, expected):
        expected_text = json.dumps(expected, ensure_ascii=False, sort_keys=True)
        actual_text = json.dumps(actual, ensure_ascii=False, sort_keys=True)
        record_property("expected", expected_text)
        record_property("actual", actual_text)
        assert actual == expected, f"expected={expected_text}\nactual={actual_text}"

    return compare


@pytest.fixture
def engine_factory():
    from ._support import make_engine

    return make_engine


@pytest.fixture
def pipeline_run(monkeypatch):
    """Run real B2/B3/B5, replacing B4, B6 and memory with explicit mocks."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.rag import orchestrator
    from ._support import make_block, make_engine, scripted_cleaner

    engine = make_engine()
    engine.get_llm.return_value = scripted_cleaner("FIRST_QUERY", dependent=False)
    engine.get_cleaner_llm.return_value = scripted_cleaner("SECOND_QUERY", dependent=True)
    memory = Mock(spec=["stats"])
    memory.stats.return_value = {}
    monkeypatch.setattr(orchestrator, "get_memory", lambda: memory)
    monkeypatch.setattr(orchestrator, "_ensure_summary_llm", Mock())
    cleaner_spy = Mock(wraps=orchestrator.step_clean_query)
    monkeypatch.setattr(orchestrator, "step_clean_query", cleaner_spy)
    embed_spy = Mock(wraps=orchestrator.step_embed_cleaned_query)
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", embed_spy)
    retrieve = Mock(return_value=[make_block(1, score=0.9)])
    generate = Mock(return_value="SYNTHETIC_ANSWER")
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", retrieve)
    monkeypatch.setattr(orchestrator, "step_generate_answer", generate)
    history = [
        {"role": "user", "content": "SYNTHETIC_PREVIOUS_QUESTION"},
        {"role": "assistant", "content": "SYNTHETIC_PREVIOUS_ANSWER"},
    ]
    response = orchestrator.run_pipeline(
        engine, "Còn ô tô thì sao?", history=history,
        verify=False, generate_followups=False,
    )
    return SimpleNamespace(
        engine=engine, cleaner=cleaner_spy, embed=embed_spy,
        retrieve=retrieve, generate=generate,
        response=response, legal_context=generate.call_args.kwargs["legal_context"],
    )
