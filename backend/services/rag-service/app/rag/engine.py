"""
Heavy resources holder: LLM (Groq), embedding model, Pinecone client,
Neo4j driver. Created once at startup, closed at shutdown.

Đây là "container" chứa toàn bộ resource nặng - được khởi tạo 1 lần khi
service start và tái sử dụng xuyên suốt vòng đời của process.
"""
from __future__ import annotations

from langchain_groq import ChatGroq
from pinecone import Pinecone
from sentence_transformers import SentenceTransformer

from app.core.config import (
    EMBEDDING_MODEL,
    EMBEDDING_DIM,
    FOLLOWUP_MAX_TOKENS,
    FOLLOWUP_MODEL,
    FOLLOWUP_REASONING_EFFORT,
    FOLLOWUP_TIMEOUT_SECONDS,
    GROQ_API_KEY,
    GROQ_MAX_TOKENS,
    GROQ_MODEL,
    GROQ_MODEL_FAST,
    GROQ_TEMPERATURE,
    PINECONE_API_KEY,
    PINECONE_INDEX_NAME,
    log,
)
from app.db.neo4j_client import get_neo4j_client
from app.rag.groq_rate_limit import GroqCooldown
from app.rag.llm_usage import UsageRecordingChatGroq


class RagEngine:
    """Singleton wrapper owning all heavy resources for the 7-step pipeline."""

    def __init__(self) -> None:
        # B6 - Generation LLM (Groq main model).
        self.llm: ChatGroq | None = None
        # B2 - Query Cleaner LLM (Groq fast model — chỉ cần trích xuất JSON có cấu trúc).
        # Dùng model riêng để không cạn quota TPD của model chính (B6 sinh câu trả lời dài).
        self.cleaner_llm: ChatGroq | None = None
        # B7 - Verifier LLM (Groq fast model - đủ tốt cho symbolic check).
        self.verifier_llm: ChatGroq | None = None
        # B8 - Follow-up Generator LLM (cấu hình riêng qua FOLLOWUP_MODEL để
        # tránh tranh chấp TPM/TPD với B6 và giới hạn max_tokens/timeout hợp lý).
        self.followup_llm: ChatGroq | None = None
        # B3 - Embedding model.
        self.embedder: SentenceTransformer | None = None
        # B4 - Pinecone vector DB.
        self.pinecone_idx = None
        # B4 - Neo4j graph DB.
        self._neo_client = None

    # ============================================================
    # INIT / CLOSE
    # ============================================================
    def init(self) -> None:
        try:
            self._init_resources()
        except Exception:
            try:
                self.close()
            except Exception as cleanup_error:
                log.warning("RAG init cleanup failed: %s", cleanup_error)
            self._neo_client = None
            self.pinecone_idx = None
            self.embedder = None
            self.llm = self.cleaner_llm = self.verifier_llm = self.followup_llm = None
            raise

    def _init_resources(self) -> None:
        if EMBEDDING_MODEL != "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2" or EMBEDDING_DIM != 384:
            raise ValueError("WRITER_READER_EMBEDDING_CONFIG_MISMATCH")
        if not GROQ_API_KEY:
            raise RuntimeError("Missing GROQ_API_KEY in env")
        verifier_model = "openai/gpt-oss-20b"
        log.info("Loading LLM (Groq main=%s, verifier=%s) ...", GROQ_MODEL, verifier_model)
        # The four clients share quota for the same configured credential.
        # An invocation makes one provider attempt. Cooldown belongs to this process.
        cooldown = GroqCooldown()
        self.llm = UsageRecordingChatGroq(
            ChatGroq(
                model=GROQ_MODEL,
                temperature=GROQ_TEMPERATURE,
                max_tokens=GROQ_MAX_TOKENS,
                api_key=GROQ_API_KEY,
                max_retries=0,
            ),
            cooldown=cooldown, model=GROQ_MODEL,
        )
        # B2 dùng model fast: tác vụ trích xuất JSON, không cần model lớn.
        self.cleaner_llm = UsageRecordingChatGroq(
            ChatGroq(
                model=GROQ_MODEL_FAST,
                temperature=0,
                api_key=GROQ_API_KEY,
                max_retries=0,
            ),
            cooldown=cooldown, model=GROQ_MODEL_FAST,
        )
        self.verifier_llm = UsageRecordingChatGroq(
            ChatGroq(
                model=verifier_model,
                temperature=0,
                reasoning_effort="low",
                max_tokens=2400,
                timeout=8.0,
                max_retries=0,
                api_key=GROQ_API_KEY,
            ),
            cooldown=cooldown, model=verifier_model,
        )
        # B8 retains its own model configuration and generation budget.
        self.followup_llm = UsageRecordingChatGroq(
            ChatGroq(
                model=FOLLOWUP_MODEL,
                temperature=0,
                max_tokens=FOLLOWUP_MAX_TOKENS,
                reasoning_effort=FOLLOWUP_REASONING_EFFORT,
                timeout=FOLLOWUP_TIMEOUT_SECONDS,
                max_retries=0,
                api_key=GROQ_API_KEY,
            ),
            cooldown=cooldown, model=FOLLOWUP_MODEL,
        )

        import os
        local_snapshot = os.getenv("EMBEDDING_LOCAL_SNAPSHOT", "").strip()
        if local_snapshot:
            log.info("Loading embedding model from local snapshot %s ...", local_snapshot)
            self.embedder = SentenceTransformer(local_snapshot, local_files_only=True)
        else:
            log.info("Loading embedding model %s ...", EMBEDDING_MODEL)
            self.embedder = SentenceTransformer(EMBEDDING_MODEL)
        if self.embedder.get_sentence_embedding_dimension() != EMBEDDING_DIM:
            raise ValueError("WRITER_READER_MODEL_DIMENSION_MISMATCH")

        log.info("Connecting Neo4j ...")
        self._neo_client = get_neo4j_client()
        self._neo_client.connect()

        log.info("Connecting Pinecone (index=%s) ...", PINECONE_INDEX_NAME)
        pc_host = os.getenv("PINECONE_HOST", "").strip() or None
        pc = Pinecone(api_key=PINECONE_API_KEY, host=pc_host) if pc_host else Pinecone(api_key=PINECONE_API_KEY)
        description = pc.describe_index(PINECONE_INDEX_NAME)
        dimension = description.get("dimension") if isinstance(description, dict) else description.dimension
        if dimension != EMBEDDING_DIM:
            raise ValueError("WRITER_READER_INDEX_DIMENSION_MISMATCH")
        index_host = os.getenv("PINECONE_INDEX_HOST", "").strip() or None
        self.pinecone_idx = pc.Index(host=index_host) if index_host else pc.Index(PINECONE_INDEX_NAME)

        log.info("RAG engine ready.")

    def close(self) -> None:
        if self._neo_client:
            self._neo_client.close()
            self._neo_client = None

    # ============================================================
    # ACCESSORS
    # ============================================================
    def get_neo_driver(self):
        if self._neo_client is None:
            return None
        return self._neo_client.driver

    def get_pinecone_index(self):
        return self.pinecone_idx

    def get_embedder(self):
        return self.embedder

    def get_llm(self):
        """B6 - answer generation."""
        return self.llm

    def get_cleaner_llm(self):
        """B2 - query cleaning (model fast, quota riêng với B6)."""
        return self.cleaner_llm or self.llm

    def get_verifier_llm(self):
        """B7 - symbolic verifier."""
        return self.verifier_llm

    def get_followup_llm(self):
        """B8 - follow-up generation (cấu hình model/quota riêng với B6)."""
        return self.followup_llm or self.llm

    def neo_session(self, database: str | None = None):
        """Convenience: open a Neo4j session against the configured database."""
        if self._neo_client is None:
            raise RuntimeError("RAG engine not initialized. Call init() first.")
        return self._neo_client.session(database=database)
