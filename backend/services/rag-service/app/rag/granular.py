"""Build whole citation units from the ownership rows already returned by B4."""
from __future__ import annotations

from collections import Counter, defaultdict
import math
import re

from app.rag.context import build_citation
from app.rag.evidence_integrity import prepare_block
from app.rag.steps.lexical import canonical_phrases, query_tokens, vehicle_issue_branches


def _opening(block, clauses, points):
    """Peel only complete graph-attested, labelled paragraphs from the suffix.

    An unrecognised aggregate cannot supply child-only citations. In particular a
    trailing exception, duplicated label or mismatched point owner cannot vanish.
    """
    body = block.get("article_text") or ""
    records = {}
    for clause in clauses:
        label = f"{clause['number']}. {clause.get('text') or ''}"
        if label in records:
            return None
        records[label] = (clause["id"], None)
        for point in points[clause["id"]]:
            records.setdefault(f"{point['number']}) {point['text']}", set())
            entries = records[f"{point['number']}) {point['text']}"]
            entries.add((clause["id"], point["id"]))
    # Match full source strings, including multiline content, at line boundaries.
    hits = []
    for text, owners in records.items():
        for m in re.finditer(r"(?m)^" + re.escape(text) + r"(?=\n|$)", body):
            hits.append((m.start(), m.end(), owners))
    if not hits:
        # Accept independent Article prose only when it contains no descendant payload.
        payloads = [c.get("text") for c in clauses] + [p["text"] for group in points.values() for p in group]
        if any(text and text in body for text in payloads) or re.search(r"(?m)^\s*(?:\d+\.|[^\W\d_]\))\s", body):
            return None
        return body
    hits.sort(key=lambda hit: hit[:2])
    previous = hits[0][0]
    first = previous
    owner = None
    visited = set()
    for start, end, owners in hits:
        if start < previous or body[previous:start].strip():
            return None
        if isinstance(owners, tuple):
            owner = owners[0]
            key = owners
        else:
            choices = [pair for pair in owners if pair[0] == owner]
            if len(choices) != 1:
                return None
            key = choices[0]
        if key in visited:
            return None
        visited.add(key)
        previous = end
    complete = len(visited) == len(clauses) + sum(len(group) for group in points.values())
    opening = body[:first].rstrip()
    if complete and not body[previous:].strip() and not re.search(r"(?m)^\s*\d+\.\s", opening):
        return opening
    return None


