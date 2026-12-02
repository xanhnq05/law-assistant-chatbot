"""
Conversation Memory Manager (extended).

Cải tiến so với phiên bản gốc (in-process only):
  - Thêm MongoDB persistence (best-effort fallback) — optional
  - Background thread auto-summarization
  - Heuristic summary fallback khi không có LLM provider
  - LRU eviction (max 500 sessions)
  - Public API cho shutdown hook

Public API:
  - ConversationMemory  (singleton)
  - get_memory()        (accessor)
  - shutdown_memory()   (cleanup background thread khi service shutdown)
"""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("rag-service")

# ============================================================
# CONSTANTS
# ============================================================
MAX_MESSAGES_PER_SESSION = 20       # FIFO trim khi vượt
MAX_HISTORY_FOR_QUERY = 6          # 3 cặp user/assistant cho multi-turn
SESSION_IDLE_TTL_SECONDS = 2 * 3600 # 2 giờ
# Ngưỡng trigger auto-summarize — import từ app.core.config (single source of
# truth) để tránh drift giữa config và runtime.
from app.core.config import SUMMARY_TRIGGER_MESSAGES  # noqa: E402
from app.core.redaction import redact  # noqa: E402
from app.rag.groq_rate_limit import LLMRateLimited  # noqa: E402
MAX_SESSIONS_IN_MEMORY = 500       # LRU cap

SUMMARY_PROMPT_TEMPLATE = """Bạn là trợ lý pháp lý. Tóm tắt ngắn gọn (≤ 200 từ) cuộc hội thoại sau
thành các ý chính, giữ lại:
  - Câu hỏi pháp luật đã hỏi
  - Điều luật / Nghị định đã được trích dẫn
  - Kết luận / mức phạt / quy định quan trọng

Không thêm thông tin ngoài cuộc hội thoại.

Cuộc hội thoại:
{transcript}

Tóm tắt (tiếng Việt, ngắn gọn):"""


