"""
Context formatting & citation helpers.

Hai hàm chính:
    - build_llm_context(): Neo4j row -> block text đưa cho LLM
    - build_citation():    Citation ngắn gọn (vd: "Nghị định 168/2024/NĐ-CP - Điều 6, Khoản 4")
"""
from __future__ import annotations

from typing import Any


# ============================================================
# LIMITS
# ============================================================
# Existing Article presentation budget. Keep the original bound; callers must
# expose the loss instead of claiming this display string is full legal text.
MAX_ARTICLE_TEXT_CHARS = 4000


# ============================================================
# NEO4J CONTEXT QUERY (B4 - Hybrid Retrieval)
# ============================================================
# Trả về document-level + chapter + article + clause + relationships.
# Tận dụng OPTIONAL MATCH để luôn có document header dù cấp sâu hơn thiếu.
# ============================================================
# NEO4J CONTEXT BATCH QUERY (P0 - 1 round-trip duy nhất)
# ============================================================
# Input: list các match với (vector_id, document_id, chapter_id, article_id, clause_id)
# Output: list các row (mỗi row ứng với 1 match), có cùng shape với NEO4J_CONTEXT_QUERY
# nhưng thêm field `vector_id` để map kết quả.
#
# Hiệu năng: 1 round-trip cho N match, thay vì N round-trips.
NEO4J_CONTEXT_BATCH_QUERY = """
UNWIND $matches AS m
MATCH (d:Document {id: m.document_id})
MATCH (a:Article {id: m.article_id, document_id: m.document_id})
OPTIONAL MATCH (c:Chapter {document_id: m.document_id})-[:HAS_ARTICLE]->(a)
WHERE m.chapter_id IS NULL OR c.id = m.chapter_id
OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(k:Clause {id: m.clause_id, document_id: m.document_id})
CALL {
    WITH a
    OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(ac:Clause)
    WHERE ac.document_id = a.document_id
    WITH ac ORDER BY ac.number, ac.id
    RETURN collect(CASE WHEN ac IS NULL THEN null ELSE {
        id: ac.id, number: ac.number, text: ac.text
    } END) AS article_clauses
}
CALL {
    WITH a
    OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(ac:Clause)-[:HAS_POINT]->(pt:Point)
    WHERE ac.document_id = a.document_id AND pt.document_id = a.document_id
    WITH ac, pt ORDER BY ac.number, pt.number
    RETURN collect(CASE WHEN pt IS NULL THEN null ELSE {
        id: pt.id, clause_id: ac.id, clause: ac.number, number: pt.number, text: pt.text
    } END) AS article_points
}
CALL {
    WITH k
    OPTIONAL MATCH (k)-[:HAS_POINT]->(cp:Point)
    WHERE cp.document_id = k.document_id
    WITH cp ORDER BY cp.number
    RETURN collect(CASE WHEN cp IS NULL THEN null ELSE {
        id: cp.id, number: cp.number, text: cp.text
    } END) AS clause_points
}
CALL {
    WITH a, k
    MATCH (a)-[:HAS_CLAUSE|HAS_POINT*0..2]->(origin)
    WHERE origin.document_id = a.document_id
      AND (k IS NULL OR origin = a OR origin = k OR (origin:Point AND origin.clause_id = k.id))
    MATCH (origin)-[edge:AMENDS|ADDS|REPLACES|REPEALS|AMENDED_BY|ADDED_IN|REPLACED_BY|REPEALED_BY]->(related)
    WHERE related:Article OR related:Clause OR related:Point
    WITH DISTINCT origin, edge, related
    ORDER BY origin.id, type(edge), related.id
    LIMIT 201
    RETURN collect({type: type(edge), source_id: origin.id, source_label: labels(origin)[0],
        source_document_id: origin.document_id, target_id: related.id,
        target_document_id: related.document_id, target_label: labels(related)[0],
        target_number: related.number, reason: edge.reason}) AS amendment_edges
}
WITH m, d, c, a, k, clause_points, article_points, article_clauses, amendment_edges,
     [r IN amendment_edges[0..200] WHERE r.type IN ['AMENDS','ADDS','REPLACES','REPEALS']] AS fwd,
     [r IN amendment_edges[0..200] WHERE r.type IN ['AMENDED_BY','ADDED_IN','REPLACED_BY','REPEALED_BY']] AS bwd
RETURN m.vector_id          AS vector_id,
       m.pinecone_score    AS pinecone_score,
       d.id                AS document_id,
       d.number            AS document_number,
       d.title             AS document_title,
       d.type              AS document_type,
       d.issuing_authority AS document_issuing_authority,
       d.date_enacted      AS document_date_enacted,
       d.date_effective    AS document_date_effective,
       d.source_version    AS source_version,
       d.source_json_sha256 AS source_json_sha256,
       d.source_artifact   AS source_artifact,
       d.source_doc_sha256 AS source_doc_sha256,
       c.id                AS chapter_id,
       c.number            AS chapter_number,
       c.title             AS chapter_title,
       a.id                AS article_id,
       a.number            AS article_number,
       a.title             AS article_title,
       a.text              AS article_text,
       k.id                AS clause_id,
       k.number            AS clause_number,
       k.text              AS clause_text,
       clause_points       AS clause_points,
       article_points      AS article_points,
       article_clauses     AS article_clauses,
       fwd                 AS forward_amendments,
       bwd                 AS backward_amendments,
       size(amendment_edges) > 200 AS amendments_truncated
"""


