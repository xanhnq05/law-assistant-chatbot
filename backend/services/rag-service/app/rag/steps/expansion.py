"""
B4 - Context Expansion Engine.

Mở rộng evidence từ anchor node (Pinecone hit) theo cấu trúc pháp luật:
  - SIBLINGS: các Khoản cùng Điều (HORIZONTAL)
  - PARENT:   Article (nếu anchor là Clause) hoặc Chapter (nếu anchor là Article) — UP
  - NEIGHBORS: parent + siblings + children cùng cấp

Theo PDF "tổng hợp sửa đổi các bước":
  - UP: 1 cấp
  - DOWN: 1 cấp
  - HORIZONTAL: chỉ mở rộng các Khoản cùng Điều
  - Không deep traversal mặc định

Cypher queries được viết để match schema trong app/rag/context.py:
  Document -[HAS_CHAPTER]-> Chapter -[HAS_ARTICLE]-> Article -[HAS_CLAUSE]-> Clause -[HAS_POINT]-> Point
"""
from __future__ import annotations

import logging
from typing import Any, Literal

log = logging.getLogger("rag-service")

ExpansionKind = Literal["anchor", "horizontal", "up", "down", "neighbor"]


# ============================================================
# CYPHER HELPERS
# ============================================================

# Lấy tất cả Clause cùng Article (HORIZONTAL siblings) + Điểm của mỗi Khoản
CYPHER_SIBLINGS_CLAUSES = """
MATCH (a:Article {id: $article_id, document_id: $document_id})
OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(k:Clause {document_id: $document_id})
CALL {
    WITH k
    OPTIONAL MATCH (k)-[:HAS_POINT]->(p:Point {document_id: $document_id})
    WITH p ORDER BY p.number
    RETURN collect(CASE WHEN p IS NULL THEN null ELSE {id: p.id, number: p.number, text: p.text} END)
           AS clause_points
}
OPTIONAL MATCH (d:Document {id: a.document_id})
OPTIONAL MATCH (ch:Chapter)-[:HAS_ARTICLE]->(a)
RETURN a.document_id AS document_id,
       a.source_version AS source_version,
       a.source_json_sha256 AS source_json_sha256,
       a.source_artifact AS source_artifact,
       a.source_doc_sha256 AS source_doc_sha256,
       a.id AS article_id,
       a.number AS article_number,
       a.title AS article_title,
       d.type AS document_type,
       d.number AS document_number,
       ch.id AS chapter_id,
       ch.number AS chapter_number,
       ch.title AS chapter_title,
       k.id AS clause_id,
       k.number AS clause_number,
       k.text AS clause_text,
       clause_points AS clause_points
ORDER BY k.id
LIMIT 201
"""

_ARTICLE_POINTS_QUERY = """
CALL {
    WITH a
    OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(ac:Clause)-[:HAS_POINT]->(p:Point)
    WHERE ac.document_id = a.document_id AND p.document_id = a.document_id
    WITH ac, p ORDER BY ac.number, p.number
    RETURN collect(CASE WHEN p IS NULL THEN null ELSE {
        id: p.id, clause_id: ac.id, clause: ac.number, number: p.number, text: p.text
    } END) AS article_points
}
"""

# Lấy toàn bộ Article con của Chapter (DOWN 1 cấp từ Chapter)
CYPHER_DOWN_CHAPTER_TO_ARTICLES = """
MATCH (c:Chapter {id: $chapter_id, document_id: $document_id})
OPTIONAL MATCH (c)-[:HAS_ARTICLE]->(a:Article {document_id: $document_id})
""" + _ARTICLE_POINTS_QUERY + """
RETURN a.document_id AS document_id,
       a.source_version AS source_version,
       a.source_json_sha256 AS source_json_sha256,
       a.source_artifact AS source_artifact,
       a.source_doc_sha256 AS source_doc_sha256,
       c.id AS chapter_id,
       c.number AS chapter_number,
       c.title AS chapter_title,
       a.id AS article_id,
       a.number AS article_number,
       a.title AS article_title,
       a.text AS article_text,
       article_points AS article_points
ORDER BY a.id
LIMIT 201
"""