def projections(block, rejections, *, require_fingerprint=True):
    meta = block.get("pinecone_meta") or {}
    owner = block.get("law_document_id")
    article = meta.get("article_id")
    if (block.get("text_source") != "neo4j" or not owner or owner != meta.get("document_id")
            or not article or block.get("related_amendments") or block.get("amendments_truncated")
            or block.get("type") not in {"article", "clause"}):
        return
    for key in ("source_version", "source_json_sha256"):
        if block.get(key) and meta.get(key) and block[key] != meta[key]:
            rejections.append({"id":block.get("vector_id"), "reason":"SOURCE_PROVENANCE_MISMATCH"})
            return
    if require_fingerprint and not (block.get("source_json_sha256") or meta.get("source_json_sha256")):
        rejections.append({"id":block.get("vector_id"), "reason":"SOURCE_FINGERPRINT_UNAVAILABLE"})
        return
    clauses = block.get("article_clauses") or []
    points = defaultdict(list)
    clause_id = meta.get("clause_id")
    # The Article rows have explicit HAS_CLAUSE and HAS_POINT owners. A Clause
    # match is restricted to that Clause even if B4 also returned its siblings.
    all_points = block.get("article_points") or []
    if not clauses and clause_id:
        clauses = [{"id": clause_id, "number": block.get("clause_number"), "text": block.get("clause_text")}]
        all_points = [dict(p, clause_id=clause_id) for p in block.get("clause_points") or []]
    clause_ids = {c.get("id") for c in clauses}
    if (not clauses or len(clause_ids) != len(clauses) or not all(c.get("id") and c.get("number") for c in clauses)
            or len({p.get("id") for p in all_points}) != len(all_points)
            or any(not p.get("id") or not p.get("number") or not p.get("text")
                   or p.get("clause_id") not in clause_ids for p in all_points)):
        rejections.append({"id":block.get("vector_id"), "reason":"CHILD_IDENTITY_UNRESOLVED"})
        return
    for p in all_points:
        points[p["clause_id"]].append(p)
    opening = _opening(block, clauses, points)
    if opening is None:
        rejections.append({"id":block.get("vector_id"), "reason":"PARENT_CONTEXT_UNRESOLVED"})
        return
    for clause in clauses:
        if clause_id and clause["id"] != clause_id:
            continue
        for point in points[clause["id"]] or [None]:
            if not point and not clause.get("text"):
                continue
            unit = {key: value for key, value in block.items() if key.startswith(("law_", "source_"))
                    or key in ("vector_id", "chapter_title", "chapter_number", "article_number", "article_title",
                               "score", "applicability", "verification_state", "is_active", "effective_from", "effective_to",
                               "expanded_from", "expansion_kind", "text_source", "pinecone_score", "rerank_score",
                               "temporal_position")}
            identity = (point or clause)["id"]
            unit.update(type="point" if point else "clause", clause_number=str(clause["number"]),
                        clause_id=clause["id"], clause_text=clause.get("text") or "",
                        point_number=str(point["number"]) if point else "", point_id=point["id"] if point else None,
                        point_text=point["text"] if point else "", article_opening=opening, article_id=article,
                        granular=True, retrieval_vector_id=block.get("vector_id"),
                        text_integrity={"completeness":"graph_unit", "raw_node_id":identity},
                        pinecone_meta={k:meta[k] for k in ("document_id","chapter_id","article_id","source_version",
                                       "source_json_sha256","source_artifact","source_doc_sha256") if k in meta})
            unit["pinecone_meta"].update(type=unit["type"], clause_id=unit["clause_id"], point_id=unit["point_id"])
            citation = build_citation(dict(unit, document_type=unit.get("law_document_type"),
                                            document_number=unit.get("law_document_number") or owner))
            if point:
                citation += ", điểm " + unit["point_number"]
            unit["citation"] = citation
            provenance = _address(unit)
            version_note = " | ".join(str(v) for v in provenance[1:3] if v)
            clause_line = f"Khoản {clause['number']}: {unit['clause_text']}" if unit["clause_text"] else ""
            point_line = f"{point['number']}) {point['text']}" if point else ""
            unit["context_block"] = "\n".join(filter(None, [citation, version_note, unit.get("article_title"),
                                                        opening, clause_line, point_line]))
            yield prepare_block(unit)


def _features(text):
    words = set(query_tokens(text))
    phrases = re.findall(r"\w+", text.casefold())
    return set(words) | {" ".join(seq) for seq in zip(phrases, phrases[1:]) if all(w in words for w in seq)}


_MEASURE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(km/h|kg|mg/l|cm|mm|%)(?!\w)", re.I)
_RANGE = re.compile(r"\btừ\s+(\d+(?:[.,]\d+)?)\s*(km/h|kg|mg/l|cm|mm|%)?\s+đến\s+(?:dưới\s+)?(\d+(?:[.,]\d+)?)\s*(km/h|kg|mg/l|cm|mm|%)", re.I)


def _inside_band(query, text):
    # A literal measurement inside a source range is a search feature only.
    for raw, unit in _MEASURE.findall(query):
        for low, low_unit, high, high_unit in _RANGE.findall(text):
            if unit == high_unit and low_unit in ("", unit):
                values = [float(x.replace(",", ".")) for x in (low, raw, high)]
                if values[0] < values[1] < values[2]:
                    return True
    return False


def _address(unit):
    meta = unit.get("pinecone_meta") or {}
    return (unit.get("law_document_id") or meta.get("document_id"),
            unit.get("source_version") or meta.get("source_version"),
            unit.get("source_json_sha256") or meta.get("source_json_sha256"),
            meta.get("article_id"), meta.get("clause_id"), meta.get("point_id"))


def _drop(unit, reason):
    owner, version, fingerprint, article, clause, point = _address(unit)
    return {"id": unit.get("vector_id"), "raw_node_id": point or clause or article,
            "document_id": owner, "source_version": version, "source_json_sha256": fingerprint,
            "original_chars": len(unit["context_block"]), "provided_chars": 0,
            "citation_index": None, "state": "omitted", "reason": reason}


