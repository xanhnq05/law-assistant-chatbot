"""Offline structural/metadata checks, independent of storage and indexing."""
from __future__ import annotations

import re
import unicodedata
from typing import Any


class DocumentIntegrityError(ValueError):
    """Ambiguous source data must be reviewed instead of silently rewritten."""

    def __init__(self, message: str, *, duplicates: list[dict] | None = None):
        super().__init__(message)
        self.duplicates = duplicates or []


def validate_document_integrity(doc: dict[str, Any]) -> None:
    """Check global node IDs and actual hierarchy ownership, including sections.

    A repeated ID is ambiguous even if both texts match: it may be a repeated
    extraction or a distinct quoted provision. Neither is silently deduplicated.
    """
    seen: dict[str, tuple[str, dict]] = {}
    duplicates: list[dict] = []
    doc_id = (doc.get("document") or {}).get("id")

    def check(node: dict, path: str, **parents: Any) -> None:
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id.strip():
            raise DocumentIntegrityError(f"INVALID_ID at {path}")
        if node_id in seen:
            first_path, first_node = seen[node_id]
            duplicates.append({"id": node_id, "first_path": first_path,
                               "second_path": path, "different_content": first_node != node})
        else:
            seen[node_id] = (path, node)
        for key, expected in parents.items():
            if node.get(key) != expected:
                raise DocumentIntegrityError(
                    f"PARENT_MISMATCH at {path}.{key}: expected {expected!r}, got {node.get(key)!r}"
                )

    def check_articles(items: list, path: str, chapter_id: str, section_id: str | None) -> None:
        for index, article in enumerate(items):
            article_path = f"{path}[{index}]"
            check(article, article_path, document_id=doc_id, chapter_id=chapter_id, section_id=section_id)
            for clause_index, clause in enumerate(article.get("clauses") or []):
                clause_path = f"{article_path}.clauses[{clause_index}]"
                check(clause, clause_path, document_id=doc_id, article_id=article["id"])
                for point_index, point in enumerate(clause.get("points") or []):
                    check(point, f"{clause_path}.points[{point_index}]",
                          document_id=doc_id, clause_id=clause["id"])

    check(doc.get("document") or {}, "document")
    for index, chapter in enumerate(doc.get("chapters") or []):
        path = f"chapters[{index}]"
        check(chapter, path, document_id=doc_id)
        check_articles(chapter.get("articles") or [], f"{path}.articles", chapter["id"], None)
        for section_index, section in enumerate(chapter.get("sections") or []):
            section_path = f"{path}.sections[{section_index}]"
            check(section, section_path, document_id=doc_id, chapter_id=chapter["id"])
            check_articles(section.get("articles") or [], f"{section_path}.articles",
                           chapter["id"], section["id"])
    if duplicates:
        details = "; ".join(f"{d['id']!r} at {d['first_path']} and {d['second_path']}" for d in duplicates)
        raise DocumentIntegrityError(f"DUPLICATE_ID: {details}; source review required", duplicates=duplicates)


def validate_metadata_consistency(extracted: dict[str, Any], supplied: dict[str, Any]) -> None:
    """Reject conflicting explicit metadata; missing extraction proves nothing.

    Only Unicode/whitespace/case presentation is normalized for document numbers.
    No legal suffix substitutions, dates, or amendment targets are inferred.
    """
    conflicts = []
    for key in ("number", "date_enacted", "date_effective"):
        source_value, form_value = extracted.get(key), supplied.get(key)
        if source_value in (None, "") or form_value in (None, ""):
            continue
        left, right = str(source_value).strip(), str(form_value).strip()
        if key == "number":
            left = re.sub(r"\s+", "", unicodedata.normalize("NFC", left)).casefold()
            right = re.sub(r"\s+", "", unicodedata.normalize("NFC", right)).casefold()
        if left != right:
            conflicts.append(f"{key}: extracted={source_value!r}, form={form_value!r}")
    if conflicts:
        raise DocumentIntegrityError("METADATA_CONFLICT: " + "; ".join(conflicts) + "; source review required")