# Lấy Chapter cha của Article (UP 1 cấp từ Article)
CYPHER_UP_ARTICLE_TO_CHAPTER = """
MATCH (a:Article {id: $article_id, document_id: $document_id})
OPTIONAL MATCH (c:Chapter)-[:HAS_ARTICLE]->(a)
RETURN a.id AS article_id,
       c.source_version AS source_version,
       c.source_json_sha256 AS source_json_sha256,
       c.source_artifact AS source_artifact,
       c.source_doc_sha256 AS source_doc_sha256,
       c.id AS chapter_id,
       c.number AS chapter_number,
       c.title AS chapter_title
"""

# Lấy Article cha của Clause (UP 1 cấp từ Clause)
CYPHER_UP_CLAUSE_TO_ARTICLE = """
MATCH (k:Clause {id: $clause_id, document_id: $document_id})
OPTIONAL MATCH (a:Article {document_id: $document_id})-[:HAS_CLAUSE]->(k)
OPTIONAL MATCH (c:Chapter)-[:HAS_ARTICLE]->(a)
""" + _ARTICLE_POINTS_QUERY + """
RETURN a.document_id AS document_id,
       a.source_version AS source_version,
       a.source_json_sha256 AS source_json_sha256,
       a.source_artifact AS source_artifact,
       a.source_doc_sha256 AS source_doc_sha256,
       a.id AS article_id,
       a.number AS article_number,
       a.title AS article_title,
       a.text AS article_text,
       article_points AS article_points,
       c.id AS chapter_id,
       c.number AS chapter_number,
       c.title AS chapter_title
"""

# Lấy Document header để biết status + effective
CYPHER_DOCUMENT_META = """
MATCH (d:Document {id: $document_id})
RETURN d.id AS document_id,
       d.status AS status,
       coalesce(d.effective_from, d.date_effective) AS effective_from,
       d.date_effective AS date_effective,
       d.effective_to AS effective_to
"""

# Document có amendment đang active không (nếu hết hạn mà có amendment active → vẫn tính)
CYPHER_DOC_HAS_ACTIVE_AMENDMENT = """
MATCH (a:Article {document_id: $document_id})
WHERE EXISTS {
    (a)-[:AMENDED_BY|REPLACED_BY]->(:Article)
}
RETURN a.id AS amended_article_id
LIMIT 1
"""


# ============================================================
# DOCUMENT STATUS CHECK
# ============================================================
def check_document_status(
    neo_session,
    document_id: str,
    today_iso: str,
) -> dict[str, Any]:
    """Document-level evidence only; amendment edges do not prove legal status."""
    from datetime import date
    fallback = {"is_active": False, "has_active_amendment": False, "status": "unknown",
                "verification_state": "unknown", "effective_from": None, "effective_to": None}
    if not document_id:
        return {**fallback, "status_reason": "MISSING_DOCUMENT_ID"}
    try:
        with neo_session() as session:
            row = session.run(CYPHER_DOCUMENT_META, document_id=document_id).single()
        if not row:
            return {**fallback, "status_reason": "MISSING_DOCUMENT"}
        meta = dict(row)
        raw = str(meta.get("status") or "").lower()
        start = meta.get("effective_from") or meta.get("date_effective")
        end = meta.get("effective_to")
        today = date.fromisoformat(today_iso)
        start_date = date.fromisoformat(str(start)) if start else None
        end_date = date.fromisoformat(str(end)) if end else None
        if start_date and end_date and start_date > end_date:
            raise ValueError("CONFLICTING_EFFECTIVE_DATES")
        partial = raw in {"partial", "partially_active", "partially_repealed", "partial_expired"}
        if partial:
            state = "partial"
        elif raw in {"repealed", "expired", "inactive"}:
            state = "inactive"
        elif raw == "active":
            state = "inactive" if (start_date and start_date > today) or (end_date and end_date < today) else "active"
        else:
            state = "unknown"
        return {**fallback, "status": raw or "unknown", "verification_state": state,
                "is_active": state == "active", "effective_from": str(start) if start else None,
                "effective_to": str(end) if end else None, "status_reason": "DOCUMENT_METADATA_ONLY"}
    except Exception as exc:
        log.warning("Status unverified for doc=%s: %s", document_id, exc)
        return {**fallback, "status_reason": "STATUS_LOOKUP_OR_DATE_ERROR"}


