"""Pure adapters: candidate endpoints, verified canonical IDs and legacy storage.

No target law is fetched here. Catalog membership is a local structural check,
not evidence of authenticity, legal effect or node existence in a real DB.
"""
from __future__ import annotations

import copy
import json
import re
import unicodedata
from pathlib import Path
from typing import Any
from app.services.document_integrity import validate_document_integrity

OPERATIONS = {"AMENDS", "ADDS", "REPLACES", "REPEALS"}
_VERBS = [(r"sửa\s+đổi", "AMENDS"), (r"bổ\s+sung", "ADDS"),
          (r"thay\s+thế|thay\s+bằng", "REPLACES"),
          (r"bãi\s+bỏ|x[oó][aá]\s+bỏ|bỏ\s+cụm\s+từ", "REPEALS")]
_ARTICLE = re.compile(r"\bĐiều\s+(\d+[a-z]?)\b", re.I)
_CLAUSE = re.compile(r"\bkhoản\s+(\d+[a-z]?)\b", re.I)
_POINT = re.compile(r"\bđiểm\s+([a-zđ])\b", re.I)
_DOC = re.compile(r"(?:Nghị\s+định|Bộ\s+luật|Luật|Thông\s+tư|Quyết\s+định|Pháp\s+lệnh|Nghị\s+quyết)\s+(?:số\s*:?\s*)?(\d+/\d{4}/[\wĐ-]+)", re.I)
_SHORT = re.compile(r"A(\d+[a-z]?)(?:\.K(\d+[a-z]?)(?:\.P([a-zđ]))?)?", re.I)
_AMENDING_CHAIN = re.compile(r"\(\s*(?:đã\s+)?(?:được\s+)?sửa\s+đổi,\s*bổ\s+sung\s+(?:một\s+số\s+điều\s+)?(?:bởi|theo)\s+[^()]+\)", re.I)
_TITLE_SUBCLAUSE = re.compile(
    r"\s+(?:quy\s+định\s+chi\s+tiết|quy\s+định\s+về|quy\s+định\s+việc|quy\s+định\s+cơ\s+sở|về\s+việc|hướng\s+dẫn\s+thi\s+hành)\b",
    re.I,
)


def _direct_target_numbers(instruction: str) -> list[str]:
    """Extract target document numbers from the operative target head, not cited titles/history."""
    cleaned = _AMENDING_CHAIN.sub("", instruction)
    head = _TITLE_SUBCLAUSE.split(cleaned, maxsplit=1)[0]
    found = list(dict.fromkeys(_DOC.findall(head)))
    return found if found else list(dict.fromkeys(_DOC.findall(cleaned)))