def _pack(ordered, supporting, diagnostic, cap, limit):
    from app.rag.admission import GRANULAR_NOTICE, OMISSION_NOTICE

    selected, deferred, addresses = [], [], set()
    diagnostic.setdefault("granular_omissions", [])
    remaining = limit - max(len(OMISSION_NOTICE), len(GRANULAR_NOTICE)) - 2
    for block in ordered + supporting:
        address = _address(block)
        if address in addresses:
            diagnostic["granular_omissions"].append(_drop(block, "SOURCE_UNIT_ALREADY_SELECTED"))
            continue
        if not (block.get("granular") or block.get("related_amendments") or block.get("amendments_truncated")) and any(
                _address(child)[:4] == address[:4]
                and (not address[4] or _address(child)[4] == address[4])
                for child in selected if child.get("granular")):
            diagnostic["granular_omissions"].append(_drop(block, "GRANULAR_DESCENDANT_SELECTED"))
            continue
        cost = len(f"[{len(selected)+1}] {block['context_block']}") + (7 if selected else 0)
        if len(selected) < cap and cost <= remaining:
            selected.append(block)
            remaining -= cost
            addresses.add(address)
        else:
            deferred.append(block)
    # B6 still issues its exact receipt for any remaining slots, including a
    # single unrepresentable block. Pre-cap omissions retain raw source identity.
    for block in deferred:
        if _address(block) in addresses:
            diagnostic["granular_omissions"].append(_drop(block, "SOURCE_UNIT_ALREADY_SELECTED"))
            continue
        if len(selected) < cap:
            selected.append(block)
            addresses.add(_address(block))
        else:
            diagnostic["granular_omissions"].append(_drop(block, "MAX_EVIDENCE" if len(block["context_block"]) <= limit
                                                         else "CONTEXT_BUDGET"))
    for i, block in enumerate(selected):
        block["selection_order"] = i
    return selected


def _plate_sanction_points(blocks, direct, rejections):
    owner = direct.get("law_document_id")
    article = direct.get("article_number")
    targets = [direct.get("point_number")] if direct.get("point_number") else [
        p.get("number") for p in direct.get("clause_points") or [] if p.get("text")
    ]
    clause = direct.get("clause_number")
    references = [re.compile(rf"\bđiểm\s+{re.escape(str(point))}\s+khoản\s+{re.escape(str(clause))}\s+Điều này\b", re.I)
                  for point in targets if point and clause]
    if not references:
        return []
    relevant = []
    for block in blocks:
        if block.get("law_document_id") != owner or block.get("article_number") != article:
            continue
        for unit in projections(block, rejections):
            text = unit.get("point_text") or unit.get("clause_text") or ""
            if "tịch thu" in text.casefold() and any(pattern.search(text) for pattern in references):
                unit["selection_required"] = True
                relevant.append(unit)
    return relevant[:1]


def _historical_leaders(blocks, question, diagnostic):
    from app.rag.selection import data_subject, data_subject_rank

    terms = _features(question)
    subject = data_subject(question)
    options, dates = [], {}
    rejections = diagnostic.setdefault("projection_rejections", [])
    for block in blocks:
        if block.get("temporal_position") != "WITHIN_DOCUMENT_DATES":
            continue
        # On dated legacy documents a graph-owned quotation can be shown
        # with unverified version metadata and source-only applicability.
        historical_text = {**block, "related_amendments": [], "amendments_truncated": False}
        for unit in projections(historical_text, rejections, require_fingerprint=False):
            text = unit.get("point_text") or unit.get("clause_text") or ""
            owner = unit.get("law_document_id")
            if re.search(r"\b(?:văn bản|nghị định|thông tư|luật|nghị quyết) này có hiệu lực", text, re.I):
                dates.setdefault(owner, unit)
                continue
            if re.search(r"hiệu lực|chuyển tiếp", unit.get("article_title") or "", re.I):
                continue
            overlap = terms & _features(text)
            phrase_score = sum(4 if " " in token else 1 for token in overlap)
            if phrase_score:
                options.append(((*data_subject_rank(text, subject), phrase_score), -len(text), unit))
    top = max(options, key=lambda row: row[:2], default=None)
    if top is None:
        return []
    direct = top[2]
    return [direct, *([dates[direct["law_document_id"]]] if direct["law_document_id"] in dates else [])]


