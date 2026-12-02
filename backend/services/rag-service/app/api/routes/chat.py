"""RAG public route - thin wrapper around the orchestrator (B1-B8).

POST /api/chat
    request : {
        "question": "...",
        "top_k": 5,
        "verify": true,
        "history": [...],            # optional, overridden by session_id if provided
        "session_id": "...",         # optional, for Memory Manager
        "generate_followups": true   # optional, B8 toggle
    }
    response: {
        "answer": "...",
        "sources": [...],
        "verification": {...},
        "followups": [...],           # B8 output
        "debug": {...}
    }
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app.core.config import log
from app.core.models import ChatRequest, ChatResponse
from app.rag.engine import RagEngine
from app.rag.groq_rate_limit import LLMRateLimited
from app.rag.memory import shutdown_memory
from app.rag.orchestrator import run_pipeline


router = APIRouter()

engine = RagEngine()


@router.on_event("startup")
async def _startup() -> None:
    try:
        engine.init()
    except Exception as exc:
        log.exception("RAG engine init failed: %s", exc)
        return

    # Optional operator-enabled publication catalog reader (fails closed if misconfigured).
    try:
        from app.rag.catalog_adapter import build_publication_reader_from_env

        reader = build_publication_reader_from_env()
        if reader is not None:
            engine.publication_reader = reader
            log.info("Publication catalog reader enabled (trust_domain=%s)", reader.trust_domain)
    except Exception as exc:
        log.exception("Publication catalog reader bootstrap failed: %s", exc)
        engine.close()
        engine.llm = None
        return

    # Bug 4: nối LLM cho Memory Manager's background summarizer ngay lúc
    # startup (thay vì chờ request đầu tiên) → summary dùng LLM thật.
    try:
        from app.rag.memory import get_memory
        from app.rag.orchestrator import _ensure_summary_llm

        _ensure_summary_llm(engine, get_memory())
    except Exception as exc:
        log.warning("Không nối được LLM cho Memory summarizer: %s", exc)


@router.on_event("shutdown")
async def _shutdown() -> None:
    reader = getattr(engine, "__dict__", {}).get("publication_reader")
    if reader is not None and getattr(reader, "_catalog_client", None) is not None:
        try:
            reader._catalog_client.close()
        except Exception:
            pass
    engine.close()
    # Cleanup background summarizer thread của Memory Manager
    shutdown_memory()


@router.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """Chạy pipeline: B1 Orchestrator → B2 → ... → B8 Follow-up.

    Mới (B2/B4 đợt sửa):
      - req.session_id: nếu có → load/save memory in-process.
      - req.history: legacy — dùng khi KHÔNG có session_id.
      - req.generate_followups: bật/tắt B8 (default True).
    """
    if not engine.get_llm():
        return JSONResponse(
            status_code=503,
            content={"detail": "RAG engine not initialized yet"},
        )
    try:
        response = await run_in_threadpool(
            run_pipeline,
            engine=engine,
            question=req.question,
            top_k=req.top_k,
            verify=req.verify,
            history=req.history if "history" in req.model_fields_set else None,
            session_id=req.session_id or None,
            generate_followups=req.generate_followups,
            historical_retry=req.historical_retry,
        )
        return response
    except LLMRateLimited as exc:
        return JSONResponse(status_code=503, content={"detail": exc.detail}, headers=exc.headers)
    except Exception as exc:
        log.exception("Chat pipeline failed")
        return JSONResponse(
            status_code=500, content={"detail": "RAG request failed"}
        )
