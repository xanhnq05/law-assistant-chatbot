"""
LangChain Orchestrator - chạy toàn bộ 7-step pipeline.

Theo image 1 & 2:
  User → B1 (Orchestrator) → B2 Cleaner → B3 Embedding →
  B4 Hybrid Retrieval → B5 Context Builder → B6 LLM Generation →
  B7 Symbolic Verification → Response

State machine:
  state.question          (str)            : câu hỏi gốc
  state.cleaned           (dict)           : output của B2
  state.query_vector      (list[float])    : output của B3
  state.retrieved_blocks  (list[dict])     : output của B4 (raw)
  state.legal_context     (LegalContext)   : output của B5 (B5 official contract)
  state.context_text      (str)            : alias của legal_context.formatted_context
                                             (giữ cho back-compat với B6 cũ)
  state.answer            (str)            : output của B6
  state.verification      (VerifyResult)   : output của B7
  state.followups         (list[dict])     : output của B8
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.config import (
    FOLLOWUP_ENABLED,
    FOLLOWUP_NUM_DEFAULT,
    RERANKER_ENABLED,
    VERIFICATION_ENABLED,
    log,
)
import os
import weakref


def _is_verification_enabled() -> bool:
    """Đọc trạng thái bật/tắt B7 (env override ưu tiên cho test & runtime toggle)."""
    raw = os.getenv("VERIFICATION_ENABLED")
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() == "true"
    return bool(VERIFICATION_ENABLED)

from app.rag.provenance import attest_citations
from app.core.models import ChatResponse, SourceItem, VerificationResult
from app.rag.engine import RagEngine
from app.rag.memory import get_memory
from app.rag.schemas.legal_context import LegalContext
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import (
    build_context_for_llm,
    build_legal_context,
    build_sources_for_response,
    build_sources_from_legal_context,
)
from app.rag.steps.embedding import build_embedding_text, step_embed_cleaned_query
from app.rag.steps.followup_generator import step_generate_followups
from app.rag.steps.generator import step_generate_answer
from app.rag.steps.retrieval import step_retrieve_hybrid
from app.rag.steps.verification import step_verify_answer
from app.rag.prompts.summary import SUMMARY_SYSTEM_PROMPT
from app.rag.llm_usage import reset_usage, usage_scope, usage_snapshot


# ============================================================
# CONFIG
# ============================================================
# Cap evidence B5 đưa vào LegalContext (để B6 prompt không bị tràn).
# B6 vẫn còn MAX_CONTEXT_CHARS=6000 như một lớp an toàn thứ 2.
B5_MAX_EVIDENCE = 10
# TODAY_OVERRIDE + DEFAULT_RETRIEVAL_INTENSITY đã được expose trong app.core.config
# (xem Plan §10 #7). Ở đây chỉ re-import để log.

# ============================================================
# MEMORY SUMMARY LLM WIRING (Bug 4)
# ============================================================
# Track instance đã nối LLM thay vì cờ bool. Nếu dùng cờ bool, khi
# memory singleton bị shutdown + tạo lại (ví dụ restart trong test, hoặc
# reload worker) thì LLM sẽ KHÔNG được nối lại → summary rơi về heuristic.
# TASK07G4O - the set of memory instances whose summary LLM is wired.
#
# It was previously a `set[int]` keyed by `id(memory)`. CPython REUSES the
# memory address of a garbage-collected object, so a NEW memory instance
# could land on the address of a previously-wired, already-collected
# instance. The new instance was then considered "already wired" and its
# summarizer silently fell back to the heuristic path.
#
# A `WeakSet` keys on the OBJECT identity and drops the entry as soon as
# the instance is collected, so the address can be reused safely.
_summary_llm_wired_for: "weakref.WeakSet[Any]" = weakref.WeakSet()


def _ensure_summary_llm(engine: RagEngine, memory) -> None:
    """Nối LLM (Groq) cho Memory Manager's background summarizer.

    BUG FIX (Bug 4): set_llm_for_summary() trước đây không được gọi ở đâu →
    summary chỉ dùng heuristic fallback. Hàm này đảm bảo summarizer dùng
    LLM thật để tạo tóm tắt chất lượng cao.

    Provider contract: (transcript: str) -> summary: str
    """
    if memory is None:
        return

    # Idempotent theo instance (memory singleton có thể bị tạo lại).
    # Keyed on the object itself (weak reference), NOT on id(memory).
    try:
        if memory in _summary_llm_wired_for:
            return
    except TypeError:
        # Not weak-referenceable (e.g. a plain stub in a test) -> fall back
        # to wiring it every time; the wiring is idempotent anyway.
        pass

    llm = engine.get_llm()
    if llm is None:
        return

    def _summarize(transcript: str) -> str:
        """Gọi LLM để tóm tắt transcript hội thoại."""
        from langchain_core.messages import HumanMessage, SystemMessage

        resp = llm.invoke([
            SystemMessage(content=SUMMARY_SYSTEM_PROMPT),
            HumanMessage(content=transcript),
        ])
        return str(getattr(resp, "content", "") or "").strip()

    try:
        memory.set_llm_for_summary(_summarize)
        try:
            _summary_llm_wired_for.add(memory)
        except TypeError:
            pass
        log.info("[Memory] Summary LLM provider wired (Groq)")
    except Exception as exc:
        log.warning("[Memory] Không nối được LLM cho summarizer: %s", exc)


@dataclass
class PipelineState:
    """State container cho pipeline (B1-B8)."""

    question: str
    cleaned: dict[str, Any] = field(default_factory=dict)
    query_vector: list[float] = field(default_factory=list)
    retrieved_blocks: list[dict[str, Any]] = field(default_factory=list)
    legal_context: LegalContext | None = None  # B5 official contract
    context_text: str = ""  # alias legal_context.formatted_context (back-compat B6)
    answer: str = ""
    verification: VerificationResult | None = None
    sources: list[dict[str, Any]] = field(default_factory=list)
    followups: list[dict[str, Any]] = field(default_factory=list)
    debug: dict[str, Any] = field(default_factory=dict)


# ============================================================
# MAIN PIPELINE RUNNER
# ============================================================
def run_pipeline(
    engine: RagEngine,
    question: str,
    top_k: int = 5,
    verify: bool = True,
    history: list[dict[str, str]] | None = None,
    session_id: str | None = None,
    generate_followups: bool = True,
) -> ChatResponse:
    """
    Chạy đầy đủ pipeline và trả về ChatResponse.

    Luồng (theo image 1):
      B1. Orchestrator (hàm này)
      B2. Query Cleaner
      B3. Embedding
      B4. Hybrid Retrieval (Pinecone + Neo4j + relationships)
      B5. Context Builder
      B6. LLM Generation (Groq) — nhận thêm history để multi-turn
      B7. Symbolic Verification (hybrid rule + LLM-as-Judge)
      B8. Follow-up Generator (chỉ chạy khi PASS)

    Args:
        history:           danh sách {role: "user"|"assistant", content: str} gần đây.
                           Nếu `session_id` được truyền → load từ Memory Manager
                           (override `history`).
        session_id:        ID phiên chat cho Memory Manager (optional).
        generate_followups: bật/tắt B8 follow-up generation.
    """
    if engine.get_llm() is None:
        raise RuntimeError("RAG engine chưa được khởi tạo. Gọi engine.init() trước.")

    # TASK07G4N: reset per-request LLM usage accumulator (observation only).
    reset_usage()

    # Only a trusted process bootstrap can install a catalog reader on the engine.
    catalog = getattr(engine, "__dict__", {}).get("publication_reader")
    pinned = catalog.pin() if catalog is not None else None
    state = PipelineState(question=question)

    # ============================================================
    # MEMORY: load history từ session_id (nếu có)
    # ============================================================
    memory = get_memory()
    # Session id thật do client truyền. Nếu không có → KHÔNG dùng session
    # "default" dùng chung để load history (sẽ gây rò dữ liệu chéo giữa
    # các user/guest không truyền session_id).
    effective_session_id = session_id or ""
    # ============================================================
    # MEMORY: nối LLM cho auto-summarization (Bug 4)
    # ============================================================
    # BUG FIX: set_llm_for_summary() chưa bao giờ được gọi ở đâu →
    # Memory Manager chỉ dùng heuristic fallback, và summary được tạo +
    # persist vào MongoDB rồi bị bỏ qua. Gọi 1 lần (idempotent) để
    # summarizer dùng LLM thật.
    _ensure_summary_llm(engine, memory)

    if not history and session_id:
        # Load history từ Memory Manager (ưu tiên hơn history truyền vào).
        loaded_history = memory.get_history_for_query(session_id)
        if loaded_history:
            history = loaded_history
            log.info(
                "[B1] Loaded %d msgs from memory session=%s",
                len(history),
                session_id,
            )

    # ============================================================
    # B2 - CLEANER
    # ============================================================
    log.info("[B2] Cleaning query (history=%d msgs) ...", len(history or []))
    # BUG FIX: trước đây KHÔNG truyền `history` vào step_clean_query →
    # _resolve_followup() không bao giờ chạy → câu follow-up chứa đại từ
    # tham chiếu ("Còn ô tô thì sao?") không được resolve.
    #
    # TASK07G4N: usage_scope chỉ gắn nhãn bước cho bộ đo token; không đổi
    # hành vi của B2.
    with usage_scope("B2"):
        state.cleaned = step_clean_query(engine.get_cleaner_llm(), question, history=history)
    # Câu hỏi đã resolve (độc lập, không cần đọc history) dùng cho retrieval
    # → B3 embed + B4 search trên câu đã làm rõ, chính xác hơn.
    resolved_query = (
        state.cleaned.get("resolved_query")
        or state.cleaned.get("cleaned_query")
        or question
    )
    if state.cleaned.get("history_dependent"):
        log.info(
            "[B2] Follow-up resolved: %r → %r",
            question[:60],
            resolved_query[:60],
        )
    # ============================================================
    # B3 - EMBEDDING
    # ============================================================
    log.info("[B3] Embedding cleaned query ...")
    if pinned is None:
        state.query_vector = step_embed_cleaned_query(engine, state.cleaned)
    else:
        state.query_vector = pinned.embed(engine, state.cleaned)

    # ============================================================
    # B4 - HYBRID RETRIEVAL (Pinecone + Neo4j + relationships)
    # ============================================================
    log.info(
        "[B4] Hybrid retrieval (top_k=%d, intent=%s, reranker=%s) ...",
        top_k,
        state.cleaned.get("intent"),
        RERANKER_ENABLED,
    )
    retrieve = step_retrieve_hybrid if pinned is None else pinned.retrieve
    state.retrieved_blocks = retrieve(
        engine=engine,
        cleaned=state.cleaned,
        query_vector=state.query_vector,
        top_k=top_k,
        query_text=resolved_query,  # câu đã resolve → reranker khớp context
    )

    # ============================================================
    # B5 - CONTEXT BUILDER (LegalContext — official B5 contract)
    # ============================================================
    log.info(
        "[B5] Building LegalContext from %d blocks (max_evidence=%d) ...",
        len(state.retrieved_blocks),
        B5_MAX_EVIDENCE,
    )
    retrieval_query = build_embedding_text(state.cleaned)

    state.legal_context = build_legal_context(
        question=state.question,
        cleaned=state.cleaned,
        retrieved_blocks=state.retrieved_blocks,
        retrieval_query=retrieval_query,
        max_evidence=B5_MAX_EVIDENCE,
    )
    attest_citations(state.legal_context.evidence, os.getenv("RAG_SOURCE_ARTIFACT_MANIFEST"),
                     revisions=pinned.revision_artifacts if pinned is not None else None)
    # Back-compat: B6 cũ đọc context_text (string). alias từ formatted_context.
    state.context_text = state.legal_context.formatted_context

    log.info(
        "[B5] LegalContext ready: %d evidence, %d citations, %d docs, ctx_chars=%d",
        len(state.legal_context.evidence),
        len(state.legal_context.citations),
        len(state.legal_context.hierarchy.documents),
        len(state.context_text),
    )

    # ============================================================
    # B6 - LLM GENERATION (nhận legal_context để smart truncation)
    # ============================================================
    log.info("[B6] Generating answer via Groq (history=%d msgs) ...", len(history or []))
    with usage_scope("B6"):
        state.answer = step_generate_answer(
            engine.get_llm(),
            state.question,
            state.context_text,
            history=history,
            legal_context=state.legal_context,  # B5 LegalContext → smart truncation
            context_summary=memory.get_context_summary(session_id) if session_id else "",
        )

    # ============================================================
    # B7 - SYMBOLIC VERIFICATION
    # ============================================================
    if state.legal_context.stats.get("b6_admission", {}).get("invoked"):
        state.sources = build_sources_from_legal_context(state.legal_context)
    effective_verify = bool(verify and _is_verification_enabled())
    if effective_verify:
        log.info("[B7] Verifying answer (hybrid rule + LLM-as-Judge) ...")
        with usage_scope("B7"):
            state.verification = step_verify_answer(
                verifier_llm=engine.get_verifier_llm(),
                question=question,
                answer=state.answer,
                # B5 LegalContext ưu tiên hơn raw retrieved_blocks
                # (B7 sẽ dùng citation ↔ evidence mapping để verify).
                legal_context=state.legal_context,
            )
        from app.rag.grounding_checks import DETERMINISTIC_ISSUES

        blocked_claims = sorted(DETERMINISTIC_ISSUES.intersection(state.verification.issues))
        if blocked_claims:
            receipt = state.legal_context.stats.get("b6_admission") or {}
            receipt["withheld_by_verification"] = blocked_claims
            state.answer = ("Câu trả lời chưa qua bước kiểm chứng căn cứ pháp lý. "
                            "Bạn có thể đối chiếu các nguồn đã trích bên dưới.")
    else:
        from app.core.models import VerificationStatus
        log.info(
            "[B7] Disabled (request.verify=%s, VERIFICATION_ENABLED=%s)",
            verify, _is_verification_enabled(),
        )
        state.verification = VerificationResult(
            status=VerificationStatus.DISABLED,
            confidence=0.0,
            has_citation=False,
            citation_count=0,
            cites_valid_doc=False,
            context_grounded=False,
            issues=["verification_disabled"],
            llm_judge_used=False,
            llm_judge_reason=None,
            grounding_basis="disabled",
            grounded_reasons=[],
        )

    # ============================================================
    # B8 - FOLLOW-UP GENERATOR (4-layer B8; chạy khi PASS/DISABLED/SKIPPED)
    # ============================================================
    b8_debug: dict[str, Any] = {}
    if FOLLOWUP_ENABLED and generate_followups:
        log.info("[B8] Generating follow-up questions ...")
        # Dùng get_followup_llm() trên RagEngine thật (tách quota model riêng với B6),
        # đồng thời tương thích mock engine trong unit test cũ chỉ stub get_llm().
        b8_llm = (
            engine.get_followup_llm()
            if isinstance(engine, RagEngine)
            else engine.get_llm()
        )
        with usage_scope("B8"):
            state.followups = step_generate_followups(
                llm=b8_llm,
                question=question,
                answer=state.answer,
                legal_context=state.legal_context,
                verification=state.verification,
                num=FOLLOWUP_NUM_DEFAULT,
                history=history,
                cleaned=state.cleaned,
                debug_out=b8_debug,
            )
    else:
        b8_debug = {
            "status": "skipped",
            "reason": "disabled_by_flag",
            "selected_count": 0,
        }
        log.info(
            "[B8] Skipped (FOLLOWUP_ENABLED=%s, generate_followups=%s)",
            FOLLOWUP_ENABLED, generate_followups,
        )

    # ============================================================
    # MEMORY: save exchange vào session (sau khi đã verify + follow-up)
    # ============================================================
    # Chỉ lưu khi client cung cấp session_id thật — tránh ghi mọi request
    # (guest + user khác) vào một session "default" dùng chung.
    if session_id:
        try:
            memory.add_exchange(
                session_id=session_id,
                user_message=question,
                assistant_message=state.answer,
                verification_status=state.verification.status.value if state.verification else "unknown",
                confidence=state.verification.confidence if state.verification else 0.0,
                followups_count=len(state.followups),
            )
        except Exception as exc:
            log.warning(
                "[Memory] Failed to save exchange for session=%s: %s",
                session_id, exc,
            )

    # ============================================================
    # BUILD RESPONSE
    # ============================================================
    state.debug = {
        "cleaned_query": state.cleaned.get("cleaned_query", ""),
        "legal_domain": state.cleaned.get("legal_domain", ""),
        "key_legal_terms": state.cleaned.get("key_legal_terms", []),
        "intent": state.cleaned.get("intent", ""),
        "retrieved_count": len(state.retrieved_blocks),
        "context_chars": len(state.context_text),
        # --- TASK07G4N: B2 trace (evaluation observability only) ---
        # B2 outputs that the response contract did not previously expose.
        # No decision is taken on these values.
        "b2": {
            "original_query": state.cleaned.get("original", question),
            "cleaned_query": state.cleaned.get("cleaned_query", ""),
            "resolved_query": state.cleaned.get("resolved_query", ""),
            "history_dependent": bool(state.cleaned.get("history_dependent", False)),
            "intent": state.cleaned.get("intent", ""),
            "legal_domain": state.cleaned.get("legal_domain", ""),
            "key_legal_terms": list(state.cleaned.get("key_legal_terms") or []),
            "missing_facts": list(state.cleaned.get("missing_facts") or []),
            "expansion_hint": state.cleaned.get("expansion_hint", ""),
            "retrieval_policy": state.cleaned.get("retrieval_policy") or {},
            "as_of_date": state.cleaned.get("as_of_date"),
            "context_summary": state.cleaned.get("context_summary", "") or "",
            "query_understanding": state.cleaned.get("query_understanding") or {},
            # --- TASK07G4O A1/A2/A3 (evaluation observability only) ---
            # The vehicle subject that B4/B5 used, the vehicle the user
            # stated EXPLICITLY in this turn, the facts the conversation
            # already confirmed, and the missing-fact classification with
            # the grounding handoff that was passed to B6.
            "vehicle_scope": state.cleaned.get("vehicle_scope") or {},
            "explicit_vehicle_scope": state.cleaned.get("explicit_vehicle_scope") or {},
            "confirmed_facts": list(state.cleaned.get("confirmed_facts") or []),
            "missing_fact_classification": state.cleaned.get("missing_fact_classification") or {},
            "grounding": state.cleaned.get("grounding") or {},
        },
        # B5 LegalContext stats (cho debug + B7)
        "legal_context": {
            "evidence_count": len(state.legal_context.evidence) if state.legal_context else 0,
            "citation_count": len(state.legal_context.citations) if state.legal_context else 0,
            "hierarchy_docs": (
                len(state.legal_context.hierarchy.documents) if state.legal_context else 0
            ),
            "stats": state.legal_context.stats if state.legal_context else {},
        },
        # B7 feature-flag observability
        "verification_enabled": effective_verify,
        # B8 follow-up stats
        "followup_count": len(state.followups),
        "b8": b8_debug,
        # Memory session
        "session_id": effective_session_id,
        "memory_stats": memory.stats(),
        # --- TASK07G4N: real LLM token usage per step (observation only) ---
        "llm_usage": usage_snapshot(),
    }

    if pinned is not None:
        state.debug["catalog_generation"] = pinned.generation
        state.debug["catalog_snapshot"] = pinned.snapshot_id
        state.debug["retrieval_trace"] = state.cleaned.get("retrieval_trace") or {}
        state.debug["query_understanding"] = state.cleaned.get("query_understanding") or {}

    return ChatResponse(
        answer=state.answer,
        sources=[SourceItem(**s) for s in state.sources],
        verification=state.verification,
        followups=state.followups,
        debug=state.debug,
    )