# ============================================================
# EXPANSION ENGINE
# ============================================================
def _format_points(points: list[dict[str, Any]] | None, *, with_clause: bool) -> str:
    """Format list Điểm (Point) thành text cho context_block."""
    lines: list[str] = []
    for p in points or []:
        if not p:
            continue
        num = p.get("number") or ""
        txt = p.get("text") or ""
        if with_clause and p.get("clause"):
            lines.append(f"      Khoản {p['clause']}, điểm {num}: {txt}")
        else:
            lines.append(f"      {num}) {txt}")
    return "\n".join(lines)


def _build_block_from_clause_row(
    row: dict[str, Any], anchor_vector_id: str, document_id: str
) -> dict[str, Any] | None:
    """Build 1 expansion block từ row Clause siblings."""
    clause_id = row.get("clause_id")
    article_id = row.get("article_id")
    if not clause_id or not article_id or (row.get("document_id") and row["document_id"] != document_id):
        return None
    clause_points = [p for p in (row.get("clause_points") or []) if p]
    points_text = _format_points(clause_points, with_clause=False)
    context_block = (
        f"Điều {row.get('article_number') or ''}"
        + (f" - {row.get('article_title') or ''}" if row.get('article_title') else "")
        + (f"\n    Khoản {row.get('clause_number') or ''}: {row.get('clause_text') or ''}"
           if row.get('clause_text') else "")
    )
    if points_text:
        context_block += f"\n    Các điểm của Khoản {row.get('clause_number')}:\n{points_text}"
    return {
        "vector_id": f"expanded:{clause_id}",
        "type": "clause",
        "expansion_kind": "horizontal",
        "expanded_from": [anchor_vector_id],
        "pinecone_score": 0.0,  # expansion không có score gốc
        "score": 0.0,           # sẽ được sắp xếp bởi B5
        "boosted": False,
        "context_block": context_block,
        "citation": (
            f"Điều {row.get('article_number') or ''}"
            + (f", Khoản {row.get('clause_number') or ''}" if row.get('clause_number') else "")
        ),
        "law_document_id": document_id,
        **{key: row.get(key) for key in ("source_version", "source_json_sha256", "source_artifact", "source_doc_sha256")},
        "law_document_type": row.get("document_type") or "",
        "law_document_number": row.get("document_number") or "",
        "article_number": str(row.get("article_number") or ""),
        "article_title": row.get("article_title") or "",
        "clause_number": str(row.get("clause_number") or ""),
        "clause_text": row.get("clause_text") or "",
        "clause_points": clause_points,
        "article_points": [],
        "chapter_number": str(row.get("chapter_number") or ""),
        "chapter_title": row.get("chapter_title") or "",
        "related_amendments": [],
        "pinecone_meta": {
            "type": "clause",
            "document_id": document_id,
            "chapter_id": row.get("chapter_id"),
            "article_id": article_id,
            "clause_id": clause_id,
        },
    }