def select_granular(blocks, cleaned, question, diagnostic, cap, limit):
    """Reserve one direct match per observable query branch, then fill by relevance."""
    requested = [b for b in blocks if b.get("query_reference_match") or b.get("query_title_match")]
    from app.rag.grounding_checks import plate_conduct_in_scope, plate_registration_mismatch

    query = cleaned.get("resolved_query") or question
    if plate_registration_mismatch(query) and not requested:
        from app.rag.selection import units as source_units

        rejections, relevant = [], []
        for block in blocks:
            if block.get("text_source") != "neo4j":
                continue
            if not plate_conduct_in_scope(block, [p["text"] for p in block.get("raw_legal_segments") or []], query):
                continue
            direct_points = [unit for unit in projections(block, rejections)
                             if plate_conduct_in_scope(unit, [unit.get("point_text") or unit.get("clause_text")], query)]
            relevant.extend(direct_points or [block])
        diagnostic["direct_conduct_candidate"] = bool(relevant)
        if relevant:
            direct = min(relevant, key=lambda b: len(b["context_block"]))
            direct["selection_required"] = True
            related = _plate_sanction_points(blocks, direct, rejections)
            ordered = [direct, *related]
            diagnostic["required_units"] = [list(key) for key in sorted(set().union(*(source_units(b) for b in ordered)))]
            return _pack(ordered, blocks, diagnostic, cap, limit)
    scoped = [b for b in blocks if b.get("amendment_passages")]
    if scoped:
        from app.rag.selection import prioritize_amendment_passages

        ordered = prioritize_amendment_passages(scoped, requested, cleaned, question, diagnostic, limit)
        return _pack(ordered, blocks, diagnostic, cap, limit)
    if cleaned.get("as_of_date") and not requested:
        from app.rag.selection import units as source_units

        historical = _historical_leaders(blocks, query, diagnostic)
        if historical:
            for block in historical:
                block["selection_required"] = True
            diagnostic["required_units"] = [list(k) for k in sorted(set().union(*(source_units(b) for b in historical)))]
            return _pack(historical, blocks, diagnostic, cap, limit)
    if ((requested and all(len(b["context_block"]) + 4 <= limit for b in requested))
            or diagnostic["unverified_requested"] or diagnostic["unresolved"]
            or (len(blocks) <= cap and sum(len(b["context_block"]) + 11 for b in blocks) <= limit)):
        return blocks
    query = (cleaned.get("resolved_query") or question).casefold()
    branches = [part for part in re.split(r"\s+(?:và|đồng thời|ngoài ra)\s+|[?;.!](?:\s|$)", query)
                if query_tokens(part)]
    vehicle_branches = vehicle_issue_branches(query)
    branch_vehicles = {part: vehicle for part, vehicle, _ in vehicle_branches}
    if branch_vehicles:
        branches = list(branch_vehicles) + [b for b in branches if not any(part in b for part in branch_vehicles)]
    diagnostic["missing_facts"] = list(cleaned.get("missing_facts") or [])
    if not branches:
        diagnostic["query_signal"] = "NO_LEXICAL_QUERY"
        return blocks
    units = {}
    standalone = []
    rejections = []
    diagnostic["projection_rejections"] = rejections
    for block in requested or blocks:
        children = list(projections(block, rejections))
        if (not children and block.get("text_source") == "neo4j" and block.get("raw_legal_segments")
                and not block.get("related_amendments")):
            standalone.append(block)
        for unit in children:
            key = _address(unit)
            units.setdefault(key, unit)
    if not units:
        diagnostic["query_signal"] = "NO_VERIFIED_CHILD_UNITS"
        return blocks
    for block in standalone:
        units.setdefault(_address(block), block)
    candidates = list(units.values())
    direct = [(u.get("point_text") or u.get("clause_text") or u.get("article_text") or "").casefold()
              for u in candidates]
    # Only restrict supportive Points when every named vehicle has a direct source
    # for the same conduct. Preserve explicit requests and additional consequences.
    shared = {tuple(phrases) for _, _, phrases in vehicle_branches}
    narrow = (len(shared) == 1 and not requested and not re.search(
        r"ngoài ra|đồng thời|tai nạn|tước|trừ điểm|tịch thu|tái phạm|gây |và (?!mô tô|xe |ô tô)", query))
    if narrow:
        groups = [[i for i, u in enumerate(candidates) if u.get("point_text")
                   and vehicle in (u.get("article_title") or "").casefold()
                   and any(p in direct[i] for p in phrases)] for _, vehicle, phrases in vehicle_branches]
        if all(groups):
            matches = {i for group in groups for i in group}
            supporting = [b for b in blocks if b.get("related_amendments") or b.get("dependency_required")]
            diagnostic["granular_omissions"] = [_drop(u, "OUTSIDE_SHARED_CONDUCT")
                for i,u in enumerate(candidates) if i not in matches]
            diagnostic["granular_omissions"].extend(_drop(b, "REPLACED_BY_DIRECT_UNITS") for b in blocks if b not in supporting)
            candidates = [u for i,u in enumerate(candidates) if i in matches]
            direct = [t for i,t in enumerate(direct) if i in matches]
            blocks = supporting
    features = [_features(t) for t in direct]
    frequencies = Counter(f for fs in features for f in fs)
    def weight(f):
        return (1 + math.log((1 + len(candidates)) / (1 + frequencies[f]))) * (1 + f.count(" "))
    keywords = [s.casefold() for s in cleaned.get("key_legal_terms") or [] if s.casefold() in query]
    query_features = _features(query + " " + question)
    title_weights = [sum(weight(f) for f in sorted(_features(u.get("article_title") or "") & query_features))
                     for u in candidates]
    rankings = []
    relevance = {}
    for branch in branches:
        terms = _features(branch)
        phrases = set(canonical_phrases(branch)) | {s for s in keywords if s in branch and " " in s}
        ranked = []
        for i, body in enumerate(direct):
            vehicle = branch_vehicles.get(branch)
            if vehicle and vehicle not in (candidates[i].get("article_title") or "").casefold():
                continue
            matches = terms & features[i]
            lexical = sum(weight(f) for f in sorted(matches))
            phrase = sum(3 * len(p.split()) for p in sorted(phrases) if p in body)
            numeric = 12 if _inside_band(branch, body) else 0
            if lexical or phrase or numeric:
                # Scope in the Article title breaks ties between similar child provisions.
                score = (lexical + phrase + numeric) * (1 + math.log1p(title_weights[i]) / 3)
                score /= 1 + math.log1p(len(body) / 150)
                ranked.append((score, i))
                relevance[i] = max(score, relevance.get(i, 0))
        rankings.append([i for _, i in sorted(ranked, key=lambda x: (-x[0], x[1]))])
    if not relevance:
        diagnostic["query_signal"] = "NO_DIRECT_QUERY_MATCH"
        return blocks
    leaders = list(dict.fromkeys(row[0] for row in rankings if row))
    ordered = leaders + [i for i in sorted(relevance, key=lambda i: (-relevance[i], i)) if i not in leaders]
    from app.rag.selection import units as source_units
    diagnostic.update(basis="Graph child ownership and literal query matches; candidate coverage only",
                      missing_facts=list(cleaned.get("missing_facts") or []),
                      query_branches=[{"query": b, "matched": bool(row)} for b,row in zip(branches, rankings)])
    required = {tuple(row) for row in diagnostic["required_units"]}
    for i in leaders:
        required.update(source_units(candidates[i]))
    diagnostic["required_units"] = [list(x) for x in sorted(required)]
    chosen = []
    for i in ordered:
        unit = candidates[i]
        unit["selection_required"] = i in leaders
        chosen.append(unit)
    diagnostic["granular_omissions"] = diagnostic.get("granular_omissions", []) + [_drop(c, "NO_DIRECT_QUERY_MATCH")
                                       for i, c in enumerate(candidates) if i not in relevance and c.get("granular")]
    exact = [b for b in requested if len(b["context_block"]) + 4 <= limit]
    return _pack(exact + chosen, blocks, diagnostic, cap, limit)
