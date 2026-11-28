"""Detect candidates; verification and persistence are separate steps.

Source IDs come from actual parsed nodes. Target labels are unresolved references,
not claims that a target node exists. Complex instructions require review.
"""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any
from app.services.relationship_contracts import (
    article_instruction, instruction_details, node_endpoint, normalize_number,
    validate_canonical_relationship_json,
)


def detect_relationships(*, parsed_doc: dict, target_doc_id: str | None = None,
                         source_doc_id: str | None = None,
                         target_documents: dict[str, dict] | None = None,
                         allow_unscoped_default: bool = True) -> list[dict[str, Any]]:
    """Return all operative candidates, including missing/ambiguous targets.

    Optional local target JSON can map explicit document numbers to actual IDs.
    When `allow_unscoped_default=False` (multi-document scoped profile), never
    assign a default `target_doc_id` unless the instruction's own/inherited scope
    determines the target document, and do not emit redundant parent group headers
    whose child points already carry the operative instructions.
    """
    from app.services.cloud_storage.doc_id import slugify_document_id

    source_id = (parsed_doc.get("document") or {}).get("id", "")
    numbers: dict[str, list[str]] = {}
    for law_id, doc in (target_documents or {}).items():
        number = (doc.get("document") or {}).get("number")
        if number:
            numbers.setdefault(normalize_number(number), []).append(law_id)
    records = []
    for chapter in parsed_doc.get("chapters") or []:
        articles = list(chapter.get("articles") or [])
        articles.extend(a for s in chapter.get("sections") or [] for a in s.get("articles") or [])
        for article in articles:
            base = article_instruction(article)
            units = []
            for clause in article.get("clauses") or []:
                details = instruction_details(clause.get("text") or "", base)
                point_units = []
                for point in clause.get("points") or []:
                    point_details = instruction_details(point.get("text") or "", details if details["operation"] else base)
                    if point_details["operation"]:
                        point_units.append((clause, point, point_details))
                if details["operation"]:
                    if point_units:
                        if not allow_unscoped_default:
                            units.extend(point_units)
                            continue
                        details["codes"].append("AMBIGUOUS_NESTED_OPERATION")
                    units.append((clause, None, details))
                units.extend(point_units)
            if not units and base["operation"]:
                units.append((None, None, base))
            for clause, point, details in units:
                codes = list(details["codes"])
                if source_doc_id and source_doc_id != source_id:
                    codes.append("SOURCE_DOCUMENT_MISMATCH")
                target_id = target_doc_id if allow_unscoped_default else None
                stated_numbers = details["target_numbers"]
                if len(stated_numbers) == 1:
                    matches = numbers.get(normalize_number(stated_numbers[0]), [])
                    if len(matches) == 1:
                        target_id = matches[0]
                    elif len(matches) > 1:
                        codes.append("AMBIGUOUS_TARGET_DOCUMENT")
                    elif not allow_unscoped_default:
                        parts = [p.strip() for p in stated_numbers[0].split("/") if p.strip()]
                        year = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
                        target_id = slugify_document_id(stated_numbers[0], year)
                elif not allow_unscoped_default:
                    codes.append("AMBIGUOUS_TARGET_DOCUMENT" if len(stated_numbers) > 1 else "UNSCOPED_TARGET_DOCUMENT")
                target = {"document_id": target_id}
                target.update({kind + "_id": value for kind, value in details["parts"].items()})
                records.append({
                    "source": node_endpoint({"document_id": source_id, "article": article, "clause": clause, "point": point}),
                    "target": target, "type": details["operation"], "description": details["text"][:200] or None,
                    "confidence": 0.85, "detected_at": datetime.now(timezone.utc).isoformat(),
                    "detection": {"codes": list(dict.fromkeys(codes)), "target_numbers": stated_numbers},
                })
    return records


def validate_relationship_json(rel_json: dict) -> None:
    """Compatibility entry point for the unchanged canonical schema."""
    validate_canonical_relationship_json(rel_json)
