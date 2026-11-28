"""Canonical document-to-vector unit recipe, independent of storage and SDK clients."""
from typing import Any, Dict, List, Optional


def _safe(v: Optional[str]) -> str:
    return (v or "").strip() or ""


def _infer_doc_type(doc: Dict[str, Any]) -> str:
    """Đoán loại văn bản."""
    t = _safe(doc.get("type"))
    if t:
        return t
    lid = (doc.get("id") or "").upper()
    if lid.startswith("L"):
        return "Luật"
    if lid.startswith("PL"):
        return "Pháp lệnh"
    return "Văn bản"


def _build_points_blob(clause: Dict[str, Any]) -> str:
    """Gộp text của tất cả điểm thành 1 chuỗi."""
    points = clause.get("points", []) or []
    if not points:
        return ""
    return "\n".join(
        f"{p.get('number', '?')}) {_safe(p.get('text'))}"
        for p in points
    )


def _build_clause_blob(
    article: Dict[str, Any],
    clause: Dict[str, Any],
    chapter_title: str,
) -> str:
    """Build text được embed cho 1 clause vector (gộp clause + points)."""
    parts = []
    if chapter_title:
        parts.append(f"[Chương {chapter_title}]")
    parts.append(f"Điều {article.get('number', '')}. {_safe(article.get('title', ''))}")
    parts.append(f"Khoản {clause.get('number', '')}: {_safe(clause.get('text', ''))}")
    points_blob = _build_points_blob(clause)
    if points_blob:
        parts.append(f"Các điểm:\n{points_blob}")
    return "\n".join(parts).strip()


def _iter_articles(chapters: List[Dict[str, Any]]):
    """Yield (article, chapter) cho tất cả articles trong document.

    Articles có thể nằm:
      - trực tiếp trong chapter: chapter["articles"][]
      - lồng trong section:      chapter["sections"][].articles[]

    Cả 2 đều phải được index — nếu bỏ qua sections[] thì toàn bộ Điều nằm trong
    Mục/Chương II+ (vd Nghị định 168/2024: Điều 6-40) sẽ không có trong Pinecone
    → retrieval không bao giờ tìm được điều luật xử phạt.
    """
    for chapter in chapters:
        for article in chapter.get("articles", []) or []:
            yield article, chapter
        for section in chapter.get("sections", []) or []:
            for article in section.get("articles", []) or []:
                yield article, chapter


def build_units(documents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Emit Article vector + Clause vector (gộp points) cho mỗi document."""
    units: List[Dict[str, Any]] = []
    for doc in documents:
        law = doc.get("document") or {}
        doc_id = law.get("id")
        if not doc_id:
            continue
        doc_type = _infer_doc_type(law)
        doc_number = law.get("number") or ""
        issuing_authority = _safe(law.get("issuing_authority"))
        date_enacted = law.get("date_enacted") or ""

        chapters = doc.get("chapters", []) or []

        for chapter in chapters:
            chapter_id = chapter.get("id")
            chapter_title = _safe(chapter.get("title"))

            for article, owner_chapter in _iter_articles([chapter]):
                article_id = article.get("id")
                article_text = _safe(article.get("text") or article.get("content") or "")

                # --- Article unit ---
                if article.get("title") or article_text:
                    article_text_full = f"{_safe(article.get('title'))} {article_text}".strip()
                    units.append({
                        "type": "article",
                        "id": article_id,
                        "document_id": doc_id,
                        "chapter_id": chapter_id,
                        "article_id": article_id,
                        "clause_id": "",
                        "point_id": "",
                        "document_type": doc_type,
                        "document_number": doc_number,
                        "issuing_authority": issuing_authority,
                        "date_enacted": date_enacted,
                        "chapter_number": chapter.get("number"),
                        "chapter_title": chapter_title,
                        "article_number": article.get("number"),
                        "article_title": _safe(article.get("title")),
                        "clause_number": "",
                        "clause_text": "",
                        "points_text": "",
                        "text": article_text_full,
                    })

                # --- Clause units (gộp points) ---
                for clause in article.get("clauses", []) or []:
                    clause_id = clause.get("id")
                    clause_text = _safe(clause.get("text", ""))
                    if not clause_text and not any(_safe(p.get("text")) for p in clause.get("points", []) or []):
                        continue

                    points_blob = _build_points_blob(clause)
                    embed_text = _build_clause_blob(article, clause, chapter_title)

                    units.append({
                        "type": "clause",
                        "id": clause_id,
                        "document_id": doc_id,
                        "chapter_id": chapter_id,
                        "article_id": article_id,
                        "clause_id": clause_id,
                        "point_id": "",
                        "document_type": doc_type,
                        "document_number": doc_number,
                        "issuing_authority": issuing_authority,
                        "date_enacted": date_enacted,
                        "chapter_number": chapter.get("number"),
                        "chapter_title": chapter_title,
                        "article_number": article.get("number"),
                        "article_title": _safe(article.get("title")),
                        "clause_number": clause.get("number"),
                        "clause_text": clause_text,
                        "points_text": points_blob,
                        "text": embed_text,
                    })

    return units
