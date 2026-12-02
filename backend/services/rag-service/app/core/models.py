"""Pydantic request/response schemas for rag-service.

Định nghĩa toàn bộ shape của input/output, bao gồm cả metadata
verification từ B7.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


# ============================================================
# REQUEST
# ============================================================
class ChatRequest(BaseModel):
    """POST /api/chat body."""

    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    # Cho phép user bật/tắt verification (mặc định bật để đảm bảo chất lượng).
    verify: bool = Field(default=True)
    # Multi-turn context: danh sách các message gần đây (tối đa 3 cặp = 6 message).
    # Giới hạn để tránh hết context window của LLM.
    history: list[dict[str, str]] = Field(
        default_factory=list,
        description="List of {role, content} messages from recent conversation. Max 6.",
    )
    # --- MỚI: session_id cho conversation memory (in-process) ---
    session_id: str | None = Field(
        default=None,
        max_length=128,
        description="ID phiên chat để load/save history từ Memory Manager. "
                    "Nếu None/empty → dùng trực tiếp `history` (legacy mode).",
    )
    # --- MỚI (B8): bật/tắt follow-up generation ---
    generate_followups: bool = Field(
        default=True,
        description="Bật/tắt B8 follow-up generation. Mặc định bật.",
    )
    historical_retry: bool = False


# ============================================================
# RESPONSE
# ============================================================
class SourceScoreDetails(BaseModel):
    """Optional retrieval signals. These values are not probabilities."""

    origin: Literal["retrieval_hit", "parent_projection", "graph_expansion", "unavailable"]
    pinecone_similarity: float | None = None
    lexical_normalized_hits: float | None = None
    fusion_score: float | None = None
    rerank_score: float | None = None


class SourceItem(BaseModel):
    """Một citation block được retrieve."""

    citation: str
    score: float
    context_block: str
    law_document_type: str = ""
    law_document_number: str = ""
    law_title: str = ""
    law_date_enacted: str = ""
    # Bổ sung từ hybrid retrieval
    law_date_effective: str = ""
    law_issuing_authority: str = ""
    chapter_number: str = ""
    chapter_title: str = ""
    article_number: str = ""
    article_title: str = ""
    clause_number: str = ""
    point_number: str | None = None
    citation_index: int | None = Field(default=None, ge=1)
    cited_in_answer: bool | None = None
    evidence_role: Literal["direct", "supporting"] | None = None
    score_details: SourceScoreDetails | None = None
    source_provenance: dict[str, str | None] | None = None
    source_verification: dict[str, str] | None = None
    # Quan hệ AMEND/REPLACE/REPEAL được phát hiện (nếu có).
    related_amendments: list[dict[str, str]] = Field(default_factory=list)


class VerificationStatus(str, Enum):
    """Trạng thái verification từ B7."""

    PASS = "pass"               # Câu trả lời đạt yêu cầu, có trích dẫn đầy đủ
    WARN = "warn"               # Đạt nhưng có cảnh báo (vd: thiếu metadata)
    FAIL = "fail"               # Không đạt (không có citation, không đúng context)
    DISABLED = "disabled"       # B7 đang tạm tắt theo cấu hình / feature flag
    SKIPPED = "skipped"         # B7 bị bỏ qua cho lượt này


class VerificationResult(BaseModel):
    """Kết quả symbolic verification (B7)."""

    status: VerificationStatus
    confidence: float = Field(..., ge=0.0, le=1.0)
    has_citation: bool = False
    citation_count: int = 0
    cites_valid_doc: bool = False
    context_grounded: bool = False
    issues: list[str] = Field(default_factory=list)
    llm_judge_used: bool = False
    llm_judge_reason: str | None = None
    # --- Grounding basis (debug/observability cho frontend) ---
    grounding_basis: str = Field(
        default="rule",
        description=(
            "Cơ sở kết luận context_grounded: 'rule' (citation↔evidence mapping "
            "+ content overlap), 'llm_judge_rescue' (rule chưa đủ nhưng LLM judge "
            "xác nhận grounded), 'verbatim_signals' (match nguyên văn)."
        ),
    )
    grounded_reasons: list[str] = Field(
        default_factory=list,
        description="Danh sách tín hiệu grounding đã dùng để kết luận (debug).",
    )


class ChatResponse(BaseModel):
    """POST /api/chat response."""

    answer: str
    sources: list[SourceItem]
    verification: VerificationResult
    # --- MỚI (B8): follow-up questions ---
    # Ghi chú (TASK07G4N): `confidence` do B8 sinh là số thực (0.0-1.0), khớp với
    # hợp đồng frontend `RagFollowup.confidence?: number`. Trước đây khai báo
    # `list[dict[str, str]]` khiến Pydantic từ chối float → mọi request có
    # `generate_followups=true` trả HTTP 500. Dùng `dict[str, Any]` để giữ đúng
    # shape mà B8 trả về mà không siết kiểu sai.
    followups: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Gợi ý câu hỏi tiếp theo (B8). Mỗi item: "
                    "{question, rationale, related_article, confidence}.",
    )
    debug: dict[str, Any]