# ============================================================
# DATA MODELS
# ============================================================
@dataclass
class Message:
    """Một message trong session."""
    role: str
    content: str
    created_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Message":
        return cls(
            role=str(data.get("role", "")),
            content=str(data.get("content", "")),
            created_at=float(data.get("created_at") or time.time()),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class Session:
    """Một phiên chat trong memory."""
    session_id: str
    messages: list[Message] = field(default_factory=list)
    summary: str = ""
    created_at: float = field(default_factory=time.time)
    last_active: float = field(default_factory=time.time)
    needs_summary: bool = False
    # Số message đã thêm kể từ lần summary CUỐI CÙNG.
    # Đây là mốc dùng để quyết định có cần summarize lại hay không —
    # tránh hiện tượng "needs_summary dính": FIFO trim giữ MAX_MESSAGES_PER_SESSION
    # (20) msg trong khi threshold chỉ 8 → len(messages) luôn >= threshold →
    # summarize lặp vô hạn mỗi lượt.
    messages_since_summary: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def touch(self) -> None:
        self.last_active = time.time()

    def is_expired(self, ttl_seconds: int = SESSION_IDLE_TTL_SECONDS) -> bool:
        return (time.time() - self.last_active) > ttl_seconds

    def to_history(self, max_msgs: int = MAX_HISTORY_FOR_QUERY) -> list[dict[str, str]]:
        """Trả về format {role, content} tương thích ChatRequest.history.

        Chấp nhận cả `Message` object lẫn dict (raw) để tương thích với
        dữ liệu deserialize từ MongoDB hoặc test fixture.
        """
        recent = self.messages[-max_msgs:]
        history: list[dict[str, str]] = []
        for m in recent:
            if isinstance(m, Message):
                history.append({"role": m.role, "content": m.content})
            elif isinstance(m, dict):
                history.append(
                    {
                        "role": str(m.get("role", "")),
                        "content": str(m.get("content", "")),
                    }
                )
        return history

    def get_messages(self) -> list[dict[str, Any]]:
        """Trả về toàn bộ messages (raw, kèm ts/metadata). Cho internal/test."""
        return [
            m.to_dict() if isinstance(m, Message) else dict(m)
            for m in self.messages
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "messages": [m.to_dict() for m in self.messages],
            "summary": self.summary,
            "created_at": self.created_at,
            "last_active": self.last_active,
            "messages_since_summary": self.messages_since_summary,
            "needs_summary": self.needs_summary,
        }


# ============================================================
# OPTIONAL MONGODB PERSISTENCE
# ============================================================
class _MongoPersistence:
    """Best-effort MongoDB persistence layer.

    Lazy-import pymongo để tránh crash nếu chưa cài. Mọi lỗi đều log +
    silently skip — in-process cache vẫn hoạt động bình thường.
    """

    def __init__(self, uri: str | None, db_name: str = "rag_memory") -> None:
        self._client = None
        self._db = None
        self._enabled = False
        self._uri = uri

        if not uri:
            log.info("[Memory] MongoDB persistence disabled (no URI)")
            return

        try:
            from pymongo import MongoClient  # type: ignore

            self._client = MongoClient(uri, serverSelectionTimeoutMS=2000)
            # Ping để verify connection ngay tại startup
            self._client.admin.command("ping")
            self._db = self._client[db_name]
            self._enabled = True
            log.info("[Memory] MongoDB persistence enabled (db=%s)", db_name)
        except Exception as exc:
            log.warning(
                "[Memory] MongoDB unavailable, falling back to in-process only: %s",
                redact(str(exc)),
            )
            self._client = None
            self._db = None
            self._enabled = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _conv_collection(self):
        if self._db is None:
            return None
        return self._db["conversations"]

    def _msg_collection(self):
        if self._db is None:
            return None
        return self._db["messages"]

    def load_session(self, session_id: str) -> Session | None:
        if not self._enabled:
            return None
        try:
            coll = self._conv_collection()
            if coll is None:
                return None
            doc = coll.find_one({"conversation_id": session_id})
            if not doc:
                return None
            # Load messages
            msg_coll = self._msg_collection()
            msgs: list[Message] = []
            if msg_coll is not None:
                for m in msg_coll.find({"conversation_id": session_id}).sort("created_at", 1):
                    msgs.append(Message.from_dict({
                        "role": m.get("role"),
                        "content": m.get("content"),
                        "created_at": m.get("created_at"),
                        "metadata": m.get("metadata") or {},
                    }))
            return Session(
                session_id=session_id,
                messages=msgs,
                summary=str(doc.get("summary") or ""),
                created_at=float(doc.get("created_at") or time.time()),
                last_active=float(doc.get("updated_at") or time.time()),
                # Khôi phục mốc đếm từ DB nếu có; nếu không thì coi như đã
                # summarize (mốc = 0) để không re-summarize ngay sau restart.
                messages_since_summary=int(doc.get("messages_since_summary") or 0),
                needs_summary=bool(doc.get("needs_summary") or False),
            )
        except Exception as exc:
            log.warning("[Memory] Mongo load failed for %s: %s", session_id, exc)
            return None

    def save_session(self, session: Session) -> None:
        if not self._enabled:
            return
        try:
            conv_coll = self._conv_collection()
            if conv_coll is not None:
                conv_coll.update_one(
                    {"conversation_id": session.session_id},
                    {
                        "$set": {
                            "conversation_id": session.session_id,
                            "summary": session.summary,
                            "created_at": session.created_at,
                            "updated_at": session.last_active,
                            "messages_since_summary": session.messages_since_summary,
                            "needs_summary": session.needs_summary,
                        }
                    },
                    upsert=True,
                )
            msg_coll = self._msg_collection()
            if msg_coll is not None:
                # Chỉ insert các message mới (có created_at > max trong DB)
                existing_max = 0.0
                for d in msg_coll.find({"conversation_id": session.session_id}).sort(
                    "created_at", -1
                ).limit(1):
                    existing_max = float(d.get("created_at") or 0.0)
                    break
                new_docs = [
                    {
                        "conversation_id": session.session_id,
                        "role": m.role,
                        "content": m.content,
                        "created_at": m.created_at,
                        "metadata": m.metadata,
                    }
                    for m in session.messages
                    if m.created_at > existing_max
                ]
                if new_docs:
                    msg_coll.insert_many(new_docs, ordered=False)
        except Exception as exc:
            log.warning("[Memory] Mongo save failed for %s: %s", session.session_id, exc)

    def save_summary(self, session_id: str, summary: str) -> None:
        if not self._enabled:
            return
        try:
            conv_coll = self._conv_collection()
            if conv_coll is None:
                return
            conv_coll.update_one(
                {"conversation_id": session_id},
                {
                    "$set": {
                        "summary": summary,
                        "updated_at": time.time(),
                        # Reset mốc đếm sau khi summarize (đồng bộ với
                        # _do_summarize trong process) → không re-summarize lặp.
                        "messages_since_summary": 0,
                        "needs_summary": False,
                    }
                },
                upsert=True,
            )
        except Exception as exc:
            log.warning("[Memory] Mongo save_summary failed: %s", exc)


# ============================================================
# BACKGROUND SUMMARIZER
# ============================================================
class _BackgroundSummarizer:
    """Background thread auto-summarize khi session vượt threshold.

    Dùng daemon thread đơn giản — không cần Redis/Celery cho in-process service.
    Có thể bị disable qua `enabled=False` (cho test).
    """

    def __init__(self, memory: "ConversationMemory", llm_provider=None) -> None:
        self._memory = memory
        self._llm_provider = llm_provider
        self._queue: dict[str, tuple[Session, float]] = {}
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.enabled = True

    def set_llm_provider(self, provider) -> None:
        """Set LLM callable: (transcript: str) -> summary: str."""
        self._llm_provider = provider

    def start(self) -> None:
        if not self.enabled or self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._worker, name="MemorySummarizer", daemon=True
        )
        self._thread.start()
        log.info("[Memory] Background summarizer started")

    def stop(self) -> None:
        self._stop.set()
        with self._cv:
            self._cv.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        log.info("[Memory] Background summarizer stopped")

    def enqueue(self, session: Session, *, ready_at: float = 0) -> None:
        if not self.enabled:
            return
        with self._cv:
            previous = self._queue.get(session.session_id)
            self._queue[session.session_id] = (session, max(ready_at, previous[1] if previous else 0))
            self._cv.notify()

    def _worker(self) -> None:
        """Pull sessions từ queue và summarize."""
        while not self._stop.is_set():
            with self._cv:
                while not self._stop.is_set():
                    now = time.monotonic()
                    ready = next((sid for sid, (_, at) in reversed(self._queue.items()) if at <= now), None)
                    if ready is not None:
                        session, _ = self._queue.pop(ready)
                        break
                    next_ready = min((at for _, at in self._queue.values()), default=now + 1)
                    self._cv.wait(timeout=max(next_ready - now, 0))
                else:
                    return

            # Summarize ngoài lock
            try:
                self._do_summarize(session)
            except LLMRateLimited as exc:
                delay = exc.retry_after_seconds if exc.retry_after_seconds is not None else 30
                self.enqueue(session, ready_at=time.monotonic() + max(1, delay))
            except Exception as exc:
                log.warning("[Memory] Summarization failed for %s: %s", session.session_id, exc)

    def _do_summarize(self, session: Session) -> None:
        """Gọi LLM (hoặc fallback heuristic) để summarize."""
        transcript = self._build_transcript(session)
        summary = ""

        if self._llm_provider is not None:
            try:
                summary = str(self._llm_provider(transcript)).strip()[:1000]
            except LLMRateLimited:
                raise
            except Exception as exc:
                log.warning("[Memory] LLM summarize failed, using heuristic: %s", exc)

        if not summary:
            summary = self._heuristic_summarize(session)

        # Re-fetch session (có thể đã thay đổi) → update summary
        current = self._memory.get(session.session_id)
        if current is None:
            return
        current.summary = summary
        current.needs_summary = False
        # Reset mốc đếm → lượt message mới sẽ tích luỹ lại từ 0.
        current.messages_since_summary = 0
        # Persist to MongoDB
        self._memory._mongo.save_summary(session.session_id, summary)
        log.info("[Memory] Summarized session=%s (len=%d)", session.session_id, len(summary))

    @staticmethod
    def _build_transcript(session: Session) -> str:
        lines: list[str] = []
        for m in session.messages[-20:]:
            role_label = "Người dùng" if m.role == "user" else "Trợ lý"
            lines.append(f"{role_label}: {m.content}")
        return "\n".join(lines)

    @staticmethod
    def _heuristic_summarize(session: Session) -> str:
        """Fallback summarize khi không có LLM."""
        last_user = next(
            (m.content for m in reversed(session.messages) if m.role == "user"),
            "",
        )
        last_assistant = next(
            (m.content for m in reversed(session.messages) if m.role == "assistant"),
            "",
        )
        parts: list[str] = []
        if last_user:
            parts.append(f"Câu hỏi gần nhất: {last_user[:200]}")
        if last_assistant:
            parts.append(f"Trả lời: {last_assistant[:300]}")
        parts.append(f"Tổng số lượt trao đổi: {len(session.messages) // 2}")
        return "\n".join(parts)


