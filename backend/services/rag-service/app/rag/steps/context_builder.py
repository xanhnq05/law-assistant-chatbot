"""
B5 - Context Builder (public surface, v2 — wrap policy + history-aware fields).

Public functions:
    - build_context_for_llm(blocks): str       — backward-compat
    - build_sources_for_response(blocks): list — backward-compat
    - build_legal_context(...): LegalContext   — official contract B5 → B6/B7

B5 là contract/interface giữa B4 (Retrieval) và B6/B7 (Gen + Verify).
Tuyệt đối KHÔNG gọi LLM, KHÔNG suy luận legal content, KHÔNG retrieval lại.

Đợt sửa mới (B2/B4):
  - Wrap retrieval_policy + history_dependent + resolved_query vào RequestInfo.
  - Mỗi evidence item có thêm is_active/effective_from/to/expansion_kind/expanded_from.
  - Hierarchy có marker expansion (expanded + expansion_summary).
"""
from __future__ import annotations

from typing import Any

from app.rag.context import build_citation, build_llm_context, collect_amendments
from app.rag.schemas.legal_context import (
    LegalContext,
    LegalContextBuilder,
    RequestInfo,
)


# ============================================================
# BACKWARD-COMPAT: format LLM-ready text + sources
# ============================================================
def build_context_for_llm(blocks: list[dict[str, Any]]) -> str:
    """
    Tổng hợp list blocks (output của B4) thành 1 chuỗi context cho LLM.

    Format:
        --- Nguồn 1 (độ tương đồng: 0.87) ---
        <context_block>
        (Quan hệ: AMENDS -> Article 6 of Nghị định 168)
        --- Nguồn 2 ...

    Lưu ý:
      - Dedup: nếu 2 blocks có cùng citation → chỉ giữ block có score cao hơn.
      - Nếu có related_amendments: highlight để LLM chú ý văn bản đang hiệu lực.
    """
    if not blocks:
        return ""

    # ============================================================
    # 1. Dedup theo citation (giữ block score cao nhất)
    # ============================================================
    seen: dict[str, dict[str, Any]] = {}
    for b in blocks:
        citation = b.get("citation") or b.get("vector_id") or ""
        if not citation:
            continue
        if citation not in seen or seen[citation]["score"] < b["score"]:
            seen[citation] = b

    deduped = list(seen.values())

    # ============================================================
    # 2. Sắp xếp theo score giảm dần
    # ============================================================
    deduped.sort(key=lambda b: b.get("score", 0.0), reverse=True)

    # ============================================================
    # 3. Format LLM-ready
    # ============================================================
    lines: list[str] = []
    for i, b in enumerate(deduped, start=1):
        score = b.get("score", 0.0)
        header = f"--- Nguồn {i} (độ tương đồng: {score:.3f}) ---"
        body = b.get("context_block") or ""
        lines.append(header)
        if body:
            lines.append(body)
        # Highlight quan hệ nếu có
        rels = b.get("related_amendments") or []
        if rels:
            rel_text = "; ".join(
                f"{r.get('type')} -> {r.get('target_label','')} {r.get('target_number','')}"
                + (f" ({r.get('reason')})" if r.get("reason") else "")
                for r in rels[:3]
            )
            lines.append(f"[Quan hệ: {rel_text}]")
        # Highlight trạng thái nếu không active (giúp LLM cảnh báo)
        if b.get("is_active") is False:
            warning_bits = []
            status = b.get("effective_to")
            if status:
                warning_bits.append(f"hết hiệu lực {status}")
            else:
                warning_bits.append("hết hiệu lực")
            lines.append(f"[⚠️ Văn bản này có thể đã {' / '.join(warning_bits)}]")
        lines.append("")

    return "\n".join(lines).strip()


