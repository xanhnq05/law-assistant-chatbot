"""Chat repository.

Consolidated từ backend_new/utils/chat/*.py (7 file) — vì chúng chỉ làm
việc với 1 collection duy nhất (`chat_history`). Trong microservice này
việc tách file nhỏ làm tăng số module không cần thiết.

Schema MongoDB:
    collection: chat_history
    mỗi user có 1 document:
        {
            "_id": ObjectId,
            "user_id": ObjectId,
            "chats": [
                {
                    "session_id": str (uuid4),
                    "title": str,
                    "messages": [{message_id, role, content, sources, created_at}],
                    "created_at": datetime,
                    "updated_at": datetime,
                    "metadata": {"message_count": int},
                }
            ],
            "created_at": datetime,
            "updated_at": datetime,
        }
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

from bson import ObjectId
from bson.errors import InvalidId

from app.db import get_mongo_client


chat_history_collection = get_mongo_client().get_collection("chat_history")


# ============================================================
# Helpers
# ============================================================
def _to_oid(user_id: Any) -> Optional[ObjectId]:
    if not user_id:
        return None
    if isinstance(user_id, ObjectId):
        return user_id
    try:
        return ObjectId(str(user_id))
    except (InvalidId, TypeError):
        return None


# ============================================================
# OWNERSHIP
# ============================================================
def check_chat_owner(user_id: Any, session_id: str) -> bool:
    if not user_id or not session_id:
        return False
    oid = _to_oid(user_id)
    if oid is None:
        return False
    document = chat_history_collection.find_one(
        {"user_id": oid, "chats.session_id": session_id},
        {"_id": 1},
    )
    return document is not None


# ============================================================
# ENSURE CHAT HISTORY DOCUMENT
# ============================================================
def ensure_chat_history(user_id: Any) -> Optional[Dict[str, Any]]:
    """Đảm bảo user có 1 document chat_history, trả về document đó."""
    oid = _to_oid(user_id)
    if oid is None:
        return None
    now = datetime.now(timezone.utc)
    chat_history_collection.update_one(
        {"user_id": oid},
        {
            "$setOnInsert": {
                "user_id": oid,
                "chats": [],
                "created_at": now,
                "updated_at": now,
            }
        },
        upsert=True,
    )
    return chat_history_collection.find_one({"user_id": oid})


# ============================================================
# CREATE
# ============================================================
def create_chat(user_id: Any, title: str = "Đoạn chat mới") -> Dict[str, Any]:
    """Tạo chat session mới (kèm upsert chat_history document)."""
    oid = _to_oid(user_id)
    if oid is None:
        raise ValueError("Invalid user_id")

    now = datetime.now(timezone.utc)
    # Đảm bảo document tồn tại
    chat_history_collection.update_one(
        {"user_id": oid},
        {
            "$setOnInsert": {
                "user_id": oid,
                "chats": [],
                "created_at": now,
                "updated_at": now,
            }
        },
        upsert=True,
    )
    new_session = {
        "session_id": str(uuid4()),
        "title": title,
        "messages": [],
        "created_at": now,
        "updated_at": now,
        "metadata": {"message_count": 0},
    }
    chat_history_collection.update_one(
        {"user_id": oid},
        {"$push": {"chats": new_session}, "$set": {"updated_at": now}},
    )
    return new_session


# ============================================================
# READ
# ============================================================
def get_chat(user_id: Any, session_id: str) -> Optional[Dict[str, Any]]:
    oid = _to_oid(user_id)
    if oid is None or not session_id:
        return None
    document = chat_history_collection.find_one(
        {"user_id": oid, "chats.session_id": session_id},
        {"chats.$": 1},
    )
    if not document:
        return None
    chats = document.get("chats", [])
    return chats[0] if chats else None


def list_user_chats(user_id: Any) -> List[Dict[str, Any]]:
    """Trả về danh sách session của user (rỗng nếu chưa có history)."""
    oid = _to_oid(user_id)
    if oid is None:
        return []
    document = chat_history_collection.find_one({"user_id": oid})
    if not document:
        return []
    return document.get("chats", [])


# ============================================================
# UPDATE
# ============================================================
def update_chat(user_id: Any, session_id: str, title: str) -> Optional[Dict[str, Any]]:
    oid = _to_oid(user_id)
    if oid is None or not session_id or not title:
        return None
    now = datetime.now(timezone.utc)
    # MongoDB không cho dùng positional projection ($) + return_document='after'
    # → phải tách 2 query: update rồi find_one.
    chat_history_collection.update_one(
        {"user_id": oid, "chats.session_id": session_id},
        {
            "$set": {
                "chats.$.title": title,
                "chats.$.updated_at": now,
                "updated_at": now,
            }
        },
    )
    return get_chat(user_id=user_id, session_id=session_id)


# ============================================================
# DELETE
# ============================================================
def delete_chat(user_id: Any, session_id: str) -> bool:
    oid = _to_oid(user_id)
    if oid is None or not session_id:
        return False
    now = datetime.now(timezone.utc)
    result = chat_history_collection.update_one(
        {"user_id": oid},
        {"$pull": {"chats": {"session_id": session_id}}, "$set": {"updated_at": now}},
    )
    return result.modified_count > 0


# ============================================================
# ADD MESSAGE
# ============================================================
def add_message(
    user_id: Any,
    session_id: str,
    role: str,
    content: str,
    sources: Optional[List[dict]] = None,
    followups: Optional[List[dict]] = None,
    verification: Optional[dict] = None,
) -> Optional[Dict[str, Any]]:
    """Push message vào session và trả về message vừa tạo."""
    if not session_id or not content:
        return None
    if role not in ("user", "assistant", "system"):
        return None
    oid = _to_oid(user_id)
    if oid is None:
        return None

    message = {
        "message_id": str(uuid4()),
        "role": role,
        "content": content,
        "sources": sources or [],
        "created_at": datetime.now(timezone.utc),
    }
    # Lưu thêm metadata RAG (B7 verification / B8 follow-ups) để frontend
    # render được trạng thái kiểm chứng + gợi ý câu hỏi tiếp theo.
    if followups is not None:
        message["followups"] = followups
    if verification is not None:
        message["verification"] = verification
    now = datetime.now(timezone.utc)
    # MongoDB không cho dùng positional projection ($) + return_document='after'
    # → update trước rồi fetch lại session để lấy message cuối.
    chat_history_collection.update_one(
        {"user_id": oid, "chats.session_id": session_id},
        {
            "$push": {"chats.$.messages": message},
            "$inc": {"chats.$.metadata.message_count": 1},
            "$set": {"chats.$.updated_at": now, "updated_at": now},
        },
    )
    session = get_chat(user_id=user_id, session_id=session_id)
    if not session:
        return None
    messages = session.get("messages", [])
    return messages[-1] if messages else message


def _append_turn_message(user_id, session_id, message, *guards):
    now = datetime.now(timezone.utc)
    return chat_history_collection.update_one(
        {"user_id": _to_oid(user_id), "chats": {"$elemMatch": {
            "session_id": session_id, "$and": list(guards),
        }}},
        {
            "$push": {"chats.$[chat].messages": message},
            "$inc": {"chats.$[chat].metadata.message_count": 1},
            "$set": {"chats.$[chat].updated_at": now, "updated_at": now},
        },
        array_filters=[{"chat.session_id": session_id}],
    ).modified_count == 1


def _no_message(**fields):
    return {"messages": {"$not": {"$elemMatch": fields}}}


def ensure_user_turn(user_id, session_id, message_id, content, sources):
    return _append_turn_message(
        user_id, session_id,
        {"message_id": message_id, "role": "user", "content": content, "sources": sources or [],
         "created_at": datetime.now(timezone.utc), "answer_state": "pending"},
        _no_message(message_id=message_id),
    )


def claim_user_turn(user_id, session_id, message_id, *, lease_seconds):
    now = datetime.now(timezone.utc)
    lease = str(uuid4())
    target = {
        "message_id": message_id, "role": "user",
        "$or": [{"answer_state": "pending"}, {"answer_state": "running", "lease_until": {"$lte": now}}],
    }
    result = chat_history_collection.update_one(
        {"user_id": _to_oid(user_id), "chats": {"$elemMatch": {
            "session_id": session_id,
            "$and": [{"messages": {"$elemMatch": target}}, _no_message(reply_to=message_id)],
        }}},
        {"$set": {
            "chats.$[chat].messages.$[turn].answer_state": "running",
            "chats.$[chat].messages.$[turn].answer_lease": lease,
            "chats.$[chat].messages.$[turn].lease_until": now + timedelta(seconds=lease_seconds),
        }},
        array_filters=[{"chat.session_id": session_id}, {"turn.message_id": message_id, "turn.role": "user"}],
    )
    return lease if result.modified_count == 1 else None


def release_user_turn(user_id, session_id, message_id, lease):
    row = "chats.$[chat].messages.$[turn]"
    chat_history_collection.update_one(
        {"user_id": _to_oid(user_id), "chats.session_id": session_id},
        {"$set": {f"{row}.answer_state": "pending"},
         "$unset": {f"{row}.answer_lease": "", f"{row}.lease_until": ""}},
        array_filters=[{"chat.session_id": session_id},
                       {"turn.message_id": message_id, "turn.answer_lease": lease}],
    )


def complete_user_turn(user_id, session_id, message_id, lease, answer):
    return _append_turn_message(
        user_id, session_id,
        {"message_id": str(uuid4()), "role": "assistant", "reply_to": message_id,
         "content": answer["answer"], "sources": answer.get("sources", []),
         "followups": answer.get("followups", []), "verification": answer.get("verification"),
         "created_at": datetime.now(timezone.utc)},
        {"messages": {"$elemMatch": {"message_id": message_id, "answer_lease": lease}}},
        _no_message(reply_to=message_id),
    )
