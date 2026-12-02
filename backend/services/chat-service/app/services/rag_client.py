"""HTTP client để gọi rag-service.

chat-service không tự chạy RAG (LLM/Embedder/Pinecone/Neo4j) — nó sẽ
POST sang rag-service mỗi khi cần trả lời. Nếu rag-service không khả
dụng, trả fallback để user không bị 500.

Cung cấp cả 2 API:
- ask(question, top_k, history)      : async
- ask_sync(question, top_k, history) : sync

history là list {role, content} của các message gần đây (tối đa 6 msg).
rag-service sẽ dùng để duy trì multi-turn conversation.

QUAN TRỌNG (integration fix):
- Luôn gửi `session_id` xuống rag-service → Memory Manager load/save
  đúng session thật (trước đây RAG luôn dùng session "default" chung).
- Bật `verify=True` + `generate_followups=True` để B7/B8 thực sự chạy.
- Trả về `verification` và `followups` (trước đây bị drop → frontend
  không bao giờ thấy 2 phần này).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import RAG_SERVICE_URL, RAG_TIMEOUT_SECONDS, log

# Số cặp user/assistant cuối gửi cho RAG (tối đa 6 msg).
MAX_HISTORY_MSGS = 6
RATE_LIMIT_MESSAGE = "Trợ lý đang chạm giới hạn xử lý. Vui lòng thử lại sau."


class RagRateLimited(Exception):
    def __init__(self, detail):
        super().__init__(RATE_LIMIT_MESSAGE)
        self.detail = detail
        seconds = detail["retry_after_seconds"]
        self.headers = {} if seconds is None else {"Retry-After": str(seconds)}


def _check_status(response: httpx.Response) -> None:
    if response.status_code == 503:
        try:
            body = response.json()
        except ValueError:
            body = None
        detail = body.get("detail") if isinstance(body, dict) else None
        if isinstance(detail, dict) and detail.get("code") == "LLM_RATE_LIMITED":
            seconds, retry_at = detail.get("retry_after_seconds"), detail.get("retry_at")
            if type(seconds) is int and 0 <= seconds <= 365 * 86400 and isinstance(retry_at, str):
                try:
                    at = datetime.fromisoformat(retry_at)
                    retry_at = at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if at.tzinfo else None
                except (ValueError, OverflowError):
                    retry_at = None
            else:
                retry_at = None
            raise RagRateLimited({
                "code": "LLM_RATE_LIMITED", "message": RATE_LIMIT_MESSAGE, "retryable": True,
                "retry_after_seconds": seconds if retry_at is not None else None,
                "retry_at": retry_at,
            })
    response.raise_for_status()


class RagClient:
    """Thin HTTP client cho rag-service (sync + async)."""

    def __init__(self, base_url: Optional[str] = None, timeout: Optional[float] = None):
        self.base_url = (base_url or RAG_SERVICE_URL).rstrip("/")
        self.timeout = timeout or RAG_TIMEOUT_SECONDS

    # ------------------------------------------------------------
    # PAYLOAD
    # ------------------------------------------------------------
    def _build_payload(
        self,
        question: str,
        top_k: int = 5,
        history: Optional[List[dict[str, str]]] = None,
        session_id: Optional[str] = None,
        verify: bool = True,
        generate_followups: bool = True,
        historical_retry: bool = False,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "question": question,
            "top_k": top_k,
            # B7 (verification) và B8 (follow-up) phải bật thì web mới
            # hiển thị được trạng thái kiểm chứng + gợi ý câu hỏi tiếp.
            "verify": verify,
            "generate_followups": generate_followups,
        }
        if session_id:
            payload["session_id"] = session_id
        if history is not None:
            # Giới hạn 3 cặp cuối (6 msg) — tránh hết context LLM
            payload["history"] = history[-MAX_HISTORY_MSGS:]
        if historical_retry:
            payload["historical_retry"] = True
        return payload

    @staticmethod
    def _normalize(data: Dict[str, Any]) -> Dict[str, Any]:
        """Chuẩn hóa response của rag-service (giữ verification/followups)."""
        verification = data.get("verification")
        if verification is not None and not isinstance(verification, dict):
            verification = getattr(verification, "model_dump", dict)()
        followups = data.get("followups") or []
        if not isinstance(followups, list):
            followups = []
        return {
            "answer": data.get("answer", ""),
            "sources": data.get("sources", []) or [],
            "verification": verification,
            "followups": followups,
            "debug": data.get("debug", {}) or {},
        }

    # ------------------------------------------------------------
    # SYNC
    # ------------------------------------------------------------
    def ask_sync(
        self,
        question: str,
        top_k: int = 5,
        history: Optional[List[dict[str, str]]] = None,
        session_id: Optional[str] = None,
        verify: bool = True,
        generate_followups: bool = True,
        historical_retry: bool = False,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}/api/chat"
        payload = self._build_payload(
            question,
            top_k=top_k,
            history=history,
            session_id=session_id,
            verify=verify,
            generate_followups=generate_followups,
            historical_retry=historical_retry,
        )
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload)
                _check_status(resp)
                data = resp.json()
        except httpx.HTTPError as exc:
            log.warning("rag-service không khả dụng (%s) — trả fallback.", exc)
            return self._fallback(str(exc))

        return self._normalize(data)

    # Alias để giữ tương thích tên hàm cũ.
    def ask_sync_safe(
        self,
        question: str,
        top_k: int = 5,
        history: Optional[List[dict[str, str]]] = None,
        session_id: Optional[str] = None,
        verify: bool = True,
        generate_followups: bool = True,
        historical_retry: bool = False,
    ) -> Dict[str, Any]:
        return self.ask_sync(
            question,
            top_k=top_k,
            history=history,
            session_id=session_id,
            verify=verify,
            generate_followups=generate_followups,
            historical_retry=historical_retry,
        )

    # ------------------------------------------------------------
    # ASYNC
    # ------------------------------------------------------------
    async def ask(
        self,
        question: str,
        top_k: int = 5,
        history: Optional[List[dict[str, str]]] = None,
        session_id: Optional[str] = None,
        verify: bool = True,
        generate_followups: bool = True,
        historical_retry: bool = False,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}/api/chat"
        payload = self._build_payload(
            question,
            top_k=top_k,
            history=history,
            session_id=session_id,
            verify=verify,
            generate_followups=generate_followups,
            historical_retry=historical_retry,
        )
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, json=payload)
                _check_status(resp)
                data = resp.json()
        except httpx.HTTPError as exc:
            log.warning("rag-service không khả dụng (%s) — trả fallback.", exc)
            return self._fallback(str(exc))

        return self._normalize(data)

    # ------------------------------------------------------------
    # FALLBACK
    # ------------------------------------------------------------
    @staticmethod
    def _fallback(reason: str) -> Dict[str, Any]:
        return {
            "answer": (
                "Xin lỗi, hệ thống RAG hiện chưa khả dụng. "
                "Vui lòng thử lại sau ít phút.\n"
                f"(Lý do: {reason})"
            ),
            "sources": [],
            "verification": None,
            "followups": [],
            "debug": {"rag_unavailable": True},
        }


def get_rag_client() -> RagClient:
    return RagClient()
