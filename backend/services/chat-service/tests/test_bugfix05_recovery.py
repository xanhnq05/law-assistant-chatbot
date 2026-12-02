import json
import threading
from copy import deepcopy
from datetime import datetime, timezone
from functools import partial
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _match(row, criteria):
    for key, wanted in criteria.items():
        if key == "$and":
            if not all(_match(row, item) for item in wanted):
                return False
        elif key == "$or":
            if not any(_match(row, item) for item in wanted):
                return False
        elif isinstance(wanted, dict) and "$not" in wanted:
            if any(_match(item, wanted["$not"]["$elemMatch"]) for item in row.get(key, [])):
                return False
        elif isinstance(wanted, dict) and "$elemMatch" in wanted:
            if not any(_match(item, wanted["$elemMatch"]) for item in row.get(key, [])):
                return False
        elif isinstance(wanted, dict) and "$lte" in wanted:
            if row.get(key) is None or row[key] > wanted["$lte"]:
                return False
        elif row.get(key) != wanted:
            return False
    return True


class ChatCollection:
    """Small in-memory equivalent for the atomic Mongo writes exercised by these tests."""
    def __init__(self, user_id, *sessions):
        self.user_id = user_id
        self.sessions = {s["session_id"]: s for s in sessions}
        self.writes = 0
        self.lock = threading.Lock()

    def find_one(self, query, projection):
        with self.lock:
            assert query["user_id"] == self.user_id
            chat = self.sessions.get(query["chats.session_id"])
            return {"chats": [deepcopy(chat)]} if chat else None

    def update_one(self, query, updates, *, array_filters=None):
        with self.lock:
            self.writes += 1
            assert query["user_id"] == self.user_id
            criteria = query.get("chats", {}).get("$elemMatch") or {"session_id": query["chats.session_id"]}
            chat = self.sessions[criteria["session_id"]]
            if not _match(chat, criteria):
                return SimpleNamespace(matched_count=0, modified_count=0)
            pushed = updates.get("$push", {})
            if pushed:
                chat["messages"].append(deepcopy(next(iter(pushed.values()))))
                chat["metadata"]["message_count"] += 1
            fields = {key.rsplit(".", 1)[-1]: value for key, value in updates.get("$set", {}).items()}
            if array_filters is not None and len(array_filters) == 2:
                selectors = {key.split(".")[1]: value for key, value in array_filters[1].items()}
                for row in chat["messages"]:
                    if _match(row, selectors):
                        row.update(fields)
                        for key in updates.get("$unset", {}):
                            row.pop(key.rsplit(".", 1)[1], None)
            else:
                chat.update(fields)
            return SimpleNamespace(matched_count=1, modified_count=1)


def _session(sid, messages=None):
    now = datetime.now(timezone.utc)
    messages = messages or []
    return {"session_id": sid, "title": "Recovery fixture", "messages": messages,
            "metadata": {"message_count": len(messages)}, "created_at": now, "updated_at": now}


@pytest.fixture
def recovery(monkeypatch):
    from app import db

    uid = ObjectId()
    store = ChatCollection(uid, _session("original"), _session("another"))
    monkeypatch.setattr(db, "get_mongo_client", lambda: SimpleNamespace(get_collection=lambda _: store))
    from app.api.routes import chats
    from app.repositories import chat_repository
    from app.services import chat_service, rag_client

    monkeypatch.setattr(chat_repository, "chat_history_collection", store)
    monkeypatch.setattr(chat_service, "_rag_client", rag_client.RagClient("http://rag-test", timeout=2))
    monkeypatch.setattr(chats, "_extract_user_id", lambda _: str(uid))
    app = FastAPI()
    app.include_router(chats.router)
    return SimpleNamespace(store=store, app=app, uid=uid, rag=rag_client, chat=chat_service)


def limited(seconds=12):
    return httpx.Response(503, json={"detail": {
        "code": "LLM_RATE_LIMITED", "retry_after_seconds": seconds,
        "retry_at": "2026-12-01T13:00:12+00:00" if seconds is not None else None,
        "retryable": True, "message": "sensitive synthetic upstream text", "extra": "private",
    }})


def good(answer="Đã trả lời."):
    return httpx.Response(200, json={"answer": answer, "sources": [], "followups": [],
                                     "verification": {"status": "disabled"}})