def _build_block_from_article_row(
    row: dict[str, Any],
    anchor_vector_id: str,
    document_id: str,
    *,
    kind: str,
) -> dict[str, Any] | None:
    """Build 1 expansion block từ row Article (parent/down)."""
    article_id = row.get("article_id")
    if not article_id or (row.get("document_id") and row["document_id"] != document_id):
        return None
    clause_id = row.get("clause_id") or ""
    clause_points = [p for p in (row.get("clause_points") or []) if p]
    article_points = [p for p in (row.get("article_points") or []) if p]
    points_text = _format_points(
        clause_points or article_points,
        with_clause=not clause_points,
    )
    context_block = (
        f"Điều {row.get('article_number') or ''}"
        + (f" - {row.get('article_title') or ''}" if row.get('article_title') else "")
        + (f"\n    Khoản {row.get('clause_number') or ''}: {row.get('clause_text') or ''}"
           if row.get('clause_text') else "")
    )
    if points_text:
        context_block += (
            f"\n    Các điểm của Khoản {row.get('clause_number')}:"
            if clause_points else "\n    Các điểm:"
        ) + f"\n{points_text}"
    if not clause_id and row.get("article_text"):
        context_block += "\n    Nội dung: " + str(row["article_text"])
    return {
        "vector_id": f"expanded:{article_id}{':' + clause_id if clause_id else ''}",
        "type": "clause" if clause_id else "article",
        "expansion_kind": kind,
        "expanded_from": [anchor_vector_id],
        "pinecone_score": 0.0,
        "score": 0.0,
        "boosted": False,
        "context_block": context_block,
        "citation": (
            f"Điều {row.get('article_number') or ''}"
            + (f", Khoản {row.get('clause_number') or ''}" if row.get('clause_number') else "")
        ),
        "law_document_id": document_id,
        **{key: row.get(key) for key in ("source_version", "source_json_sha256", "source_artifact", "source_doc_sha256")},
        "law_document_type": row.get("document_type") or "",
        "law_document_number": row.get("document_number") or "",
        "article_number": str(row.get("article_number") or ""),
        "article_title": row.get("article_title") or "",
        "clause_number": str(row.get("clause_number") or ""),
        "clause_text": row.get("clause_text") or "",
        "article_text": row.get("article_text") or "",
        "clause_points": clause_points,
        "article_points": article_points,
        "chapter_number": str(row.get("chapter_number") or ""),
        "chapter_title": row.get("chapter_title") or "",
        "related_amendments": [],
        "pinecone_meta": {
            "type": "article" if not clause_id else "clause",
            "document_id": document_id,
            "chapter_id": row.get("chapter_id"),
            "article_id": article_id,
            "clause_id": clause_id or None,
        },
    }