def build_sources_for_response(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Convert list blocks (B4) thành list SourceItem-serializable dicts.

    Dedup theo citation để FE không hiển thị trùng.
    """
    seen: dict[str, dict[str, Any]] = {}
    for b in blocks:
        citation = b.get("citation") or b.get("vector_id") or ""
        if not citation:
            continue
        if citation not in seen or seen[citation]["score"] < b["score"]:
            seen[citation] = {
                "citation": citation,
                "score": round(float(b.get("score", 0.0)), 4),
                "context_block": b.get("context_block") or "",
                "law_document_type": b.get("law_document_type", ""),
                "law_document_number": b.get("law_document_number", ""),
                "law_title": b.get("law_title", ""),
                "law_date_enacted": b.get("law_date_enacted", ""),
                "law_date_effective": b.get("law_date_effective", ""),
                "law_issuing_authority": b.get("law_issuing_authority", ""),
                "chapter_number": b.get("chapter_number", ""),
                "chapter_title": b.get("chapter_title", ""),
                "article_number": b.get("article_number", ""),
                "article_title": b.get("article_title", ""),
                "clause_number": b.get("clause_number", ""),
                "related_amendments": b.get("related_amendments", []),
            }

    items = list(seen.values())
    items.sort(key=lambda x: x["score"], reverse=True)
    return items


def build_sources_from_legal_context(legal_context: LegalContext) -> list[dict[str, Any]]:
    """
    Build `sources[]` từ LegalContext.evidence — THỨ TỰ KHỚP 1-1 với
    chỉ số `[N]` mà B6 gắn vào từng evidence trong context.

    BUG FIX (minh bạch): trước đây `sources[]` được build từ
    `retrieved_blocks` (dedup theo citation) trong khi `[N]` trong context
    đánh số theo `legal_context.evidence` (dedup theo stable_id) → hai thứ
    tự KHÁC NHAU → citation chip `[2]` ở frontend trỏ sang nguồn sai.

    Cách sửa: sources lấy trực tiếp từ evidence, cùng thứ tự, cùng bộ
    đánh số.
    """
    sources: list[dict[str, Any]] = []
    for ev in legal_context.evidence:
        meta = ev.metadata or {}
        citation = (
            meta.get("citation")
            or meta.get("vector_id")
            or ""
        )
        sources.append({
            "citation": citation,
            "score": round(float(ev.scores.final_score), 4),
            "context_block": ev.context_block or "",
            "law_document_type": meta.get("law_document_type", ""),
            "law_document_number": meta.get("law_document_number", ""),
            "law_title": meta.get("law_title", ""),
            "law_date_enacted": meta.get("law_date_enacted", ""),
            "law_date_effective": meta.get("law_date_effective", ""),
            "law_issuing_authority": meta.get("law_issuing_authority", ""),
            "chapter_number": meta.get("chapter_number", ""),
            "chapter_title": meta.get("chapter_title", ""),
            "article_number": meta.get("article_number", ""),
            "article_title": meta.get("article_title", ""),
            "clause_number": meta.get("clause_number", ""),
            "related_amendments": ev.amendments or [],
        })
    return sources


# ============================================================
# NEW: BUILD LEGAL CONTEXT (B5 official contract, v2 — policy + history)
# ============================================================
def build_legal_context(
    *,
    question: str,
    cleaned: dict[str, Any],
    retrieved_blocks: list[dict[str, Any]],
    retrieval_query: str | None = None,
    max_evidence: int = 10,
) -> LegalContext:
    """Build LegalContext (B5 official output) từ:
        - `question`              : raw user query (từ B1)
        - `cleaned`               : B2 output (cleaned_query, intent, retrieval_policy,
                                     resolved_query, history_dependent, missing_facts)
        - `retrieved_blocks`      : B4 output (list[dict], có thêm is_active,
                                     expansion_kind, expanded_from)
        - `retrieval_query`       : B3 enriched query (mặc định = cleaned_query + terms)
        - `max_evidence`          : cap số evidence cho B6 context window

    Returns:
        LegalContext (Pydantic). Gồm:
            - request     (echo từ B2/B3 + retrieval_policy + history fields)
            - evidence[]  (structured source of truth + status + expansion fields)
            - hierarchy   (group theo Document→Chapter→Article→Clause + expansion markers)
            - formatted_context (LLM-ready string, reuse build_context_for_llm)
            - citations[] (1-1 với evidence, có FK evidence_id)
            - stats       (cho B7 + debug, bao gồm retrieval_policy echo)

    Lưu ý:
        - Hàm này KHÔNG gọi LLM, KHÔNG retrieval.
        - `formatted_context` reuse `build_context_for_llm()` cũ để
          KHÔNG phá vỡ format mà B6 đã test.
        - `evidence` và `citations` derive từ B4 block + dedup theo stable_id.
    """
    # ===== Build RequestInfo (đã có policy + history_dependent) =====
    key_terms = list(cleaned.get("key_legal_terms") or [])
    resolved_q = str(
        cleaned.get("resolved_query")
        or cleaned.get("cleaned_query")
        or question
        or ""
    )
    normalized = str(cleaned.get("cleaned_query") or resolved_q or question or "")
    if retrieval_query is None:
        if key_terms:
            retrieval_query = f"{normalized}\nThuật ngữ: {' '.join(key_terms[:5])}"
        else:
            retrieval_query = normalized

    # Policy + history fields (mặc định rỗng nếu B2 không truyền)
    retrieval_policy = cleaned.get("retrieval_policy") or {}
    history_dependent = bool(cleaned.get("history_dependent", False))

    request = RequestInfo(
        original_query=str(question or ""),
        normalized_query=normalized,
        retrieval_query=retrieval_query,
        language="vi",
        intent=str(cleaned.get("intent") or "general_info"),
        legal_domain=str(cleaned.get("legal_domain") or ""),
        key_terms=key_terms,
        resolved_query=resolved_q,
        history_dependent=history_dependent,
        retrieval_policy=retrieval_policy,
    )

    # Reuse existing formatter để B6 không phải đổi
    formatted_context = build_context_for_llm(retrieved_blocks)

    builder = LegalContextBuilder(max_evidence=max_evidence)
    return builder.build(
        request=request,
        retrieved_blocks=retrieved_blocks,
        formatted_context=formatted_context,
    )
