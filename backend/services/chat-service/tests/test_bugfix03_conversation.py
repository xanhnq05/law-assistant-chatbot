"""Exercise chat HTTP completion and history reload without an external database."""
from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timezone
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_bugfix05_recovery import ChatCollection


def test_declined_reply_round_trips_and_legal_reply_keeps_its_fields(monkeypatch):
    from app import db

    user_id = ObjectId()
    session_id = "scope-fixture"
    stamp = datetime.now(timezone.utc)
    legal_message = {
        "message_id": "prior-assistant",
        "role": "assistant",
        "content": "Nội dung pháp lý trước [1].",
        "sources": [{"citation": "Nguồn trước"}],
        "followups": [{"question": "Câu hỏi trước?"}],
        "verification": {"status": "disabled", "grounding_basis": "disabled"},
        "created_at": stamp,
    }
    session = {
        "session_id": session_id, "title": "Phiên kiểm thử", "created_at": stamp, "updated_at": stamp,
        "messages": [
            {"message_id": "prior-user", "role": "user", "content": "Câu hỏi pháp lý trước.", "created_at": stamp},
            deepcopy(legal_message),
        ],
        "metadata": {"message_count": 2},
    }

    collection = ChatCollection(user_id, session)
    monkeypatch.setattr(db, "get_mongo_client", lambda: SimpleNamespace(get_collection=lambda _: collection))
    from app.api.routes import chats
    from app.repositories import chat_repository
    from app.services import rag_client

    monkeypatch.setattr(chat_repository, "chat_history_collection", collection)
    monkeypatch.setattr(chats, "_extract_user_id", lambda _: str(user_id))

    outside_question = "Máy tính văn phòng nên mua dòng nào?"
    outside_reply = {
        "answer": (
            "Tôi là trợ lý pháp luật chuyên về giao thông đường bộ, hỗ trợ tra cứu quy định giao thông, "
            "mức xử phạt vi phạm và các vấn đề pháp lý liên quan. "
            "Câu hỏi của bạn nằm ngoài phạm vi hỗ trợ hiện tại của tôi."
        ),
        "sources": [], "followups": [],
        "verification": {"status": "skipped", "grounding_basis": "out_of_scope", "confidence": 0, "issues": []},
    }
    legal_question = "Thế còn ô tô thì sao?"
    legal_reply = {
        "answer": "Nội dung pháp lý tiếp theo [1].",
        "sources": [{"citation": "Nguồn mới"}],
        "followups": [{"question": "Câu hỏi mới?"}],
        "verification": {"status": "disabled", "grounding_basis": "disabled", "issues": ["verification_disabled"]},
    }

    def respond(request):
        assert request.method == "POST" and request.url.path == "/api/chat"
        payload = json.loads(request.content)
        assert payload["session_id"] == session_id
        question = payload["question"]
        assert question not in [item["content"] for item in payload["history"]]
        if question == outside_question:
            return httpx.Response(200, json=outside_reply)
        assert question == legal_question
        assert outside_reply["answer"] in [item["content"] for item in payload["history"]]
        return httpx.Response(200, json=legal_reply)

    app = FastAPI()
    app.include_router(chats.router)
    rag_http_client = partial(httpx.Client, transport=httpx.MockTransport(respond))
    monkeypatch.setattr(rag_client.httpx, "Client", rag_http_client)
    path = f"/chats/{session_id}"
    with TestClient(app) as client:
        first = client.post(f"{path}/messages", json={"role": "user", "content": outside_question})
        assert first.status_code == 201
        assert first.headers["content-type"].startswith("application/json")
        declined = first.json()["messages"][-1]
        assert declined["content"] == outside_reply["answer"]
        assert declined["sources"] == declined["followups"] == []
        assert declined["verification"] == outside_reply["verification"]

        reloaded = client.get(path)
        assert reloaded.status_code == 200
        assert reloaded.json()["messages"][-1] == declined

        second = client.post(f"{path}/messages", json={"role": "user", "content": legal_question})
        assert second.status_code == 201
        second_history = second.json()["messages"]
        assert second_history[-3] == declined
        assert second_history[-1]["content"] == legal_reply["answer"]
        for key in ("sources", "followups", "verification"):
            assert second_history[1][key] == legal_message[key]
            assert second_history[-1][key] == legal_reply[key]
        assert client.get(path).json()["messages"] == second_history

    assert collection.writes == 6


def test_rag_history_preserves_three_previous_pairs_after_excluding_current(monkeypatch):
    from app import db

    collection = Mock()
    monkeypatch.setattr(db, "get_mongo_client", lambda: SimpleNamespace(get_collection=lambda _: collection))
    from app.services.chat_service import _extract_history_for_rag

    saved = [
        {"message_id": str(i), "role": "user" if i % 2 == 0 else "assistant", "content": f"lượt {i}"}
        for i in range(9)
    ]
    history = _extract_history_for_rag({"messages": saved}, exclude_message_id="8")
    assert [msg["content"] for msg in history] == [f"lượt {i}" for i in range(2, 8)]