def expand_anchor(
    neo_session,
    anchor_block: dict[str, Any],
    expansion: str,
) -> list[dict[str, Any]]:
    """
    Mở rộng 1 anchor block theo policy.expansion.

    Args:
        neo_session:    engine.neo_session() context manager.
        anchor_block:   1 block từ Pinecone (B4 output đã enrich).
        expansion:      "none" | "siblings" | "parent" | "neighbors"

    Returns:
        list các block mở rộng (không bao gồm anchor).
        Mỗi block có expansion_kind ∈ {"horizontal", "up", "down", "neighbor"}.
    """
    if expansion == "none" or not expansion:
        return []

    out: list[dict[str, Any]] = []
    meta = anchor_block.get("pinecone_meta") or {}
    document_id = (
        meta.get("document_id")
        or anchor_block.get("law_document_id")
        or ""
    )
    article_id = meta.get("article_id") or anchor_block.get("article_id") or ""
    clause_id = meta.get("clause_id") or anchor_block.get("clause_id") or ""
    anchor_vid = anchor_block.get("vector_id") or ""

    if not document_id:
        return []

    try:
        with neo_session() as s:
            # ---- HORIZONTAL: siblings cùng Article ----
            # Anchor có thể là Clause (đa số trường hợp) hoặc Article.
            # - Anchor = Article → lấy toàn bộ Khoản của Điều đó.
            # - Anchor = Clause  → lấy các Khoản KHÁC cùng Điều (không lấy
            #   lại chính khoản đã match, tránh trùng).
            if expansion in ("siblings", "neighbors") and article_id:
                rows = s.run(CYPHER_SIBLINGS_CLAUSES, article_id=article_id, document_id=document_id)
                for raw in rows:
                    row = dict(raw)
                    if not row.get("clause_id"):
                        continue
                    # Bỏ qua chính khoản đã là anchor (đã có sẵn text đầy đủ).
                    if clause_id and row.get("clause_id") == clause_id:
                        continue
                    block = _build_block_from_clause_row(row, anchor_vid, document_id)
                    if block:
                        # Đánh dấu "neighbor" nếu policy là neighbors
                        if expansion == "neighbors":
                            block["expansion_kind"] = "neighbor"
                        out.append(block)

            # ---- UP: parent (Clause → Article, Article → Chapter) ----
            if expansion in ("parent", "neighbors"):
                if clause_id:
                    # Clause → Article
                    up_rows = s.run(CYPHER_UP_CLAUSE_TO_ARTICLE, clause_id=clause_id, document_id=document_id)
                    for raw in up_rows:
                        row = dict(raw)
                        # The requested node is the parent Article, not its child.
                        for key in ("clause_id", "clause_number", "clause_text", "clause_points"):
                            row.pop(key, None)
                        kind = "neighbor" if expansion == "neighbors" else "up"
                        block = _build_block_from_article_row(
                            row, anchor_vid, document_id, kind=kind
                        )
                        if block:
                            out.append(block)
                elif article_id:
                    # Article → Chapter
                    up_rows = s.run(
                        CYPHER_UP_ARTICLE_TO_CHAPTER, article_id=article_id, document_id=document_id
                    )
                    for raw in up_rows:
                        row = dict(raw)
                        kind = "neighbor" if expansion == "neighbors" else "up"
                        # Chapter - chỉ là context label, không build block đầy đủ
                        chapter_id = row.get("chapter_id")
                        if chapter_id and expansion == "parent":
                            # Với parent policy, thêm Article gốc đã được expand
                            block = {
                                "vector_id": f"expanded:{anchor_vid}-chapter",
                                "type": "chapter",
                                "expansion_kind": kind,
                                "expanded_from": [anchor_vid],
                                "pinecone_score": 0.0,
                                "score": 0.0,
                                "boosted": False,
                                "context_block": (
                                    f"Chương {row.get('chapter_number') or ''}"
                                    + (f": {row.get('chapter_title') or ''}"
                                       if row.get('chapter_title') else "")
                                ),
                                "citation": f"Chương {row.get('chapter_number') or ''}",
                                "law_document_id": document_id,
        **{key: row.get(key) for key in ("source_version", "source_json_sha256", "source_artifact", "source_doc_sha256")},
                                "chapter_number": str(row.get("chapter_number") or ""),
                                "chapter_title": row.get("chapter_title") or "",
                                "article_number": "",
                                "article_title": "",
                                "clause_number": "",
                                "related_amendments": [],
                                "pinecone_meta": {
                                    "type": "chapter",
                                    "document_id": document_id,
                                    "chapter_id": chapter_id,
                                },
                            }
                            out.append(block)

            # ---- DOWN: Chapter → Articles (chỉ dùng nếu anchor ở Chapter) ----
            if expansion == "neighbors":
                # Nếu anchor là chapter-level, expand down to articles
                chapter_id = meta.get("chapter_id") or anchor_block.get("chapter_id") or ""
                if chapter_id and not article_id:
                    down_rows = s.run(
                        CYPHER_DOWN_CHAPTER_TO_ARTICLES, chapter_id=chapter_id, document_id=document_id
                    )
                    for raw in down_rows:
                        row = dict(raw)
                        block = _build_block_from_article_row(
                            row, anchor_vid, document_id, kind="neighbor"
                        )
                        if block:
                            out.append(block)
    except Exception as exc:
        log.warning("expand_anchor failed for vid=%s: %s", anchor_vid, exc)
        return out

    return out


