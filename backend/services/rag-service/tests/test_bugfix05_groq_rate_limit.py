from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.models import VerificationStatus
from app.rag.groq_rate_limit import GroqCooldown, LLMRateLimited
from app.rag.llm_usage import UsageRecordingChatGroq


class ProviderError(Exception):
    def __init__(self, status=429, headers=None, body=None):
        super().__init__("synthetic provider details")
        self.status_code = status
        self.response = httpx.Response(status, headers=headers)
        self.body = body


class Clock:
    now = 0

    def rate_limit(self):
        return GroqCooldown(monotonic=lambda: self.now, wall_clock=lambda: 1704067200 + self.now)


@pytest.mark.parametrize(("headers", "body", "expected"), [
    ({"Retry-After": "12", "x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "21s"}, {},
     (12, "TPM")),
    ({"Retry-After": "Mon, 01 Jan 2024 00:00:04 GMT"}, {}, (4, None)),
    ({}, {}, (None, None)),
    ({"Retry-After": "invalid", "x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "n/a"},
     {}, (None, None)),
    ({"x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "7.66s"}, {}, (8, "TPM")),
    ({"x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "2m59.56s"}, {}, (180, "RPD")),
    ({"x-ratelimit-reset-tokens": "7s", "x-ratelimit-reset-requests": "1d"},
     {"error": {"message": "Requests per minute (RPM)"}}, (None, "RPM")),
    ({"x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "7s"},
     {"error": {"message": "Tokens per day (TPD)"}}, (None, "TPD")),
    ({"Retry-After": "610"}, {"message": "Tokens per day (TPD)"}, (610, "TPD")),
    ({"x-ratelimit-remaining-requests": "5", "x-ratelimit-reset-requests": "1d"}, {}, (None, None)),
])
def test_provider_timing_classification(headers, body, expected):
    gate = Clock().rate_limit()
    limit = gate.observe("model", ProviderError(headers=headers, body=body))
    assert (limit.retry_after_seconds, limit.quota) == expected
    assert (limit.retry_at is None) == (expected[0] is None)
    assert (limit.headers == {}) == (expected[0] is None)
    assert "synthetic provider" not in str(limit.detail)


def test_shared_model_cooldown_concurrent_requests_and_recovery_keep_payload():
    clock = Clock()
    gate = clock.rate_limit()
    reply = SimpleNamespace(content="Đã trả lời")
    client = Mock()
    client.invoke.side_effect = [ProviderError(headers={"Retry-After": "8"}), reply]
    sibling = Mock()
    primary = UsageRecordingChatGroq(client, cooldown=gate, model="shared")
    optional = UsageRecordingChatGroq(sibling, cooldown=gate, model="shared")
    messages = [{"role": "system", "content": "instructions"}, {"role": "user", "content": "original evidence"}]
    with pytest.raises(LLMRateLimited):
        primary.invoke(messages, response_format={"type": "json_object"})
    clock.now = 3

    def concurrent_request(_):
        with pytest.raises(LLMRateLimited) as caught:
            optional.invoke(messages)
        return caught.value.retry_after_seconds

    with ThreadPoolExecutor(max_workers=8) as workers:
        assert list(workers.map(concurrent_request, range(20))) == [5] * 20
    sibling.invoke.assert_not_called()
    clock.now = 8
    assert primary.invoke(messages, response_format={"type": "json_object"}) is reply
    assert client.invoke.call_args_list[0] == client.invoke.call_args_list[1]


def test_unknown_reporting_and_organization_scope():
    clock = Clock()
    gate = clock.rate_limit()
    gate.observe("one", ProviderError(body={"message": "Input tokens per minute (ITPM)"}))
    with pytest.raises(LLMRateLimited) as refused:
        gate.check("two")
    assert refused.value.retry_at is None
    assert refused.value.retry_after_seconds is None
    clock.now = 5
    gate.check("two")
    gate.observe("one", ProviderError(headers={"Retry-After": "10"}))
    gate.check("two")


@pytest.mark.parametrize("status", [400, 401, 403])
def test_non_429_is_not_retried_and_creates_no_cooldown(status):
    gate = Clock().rate_limit()
    client = Mock()
    client.invoke.side_effect = ProviderError(status)
    llm = UsageRecordingChatGroq(client, cooldown=gate, model="same")
    with pytest.raises(ProviderError):
        llm.invoke([])
    client.invoke.assert_called_once()
    gate.check("same")


@pytest.mark.asyncio
async def test_async_invocation_shares_the_sync_cooldown():
    from unittest.mock import AsyncMock

    client = SimpleNamespace(ainvoke=AsyncMock(side_effect=ProviderError()))
    gate = Clock().rate_limit()
    llm = UsageRecordingChatGroq(client, cooldown=gate, model="same")
    with pytest.raises(LLMRateLimited):
        await llm.ainvoke([])
    with pytest.raises(LLMRateLimited):
        llm.invoke([])
    client.ainvoke.assert_awaited_once()


@pytest.mark.parametrize("backup", [None, "test-primary", "test-unapproved"])
def test_engine_never_configures_backup_and_disables_sdk_retry(backup, monkeypatch):
    from app.rag import engine

    if backup is not None:
        monkeypatch.setenv("GROQ_API_KEY_V1_BACKUP", backup)
    else:
        monkeypatch.delenv("GROQ_API_KEY_V1_BACKUP", raising=False)
    monkeypatch.setattr(engine, "GROQ_API_KEY", "test-primary")
    monkeypatch.setattr(engine, "ChatGroq", Mock())
    monkeypatch.setattr(engine, "SentenceTransformer", Mock(side_effect=RuntimeError("after clients configured")))
    with pytest.raises(RuntimeError, match="after clients configured"):
        engine.RagEngine()._init_resources()
    assert engine.ChatGroq.call_count == 4
    for call in engine.ChatGroq.call_args_list:
        assert call.kwargs["api_key"] == "test-primary"
        assert call.kwargs["max_retries"] == 0


@pytest.mark.parametrize("verify", [True, False])
@pytest.mark.parametrize("stage", ["B2", "B6"])
def test_required_rate_limit_reaches_http_without_saving_memory(stage, verify, monkeypatch):
    from app.api.routes import chat
    from app.rag import orchestrator
    from tests.test_bugfix04b_query_clarification import ALCOHOL_PASSAGE, _evidence

    llm = Mock()
    llm.invoke.side_effect = LLMRateLimited(7, "2026-12-01T10:00:07Z", "TPM")
    memory = Mock()
    memory.get_context_summary.return_value = ""
    monkeypatch.setattr(orchestrator, "get_memory", lambda: memory)
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", Mock(return_value=[0.1]))
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", Mock(return_value=[_evidence(ALCOHOL_PASSAGE)]))
    verifier = Mock()
    monkeypatch.setattr(orchestrator, "step_verify_answer", verifier)
    engine = SimpleNamespace(get_llm=lambda: llm, get_cleaner_llm=lambda: llm if stage == "B2" else None)
    monkeypatch.setattr(chat, "engine", engine)
    app = FastAPI()
    # Mount just the endpoint. The fixture owns engine initialization.
    app.post("/api/chat")(chat.chat)
    with TestClient(app) as client:
        response = client.post("/api/chat", json={
            "question": "Xe máy có nồng độ cồn 0,3 mg/l khí thở bị phạt bao nhiêu?",
            "session_id": "audit", "history": [], "verify": verify,
        })
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "7"
    assert response.json()["detail"]["code"] == "LLM_RATE_LIMITED"
    assert response.json()["detail"]["retry_at"] == "2026-12-01T10:00:07Z"
    memory.add_exchange.assert_not_called()
    verifier.assert_not_called()


def test_b7_rate_limited_judge_preserves_non_pass_semantic_policy():
    from tests.test_task08d2_claim_verification import PARAPHRASE, Script, request, verify_claims

    def fail(_):
        raise LLMRateLimited()

    decision = verify_claims(request(PARAPHRASE), Script(fail))
    assert decision.trace["judge_status"] == "RATE_LIMITED"
    assert decision.verification.status != VerificationStatus.PASS


def test_b8_rate_limit_preserves_answer_on_pipeline(monkeypatch):
    from app.rag import orchestrator
    from tests.test_bugfix04b_query_clarification import ALCOHOL_PASSAGE, _evidence

    main = "Các trường hợp được quy định tại nguồn [1]."
    llm = Mock()
    llm.invoke.side_effect = [SimpleNamespace(content=main), LLMRateLimited()]
    memory = Mock()
    memory.get_context_summary.return_value = ""
    monkeypatch.setattr(orchestrator, "get_memory", lambda: memory)
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", Mock(return_value=[0.1]))
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", Mock(return_value=[_evidence(ALCOHOL_PASSAGE)]))
    monkeypatch.setattr(orchestrator, "FOLLOWUP_ENABLED", True)
    engine = SimpleNamespace(get_llm=lambda: llm, get_cleaner_llm=lambda: None)
    response = orchestrator.run_pipeline(engine, "Tra cứu quy định nồng độ cồn.", verify=False,
                                         history=[], session_id="audit")
    assert response.answer == main
    assert response.followups == [] and response.debug["b8"]["reason"] == "rate_limited"
    memory.add_exchange.assert_called_once()


def test_summary_rate_limit_does_not_replace_prior_summary_or_drop_history():
    from app.rag.memory import Message, Session, _BackgroundSummarizer

    sess = Session("test")
    sess.messages = [Message("user", "câu hỏi"), Message("assistant", "câu trả lời")]
    sess.summary = "prior"
    sess.needs_summary = True
    sess.messages_since_summary = 8
    memory = Mock()
    background = _BackgroundSummarizer(memory, Mock(side_effect=LLMRateLimited()))
    with pytest.raises(LLMRateLimited):
        background._do_summarize(sess)
    assert sess.summary == "prior" and sess.needs_summary and sess.messages_since_summary == 8
    assert len(sess.messages) == 2
    memory._mongo.save_summary.assert_not_called()


def test_summary_worker_requeues_a_429_after_the_reported_delay(monkeypatch):
    import threading

    from app.rag import memory as memory_module

    fake_seconds = 10
    monkeypatch.setattr(memory_module, "time", SimpleNamespace(monotonic=lambda: fake_seconds))
    sess = memory_module.Session("summary-retry")
    provider = Mock(side_effect=LLMRateLimited(12, "2026-12-01T12:00:12Z"))
    worker = memory_module._BackgroundSummarizer(Mock(), provider)
    queued = threading.Event()
    original_enqueue = worker.enqueue

    def seen(session, *, ready_at=0):
        original_enqueue(session, ready_at=ready_at)
        if ready_at:
            queued.set()

    monkeypatch.setattr(worker, "enqueue", seen)
    worker.enqueue(sess)
    worker.start()
    try:
        assert queued.wait(3)
        assert worker._queue[sess.session_id] == (sess, 22)
        provider.assert_called_once()
    finally:
        worker.stop()


def test_b2_does_not_guess_when_history_resolver_is_rate_limited():
    from app.rag.steps.cleaner import step_clean_query

    prior = [{"role": "user", "content": "Đi xe máy vượt đèn đỏ bị phạt bao nhiêu?"}]
    provider = Mock()
    provider.invoke.side_effect = LLMRateLimited()
    with pytest.raises(LLMRateLimited):
        step_clean_query(provider, "Còn ô tô thì sao?", history=prior)
    provider.invoke.assert_called_once()
