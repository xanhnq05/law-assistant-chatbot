"""Resolve operative instructions against immutable targets across single or multiple instruments.

Never mutate either source or target text. Keep G4J exact proof digests on existing
verified targets while resolving per-instruction target document scope, nested
parent-clause inheritance, compound clause/point replacements, ADDS operations,
and stable pending references when a designated target document is not yet available.
"""
import hashlib
import json
import re
from datetime import date

from app.services.cloud_storage.doc_id import slugify_document_id
from app.services.relationship_contracts import _DOC, catalog, normalize_number


def sha(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def checksum(value):
    return sha(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


NUMBER = r"\d+[a-z]?"
ADDRESS = re.compile(rf"(?:(?:các\s+)?(?:điểm (?P<point>[a-zđ])) *)?(?:(?:các\s+)?(?:khoản (?P<clause>{NUMBER})) *)?"
                     rf"(?:(?:điều (?P<article>{NUMBER})))?", re.I)
BARE_POINT_CLAUSE = re.compile(rf"(?P<point>[a-zđ])\s+khoản\s+(?P<clause>{NUMBER})(?:\s+điều\s+(?P<article>{NUMBER}))?", re.I)
BARE_CLAUSE_ARTICLE = re.compile(rf"(?P<clause>{NUMBER})\s+điều\s+(?P<article>{NUMBER})", re.I)
CHANGE = r"(?:sửa đổi(?:,\s*bổ sung)?|thay thế)"
GROUP = re.compile(r"(?:sửa đổi(?:,\s*bổ sung)?|thay thế|bổ sung|bãi bỏ)\s+(?:một số điều|các điều)\s+của\s+", re.I)
QUOTED = r'[“"]([^“”"]+)[”"]'
QUOTED_GREEDY = r'[“"](.+)[”"]'
RELATIONS = {
    "RENAME_ARTICLE": "AMENDS",
    "REPLACE_UNIT": "AMENDS",
    "REPLACE_PHRASE": "REPLACES",
    "REMOVE_PHRASE": "REPEALS",
    "REPEAL_UNIT": "REPEALS",
    "ADD_UNIT": "ADDS",
}
_DOC_FULL = re.compile(
    r"(?P<kind>Nghị\s+định|Bộ\s+luật|Luật|Thông\s+tư(?:\s+liên\s+tịch)?|Quyết\s+định|Pháp\s+lệnh|Nghị\s+quyết)"
    r"\s+(?:số\s*:?\s*)?(?P<number>\d+/\d{4}/[\wĐ-]+)",
    re.I,
)
_AMENDING_NOTE = re.compile(
    r"\(\s*(?:đã\s+)?(?:được\s+)?sửa\s+đổi,\s*bổ\s+sung\s+(?:một\s+số\s+điều\s+)?(?:bởi|theo)\s+[^()]+\)",
    re.I,
)
_DESCRIPTIVE_TITLE_TAIL = re.compile(
    r"\s+(?:quy\s+định\s+chi\s+tiết|quy\s+định\s+về|quy\s+định\s+việc|quy\s+định\s+cơ\s+sở|"
    r"quy\s+định\s+xây\s+dựng|về\s+việc|về\s+hợp\s+tác|về\s+an\s+ninh|về\s+quản\s+lý|"
    r"về\s+thực\s+hiện|hướng\s+dẫn\s+thi\s+hành)\b",
    re.I,
)
_SHORTHAND_SELF = re.compile(r"\b(?:Nghị\s+định|Luật|Bộ\s+luật|Thông\s+tư|Quyết\s+định|Pháp\s+lệnh|Nghị\s+quyết)\s+(?:đó|vừa\s+nêu)\b", re.I)


def stable_target_id(document_number: str, doc_kind: str | None = None) -> str:
    """Derive deterministic canonical law_id from an explicit legal document number."""
    parts = [p.strip() for p in document_number.split("/") if p.strip()]
    year = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
    return slugify_document_id(document_number, year, doc_kind)


def resolve_heading_scope(heading: str) -> dict:
    """Resolve an article heading's designated target instrument without confusing cited laws."""
    raw = (heading or "").strip()
    stripped = _AMENDING_NOTE.sub("", raw).strip()
    group = GROUP.match(stripped)
    if not group:
        return {"status": "none"}
    remainder = stripped[group.end():]
    dm = _DOC_FULL.match(remainder)
    if not dm:
        return {"status": "ambiguous", "code": "AMBIGUOUS_TARGET_DOCUMENT", "basis": "UNPARSED_GROUP_HEADING"}
    operative_head = _DESCRIPTIVE_TITLE_TAIL.split(remainder, maxsplit=1)[0]
    head_mentions = list(_DOC_FULL.finditer(operative_head))
    if (len(head_mentions) != 1
            or len(re.findall(r"\d+/\d{4}/", operative_head)) != 1
            or re.search(r"(?:\bvà|,)\s+(?:các\s+|một\s+số\s+)?(?:Nghị\s+định|Bộ\s+luật|Luật|Thông\s+tư|Quyết\s+định|Pháp\s+lệnh|Nghị\s+quyết|số\s*:?\s*\d)",
                         operative_head, re.I)):
        return {"status": "ambiguous", "code": "AMBIGUOUS_TARGET_DOCUMENT", "basis": "MULTIPLE_INSTRUMENTS_IN_HEADING"}
    raw_number = dm.group("number")
    doc_kind = " ".join(dm.group("kind").split())
    art_match = re.search(r"\bĐiều\s+(\d+[a-z]?)\s+của\s*$", stripped[:group.end()], re.I)
    enclosing = {"article": art_match.group(1)} if art_match else {}
    return {
        "status": "resolved",
        "raw_number": raw_number,
        "normalized_number": normalize_number(raw_number),
        "doc_kind": doc_kind,
        "target_id": stable_target_id(raw_number, doc_kind),
        "enclosing": enclosing,
        "basis": "ARTICLE_HEADING",
    }


def resolve_instruction_target(text: str, inherited_scope: dict | None) -> dict:
    """Determine target document for one operative instruction before quoted replacement text."""
    head = re.split(r'[“"«]|\bnhư\s+sau\s*:', (text or "").strip(), maxsplit=1, flags=re.I)[0]
    head_no_chain = _AMENDING_NOTE.sub("", head)
    # Distinguish direct target ("... của Nghị định số X") from mere cross-citation ("theo quy định tại ...", "ban hành kèm theo ...")
    non_cited = re.sub(
        r"(?:theo\s+quy\s+định\s+tại|quy\s+định\s+tại|ban\s+hành\s+kèm\s+theo|kèm\s+theo)\s+"
        r"(?:các\s+|một\s+số\s+)?(?:điểm|khoản|điều|mẫu|phụ\s+lục)?[^.;“”\"]*?"
        r"(?:Nghị\s+định|Bộ\s+luật|Luật|Thông\s+tư|Quyết\s+định|Pháp\s+lệnh|Nghị\s+quyết)\s+(?:số\s*:?\s*)?\d+/\d{4}/[\wĐ-]+",
        "",
        head_no_chain,
        flags=re.I,
    )
    direct = list(_DOC_FULL.finditer(non_cited))
    if len(direct) > 1 or re.search(
            r"(?:của|tại)\s+[^.;:“”\"]*?(?:\bvà|,)\s+(?:các\s+|một\s+số\s+)?(?:Nghị\s+định|Bộ\s+luật|Luật|Thông\s+tư|Quyết\s+định|số\s*:?\s*\d)",
            non_cited, re.I):
        return {"status": "ambiguous", "code": "AMBIGUOUS_TARGET_DOCUMENT", "basis": "MULTIPLE_DIRECT_TARGETS_IN_INSTRUCTION"}
    if len(direct) == 1:
        raw_number = direct[0].group("number")
        doc_kind = " ".join(direct[0].group("kind").split())
        return {
            "status": "resolved",
            "raw_number": raw_number,
            "normalized_number": normalize_number(raw_number),
            "doc_kind": doc_kind,
            "target_id": stable_target_id(raw_number, doc_kind),
            "enclosing": {},
            "basis": "EXPLICIT_INSTRUCTION_TARGET",
        }
    if inherited_scope and inherited_scope.get("status") == "resolved":
        basis = "CONTEXTUAL_SHORTHAND_INHERITED" if _SHORTHAND_SELF.search(non_cited) else inherited_scope["basis"] + "_INHERITED"
        return {**inherited_scope, "basis": basis}
    if inherited_scope and inherited_scope.get("status") == "ambiguous":
        return inherited_scope
    return {"status": "unscoped", "code": "UNSCOPED_TARGET_DOCUMENT", "basis": "NO_TARGET_DOCUMENT_IN_SCOPE"}


def addresses(text, enclosing=None):
    """An omitted enclosing address is inherited only within the same coordinated list."""
    result = []
    enclosing = enclosing or {}
    article, clause = enclosing.get("article"), enclosing.get("clause")
    level_hint = None
    cleaned = re.sub(
        r"\s+của\s+(?:Nghị\s+định|Bộ\s+luật|Luật|Thông\s+tư(?:\s+liên\s+tịch)?|Quyết\s+định|Pháp\s+lệnh|Nghị\s+quyết)\s+(?:(?:số\s*:?\s*)?\d+/\d{4}/[\wĐ-]+|đó|vừa\s+nêu).*$",
        "",
        text.strip(),
        flags=re.I,
    )
    cleaned = re.sub(
        r"\s+(?:Nghị\s+định|Bộ\s+luật|Luật|Thông\s+tư(?:\s+liên\s+tịch)?|Quyết\s+định|Pháp\s+lệnh|Nghị\s+quyết)\s+(?:số\s*:?\s*)?\d+/\d{4}/[\wĐ-]+.*$",
        "",
        cleaned,
        flags=re.I,
    )
    chunks = [c.strip() for c in re.split(r"\s*;\s*|\s*,\s*|\s+và\s+", cleaned, flags=re.I) if c.strip()]
    if not chunks:
        raise ValueError("AMBIGUOUS_ADDRESS")
    for chunk in reversed(chunks):
        match = ADDRESS.fullmatch(chunk)
        point = parent = outer = None
        if match and any(match.groups()):
            point, parent, outer = match.groups()
            if point:
                level_hint = "point"
            elif parent:
                level_hint = "clause"
            elif outer:
                level_hint = "article"
        elif (m_pc := BARE_POINT_CLAUSE.fullmatch(chunk)):
            point, parent, outer = m_pc.groups()
            level_hint = "point"
        elif (m_ca := BARE_CLAUSE_ARTICLE.fullmatch(chunk)):
            parent, outer = m_ca.groups()
            level_hint = "clause"
        elif level_hint == "point" and re.fullmatch(r"[a-zđ]", chunk, re.I):
            point = chunk
        elif level_hint == "clause" and re.fullmatch(NUMBER, chunk, re.I):
            parent = chunk
        else:
            raise ValueError("AMBIGUOUS_ADDRESS")
        if outer:
            article = outer
            if not parent and not point:
                clause = None
        if parent:
            clause = parent
        if not article or (point and not clause):
            raise ValueError("INCOMPLETE_ADDRESS")
        parts = {"article": article}
        if parent or point:
            parts["clause"] = clause
        if point:
            parts["point"] = point
        if any(parts.get(k, "").casefold() != str(v).casefold() for k, v in enclosing.items()):
            raise ValueError("CONFLICTING_PARENT_SCOPE")
        if parts in result:
            raise ValueError("DUPLICATE_ADDRESS")
        result.append(parts)
    return result[::-1]


def _split_multi_quoted(refs: list[dict], body: str) -> list[str]:
    levels = {list(r.keys())[-1] for r in refs}
    if len(levels) != 1:
        raise ValueError("REPLACEMENT_LABEL_MISMATCH")
    level = next(iter(levels))
    if level == "point":
        bodies = re.split(r"(?m)^([a-zđ])\)\s+", body)
        labels = [r.get("point") for r in refs]
    elif level == "clause":
        bodies = re.split(r"(?m)^(\d+[a-z]?)\.\s+", body)
        labels = [r.get("clause") for r in refs]
    else:
        bodies = re.split(r"(?m)^Điều\s+(\d+[a-z]?)\.\s+", body)
        labels = [r.get("article") for r in refs]
    if bodies[0].strip() or [x.casefold() for x in bodies[1::2]] != [x.casefold() for x in labels] or len(set(x.casefold() for x in labels)) != len(labels):
        raise ValueError("REPLACEMENT_LABEL_MISMATCH")
    return [value.strip() for value in bodies[2::2]]


def _extract_single_quoted(ref: dict, body: str, kind: str) -> str:
    level, number = list(ref.items())[-1]
    heading = {"article": "Điều " + re.escape(number) + r"\.",
               "clause": re.escape(number) + r"\.",
               "point": re.escape(number) + r"\)"}[level]
    labelled = re.fullmatch(heading + r"\s+(.+)", body, re.S | re.I)
    if not labelled or (kind == "RENAME_ARTICLE" and (level != "article" or "\n" in body)):
        raise ValueError("REPLACEMENT_LABEL_MISMATCH")
    return labelled[1].strip() if kind != "RENAME_ARTICLE" else labelled[1]


def extract(text, enclosing=None):
    text = text.strip().rstrip(".;").strip()
    head_preview = re.split(r"như\s+sau\s*:", text, maxsplit=1, flags=re.I)[0]
    if re.search(r"\bphụ\s+lục\b|\bmẫu\s+[A-Z0-9Đ-]+", head_preview, re.I) and not re.search(r"\btại\s+(?:điểm|khoản|điều)\b", head_preview, re.I):
        raise ValueError("UNSUPPORTED_APPENDIX_OR_FORM_TARGET")
    for kind, pattern in (
        ("REPLACE_PHRASE", "thay thế cụm từ " + QUOTED + " (?:bằng|thành) (?:cụm từ )?" + QUOTED + " tại (.+)"),
        ("REMOVE_PHRASE", "(?:bãi bỏ|x[oó][aá] bỏ|bỏ) cụm từ " + QUOTED + " tại (.+)"),
        ("ADD_UNIT", r"bổ sung (.+?) (?:vào )?(?P<pos>sau|trước) (?P<anchor>(?:điểm [a-zđ] )?(?:khoản \d+[a-z]? )?điều \d+[a-z]?(?: của [^\n:]+)?) như sau:\s*" + QUOTED_GREEDY),
        ("REPEAL_UNIT", "bãi bỏ (.+)"),
        ("RENAME_ARTICLE", CHANGE + r" tên (điều .+?) như sau:\s*" + QUOTED),
        ("REPLACE_UNIT", CHANGE + r" (.+?) như sau:\s*" + QUOTED_GREEDY),
    ):
        m = re.fullmatch(pattern, text, re.S | re.I)
        if not m:
            continue
        if kind == "ADD_UNIT":
            added_raw, pos, anchor_raw, body = m.group(1), m.group("pos").lower(), m.group("anchor"), m.group(4)
            anchors = addresses(anchor_raw, enclosing)
            if len(anchors) != 1:
                raise ValueError("AMBIGUOUS_ANCHOR_ADDRESS")
            anchor = anchors[0]
            anchor_enclosing = {"article": anchor["article"]}
            if "point" in anchor and "clause" in anchor:
                anchor_enclosing["clause"] = anchor["clause"]
            refs = addresses(
                added_raw if re.search(r"\bđiều\b", added_raw, re.I)
                else (f"{added_raw} khoản {anchor['clause']} Điều {anchor['article']}"
                      if "point" in anchor and not re.search(r"\bkhoản\b", added_raw, re.I)
                      else f"{added_raw} Điều {anchor['article']}"),
                anchor_enclosing,
            )
            values = _split_multi_quoted(refs, body) if len(refs) > 1 else [_extract_single_quoted(refs[0], body, kind)]
            return [(kind, ref, {"position": pos, "anchor": anchor}, val) for ref, val in zip(refs, values)]
        if kind in ("REPLACE_UNIT", "RENAME_ARTICLE"):
            scope, body = m.groups()
            refs = addresses(scope, enclosing)
            if len(refs) > 1:
                if kind == "RENAME_ARTICLE":
                    raise ValueError("REPLACEMENT_LABEL_MISMATCH")
                return [(kind, ref, None, val) for ref, val in zip(refs, _split_multi_quoted(refs, body))]
            ref, = refs
            return [(kind, ref, None, _extract_single_quoted(ref, body, kind))]

        groups = m.groups()
        loc = groups[-1]
        if re.search(r"\bphụ\s+lục\b|\bmẫu\b", loc, re.I):
            raise ValueError("UNSUPPORTED_APPENDIX_OR_FORM_TARGET")
        old = groups[0] if "PHRASE" in kind else None
        new = groups[1] if kind == "REPLACE_PHRASE" else ""
        return [(kind, ref, old, new) for ref in addresses(loc, enclosing)]
    raise ValueError("UNSUPPORTED_INSTRUCTION")


def temporal_evidence(doc):
    evidence = []
    for row in catalog(doc):
        node = row["node"]
        if row["level"] == "article" and node.get("clauses"):
            continue
        text = node.get("text", "")
        if not re.search(r"hiệu lực|chuyển tiếp", text, re.I):
            continue
        # Quoted clauses and exceptions are evidence for review, never a general commencement.
        m = re.fullmatch(r"(?:Nghị định|Luật|Thông tư|Quyết định) này có hiệu lực(?: thi hành)? "
                         r"(?:kể )?từ ngày (\d{1,2}) tháng (\d{1,2}) năm (\d{4})\.", text, re.I)
        start = None
        if m and re.fullmatch(r"hiệu lực(?: thi hành)?|điều khoản thi hành", row["article"].get("title", ""), re.I):
            try:
                start = date(*map(int, reversed(m.groups()))).isoformat()
            except ValueError:
                pass
        evidence.append(dict(unit=node["id"], text=text, sha256=sha(text), general_start=start))
    return evidence


def temporal_order(proofs):
    """Chronological evidence for one target; ordering is never a finding of current effect."""
    if not proofs or len({(p["target"], p["target_revision"]) for p in proofs}) != 1:
        return {"status": "UNKNOWN", "reason": "TARGET_SCOPE"}
    events = []
    for p in proofs:
        dates = {e["general_start"] for e in p["temporal"] if e["general_start"]}
        if p["status"] != "valid" or len(dates) != 1:
            return {"status": "UNKNOWN", "reason": "DATE_OR_SCOPE_UNVERIFIED"}
        events.append((dates.pop(), p["source_revision"], p["source"]))
    if len({e[0] for e in events}) != len(events):
        return {"status": "UNKNOWN", "reason": "SAME_DATE_REVIEW"}
    return {"status": "CHRONOLOGY_ONLY", "events": sorted(events)}


def scoped_text(node):
    text = node.get("text", "")
    if node.get("points"):
        text += "\n" + "\n".join(p["number"] + ") " + p["text"] for p in node["points"])
    if node.get("title"):
        text = node["title"] + "\n" + text
    return text


def _parent_clause_enclosing(parent: str, instruction: str, article_enclosing: dict | None) -> tuple[dict, str]:
    enclosing = dict(article_enclosing or {})
    effective = instruction
    if not parent:
        return enclosing, effective
    parent_head = parent.strip().splitlines()[0].strip()
    scoped_list = re.fullmatch(
        CHANGE + r"\s+(?:(?:các|một số)\s+(?:điểm|khoản)\s+(?:tại|của|thuộc)\s+)?(.+?)\s+(?:như\s+)?sau:",
        parent_head,
        re.I,
    )
    if re.fullmatch(r"thay thế (?:một số|các) cụm từ (?:như )?sau:", parent_head, re.I):
        if not re.match(r"thay thế cụm từ ", instruction, re.I):
            raise ValueError("UNVERIFIED_PARENT_INSTRUCTION")
        return enclosing, effective
    if re.fullmatch(r"bãi bỏ (?:một số|các) (?:quy định|cụm từ(?:,\s*điểm\s*khoản)?)\s*(?:như )?sau:", parent_head, re.I):
        if re.match(r"(?:điểm|khoản|điều) ", instruction, re.I):
            return enclosing, "Bãi bỏ " + instruction
        if re.match(r"(?:bãi bỏ|x[oó][aá] bỏ|bỏ cụm từ) ", instruction, re.I):
            return enclosing, effective
        raise ValueError("CONFLICTING_PARENT_OPERATION")
    if scoped_list:
        group_scopes = addresses(scoped_list[1], enclosing)
        if len(group_scopes) == 1:
            return group_scopes[0], effective
        common_arts = {g["article"] for g in group_scopes}
        if len(common_arts) != 1:
            raise ValueError("AMBIGUOUS_PARENT_SCOPE")
        shared = {"article": next(iter(common_arts))}
        common_clauses = {g.get("clause") for g in group_scopes}
        if len(common_clauses) == 1 and None not in common_clauses:
            shared["clause"] = next(iter(common_clauses))
        return shared, effective
    raise ValueError("UNVERIFIED_PARENT_INSTRUCTION")


def _target_catalog_map(target_documents: dict[str, dict], target_hashes: dict[str, str], target_revisions: dict[str, str],
                        fallback_owner: str | None, fallback_doc: dict | None, fallback_hash: str | None, fallback_pin: str | None):
    by_number = {}
    docs = dict(target_documents or {})
    hashes = dict(target_hashes or {})
    pins = dict(target_revisions or {})
    if fallback_owner and fallback_doc and fallback_owner not in docs:
        docs[fallback_owner] = fallback_doc
    if fallback_owner and fallback_hash and fallback_owner not in hashes:
        hashes[fallback_owner] = fallback_hash
    if fallback_owner and fallback_pin and fallback_owner not in pins:
        pins[fallback_owner] = fallback_pin
    for law_id, tdoc in docs.items():
        num = (tdoc.get("document") or {}).get("number")
        if num:
            by_number.setdefault(normalize_number(num), []).append(law_id)
    node_maps = {}
    for law_id, tdoc in docs.items():
        tmap = {}
        for row in catalog(tdoc or {}):
            tmap.setdefault(tuple((k, str(v).casefold()) for k, v in row["parts"].items()), []).append(row["node"])
        node_maps[law_id] = tmap
    return docs, hashes, pins, by_number, node_maps


def resolve_scoped(record, doc, target_doc=None, target_hash=None, prior=None, *,
                   target_documents=None, target_hashes=None, target_revisions=None,
                   known_target_ids=None):
    """Resolve operative amendment instructions across one or multiple target documents.

    Preserves exact G4J proof schema/digests on single-target / existing-target pins while
    resolving multi-document instructions to their true target document without falling back
    to an unrelated `amends_document_id`.
    """
    prior = list(prior or [])
    meta = record.get("metadata") or {}
    declared_owner = meta.get("amends_document_id")
    declared_pin = meta.get("amends_revision_id")
    multi_mode = target_documents is not None or record.get("amendment_profile") == "scoped-v2"

    # Legacy G4J single-target unit-test compatibility: if caller passed wrong single `target_doc`
    # in scoped-v1 without `target_documents`, keep exact G4J behavior for single-target tests.
    docs, hashes, pins, by_number, node_maps = _target_catalog_map(
        target_documents, target_hashes, target_revisions,
        declared_owner, target_doc, target_hash, declared_pin,
    )
    known_ids = dict(known_target_ids or {})
    proofs, covered, seen_identities = [], set(), set()
    temporal = temporal_evidence(doc)
    doc_title_scope = resolve_heading_scope((doc.get("document") or {}).get("title") or "")

    for row in catalog(doc):
        if row["level"] != "article":
            continue
        art = row["node"]
        heading = art.get("title", "")
        art_scope = resolve_heading_scope(heading)
        if art_scope["status"] == "none" and doc_title_scope["status"] != "none":
            art_scope = {**doc_title_scope, "basis": "DOCUMENT_TITLE"}
        if art_scope["status"] == "ambiguous":
            source_ids = {n["node"]["id"] for n in catalog(doc) if n["article"]["id"] == art["id"]}
            covered.update(source_ids)
            for leaf in (art.get("clauses") or [art]):
                for src in (leaf.get("points") or [leaf]):
                    proofs.append(dict(
                        profile="scoped-v1", source=src["id"], source_revision=record["_id"],
                        source_endpoint={"document_id": record["law_id"], "ref": src["id"]},
                        source_sha256=sha(src.get("text") or ""), heading=heading,
                        parent_instruction=leaf["text"] if src is not leaf else "",
                        target=None, target_endpoint={"document_id": None},
                        target_document_number=None, target_revision=None, target_document_sha256=None,
                        instruction=src.get("text") or "", temporal=temporal,
                        kind="UNRESOLVED", operation=None, status="ambiguous" if multi_mode else "unresolved",
                        codes=["AMBIGUOUS_TARGET_DOCUMENT"],
                    ))
            continue

        clauses = art.get("clauses") or []
        work_items = []
        if clauses:
            for clause in clauses:
                children = clause.get("points") or [clause]
                for source in children:
                    work_items.append((clause, source, clause["text"] if source is not clause else ""))
        elif art_scope["status"] == "resolved" and (art.get("text") or "").strip():
            work_items.append((None, art, ""))
        elif not multi_mode:
            continue

        for clause, source, parent in work_items:
            instruction = source.get("text") or ""
            inst_target = resolve_instruction_target(instruction, art_scope if art_scope["status"] != "none" else None)
            if inst_target["status"] == "unscoped":
                # Check if this node actually attempts an operative amendment without a target document!
                head_line = re.split(r'[“"«:]|\n', instruction.strip(), maxsplit=1)[0]
                if re.match(r"^(?:sửa đổi|bổ sung|thay thế|bãi bỏ|x[oó][aá] bỏ|bỏ cụm từ)\b", head_line, re.I):
                    covered.add(source["id"])
                    if clause:
                        covered.add(clause["id"])
                    covered.add(art["id"])
                    proofs.append(dict(
                        profile="scoped-v1", source=source["id"], source_revision=record["_id"],
                        source_endpoint={"document_id": record["law_id"], "ref": source["id"]},
                        source_sha256=sha(instruction), heading=heading, parent_instruction=parent,
                        target=None, target_endpoint={"document_id": None},
                        target_document_number=None, target_revision=None, target_document_sha256=None,
                        instruction=instruction, temporal=temporal,
                        kind="UNRESOLVED", operation=None, status="ambiguous",
                        codes=["UNSCOPED_TARGET_DOCUMENT"],
                        scope_provenance={"basis": inst_target["basis"], "resolved": False},
                    ))
                continue
            if inst_target["status"] == "ambiguous":
                covered.add(source["id"])
                if clause:
                    covered.add(clause["id"])
                covered.add(art["id"])
                proofs.append(dict(
                    profile="scoped-v1", source=source["id"], source_revision=record["_id"],
                    source_endpoint={"document_id": record["law_id"], "ref": source["id"]},
                    source_sha256=sha(instruction), heading=heading, parent_instruction=parent,
                    target=None, target_endpoint={"document_id": None},
                    target_document_number=None, target_revision=None, target_document_sha256=None,
                    instruction=instruction, temporal=temporal,
                    kind="UNRESOLVED", operation=None, status="ambiguous",
                    codes=[inst_target["code"]],
                    scope_provenance={"basis": inst_target["basis"], "resolved": False},
                ))
                continue

            number = inst_target["normalized_number"]
            if not multi_mode and target_doc is not None:
                single_num = normalize_number((target_doc.get("document") or {}).get("number") or "")
                if single_num and number != single_num:
                    continue

            covered.add(art["id"])
            if clause:
                covered.add(clause["id"])
            covered.add(source["id"])

            matched_laws = by_number.get(number, [])
            if len(matched_laws) == 1:
                resolved_owner = matched_laws[0]
            elif number in known_ids:
                resolved_owner = known_ids[number]
            elif not multi_mode and declared_owner and not target_doc:
                resolved_owner = declared_owner
            else:
                resolved_owner = inst_target["target_id"]

            if resolved_owner == record.get("law_id"):
                proofs.append(dict(
                    profile="scoped-v1", source=source["id"], source_revision=record["_id"],
                    source_endpoint={"document_id": record["law_id"], "ref": source["id"]},
                    source_sha256=sha(instruction), heading=heading, parent_instruction=parent,
                    target=None, target_endpoint={"document_id": resolved_owner},
                    target_document_number=number, target_revision=None, target_document_sha256=None,
                    instruction=instruction, temporal=temporal,
                    kind="UNRESOLVED", operation=None, status="invalid",
                    codes=["SELF_TARGET_FORBIDDEN"],
                ))
                continue

            tdoc = docs.get(resolved_owner)
            thash = hashes.get(resolved_owner)
            tpin = pins.get(resolved_owner)
            tmap = node_maps.get(resolved_owner, {})

            # Keep exact G4J field set on single-target / existing-target valid proofs so G4J digests never drift!
            base = dict(
                profile="scoped-v1", source=source["id"], source_revision=record["_id"],
                source_endpoint={"document_id": record["law_id"], "ref": source["id"]},
                source_sha256=sha(instruction), heading=heading, parent_instruction=parent,
                target_document_number=number, target_revision=tpin,
                target_document_sha256=thash, instruction=instruction, temporal=temporal,
            )
            if multi_mode and (not tdoc or resolved_owner != declared_owner or tpin != declared_pin):
                base["scope_provenance"] = {
                    "basis": inst_target["basis"],
                    "designated_number": inst_target["raw_number"],
                    "target_document_id": resolved_owner,
                    "target_available": bool(tdoc),
                }

            try:
                enclosing, effective = _parent_clause_enclosing(parent, instruction, inst_target.get("enclosing"))
                ops = extract(effective, enclosing)
            except ValueError as exc:
                code = str(exc)
                status = "ambiguous" if code.startswith("AMBIGUOUS") else "unresolved"
                proofs.append(dict(base, target=None, target_endpoint={"document_id": resolved_owner},
                                   kind="UNRESOLVED", operation=None, status=status, codes=[code]))
                continue

            for kind, parts, meta_or_old, new in ops:
                dedup_key = (source["id"], resolved_owner, kind, tuple(sorted((k, v.casefold()) for k, v in parts.items())))
                if dedup_key in seen_identities:
                    continue
                seen_identities.add(dedup_key)

                key_tuple = tuple((k, str(v).casefold()) for k, v in parts.items())
                hits = tmap.get(key_tuple, [])
                node = hits[0] if len(hits) == 1 else None
                reason = None
                before = after = None
                extra_fields = {}

                if kind == "ADD_UNIT":
                    anchor = meta_or_old["anchor"]
                    position = meta_or_old["position"]
                    extra_fields["addition_anchor"] = {"position": position, **anchor}
                    anchor_key = tuple((k, str(v).casefold()) for k, v in anchor.items())
                    anchor_hits = tmap.get(anchor_key, [])
                    anchor_node = anchor_hits[0] if len(anchor_hits) == 1 else None
                    if not tdoc:
                        reason = "TARGET_DOCUMENT_NOT_AVAILABLE" if multi_mode and resolved_owner not in known_ids else "TARGET_REVISION_REQUIRED"
                    elif node is not None:
                        reason = "ADDED_TARGET_ALREADY_EXISTS"
                    elif not anchor_node:
                        reason = "ANCHOR_UNIT_NOT_FOUND"
                    else:
                        before = ""
                        after = new
                        extra_fields["anchor_unit_id"] = anchor_node["id"]
                        extra_fields["anchor_unit_sha256"] = checksum(anchor_node)
                    target_node_id = anchor_node["id"] if (tdoc and anchor_node and not reason) else None
                    target_unit_hash = checksum(anchor_node) if (tdoc and anchor_node and not reason) else None
                    after_origin = "QUOTED_ADDITION"
                else:
                    old = meta_or_old
                    if not tdoc:
                        reason = "TARGET_DOCUMENT_NOT_AVAILABLE" if multi_mode and resolved_owner not in known_ids else "TARGET_REVISION_REQUIRED"
                    elif not node:
                        reason = "TARGET_MISSING_OR_AMBIGUOUS"
                    else:
                        before = node.get("title") if kind == "RENAME_ARTICLE" else scoped_text(node)
                        if not before:
                            reason = "EMPTY_TARGET_CONTENT"
                        elif old and before.count(old) != 1:
                            reason = "PHRASE_NOT_FOUND" if old not in before else "AMBIGUOUS_PHRASE"
                        else:
                            after = before.replace(old, new, 1) if old else new
                    target_node_id = node["id"] if (node and not reason) else (node["id"] if node else None)
                    target_unit_hash = checksum(node) if node else None
                    after_origin = "DERIVED" if (meta_or_old or kind == "REPEAL_UNIT") else "QUOTED_REPLACEMENT"

                proof_row = dict(
                    base, scope=parts, target=target_node_id,
                    target_endpoint={"document_id": resolved_owner, **{k + "_id": v for k, v in parts.items()}},
                    kind=kind, operation=RELATIONS[kind], before=before, after=after,
                    after_origin=after_origin,
                    status="unresolved" if reason else "valid",
                    codes=[reason] if reason else [],
                    target_unit_sha256=target_unit_hash,
                    **extra_fields,
                )
                proofs.append(proof_row)

    remaining_prior = [p for p in prior if p.get("source") not in covered]
    return remaining_prior + proofs


def summarize_pending_targets(proofs: list[dict]) -> list[dict]:
    """Build deterministic pending amendment reference summary for missing/unpinned targets."""
    grouped = {}
    for p in proofs:
        codes = set(p.get("codes") or [])
        if not codes & {"TARGET_DOCUMENT_NOT_AVAILABLE", "TARGET_REVISION_REQUIRED"}:
            continue
        doc_id = (p.get("target_endpoint") or {}).get("document_id")
        if not doc_id:
            continue
        state = "TARGET_DOCUMENT_NOT_AVAILABLE" if "TARGET_DOCUMENT_NOT_AVAILABLE" in codes else "TARGET_REVISION_REQUIRED"
        entry = grouped.setdefault(doc_id, {
            "target_document_id": doc_id,
            "target_document_number": p.get("target_document_number"),
            "state": state,
            "pending_instruction_sources": [],
            "pending_operation_count": 0,
            "operations": [],
        })
        if p["source"] not in entry["pending_instruction_sources"]:
            entry["pending_instruction_sources"].append(p["source"])
        entry["pending_operation_count"] += 1
        entry["operations"].append({
            "source": p["source"],
            "source_sha256": p.get("source_sha256"),
            "scope": p.get("scope"),
            "kind": p.get("kind"),
            "operation": p.get("operation"),
            "instruction": p.get("instruction"),
        })
    return [grouped[k] for k in sorted(grouped)]