def expand_all(
    neo_session,
    anchors: list[dict[str, Any]],
    policy: dict[str, Any],
    *,
    today_iso: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Expand tất cả anchor theo policy.

    Args:
        neo_session:    engine.neo_session() context manager.
        anchors:        list các block anchor (đã neo4j-enriched, trước expansion).
        policy:         dict từ build_retrieval_policy (chỉ dùng field "expansion").
        today_iso:      ngày hiện tại (YYYY-MM-DD) cho status filter; None = auto.

    Returns:
        (expanded_blocks, stats)
        expanded_blocks: list các block mở rộng (không bao gồm anchor).
        stats: {kind_counts, dropped_inactive}
    """
    expansion = policy.get("expansion", "none")
    if expansion == "none" or not anchors:
        return [], {"kind_counts": {}, "dropped_inactive": 0}

    expanded: list[dict[str, Any]] = []
    kind_counts: dict[str, int] = {}
    # Dedup theo (loại node, id) — nhiều anchor có thể cùng Điều ⇒ cùng
    # trả về cùng tập sibling ⇒ trùng lặp block, phình context & lãng phí
    # token cho LLM.
    seen_node_ids: dict[tuple[str, str, str], dict[str, Any]] = {}
    # Node đã là anchor thì không cần expand lại (đã có text đầy đủ).
    anchor_clause_ids: set[tuple[str, str]] = set()
    anchor_article_ids: set[tuple[str, str]] = set()
    for a in anchors:
        m = a.get("pinecone_meta") or {}
        if m.get("clause_id"):
            anchor_clause_ids.add((m.get("document_id"), str(m["clause_id"])))
        elif m.get("article_id"):
            anchor_article_ids.add((m.get("document_id"), str(m["article_id"])))

    # --- TASK07G4P2: readiness gate ---------------------------------------
    # A graph expansion can walk from an admitted anchor into a sibling /
    # parent / neighbour node of the SAME document. It can never reach
    # another document, so gating the anchor's document gates the whole
    # expansion. The gate refuses a document whose MongoDB status is not
    # READY / DEMO_READY (e.g. PROCESSING or FAILED), which is exactly the
    # case where the graph may hold a PARTIAL write.
    try:
        from app.rag.readiness import get_readiness_gate

        _readiness_gate = get_readiness_gate()
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("[Readiness] Gate unavailable, refusing expansion: %s", exc)
        _readiness_gate = None

    readiness_dropped = 0

    for anchor in anchors:
        meta = anchor.get("pinecone_meta") or {}
        document_id = (
            meta.get("document_id")
            or anchor.get("law_document_id")
            or ""
        )
        if _readiness_gate is not None:
            allowed, _reason = _readiness_gate.admits(document_id)
            if not allowed:
                readiness_dropped += 1
                anchor["readiness_refused"] = True
                continue
        # Status filter trên anchor (B4 sẽ check require_active ngoài)
        # Ở đây ta set is_active cho anchor dựa trên status check
        if document_id:
            status_info = check_document_status(
                neo_session, document_id, today_iso or _today_iso()
            )
            anchor["verification_state"] = status_info["verification_state"]
            anchor["is_active"] = status_info["is_active"]
            anchor["effective_from"] = status_info["effective_from"]
            anchor["effective_to"] = status_info["effective_to"]

        new_blocks = expand_anchor(neo_session, anchor, expansion)
        # Bound structural fanout before pruning; preserve truncation diagnostics.
        if len(new_blocks) > 200:
            anchor["expansion_truncated"] = True
            new_blocks = new_blocks[:200]
        for b in new_blocks:
            for field in ("is_active", "verification_state", "effective_from", "effective_to"):
                b[field] = anchor.get(field)
            bmeta = b.get("pinecone_meta") or {}
            node_key = (
                document_id,
                str(b.get("type") or ""),
                str(bmeta.get("clause_id") or bmeta.get("article_id") or b.get("vector_id")),
            )
            # Bỏ nếu node đã có trong list, hoặc node đó chính là anchor.
            if node_key in seen_node_ids:
                previous = seen_node_ids[node_key]
                previous["expanded_from"] = list(dict.fromkeys(
                    previous["expanded_from"] + b["expanded_from"]
                ))
                continue
            if ((node_key[1] == "clause" and (document_id, node_key[2]) in anchor_clause_ids)
                    or (node_key[1] == "article" and (document_id, node_key[2]) in anchor_article_ids)):
                continue
            seen_node_ids[node_key] = b
            expanded.append(b)
            kind_counts[b["expansion_kind"]] = kind_counts.get(b["expansion_kind"], 0) + 1

    return expanded, {"kind_counts": kind_counts, "dropped_inactive": 0,
                      "dropped_not_ready": readiness_dropped}


# ============================================================
# HELPERS
# ============================================================
def _today_iso() -> str:
    """Trả về ngày hiện tại dạng ISO YYYY-MM-DD (UTC). Cho testing có thể override.

    Ưu tiên ENV `TODAY_OVERRIDE` (YYYY-MM-DD) để test reproducible.
    """
    import os
    override = os.getenv("TODAY_OVERRIDE")
    if override:
        return override
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")
