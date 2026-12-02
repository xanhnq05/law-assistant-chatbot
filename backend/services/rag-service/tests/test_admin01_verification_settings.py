"""ADMIN01 API, configuration lifetime and the actual chat entry point."""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import chat, verification_settings as route
from app.core import verification_settings
from app.core.models import VerificationResult, VerificationStatus
from app.rag import orchestrator
from tests.test_bugfix04b_query_clarification import ALCOHOL_PASSAGE, ALCOHOL_QUESTION, _evidence

URL = "/internal/admin/settings/verification"
AUTH = {"Authorization": "Bearer test-admin"}


@pytest.fixture
def api(monkeypatch, caplog):
    settings = verification_settings.VerificationSettings(False)
    monkeypatch.setattr(verification_settings, "settings", settings)
    identity = AsyncMock(return_value=httpx.Response(
        200, json={"id": "fixture-admin", "role": "admin"}, request=httpx.Request("GET", "http://doc/admin/me"),
    ))
    auth_client = AsyncMock()
    auth_client.__aenter__.return_value.get = identity
    monkeypatch.setattr(route.httpx, "AsyncClient", Mock(return_value=auth_client))
    app = FastAPI()
    app.include_router(route.router)
    app.post("/api/chat")(chat.chat)
    caplog.set_level("INFO", logger="rag-service")
    with TestClient(app) as client:
        yield client, identity


@pytest.mark.parametrize("default", [True, False])
def test_process_default_and_restart(default):
    script = """
import os
from app.core.verification_settings import settings
value = settings.is_enabled()
assert value == (os.environ['VERIFICATION_ENABLED'] == 'true')
assert settings.default_enabled == value
assert settings.set_enabled(not value)
assert settings.is_enabled() != value and settings.default_enabled == value
print(value)
"""
    env = dict(os.environ, VERIFICATION_ENABLED=str(default).lower(), PYTHON_DOTENV_DISABLED="1")
    starts = [subprocess.check_output([sys.executable, "-c", script], env=env, text=True).strip() for _ in range(2)]
    assert starts == [str(default)] * 2


def test_get_put_are_idempotent_and_keep_startup_default(api, caplog):
    client, identity = api
    off = {"enabled": False, "default_enabled": False, "experimental": True, "persistence": "process"}
    on = dict(off, enabled=True)
    assert client.get(URL, headers=AUTH).json() == off
    for enabled in (True, True, False, False):
        expected = on if enabled else off
        assert client.put(URL, headers=AUTH, json={"enabled": enabled}).json() == expected
        assert client.get(URL, headers=AUTH).json() == expected
    assert sum("admin_verification_changed" in row.getMessage() for row in caplog.records) == 2
    assert identity.call_args.kwargs["headers"] == AUTH


@pytest.mark.parametrize("payload", [{}, {"enabled": 1}, {"enabled": "true"}, {"enabled": None},
                                     {"enabled": True, "key": "GROQ_API_KEY"}])
def test_invalid_payload_cannot_change_the_setting(api, payload):
    client, _ = api
    assert client.put(URL, headers=AUTH, json=payload).status_code == 422
    assert not verification_settings.settings.is_enabled()


@pytest.mark.parametrize(("role_status", "role", "expected"), [(401, None, 401), (403, None, 403),
                                                                (200, "user", 403), (503, None, 503)])
def test_permission_and_auth_service_failure(api, role_status, role, expected):
    client, identity = api
    assert client.put(URL, json={"enabled": True}).status_code == 401
    identity.assert_not_called()
    identity.return_value = httpx.Response(role_status, json={"id": "fixture", "role": role},
                                           request=httpx.Request("GET", "http://doc/admin/me"))
    assert client.put(URL, headers=AUTH, json={"enabled": True}).status_code == expected
    assert not verification_settings.settings.is_enabled()


def test_chat_already_in_generation_keeps_its_snapshot(api, monkeypatch):
    client, _ = api
    started, release = Event(), Event()
    answer = "Nội dung có căn cứ [1]."
    memory = Mock()
    old_exchange = {"assistant_message": "Câu trả lời cũ", "verification_status": "PASS"}
    saved = [dict(old_exchange)]
    memory.stats.return_value = {}
    memory.get_context_summary.return_value = ""
    memory.add_exchange.side_effect = lambda **exchange: saved.append(exchange)
    monkeypatch.setattr(orchestrator, "get_memory", lambda: memory)
    monkeypatch.setattr(orchestrator, "_ensure_summary_llm", lambda *args: None)
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", lambda *args, **kwargs: [0.1])
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", lambda *args, **kwargs: [_evidence(ALCOHOL_PASSAGE)])
    monkeypatch.setattr(orchestrator, "FOLLOWUP_ENABLED", True)
    engine = SimpleNamespace(get_llm=lambda: object(), get_cleaner_llm=lambda: None, get_verifier_llm=lambda: None)
    monkeypatch.setattr(chat, "engine", engine)
    verifier = Mock(return_value=SimpleNamespace(
        verification=VerificationResult(status=VerificationStatus.PASS, confidence=1.0),
        final_answer=answer, withheld=False, trace={},
    ))
    monkeypatch.setattr(orchestrator, "step_verify_answer", verifier)
    followups = Mock(return_value=[])
    monkeypatch.setattr(orchestrator, "step_generate_followups", followups)

    def generate(_llm, question, *_args, **_kwargs):
        if question.endswith("Ca A"):
            started.set()
            assert release.wait(8)
        return answer

    monkeypatch.setattr(orchestrator, "step_generate_answer", generate)

    def ask(suffix):
        return client.post("/api/chat", json={
            "question": f"{ALCOHOL_QUESTION} {suffix}", "verify": True, "generate_followups": True,
            "history": [], "session_id": f"fixture-{suffix}",
        })

    assert client.put(URL, headers=AUTH, json={"enabled": True}).json()["enabled"]
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(ask, "Ca A")
        try:
            assert started.wait(5)
            assert client.put(URL, headers=AUTH, json={"enabled": False}).json()["enabled"] is False
            assert not first.done()
            second = workers.submit(ask, "Ca B").result(timeout=5)
            assert second.status_code == 200
        finally:
            release.set()
        a = first.result(timeout=5)

    assert a.status_code == 200
    assert a.json()["debug"]["verification_enabled"] and a.json()["verification"]["status"] == "pass"
    b = second.json()
    assert b["debug"]["verification_enabled"] is False and b["verification"]["status"] == "disabled"
    verifier.assert_called_once()
    assert verifier.call_args.kwargs["question"].endswith("Ca A")
    assert {call.kwargs["verification"].status for call in followups.call_args_list} == {
        VerificationStatus.PASS, VerificationStatus.DISABLED,
    }
    assert saved[0] == old_exchange
    assert len(saved) == 3