NEO4J_CONTEXT_QUERY = NEO4J_CONTEXT_BATCH_QUERY.replace(
    "UNWIND $matches AS m", "WITH {document_id: $document_id, article_id: $article_id, "
    "chapter_id: $chapter_id, clause_id: $clause_id, vector_id: null, pinecone_score: null} AS m")


def _bool_or_str(v: Any) -> str:
    return "" if v is None else str(v)


# ============================================================
# BUILD CITATION
# ============================================================
def build_citation(ctx: dict[str, Any]) -> str:
    """Build a short citation string e.g. 'Nghị định 168/2024/NĐ-CP - Điều 6, Khoản 4'."""
    doc_type = ctx.get("document_type") or "Văn bản"
    doc_number = ctx.get("document_number") or ""
    citation_full = f"{doc_type} {doc_number}".strip()

    article_parts = []
    if ctx.get("article_number"):
        article_parts.append(f"Điều {ctx['article_number']}")
    if ctx.get("clause_number"):
        article_parts.append(f"Khoản {ctx['clause_number']}")

    if citation_full and article_parts:
        citation_full += " - "
    citation_full += ", ".join(article_parts)
    return citation_full


# ============================================================
# BUILD LLM CONTEXT BLOCK
# ============================================================
def build_llm_context(ctx: dict[str, Any]) -> str:
    """Format a Neo4j result row into a readable citation block cho LLM.

    Luôn bao gồm *document-level* metadata (type, number, issuer,
    enactment date) để LLM phân biệt rõ Luật vs Nghị định vs Pháp lệnh.
    """
    if not ctx:
        return ""

    parts: list[str] = []
    doc_type = ctx.get("document_type") or "Văn bản"
    doc_number = ctx.get("document_number") or ""
    doc_title = ctx.get("document_title") or ""
    authority = ctx.get("document_issuing_authority") or ""
    date_en = ctx.get("document_date_enacted") or ""
    date_eff = ctx.get("document_date_effective") or ""

    header = f"{doc_type} {doc_number}".strip() + (f" - {doc_title}" if doc_title else "")
    parts.append(header)

    meta_bits = []
    if authority:
        meta_bits.append(f"Cơ quan ban hành: {authority}")
    if date_en:
        meta_bits.append(f"Ngày ban hành: {date_en}")
    if date_eff:
        meta_bits.append(f"Ngày có hiệu lực: {date_eff}")
    if meta_bits:
        parts.append("  " + " | ".join(meta_bits))

    if ctx.get("chapter_number"):
        parts.append(f"  Chương {ctx['chapter_number']}: {ctx.get('chapter_title') or ''}")
    if ctx.get("article_number"):
        parts.append(f"  Điều {ctx['article_number']}: {ctx.get('article_title') or ''}")
        # `article_text` là TOÀN BỘ nội dung Điều (gồm mọi Khoản + Điểm).
        # Chỉ in khi block KHÔNG gắn với 1 Khoản cụ thể — nếu đã có Khoản thì
        # article_text là dữ liệu lặp lại ⇒ phình context gấp nhiều lần mà
        # không thêm thông tin cho LLM.
        if ctx.get("article_text") and not ctx.get("clause_number"):
            article_text = str(ctx["article_text"])
            if len(article_text) > MAX_ARTICLE_TEXT_CHARS:
                article_text = (
                    article_text[:MAX_ARTICLE_TEXT_CHARS].rstrip()
                    + f"\n    [... (còn {len(ctx['article_text']) - MAX_ARTICLE_TEXT_CHARS} ký tự)]"
                )
            parts.append(f"    Nội dung: {article_text}")
        if not ctx.get("clause_number"):
            article_body = str(ctx.get("article_text") or "")
            for clause in ctx.get("article_clauses") or []:
                if clause and clause.get("text") and str(clause["text"]) not in article_body:
                    parts.append(f"    Khoản {clause.get('number') or ''}: {clause['text']}")
    if ctx.get("clause_number"):
        parts.append(f"    Khoản {ctx['clause_number']}: {ctx.get('clause_text') or ''}")

    # --- Điểm (Point) ---
    # Điểm là nơi chứa MÔ TẢ HÀNH VI VI PHẠM cụ thể (mức phạt nằm ở Khoản,
    # hành vi nằm ở Điểm). Không có Điểm → LLM không biết hành vi cụ thể
    # nào bị phạt → trả lời sai hoặc thiếu.
    # Chỉ in Điểm của đúng Khoản đang match; nếu match ở cấp Điều thì in
    # Điểm của tất cả Khoản trong Điều (đã gộp theo Khoản trong query).
    clause_points = [p for p in (ctx.get("clause_points") or []) if p]
    if clause_points:
        parts.append(f"    Các điểm của Khoản {ctx.get('clause_number')}:")
        for p in clause_points:
            parts.append(f"      {p.get('number')}) {p.get('text') or ''}")
    else:
        article_points = [p for p in (ctx.get("article_points") or []) if p]
        if article_points and not ctx.get("clause_number"):
            parts.append("    Các điểm:")
            for p in article_points:
                parts.append(
                    f"      Khoản {p.get('clause')}, điểm {p.get('number')}: {p.get('text') or ''}"
                )

    # Phần relationships (B5 - Context Builder sẽ dùng để highlight quan hệ)
    amendments = (ctx.get("forward_amendments") or []) + (ctx.get("backward_amendments") or [])
    rels = [a for a in amendments if a and a.get("type") and a.get("target_id")]
    if rels:
        parts.append("  Quan hệ sửa đổi/bổ sung:")
        seen = set()
        for r in rels:
            key = (r.get("source_document_id"), r.get("source_id"), r.get("type"), r.get("target_document_id"), r.get("target_id"))
            if key in seen:
                continue
            seen.add(key)
            target_label = r.get("target_label") or ""
            target_number = r.get("target_number") or ""
            reason = r.get("reason") or ""
            parts.append(
                f"    - {r.get('type')} -> {target_label} {target_number}"
                + (f" ({reason})" if reason else "")
            )

    return "\n".join(parts)


# ============================================================
# FLATTEN AMENDMENTS (cho SourceItem)
# ============================================================
def collect_amendments(ctx: dict[str, Any]) -> list[dict[str, str]]:
    """Trả về danh sách quan hệ dạng dict ngắn cho SourceItem."""
    out: list[dict[str, str]] = []
    amendments = (ctx.get("forward_amendments") or []) + (ctx.get("backward_amendments") or [])
    seen = set()
    for r in amendments:
        if not r or not r.get("type") or not r.get("target_id"):
            continue
        key = (r.get("source_document_id"), r.get("source_id"), r.get("type"), r.get("target_document_id"), r.get("target_id"))
        if key in seen:
            continue
        seen.add(key)
        out.append({
            **{key: r[key] for key in ("source_id", "source_label", "source_document_id", "target_document_id") if key in r},
            "type": r.get("type", ""),
            "target_id": r.get("target_id", ""),
            "target_label": r.get("target_label", ""),
            "target_number": r.get("target_number", ""),
            "reason": r.get("reason", ""),
        })
    return out
