"""Configuration & logging setup cho rag-service.

rag-service là **self-contained microservice**:
  - Tất cả biến môi trường load từ `backend/.env` (single source of truth).
  - KHÔNG share config với service khác qua import.
  - Tất cả resource (Neo4j, Pinecone, Groq, embedder) đều do service này
    tự khởi tạo.

Load order:
  1. `backend/services/rag-service/.env` (nếu có - override)
  2. `backend/.env` (single source of truth)
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv


# ============================================================
# .env loading
# ============================================================
# File .env ở thư mục gốc `backend/` chứa toàn bộ secrets.
# Service-local .env (nếu có) sẽ override.
# Path layout: backend/services/rag-service/app/core/config.py
#   parents[0] = app/core/
#   parents[1] = app/
#   parents[2] = rag-service/
#   parents[3] = services/
#   parents[4] = backend/         ← đây là root
_BACKEND_DIR = Path(__file__).resolve().parents[4]  # = backend/
_SERVICE_DIR = Path(__file__).resolve().parents[2]  # = backend/services/rag-service/

for candidate in [
    _SERVICE_DIR / ".env",       # ưu tiên service-local
    _BACKEND_DIR / ".env",       # fallback root
]:
    if candidate.exists():
        load_dotenv(candidate, override=False)


# ============================================================
# TLS trust for Neo4j Aura (TASK07G4P1)
# ============================================================
# Aura serves a genuine leaf certificate (CN=neo4j.io, SSL.com issuer) but
# omits the SSL.com intermediate CA. A container/host trust store that lacks
# that intermediate cannot complete the chain and the driver reports it as
# `ServiceUnavailable: Unable to retrieve routing information`.
#
# Pointing SSL_CERT_FILE at the certifi bundle completes the chain WITHOUT
# disabling certificate verification: no CERT_NONE, no TRUST_ALL_CERTIFICATES.
if not os.getenv("SSL_CERT_FILE", "").strip():
    try:
        import certifi

        os.environ["SSL_CERT_FILE"] = certifi.where()
    except Exception:  # pragma: no cover - certifi is a transitive dependency
        pass


# ============================================================
# Logging
# ============================================================
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)-7s | %(name)-22s | %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("rag-service")

# TASK07G4Q — Credential hygiene.
# The MongoDB/Neo4j URIs embed account credentials. A root-level filter
# scrubs them from every log record (including exception tracebacks), so no
# call site can leak a password by accident.
from app.core.redaction import install_redaction_filter  # noqa: E402

install_redaction_filter()


# ============================================================
# SERVICE METADATA
# ============================================================
SERVICE_NAME = "rag-service"
SERVICE_PORT = int(os.getenv("RAG_SERVICE_PORT", "8003"))


# ============================================================
# GROQ (LLM)
# ============================================================
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
# Model nhỏ hơn cho B7 verifier (nhanh + rẻ).
GROQ_MODEL_FAST = os.getenv("GROQ_MODEL_FAST", "openai/gpt-oss-20b")
GROQ_TEMPERATURE = float(os.getenv("GROQ_TEMPERATURE", "0"))
GROQ_MAX_TOKENS = int(os.getenv("GROQ_MAX_TOKENS", "4096"))

# ============================================================
# EMBEDDING (B3)
# ============================================================
EMBEDDING_MODEL = os.getenv(
    "EMBEDDING_MODEL",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "384"))


# ============================================================
# PINECONE (B4 - vector)
# ============================================================
PINECONE_API_KEY = os.getenv("PINECONE_API_KEY")
PINECONE_INDEX_NAME = os.getenv("PINECONE_INDEX_NAME", "law-rag-v1")
PINECONE_NAMESPACE = os.getenv("PINECONE_NAMESPACE", "")
# Lấy dư từ Pinecone để B4 filter/rerank lại.
PINECONE_TOP_K = int(os.getenv("PINECONE_TOP_K", "8"))


# ============================================================
# NEO4J (B4 - graph)
# ============================================================
NEO4J_URI = os.getenv("NEO4J_URI", "").strip() or None
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "").strip() or None
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j").strip() or "neo4j"
# Seconds. TLS trust uses Python/system CAs (SSL_CERT_FILE can add an approved CA).
NEO4J_CONNECTION_TIMEOUT = float(os.getenv("NEO4J_CONNECTION_TIMEOUT", "10"))
NEO4J_CONNECTION_ACQUISITION_TIMEOUT = float(
    os.getenv("NEO4J_CONNECTION_ACQUISITION_TIMEOUT", "30")
)
NEO4J_MAX_TRANSACTION_RETRY_TIME = float(os.getenv("NEO4J_MAX_TRANSACTION_RETRY_TIME", "15"))


# ============================================================
# VERIFICATION (B7)
# ============================================================
# Feature flag bật/tắt toàn bộ bước B7 (rule-based + deterministic + LLM judge).
# Mặc định "true" để bảo toàn hành vi cũ và sẵn sàng bật lại ở TASK08D.
VERIFICATION_ENABLED = os.getenv("VERIFICATION_ENABLED", "true").strip().lower() == "true"
# Ngưỡng chấp nhận câu trả lời từ symbolic verifier (0.0 - 1.0).
VERIFICATION_PASS_THRESHOLD = float(os.getenv("VERIFICATION_PASS_THRESHOLD", "0.6"))
# Bật/tắt LLM-as-Judge (vẫn chạy rule-based nếu False).
VERIFIER_LLM_ENABLED = os.getenv("VERIFIER_LLM_ENABLED", "true").lower() == "true"


# ============================================================
# RERANKER (B4 - optional hook)
# ============================================================
# Bật để dùng cross-encoder reranking (chậm hơn nhưng precision cao hơn).
# Mặc định tắt để giữ latency thấp + không tốn RAM.
# Cần ~2GB RAM cho bge-reranker-v2-m3.
RERANKER_ENABLED = os.getenv("RERANKER_ENABLED", "false").lower() == "true"
# Số candidate tối đa đưa vào reranker (sau soft boost + trước rerank).
RERANKER_TOP_N = int(os.getenv("RERANKER_TOP_N", "20"))


# ============================================================
# LANGSMITH (observability)
# ============================================================
LANGSMITH_TRACING = os.getenv("LANGSMITH_TRACING", "false").lower() == "true"
LANGSMITH_PROJECT = os.getenv("LANGSMITH_PROJECT", "law assistant chatbot")


# ============================================================
# CORS
# ============================================================
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:8080")


# ============================================================
# MEMORY MANAGER (Conversation Memory + MongoDB persistence)
# ============================================================
# MongoDB URI để persist conversation. Optional — để trống = in-process only.
# Theo PDF "Với stack hiện tại, có thể dùng MongoDB".
MONGODB_URI = os.getenv("MONGODB_URI", "").strip() or None
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "rag_memory")

# Background summarization trigger (số message tối thiểu trước khi auto-summarize).
# Đây là SINGLE SOURCE OF TRUTH — app/rag/memory.py import từ đây (không tự
# định nghĩa lại) để tránh drift giữa config và runtime.
SUMMARY_TRIGGER_MESSAGES = int(os.getenv("SUMMARY_TRIGGER_MESSAGES", "8"))


# ============================================================
# FOLLOW-UP GENERATOR (B8)
# ============================================================
# Số câu follow-up mặc định (max 5).
FOLLOWUP_NUM_DEFAULT = int(os.getenv("FOLLOWUP_NUM_DEFAULT", "3"))
FOLLOWUP_NUM_MAX = int(os.getenv("FOLLOWUP_NUM_MAX", "5"))
# Bật/tắt follow-up generation. Tắt để tiết kiệm token khi không cần.
FOLLOWUP_ENABLED = os.getenv("FOLLOWUP_ENABLED", "true").lower() == "true"
# Model riêng cho B8 (mặc định dùng GROQ_MODEL_FAST nếu bật hoặc GROQ_MODEL;
# có thể cấu hình độc lập qua env FOLLOWUP_MODEL mà không ảnh hưởng B6).
FOLLOWUP_MODEL = os.getenv("FOLLOWUP_MODEL", GROQ_MODEL_FAST).strip() or GROQ_MODEL_FAST
FOLLOWUP_MAX_TOKENS = int(os.getenv("FOLLOWUP_MAX_TOKENS", "1024"))
FOLLOWUP_REASONING_EFFORT = os.getenv("FOLLOWUP_REASONING_EFFORT", "low").strip() or "low"
FOLLOWUP_TIMEOUT_SECONDS = float(os.getenv("FOLLOWUP_TIMEOUT_SECONDS", "25"))
# Structured token-aware context budgets (chars) cho B8.1 Context Preparation.
FOLLOWUP_CONTEXT_CHAR_BUDGET = int(os.getenv("FOLLOWUP_CONTEXT_CHAR_BUDGET", "1500"))
FOLLOWUP_ANSWER_CHAR_BUDGET = int(os.getenv("FOLLOWUP_ANSWER_CHAR_BUDGET", "700"))


# ============================================================
# B2/B4 RETRIEVAL POLICY (Plan §10 #7)
# ============================================================
# Default retrieval intensity dùng khi policy.intensity không do B2 set rõ ràng.
# Một trong: "default" | "deep" | "list".
DEFAULT_RETRIEVAL_INTENSITY = os.getenv(
    "DEFAULT_RETRIEVAL_INTENSITY", "default"
).lower()
# Override ngày hệ thống cho status filter (định dạng YYYY-MM-DD).
# Dùng cho test reproducible (vd: TODAY_OVERRIDE=2024-01-01).
# Để None = dùng datetime.now(timezone.utc).
TODAY_OVERRIDE: str | None = os.getenv("TODAY_OVERRIDE") or None

# ============================================================
# PUBLICATION CATALOG READER (Optional — off by default)
# ============================================================
PUBLICATION_CATALOG_ENABLED = (
    os.getenv("PUBLICATION_CATALOG_ENABLED", "false").strip().lower() == "true"
)
PUBLICATION_TRUST_DOMAIN = os.getenv("PUBLICATION_TRUST_DOMAIN", "PRODUCTION").strip().upper()
PUBLICATION_CATALOG_COLLECTION = os.getenv("PUBLICATION_CATALOG_COLLECTION", "publication_catalog").strip() or "publication_catalog"
