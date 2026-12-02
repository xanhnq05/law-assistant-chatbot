"""Pydantic schema cho ChatMessage."""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    message_id: Optional[str] = None
    reply_to: Optional[str] = None
    role: str = Field(..., pattern="^(user|assistant|system)$")
    content: str
    sources: List[dict] = Field(default_factory=list)
    # --- Metadata RAG ---
    # B8: gợi ý câu hỏi tiếp theo (list {question, rationale, ...}).
    followups: List[dict] = Field(default_factory=list)
    # B7: kết quả symbolic verification ({status, confidence, issues, ...}).
    verification: Optional[dict] = None
    created_at: Optional[datetime] = None


class AddMessageRequest(BaseModel):
    # session_id đã có ở URL path → không cần trong body.
    # Bỏ qua để tránh trùng lặp và giảm sai sót.
    role: str = Field(..., pattern="^(user|assistant|system)$")
    content: str
    sources: List[dict] = Field(default_factory=list)
    # Stable per logical user turn. A 503 also returns a server-issued ID for legacy sends.
    message_id: UUID | None = None