def normalize_number(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", value)).casefold()


def instruction_details(text: str, inherited: dict | None = None) -> dict:
    """Read one operative instruction; quoted replacement bodies are excluded.

    Complex lists/multiple operations remain review candidates, not a guessed
    first match. Inherited scope is used only for components not stated locally.
    """
    inherited = inherited or {}
    instruction = re.split(r'[“"«:]|\n', text.strip(), maxsplit=1)[0]
    operation_matches = []
    for pattern, operation in _VERBS:
        operation_matches.extend((m.start(), operation) for m in re.finditer(pattern, instruction, re.I))
    operation_matches.sort()
    # A mention of a verb inside explanatory prose does not establish an edge.
    if not operation_matches or instruction[:operation_matches[0][0]].strip():
        return {"operation": None, "parts": {}, "target_numbers": [], "codes": [], "text": instruction}
    operations = list(dict.fromkeys(op for _, op in operation_matches))
    codes = ["AMBIGUOUS_OPERATION"] if len(operations) > 1 else []
    arts, clauses, points = _ARTICLE.findall(instruction), _CLAUSE.findall(instruction), _POINT.findall(instruction)
    if any(len(values) > 1 for values in (arts, clauses, points)):
        codes.append("AMBIGUOUS_TARGET_REFERENCE")
    parts = dict(inherited.get("parts") or {})
    if arts:
        # An explicit Article scope replaces, rather than narrows, inherited scope.
        parts = {"article": arts[0]}
    elif "AMBIGUOUS_TARGET_REFERENCE" in (inherited.get("codes") or []):
        codes.append("AMBIGUOUS_TARGET_REFERENCE")
    if clauses:
        parts.pop("point", None)
        parts["clause"] = clauses[0]
    if points:
        parts["point"] = points[0]
    numbers = _direct_target_numbers(instruction) or list(inherited.get("target_numbers") or [])
    if len(numbers) > 1:
        codes.append("AMBIGUOUS_TARGET_DOCUMENT")
    return {"operation": operations[0], "parts": parts, "target_numbers": numbers,
            "codes": codes, "text": instruction}


def article_instruction(article: dict) -> dict:
    title = instruction_details(article.get("title") or "")
    if title["operation"] and title["parts"]:
        return title
    # TASK 01 aggregate includes Clause text; examine only the lead prefix.
    lead = article.get("text") or ""
    for clause in article.get("clauses") or []:
        marker = f"{clause.get('number')}. {clause.get('text') or ''}"
        at = lead.find(marker)
        if at >= 0:
            lead = lead[:at]
    body = instruction_details(lead, title)
    return body if body["operation"] else title


def catalog(doc: dict) -> list[dict]:
    nodes = []
    doc_id = (doc.get("document") or {}).get("id")
    for chapter in doc.get("chapters") or []:
        articles = list(chapter.get("articles") or [])
        articles.extend(a for section in chapter.get("sections") or [] for a in section.get("articles") or [])
        for article in articles:
            base = {"document_id": doc_id, "article": article, "clause": None, "point": None}
            nodes.append({**base, "node": article, "level": "article", "parts": {"article": str(article.get("number"))}})
            for clause in article.get("clauses") or []:
                parts = {"article": str(article.get("number")), "clause": str(clause.get("number"))}
                nodes.append({**base, "clause": clause, "node": clause, "level": "clause", "parts": parts})
                for point in clause.get("points") or []:
                    nodes.append({**base, "clause": clause, "point": point, "node": point, "level": "point",
                                  "parts": {**parts, "point": str(point.get("number"))}})
    return nodes


def source_instruction(entry: dict) -> dict:
    details = article_instruction(entry["article"])
    if entry["clause"] is not None:
        clause_details = instruction_details(entry["clause"].get("text") or "", details)
        if clause_details["operation"] or entry["point"] is None:
            details = clause_details
    if entry["point"] is not None:
        details = instruction_details(entry["point"].get("text") or "", details)
    return details


def node_endpoint(entry: dict) -> dict:
    return {"document_id": entry["document_id"], **{
        level + "_id": entry[level]["id"] for level in ("article", "clause", "point") if entry[level] is not None}}


def resolve_endpoint(endpoint: Any, doc: dict, side: str) -> tuple[dict | None, list[str]]:
    label = side.upper()
    if not isinstance(endpoint, dict):
        return None, [f"INVALID_{label}_REFERENCE"]
    if endpoint.get("document_id") != (doc.get("document") or {}).get("id"):
        return None, [f"{label}_DOCUMENT_MISMATCH"]
    try:
        validate_document_integrity(doc)
    except (ValueError, TypeError, AttributeError) as exc:
        return None, [f"AMBIGUOUS_{label}_NODE" if getattr(exc, "duplicates", None)
                      else f"{label}_DOCUMENT_INVALID"]
    nodes = catalog(doc)
    ref = endpoint.get("ref")
    if ref is not None:
        if not isinstance(ref, str) or not ref.strip():
            return None, [f"INVALID_{label}_REFERENCE"]
        ref = ref.strip()
        if ref.startswith(str(endpoint["document_id"])):
            matches = [n for n in nodes if n["node"].get("id") == ref]
        else:
            match = _SHORT.fullmatch(ref)
            if not match:
                return None, [f"INVALID_{label}_REFERENCE"]
            parts = {k: v for k, v in zip(("article", "clause", "point"), match.groups()) if v is not None}
            matches = [n for n in nodes if {k: v.casefold() for k, v in n["parts"].items()} == {k: v.casefold() for k, v in parts.items()}]
    else:
        supplied = {k: endpoint.get(k + "_id") for k in ("article", "clause", "point") if endpoint.get(k + "_id") not in (None, "")}
        if not supplied:
            return None, [f"MISSING_{label}_REFERENCE"]
        if any(not isinstance(v, str) for v in supplied.values()):
            return None, [f"INVALID_{label}_REFERENCE"]
        level = next(k for k in ("point", "clause", "article") if k in supplied)
        # Short labels require their legal parent scope; a full ID can identify it.
        if "article" not in supplied and not supplied[level].startswith(str(endpoint["document_id"])):
            return None, [f"INVALID_{label}_REFERENCE"]
        if level == "point" and "clause" not in supplied and not supplied[level].startswith(str(endpoint["document_id"])):
            return None, [f"INVALID_{label}_REFERENCE"]
        matches = [n for n in nodes if n["level"] == level and all(
            n[k] is not None and value.strip() in (str(n[k].get("id")), str(n[k].get("number")))
            for k, value in supplied.items())]
    if not matches:
        return None, [f"{label}_NODE_NOT_FOUND"]
    if len(matches) != 1:
        return None, [f"AMBIGUOUS_{label}_NODE"]
    if ref is not None:
        # Never let ref silently override contradictory endpoint object fields.
        entry = matches[0]
        for kind in ("article", "clause", "point"):
            value = endpoint.get(kind + "_id")
            if value not in (None, "") and (entry[kind] is None or value not in (
                    entry[kind].get("id"), str(entry[kind].get("number")))):
                return None, [f"CONFLICTING_{label}_REFERENCE"]
    if not isinstance(matches[0]["node"].get("id"), str) or not matches[0]["node"]["id"]:
        return None, [f"INVALID_{label}_REFERENCE"]
    return matches[0], []


def validate_canonical_relationship_json(payload: dict) -> None:
    """Validate the unchanged public import schema, never a storage envelope."""
    import jsonschema
    path = Path(__file__).resolve().parents[2] / "schema/relationship-schema.json"
    if not path.is_file():
        raise ValueError("RELATIONSHIP_SCHEMA_MISSING")
    try:
        jsonschema.validate(payload, json.loads(path.read_text(encoding="utf-8")))
    except jsonschema.ValidationError as exc:
        raise ValueError(f"RELATIONSHIP_SCHEMA_INVALID at {list(exc.path)}: {exc.message}") from exc
    for row in payload["relationships"]:
        if any(not row[k].strip() for k in ("source_ref", "target_ref")):
            raise ValueError("RELATIONSHIP_SCHEMA_INVALID: empty provision ref")


def endpoint_identity(endpoint: dict) -> tuple:
    """Normalize legacy numeric labels/full standard IDs for dedup keys only.

    This does not construct/export a node or claim it exists. Opaque full IDs
    retain exact identity; ambiguous historical data is not silently repaired.
    """
    if not isinstance(endpoint, dict) or not isinstance(endpoint.get("document_id"), str) or not endpoint["document_id"]:
        raise ValueError("INVALID_ENDPOINT_DOCUMENT")
    doc_id = endpoint["document_id"]
    ref = endpoint.get("ref")
    parts = {}
    opaque = set()
    if ref:
        match = _SHORT.fullmatch(ref)
        if match:
            parts = {k: v for k, v in zip(("article", "clause", "point"), match.groups()) if v is not None}
        elif ref.startswith(doc_id):
            endpoint = {**endpoint, "article_id": ref}
        else:
            raise ValueError("INVALID_ENDPOINT_REFERENCE")
    for kind in ("article", "clause", "point"):
        value = endpoint.get(kind + "_id")
        if value in (None, ""):
            continue
        if not isinstance(value, str):
            raise ValueError("INVALID_ENDPOINT_REFERENCE")
        value = unicodedata.normalize("NFC", value.strip())
        if value.startswith(doc_id):
            match = re.fullmatch(re.escape(doc_id) + r"-A-(\d+[a-z]?)(?:-K(\d+[a-z]?)(?:-P([a-zđ]))?)?", value, re.I)
            if match:
                for k, v in zip(("article", "clause", "point"), match.groups()):
                    if v is not None:
                        if k in parts and parts[k].casefold() != v.casefold():
                            raise ValueError("CONFLICTING_ENDPOINT_REFERENCE")
                        parts[k] = v
            else:
                parts[kind] = value
                opaque.add(kind)
        elif re.fullmatch(r"\d+[a-z]?" if kind != "point" else r"[a-zđ]", value, re.I):
            if kind in parts and parts[kind].casefold() != value.casefold():
                raise ValueError("CONFLICTING_ENDPOINT_REFERENCE")
            parts[kind] = value
        else:
            raise ValueError("INVALID_ENDPOINT_REFERENCE")
    if not parts or "article" not in parts or ("point" in parts and "clause" not in parts):
        raise ValueError("MISSING_ENDPOINT_REFERENCE")
    return (doc_id, *(parts.get(k, "") if k in opaque else parts.get(k, "").casefold()
                      for k in ("article", "clause", "point")))


def relationship_identity(record: dict) -> tuple:
    if not isinstance(record, dict) or record.get("type") not in OPERATIONS:
        raise ValueError("INVALID_RELATIONSHIP_OPERATION")
    return endpoint_identity(record.get("source")), endpoint_identity(record.get("target")), record["type"]


def validate_storage_relationships(payload: dict, law_id: str) -> None:
    if not isinstance(payload, dict) or payload.get("law_id", law_id) != law_id:
        raise ValueError("INVALID_RELATIONSHIP_STORAGE_OWNER")
    for direction in ("incoming", "outgoing"):
        if not isinstance(payload.get(direction), list):
            raise ValueError(f"INVALID_RELATIONSHIP_STORAGE_{direction.upper()}")
        for record in payload[direction]:
            relationship_identity(record)
            # Existing storage mirrors incoming, so owner is source in both lists.
            if record["source"]["document_id"] != law_id:
                raise ValueError("RELATIONSHIP_STORAGE_OWNER_MISMATCH")


def storage_candidates(payload: dict, direction: str = "outgoing") -> list[dict]:
    """Read legacy/full-ID storage without treating it as verified evidence.

    Mirrored incoming endpoints are swapped back to amendment -> target. These
    candidates still require local source/target verification before import.
    """
    if direction not in ("incoming", "outgoing"):
        raise ValueError("INVALID_RELATIONSHIP_DIRECTION")
    validate_storage_relationships(payload, payload.get("law_id"))
    records = copy.deepcopy(payload[direction])
    if direction == "incoming":
        for record in records:
            record["source"], record["target"] = record["target"], record["source"]
    return records


def _legacy_transport(edge: dict, source: dict, target: dict) -> tuple[dict | None, str | None]:
    if source["level"] != "article":
        return None, "IMPORTER_SOURCE_LABEL_UNSUPPORTED"
    parts = target["parts"]
    short = "A" + parts["article"]
    expected = target["document_id"] + "-A-" + parts["article"]
    if "clause" in parts:
        short += ".K" + parts["clause"]
        expected += "-K" + parts["clause"]
    if "point" in parts:
        short += ".P" + parts["point"]
        expected += "-P" + parts["point"]
    # Explicit capability boundary of the unchanged Neo4j normalizer.
    if not re.fullmatch(r"A\d+(?:\.K\d+\w*(?:\.P\w+)?)?", short) or expected != edge["target_ref"]:
        return None, "IMPORTER_TARGET_REFERENCE_UNSUPPORTED"
    return {**edge, "target_ref": short}, None


def whole_clause_amendment(source, source_doc, target_doc, metadata_target_id):
    """A quoted, numbered new wording of one existing clause in a single principal act."""
    if not source or source["level"] != "article" or not target_doc:
        return None
    document = target_doc["document"]
    if document["id"] != metadata_target_id or document["id"] == source["document_id"]:
        return None
    title = source_doc["document"].get("title") or ""
    principal = re.split(r"\bđược sửa đổi, bổ sung bởi\b", title, maxsplit=1, flags=re.I)[0]
    head = re.match(r"^Sửa đổi, bổ sung (?:một số điều|Điều \d+) của\s+", principal, re.I)
    if not head or not _DOC.match(principal, head.end()):
        return None
    numbers = _DOC.findall(principal)
    if len(numbers) != 1 or normalize_number(numbers[0]) != normalize_number(document.get("number") or ""):
        return None
    node = source["node"]
    heading = node.get("title") or ""
    match = re.fullmatch(r"Sửa đổi, bổ sung khoản (\d+[a-z]?) Điều (\d+[a-z]?)", heading, re.I)
    body = (node.get("text") or "").strip()
    if not match or node.get("clauses") or not re.fullmatch(
        r"“" + re.escape(match[1]) + r"\. [^“”\n]+”\.?", body
    ):
        return None
    return {"document_title": title, "target_number": numbers[0], "instruction": heading,
            "quoted_text": body, "basis": "WHOLE_EXISTING_CLAUSE_AMENDED"}


def scoped_clause_replacement(source, target, target_doc):
    """A numbered source clause replaces the quoted whole clause of one named decree."""
    if not source or not target or source["level"] != "clause" or target["level"] != "clause":
        return None
    if source["document_id"] == target["document_id"]:
        return None
    title = source["article"].get("title") or ""
    scope = re.match(r"^Sửa đổi, bổ sung một số điều của\s+", title, re.I)
    refs = _DOC.findall(title)
    if not scope or not _DOC.match(title, scope.end()) or len(refs) != 1:
        return None
    if normalize_number(refs[0]) != normalize_number(target_doc["document"].get("number") or ""):
        return None
    text = (source["node"].get("text") or "").strip()
    match = re.fullmatch(r"(Sửa đổi, bổ sung khoản (\d+[a-z]?) Điều (\d+[a-z]?) như sau):\s*"
                         r"(“\2\.\s+[^“”]+”)\.?", text, re.I)
    if (not match or source["node"].get("points")
            or target["parts"] != {"article": match[3], "clause": match[2]}):
        return None
    return {"article_title": title, "target_number": refs[0], "instruction": match[1],
            "quoted_text": match[4], "basis": "WHOLE_EXISTING_CLAUSE_AMENDED"}


def build_relationship_contracts(records: list[dict], *, source_document: dict,
                                 target_documents: dict[str, dict] | None = None,
                                 metadata_target_id: str | None = None,
                                 source_title_evidence: str | None = None,
                                 configured_target_ids: list[str] | None = None) -> dict:
    """Classify every candidate; promote only locally verified exact node refs."""
    targets = target_documents or {}
    allowed = set(configured_target_ids if configured_target_ids is not None else [metadata_target_id] if metadata_target_id else [])
    source_id = (source_document.get("document") or {}).get("id")
    counts = {"detected": len(records), "valid": 0, "invalid": 0, "ambiguous": 0, "unresolved": 0, "duplicates": 0}
    result = {"counts": counts, "items": [], "canonical": [], "outgoing": [], "legacy_imports": [], "importer_issues": []}
    groups, transport_groups, seen = {}, {}, set()
    for index, record in enumerate(records):
        item = {"index": index, "candidate": copy.deepcopy(record), "source_ref": None, "target_ref": None, "codes": []}
        codes = item["codes"]
        if not isinstance(record, dict):
            codes.append("INVALID_CANDIDATE")
            record = {}
        if record.get("type") not in OPERATIONS:
            codes.append("INVALID_OPERATION")
        source, errors = resolve_endpoint(record.get("source"), source_document, "source")
        codes.extend(errors)
        details = source_instruction(source) if source else {}
        if source:
            item["source_ref"] = source["node"]["id"]
            codes.extend(details.get("codes") or [])
            if not details.get("operation"):
                codes.append("NON_OPERATIVE_SOURCE")
            elif details["operation"] != record.get("type"):
                codes.append("OPERATION_MISMATCH")
        codes.extend((record.get("detection") or {}).get("codes") or [])
        target_endpoint = record.get("target") or {}
        target_id = target_endpoint.get("document_id") if isinstance(target_endpoint, dict) else None
        if metadata_target_id and metadata_target_id not in allowed:
            codes.append("TARGET_CONFIG_MISMATCH")
        if target_id and target_id not in allowed:
            codes.append("TARGET_DOCUMENT_MISMATCH")
        target_doc = targets.get(target_id)
        target = None
        if not target_doc:
            codes.append("UNVERIFIED_TARGET")
            # Syntax validation still reports missing/invalid refs without a catalog.
            try:
                endpoint_identity(target_endpoint)
            except (ValueError, TypeError, AttributeError):
                codes.append("MISSING_TARGET_REFERENCE" if isinstance(target_endpoint, dict) and not any(target_endpoint.get(k) for k in ("ref", "article_id", "clause_id", "point_id")) else "INVALID_TARGET_REFERENCE")
        else:
            target, errors = resolve_endpoint(target_endpoint, target_doc, "target")
            codes.extend(errors)
            if target:
                item["target_ref"] = target["node"]["id"]
            numbers = details.get("target_numbers") or []
            basis = whole_clause_amendment(source, source_document, target_doc, metadata_target_id)
            if (basis and source_title_evidence == basis["document_title"]
                    and target and target["level"] == "clause" and record.get("type") == "AMENDS"
                    and not numbers and details.get("parts") == target["parts"]):
                item["source_basis"] = basis
                numbers = [basis["target_number"]]
                codes[:] = [code for code in codes if code != "AMBIGUOUS_OPERATION"]
            scoped = scoped_clause_replacement(source, target, target_doc)
            if (scoped and record.get("type") == "AMENDS" and target_id == metadata_target_id
                    and numbers == [scoped["target_number"]]):
                item["source_basis"] = scoped
                codes[:] = [code for code in codes if code != "AMBIGUOUS_OPERATION"]
            actual_number = (target_doc.get("document") or {}).get("number")
            if not numbers or not actual_number:
                codes.append("UNVERIFIED_TARGET_DOCUMENT")
            elif len(numbers) != 1:
                codes.append("AMBIGUOUS_TARGET_DOCUMENT")
            elif normalize_number(numbers[0]) != normalize_number(actual_number):
                codes.append("TARGET_DOCUMENT_MISMATCH")
        if source and not details.get("parts"):
            codes.append("MISSING_TARGET_REFERENCE")
        if target and details.get("parts") and not any(c.startswith("AMBIGUOUS") for c in codes):
            if {k: v.casefold() for k, v in details["parts"].items()} != {k: v.casefold() for k, v in target["parts"].items()}:
                codes.append("TARGET_REFERENCE_MISMATCH")
        codes[:] = list(dict.fromkeys(codes))
        if codes:
            unresolved = {"UNVERIFIED_TARGET", "UNVERIFIED_TARGET_DOCUMENT", "TARGET_NODE_NOT_FOUND", "UNRESOLVED_TARGET_DOCUMENT"}
            if any(c not in unresolved and not c.startswith("AMBIGUOUS") for c in codes):
                status = "invalid"
            elif any(c.startswith("AMBIGUOUS") for c in codes):
                status = "ambiguous"
            else:
                status = "unresolved"
            codes.append("REQUIRES_REVIEW")
        else:
            status = "valid"
        item["status"] = status
        counts[status] += 1
        result["items"].append(item)
        if status != "valid":
            continue
        edge = {"source_ref": item["source_ref"], "target_ref": item["target_ref"], "type": record["type"], "description": record.get("description")}
        identity = (source_id, target_id, edge["source_ref"], edge["target_ref"], edge["type"])
        if identity in seen:
            counts["duplicates"] += 1
            continue
        seen.add(identity)
        group = groups.setdefault(target_id, {"source_document": source_id, "target_document": target_id, "relationships": []})
        group["relationships"].append(edge)
        stored = {k: copy.deepcopy(v) for k, v in record.items() if k != "detection"}
        stored.update(source=node_endpoint(source), target=node_endpoint(target))
        result["outgoing"].append(stored)
        transport, issue = _legacy_transport(edge, source, target)
        if issue:
            result["importer_issues"].append({"index": index, "code": issue, "source_ref": edge["source_ref"], "target_ref": edge["target_ref"]})
        else:
            transport_groups.setdefault(target_id, {"source_document": source_id, "target_document": target_id, "relationships": []})["relationships"].append(transport)
    result["canonical"] = list(groups.values())
    result["legacy_imports"] = list(transport_groups.values())
    for payload in result["canonical"] + result["legacy_imports"]:
        validate_canonical_relationship_json(payload)
    counts["canonical"] = len(result["outgoing"])
    result["review_codes"] = ["NO_OPERATIVE_RELATIONSHIPS_DETECTED"] if not records else []
    result["requires_review"] = bool(counts["invalid"] or counts["ambiguous"] or counts["unresolved"] or result["importer_issues"] or result["review_codes"])
    return result