@pytest.mark.parametrize("client_id,seconds", [(False, 12), (True, None)])
def test_503_round_trip_and_same_message_retry(recovery, monkeypatch, client_id, seconds):
    seen = []

    def respond(request):
        seen.append(json.loads(request.content))
        return limited(seconds) if len(seen) < 3 else good()

    monkeypatch.setattr(recovery.rag.httpx, "Client",
                        partial(httpx.Client, transport=httpx.MockTransport(respond)))
    body = {"role": "user", "content": "Câu hỏi vẫn được giữ."}
    if client_id:
        body["message_id"] = str(uuid4())
    path = "/chats/original/messages"
    with TestClient(recovery.app) as client:
        first = client.post(path, json=body)
        assert first.status_code == 503
        error = first.json()["detail"]
        assert error["code"] == "LLM_RATE_LIMITED" and error["retryable"]
        assert error["retry_after_seconds"] == seconds
        assert error["retry_at"] == ("2026-12-01T13:00:12Z" if seconds is not None else None)
        assert first.headers.get("Retry-After") == (str(seconds) if seconds is not None else None)
        assert "sensitive" not in first.text and "extra" not in error
        assert error["message_id"] == body.get("message_id", error["message_id"])
        body["message_id"] = error["message_id"]
        stored = client.get("/chats/original").json()["messages"]
        assert [(m["message_id"], m["role"], m["content"]) for m in stored] == [
            (body["message_id"], "user", body["content"])]
        assert client.post(path, json=body).status_code == 503
        assert client.post(path, json=body).status_code == 201
        replay = client.post(path, json=body)
        assert replay.status_code == 201
        msgs = replay.json()["messages"]
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[-1]["reply_to"] == body["message_id"]
        assert client.post(path, json={**body, "content": "another"}).status_code == 409
    assert len(seen) == 3
    assert seen[0] == seen[1] == seen[2]
    assert seen[0]["history"] == [] and seen[0]["session_id"] == "original"


def test_pending_turn_stays_out_of_history_and_historical_retry_has_no_future_context(recovery, monkeypatch):
    seen = []

    def respond(request):
        seen.append(json.loads(request.content))
        return limited() if len(seen) == 1 else good()

    monkeypatch.setattr(recovery.rag.httpx, "Client",
                        partial(httpx.Client, transport=httpx.MockTransport(respond)))
    path = "/chats/original/messages"
    old = {"role": "user", "content": "Câu hỏi cũ", "message_id": str(uuid4())}
    new = {"role": "user", "content": "Câu hỏi mới", "message_id": str(uuid4())}
    with TestClient(recovery.app) as client:
        assert client.post(path, json=old).status_code == 503
        assert client.post(path, json=new).status_code == 201
        assert client.post(path, json=old).status_code == 201
    assert seen[1]["history"] == seen[2]["history"] == []
    assert seen[2]["historical_retry"] is True


def test_concurrent_same_turn_claims_provider_once(recovery, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from fastapi import HTTPException

    entered = threading.Event()
    released = threading.Event()
    msg_id = str(uuid4())
    calls = []

    def ask(*_, **__):
        calls.append(msg_id)
        entered.set()
        assert released.wait(timeout=5)
        return {"answer": "Đáp án."}

    monkeypatch.setattr(recovery.chat._rag_client, "ask_sync_safe", ask)

    def send():
        return recovery.chat.add_chat_message(recovery.uid, "original", "user", "Một lượt", message_id=msg_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(send)
        assert entered.wait(timeout=5)
        try:
            with pytest.raises(HTTPException) as conflict:
                send()
            assert conflict.value.detail["code"] == "MESSAGE_IN_PROGRESS"
            with pytest.raises(HTTPException) as different:
                recovery.chat.add_chat_message(recovery.uid, "original", "user", "Nội dung khác", message_id=msg_id)
            assert different.value.detail["code"] == "MESSAGE_ID_CONFLICT"
        finally:
            released.set()
        assert len(first.result(timeout=5)["messages"]) == 2
    assert calls == [msg_id]


@pytest.mark.parametrize("second_session", ["original", "another"])
def test_concurrent_distinct_turns_keep_their_session_and_reply_to(recovery, monkeypatch, second_session):
    from concurrent.futures import ThreadPoolExecutor

    together = threading.Barrier(2)
    inputs = [("original", str(uuid4()), "Tình huống A."),
              (second_session, str(uuid4()), "Tình huống B.")]

    def answer(request):
        payload = json.loads(request.content)
        assert (payload["session_id"], payload["question"]) in {(sid, query) for sid, _, query in inputs}
        assert payload["history"] == []
        together.wait(timeout=4)
        return good(f"Đáp án cho {payload['question']}")

    monkeypatch.setattr(recovery.rag.httpx, "Client",
                        partial(httpx.Client, transport=httpx.MockTransport(answer)))
    with TestClient(recovery.app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        def send(sid, mid, query):
            return client.post(f"/chats/{sid}/messages", json={
                "role": "user", "content": query, "message_id": mid,
            })

        futures = [pool.submit(send, *data) for data in inputs]
        for future in futures:
            assert future.result(timeout=6).status_code == 201
        for sid in {"original", "another"}:
            messages = client.get(f"/chats/{sid}").json()["messages"]
            expected = {mid: query for session, mid, query in inputs if session == sid}
            users = [m for m in messages if m["role"] == "user"]
            replies = [m for m in messages if m["role"] == "assistant"]
            assert len(users) == len(replies) == len(expected)
            assert {m["message_id"]: m["content"] for m in users} == expected
            assert {m["reply_to"]: m["content"] for m in replies} == {
                mid: f"Đáp án cho {query}" for mid, query in expected.items()
            }
