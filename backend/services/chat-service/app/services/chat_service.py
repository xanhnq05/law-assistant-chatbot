"""Chat-service business layer.

Responsibilities:
- CRUD chat session (create / list / get / update title / delete)
- Thêm message (user) + gọi rag-service để sinh câu trả lời (assistant)
- Kiểm tra ownership mọi thao tác

KHÔNG trực tiếp truy vấn MongoDB — qua chat_repository.
KHÔNG tự chạy RAG — qua rag_client (HTTP sang rag-service).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from uuid import uuid4

from fastapi import HTTPException, status

from app.core.config import RAG_TIMEOUT_SECONDS, log
from app.repositories.chat_repository import (
    add_message as repo_add_message,
    check_chat_owner,
    claim_user_turn,
    complete_user_turn,
    create_chat,
    delete_chat,
    get_chat,
    list_user_chats,
    ensure_user_turn,
    release_user_turn,
    update_chat,
)
from app.services.rag_client import RagClient, RagRateLimited, get_rag_client

# ── Context limiting ──────────────────────────────────────────────────────
# Giới hạn history gửi cho RAG:
#   - Tối đa MAX_HISTORY_PAIRS cặp user/assistant = MAX_HISTORY_MSGS messages
#   - Chỉ gửi 3 cặp cuối (6 msg) để tránh hết context window LLM
MAX_HISTORY_PAIRS = 3
MAX_HISTORY_MSGS = MAX_HISTORY_PAIRS * 2


_rag_client: Optional[RagClient] = None


def _rag() -> RagClient:
    global _rag_client
    if _rag_client is None:
        _rag_client = get_rag_client()
    return _rag_client


# ============================================================
# CRUD
# ============================================================
DEFAULT_CHAT_TITLE = "Đoạn chat mới"
AUTO_RENAME_MAX_CHARS = 30


def create_new_chat(user_id: Any, title: str = DEFAULT_CHAT_TITLE) -> Dict[str, Any]:
    try:
        return create_chat(user_id=user_id, title=title)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


def get_user_chat(user_id: Any, session_id: str) -> Dict[str, Any]:
    if not session_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="session_id is required"
        )
    if not check_chat_owner(user_id=user_id, session_id=session_id):
        # Phân biệt 404 (không tồn tại) và 403 (không thuộc user) — đã có
        # owner-check fail, ta không lộ thông tin đó là 404 hay 403.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat session not found or access denied",
        )
    session = get_chat(user_id=user_id, session_id=session_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found"
        )
    return session


def update_user_chat(user_id: Any, session_id: str, title: str) -> Dict[str, Any]:
    if not session_id or not title:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="session_id and title are required",
        )
    if not check_chat_owner(user_id=user_id, session_id=session_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat session not found or access denied",
        )
    session = update_chat(user_id=user_id, session_id=session_id, title=title)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found"
        )
    return session


def delete_user_chat(user_id: Any, session_id: str) -> Dict[str, bool]:
    if not session_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="session_id is required"
        )
    if not check_chat_owner(user_id=user_id, session_id=session_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat session not found or access denied",
        )
    return {"deleted": delete_chat(user_id=user_id, session_id=session_id)}


def get_user_history(user_id: Any) -> List[Dict[str, Any]]:
    return list_user_chats(user_id=user_id)


# ============================================================
# ADD MESSAGE + AUTO ANSWER
# ============================================================
def add_chat_message(
    user_id: Any,
    session_id: str,
    role: str,
    content: str,
    sources: Optional[List[dict]] = None,
    generate_answer: bool = True,
    top_k: int = 5,
    message_id: str | None = None,
) -> Dict[str, Any]:
    """Push message mới + (nếu role=user) gọi RAG để push câu trả lời assistant.

    RAG được truyền thêm history gần đây (tối đa MAX_HISTORY_PAIRS cặp)
    để duy trì multi-turn conversation mà không hết context window.
    """
    if not session_id or not role or not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="session_id, role and content are required",
        )
    if not check_chat_owner(user_id=user_id, session_id=session_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat session not found or access denied",
        )

    managed = role == "user" and generate_answer
    if managed:
        message_id = message_id or str(uuid4())
        inserted = ensure_user_turn(user_id, session_id, message_id, content, sources)
    else:
        if message_id is not None:
            raise HTTPException(status_code=400, detail="message_id is supported for user turns with an answer")
        inserted = repo_add_message(user_id=user_id, session_id=session_id, role=role, content=content, sources=sources)
        if not inserted:
            raise HTTPException(status_code=400, detail="Invalid message payload")

    # Auto-rename session lần đầu (giống ChatGPT): nếu session vẫn mang
    # title mặc định thì lấy 30 ký tự đầu của message user làm title.
    if role == "user" and inserted:
        try:
            current = get_chat(user_id=user_id, session_id=session_id)
            if current and current.get("title") == DEFAULT_CHAT_TITLE:
                new_title = content.strip()[:AUTO_RENAME_MAX_CHARS]
                if new_title:
                    update_chat(user_id=user_id, session_id=session_id, title=new_title)
                    log.info("Auto-renamed session %s → %r", session_id[:8], new_title)
        except Exception as exc:
            log.warning("Auto-rename session thất bại: %s", exc)

    if managed:
        _answer_user_turn(user_id, session_id, message_id, content, top_k)

    full_session = get_chat(user_id=user_id, session_id=session_id)
    if full_session is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Không lấy lại được session sau khi thêm message",
        )
    return full_session


def _answer_user_turn(user_id, session_id, message_id, content, top_k):
    session = get_chat(user_id=user_id, session_id=session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    messages = session.get("messages", [])
    original = next((m for m in messages if m.get("message_id") == message_id), {})
    if original.get("role") != "user" or original.get("content") != content or not original.get("answer_state"):
        raise HTTPException(status_code=409, detail={"code": "MESSAGE_ID_CONFLICT", "message_id": message_id})
    if any(m.get("reply_to") == message_id for m in messages):
        return
    lease = claim_user_turn(user_id, session_id, message_id, lease_seconds=max(150, RAG_TIMEOUT_SECONDS + 20))
    if lease is None:
        latest = get_chat(user_id=user_id, session_id=session_id) or {}
        if any(m.get("reply_to") == message_id for m in latest.get("messages", [])):
            return
        raise HTTPException(status_code=409, detail={"code": "MESSAGE_IN_PROGRESS", "message_id": message_id})

    completed = False
    try:
        historical_retry = messages[-1].get("message_id") != message_id
        answer = _rag().ask_sync_safe(
            content, top_k=top_k, history=_extract_history_for_rag(session, message_id),
            session_id=session_id, historical_retry=historical_retry,
        )
        if answer.get("debug", {}).get("rag_unavailable"):
            raise HTTPException(status_code=503, detail={
                "code": "RAG_UNAVAILABLE", "message": "Trợ lý tạm thời chưa khả dụng.",
                "message_id": message_id, "retryable": True,
            })
        completed = complete_user_turn(user_id, session_id, message_id, lease, answer)
        if not completed:
            raise HTTPException(status_code=409, detail={"code": "MESSAGE_IN_PROGRESS", "message_id": message_id})
    except RagRateLimited as exc:
        raise HTTPException(status_code=503, detail={**exc.detail, "message_id": message_id},
                            headers=exc.headers) from None
    finally:
        if not completed:
            try:
                release_user_turn(user_id, session_id, message_id, lease)
            except Exception:
                log.warning("Could not release chat turn lease")


def _extract_history_for_rag(
    session: Optional[Dict[str, Any]],
    exclude_message_id: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Trích lịch sử hội thoại gần đây (tối đa MAX_HISTORY_MSGS msg) cho RAG.

    Args:
        session:           session chat (dict) — có thể None.
        exclude_message_id: id của message user hiện tại để loại khỏi history
                            (tránh gửi trùng câu hỏi cho RAG).
    """
    if not session:
        return []
    messages = []
    for item in session.get("messages", []):
        if exclude_message_id and item.get("message_id") == exclude_message_id:
            break
        messages.append(item)
    replies = {m["reply_to"]: m for m in messages if m.get("role") == "assistant" and m.get("reply_to")}

    history: List[Dict[str, str]] = []
    for m in messages:
        if m.get("role") not in ("user", "assistant"):
            continue
        content = m.get("content") or ""
        if not content or m.get("reply_to"):
            continue
        if m.get("answer_state"):
            reply = replies.get(m.get("message_id"))
            if reply:
                history.extend([{"role": "user", "content": content},
                                {"role": "assistant", "content": reply["content"]}])
            continue
        history.append({"role": m.get("role"), "content": content})
    return history[-MAX_HISTORY_MSGS:]