# ============================================================
# MAIN: ConversationMemory
# ============================================================
class ConversationMemory:
    """Singleton conversation memory manager.

    Architecture:
      - In-process LRU cache (OrderedDict) cho active sessions.
      - Optional MongoDB persistence (best-effort fallback).
      - Background thread auto-summarization.
    """

    def __init__(
        self,
        mongo_uri: str | None = None,
        db_name: str = "rag_memory",
    ) -> None:
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._lock = threading.RLock()
        # TASK07G4N: honour the configured database name so evaluation runs can
        # be isolated from real user sessions (MONGODB_DB_NAME).
        self._mongo = _MongoPersistence(mongo_uri, db_name=db_name)
        self._summarizer = _BackgroundSummarizer(memory=self)
        self._summarizer.start()

    # ── Session ops ────────────────────────────────────────────────────
    def get_or_create(self, session_id: str) -> Session:
        """Get session nếu tồn tại (LRU touch), else create mới + load từ Mongo."""
        if not session_id:
            session_id = "default"
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is not None:
                if sess.is_expired():
                    log.info("[Memory] Session %s expired; resetting", session_id)
                    self._sessions.pop(session_id, None)
                    sess = None
                else:
                    sess.touch()
                    self._sessions.move_to_end(session_id)
                    return sess

            # Try load from Mongo first
            if self._mongo.enabled:
                loaded = self._mongo.load_session(session_id)
                if loaded is not None:
                    sess = loaded
            if sess is None:
                sess = Session(session_id=session_id)

            self._sessions[session_id] = sess
            self._evict_if_needed()
            return sess

    def get(self, session_id: str) -> Session | None:
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess and not sess.is_expired():
                sess.touch()
                self._sessions.move_to_end(session_id)
                return sess
            return None

    def delete(self, session_id: str) -> bool:
        with self._lock:
            return self._sessions.pop(session_id, None) is not None

    def clear_all(self) -> None:
        with self._lock:
            self._sessions.clear()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            sessions = [
                {
                    "session_id": s.session_id,
                    "message_count": len(s.messages),
                    "messages_since_summary": s.messages_since_summary,
                    "has_summary": bool(s.summary),
                    "needs_summary": s.needs_summary,
                    "last_active": s.last_active,
                }
                for s in self._sessions.values()
            ]
            return {
                "session_count": len(self._sessions),
                "active_sessions": len(self._sessions),
                "mongo_enabled": self._mongo.enabled,
                "summarizer_queue_size": len(self._summarizer._queue),
                "sessions": sessions,
            }

    def get_session_messages(self, session_id: str) -> list[dict[str, Any]]:
        """Backward-compat: trả về raw messages (cho test/debug)."""
        sess = self.get(session_id)
        if sess is None:
            return []
        return sess.get_messages()

    # ── Message ops ────────────────────────────────────────────────────
    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> Message:
        return self._append_messages(session_id, [(str(role), str(content))], metadata)[0]

    def _append_messages(
        self, session_id: str, entries: list[tuple[str, str]], metadata: dict[str, Any] | None,
    ) -> list[Message]:
        with self._lock:
            sess = self.get_or_create(session_id)
            messages = [Message(role=role, content=content, metadata=dict(metadata or {}))
                        for role, content in entries]
            sess.messages.extend(messages)
            sess.messages_since_summary += len(messages)
            # Chỉ chuyển False→True mới enqueue. Nếu dùng len(messages) >=
            # threshold thì sau FIFO trim (giữ 20 msg > threshold 8) cờ luôn
            # True → summarize lặp vô hạn mỗi lượt.
            should_summarize = (
                sess.messages_since_summary >= SUMMARY_TRIGGER_MESSAGES
                and not sess.needs_summary
            )
            sess.needs_summary = sess.messages_since_summary >= SUMMARY_TRIGGER_MESSAGES
            # FIFO trim
            if len(sess.messages) > MAX_MESSAGES_PER_SESSION:
                sess.messages = sess.messages[-MAX_MESSAGES_PER_SESSION:]
            sess.touch()
            # Persist (best-effort)
            self._mongo.save_session(sess)
        # Enqueue summarization CHỈ khi vừa chuyển False→True (1 lần/lượt).
        if should_summarize:
            self._summarizer.enqueue(sess)
        return messages

    def add_exchange(
        self,
        session_id: str,
        user_message: str,
        assistant_message: str,
        **metadata: Any,
    ) -> None:
        """Convenience: add cả user + assistant message cùng lúc."""
        self._append_messages(
            session_id, [("user", str(user_message)), ("assistant", str(assistant_message))], metadata,
        )

    # ── Retrieve cho query ─────────────────────────────────────────────
    def get_history_for_query(
        self,
        session_id: str,
        max_msgs: int = MAX_HISTORY_FOR_QUERY,
    ) -> list[dict[str, str]]:
        sess = self.get(session_id)
        if sess is None:
            # Session chưa có trong cache (ví dụ service vừa restart) → thử
            # load từ MongoDB để không mất lịch sử multi-turn.
            sess = self._load_from_mongo(session_id)
        if sess is None:
            return []
        return sess.to_history(max_msgs)

    def get_context_summary(self, session_id: str) -> str:
        sess = self.get(session_id)
        if sess is None:
            sess = self._load_from_mongo(session_id)
        if sess is None:
            return ""
        return sess.summary

    def _load_from_mongo(self, session_id: str) -> Session | None:
        """Load a session from MongoDB when it is missing from the process cache.

        Dùng khi session chưa có trong LRU cache — ví dụ sau khi service restart
        hoặc khi request đến session do người dùng khác tạo trước đó.
        """
        if not session_id or not self._mongo.enabled:
            return None
        try:
            loaded = self._mongo.load_session(session_id)
        except Exception as exc:
            log.warning("[Memory] Mongo fallback load failed for %s: %s", session_id, exc)
            return None
        if loaded is None:
            return None
        with self._lock:
            # A completing exchange can populate the cache while this read is in flight.
            loaded = self._sessions.setdefault(session_id, loaded)
            self._sessions.move_to_end(session_id)
            self._evict_if_needed()
        log.info("[Memory] Loaded session=%s from MongoDB", session_id)
        return loaded

    # ── Summary management ─────────────────────────────────────────────
    def set_summary(self, session_id: str, summary: str) -> None:
        sess = self.get_or_create(session_id)
        sess.summary = str(summary)
        # Reset mốc đếm + cờ → không re-summarize ngay sau khi vừa summarize.
        sess.messages_since_summary = 0
        sess.needs_summary = False
        self._mongo.save_summary(session_id, sess.summary)

    def needs_summary(self, session_id: str) -> bool:
        sess = self.get(session_id)
        if sess is None:
            return False
        # Tính lại từ mốc messages_since_summary (không phụ thuộc FIFO trim).
        return sess.messages_since_summary >= SUMMARY_TRIGGER_MESSAGES

    def set_llm_for_summary(self, provider) -> None:
        """Inject LLM callable cho summarizer.

        `provider(transcript: str) -> summary: str`
        """
        self._summarizer.set_llm_provider(provider)

    # ── Lifecycle ──────────────────────────────────────────────────────
    def shutdown(self) -> None:
        self._summarizer.stop()

    def _evict_if_needed(self) -> None:
        if len(self._sessions) <= MAX_SESSIONS_IN_MEMORY:
            return
        # Pop oldest (FIFO từ OrderedDict)
        for _ in range(len(self._sessions) - MAX_SESSIONS_IN_MEMORY):
            self._sessions.popitem(last=False)


# ============================================================
# SINGLETON ACCESSOR
# ============================================================
_memory_singleton: ConversationMemory | None = None
_singleton_lock = threading.Lock()


def get_memory() -> ConversationMemory:
    """Get singleton ConversationMemory instance."""
    global _memory_singleton
    if _memory_singleton is None:
        with _singleton_lock:
            if _memory_singleton is None:
                from app.core.config import MONGODB_DB_NAME, MONGODB_URI

                _memory_singleton = ConversationMemory(
                    mongo_uri=MONGODB_URI,
                    db_name=MONGODB_DB_NAME,
                )
    return _memory_singleton


def shutdown_memory() -> None:
    """Cleanup background thread. Gọi khi service shutdown."""
    global _memory_singleton
    if _memory_singleton is not None:
        _memory_singleton.shutdown()
        _memory_singleton = None
