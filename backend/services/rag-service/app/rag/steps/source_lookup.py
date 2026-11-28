"""Documentary retrieval. References select source passages, never an applicability ruling."""
import re

from app.rag.steps.lexical import query_tokens
from app.rag.steps.scope import PROVISION_LOOKUP

# A dated commencement question can refer to exceptions in individual clauses.
# Read the date from the operative clause, not the document's publication metadata.
_DATED_CLAUSES = """
MATCH (d:Document)-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)-[:HAS_CLAUSE]->(c:Clause)
WHERE d.id IN $owners AND ch.document_id=d.id AND a.document_id=d.id AND c.document_id=d.id
  AND toLower(c.text) CONTAINS 'hiệu lực'
  AND toLower(c.text) =~ $date_pattern
RETURN d.id AS document_id,ch.id AS chapter_id,a.id AS article_id,c.id AS clause_id
ORDER BY a.id,c.id LIMIT 21
"""

_COMMENCEMENT_REQUEST = re.compile(
    r"\bhiệu lực(?:\s+thi hành)?\s+(?:kể\s+)?(?:từ\s+)?(?:ngày nào|khi nào|bao giờ)\b"
    r"|\bngày\s+(?:có\s+)?hiệu lực(?:\s+thi hành)?\s+là\s+(?:ngày\s+)?nào\b"
)
_GENERAL_COMMENCEMENT = (
    r"(?is)^\s*(?:nghị định|thông tư|quyết định|nghị quyết|(?:bộ )?luật|văn bản) này"
    r"\s+có hiệu lực(?:\s+thi hành)?\s+(?:kể\s+)?từ ngày"
    r"\s+\d{1,2}\s+tháng\s+\d{1,2}\s+năm\s+\d{4}\s*\.?\s*$"
)


def _commencement_rows(engine, owner, diagnostics):
    """Read at most one unambiguous general commencement clause for a resolved owner."""
    lookup = diagnostics["commencement_lookup"] = {"document_id": owner}
    try:
        with engine.neo_session() as session:
            rows = [dict(row) for row in session.run(
                _DATED_CLAUSES, owners=[owner], date_pattern=_GENERAL_COMMENCEMENT)]
    except Exception as exc:
        lookup["error"] = type(exc).__name__
        return []
    lookup["matched"] = len(rows)
    return rows if len(rows) == 1 and rows[0]["document_id"] == owner else []

# Only use pairs with an adjudicated source and two current owner-matched passages.
# Return the source even when the question names an incorrect target. Do not expand
# that asserted target into a legal relationship.
_AMENDMENT_PAIR = """
MATCH (d:Document)-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)
      -[r:AMENDS]->(c:Clause)<-[:HAS_CLAUSE]-(ta:Article)<-[:HAS_ARTICLE]-(tc:Chapter)<-[:HAS_CHAPTER]-(t:Document)
WHERE d.id IN $sources AND ch.document_id=d.id AND a.document_id=d.id
  AND ($articles IS NULL OR a.id IN $articles)
  AND ($target_owners IS NULL OR t.id IN $target_owners)
  AND all(ref IN $targets WHERE toString(ta.number)=ref.article_number
      AND (ref.clause_number IS NULL OR toString(c.number)=ref.clause_number) AND ref.point_number IS NULL)
  AND t.id<>d.id AND tc.document_id=t.id AND ta.document_id=t.id AND c.document_id=t.id
  AND r.source_ref=a.id AND r.target_ref=c.id AND r.source_instruction=a.title
  AND r.source_text=a.text AND r.target_text=c.text AND r.source_document_title=d.title
  AND r.source_json_sha256 IS NOT NULL AND r.target_json_sha256 IS NOT NULL
WITH d,ch,a,r,c,ta,tc,t,
     size([w IN $terms WHERE toLower(ta.title) CONTAINS w]) AS hits
WHERE $articles IS NOT NULL OR hits > 0 OR NOT (t.id IN $owners)
   OR ($target_owners IS NOT NULL AND size($targets) = 1 AND $targets[0].clause_number IS NOT NULL)
ORDER BY (t.id IN $owners) DESC, hits DESC,a.id
LIMIT 2
RETURN {document_id:d.id,chapter_id:ch.id,article_id:a.id,verified_text:r.source_text,document_status:d.status,source_json_sha256:r.source_json_sha256} AS source,
       {document_id:t.id,chapter_id:tc.id,article_id:ta.id,clause_id:c.id,verified_text:r.target_text,document_status:t.status,source_json_sha256:r.target_json_sha256} AS target
"""

_TRANSITIONAL = """
MATCH (d:Document)-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)-[:HAS_CLAUSE]->(c:Clause)
WHERE ($owners IS NULL OR d.id IN $owners) AND ch.document_id=d.id AND a.document_id=d.id AND c.document_id=d.id
  AND toLower(a.title) CONTAINS 'chuyển tiếp' AND toLower(c.text) CONTAINS 'cấp trước'
  AND any(phrase IN $subjects WHERE toLower(c.text) CONTAINS phrase)
RETURN d.id AS document_id,ch.id AS chapter_id,a.id AS article_id,c.id AS clause_id,c.text AS operative_text
ORDER BY d.id,a.id,c.id
"""


_REPEALS_ARTICLE_TEXT = """
MATCH (d:Document)-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)-[:HAS_CLAUSE]->(c:Clause)
WHERE d.id IN $owners AND ch.document_id=d.id AND a.document_id=d.id AND c.document_id=d.id
  AND toLower(c.text) CONTAINS 'bãi bỏ'
  AND any(pat IN $patterns WHERE toLower(c.text) =~ pat)
RETURN d.id AS document_id,ch.id AS chapter_id,a.id AS article_id,c.id AS clause_id
ORDER BY d.id,a.id,c.id LIMIT 4
"""


def transitional_rows(session, question, owners):
    # Match the subject of the permit, excluding generic words about its date or validity.
    subject = re.search(r"\bgiấy\s+(?:cho\s+)?phép\s+(.+?)\s+(?:được\s+)?cấp trước\b", question)
    if not subject:
        return []
    words = subject[1].split()
    phrases = [" ".join(words[i:i+3]) for i in range(len(words)-2)]
    if not phrases:
        return []
    rows = [dict(r) for r in session.run(_TRANSITIONAL, owners=owners, subjects=phrases)]
    terms = set(query_tokens(subject[1])) - {"dùng", "sử", "dụng"}
    rows = [r for r in rows if terms and terms <= set(query_tokens(r["operative_text"]))]
    if not rows:
        return []
    references = []
    for row in rows:
        for number in re.findall(r"\bĐiều\s+(\d+[a-zđ]?)\s+của Nghị định này", row["operative_text"], re.I):
            ref = dict(document_id=row["document_id"], article_number=number, clause_number=None, point_number=None)
            if ref not in references:
                references.append(ref)
    matched_owners = sorted({r["document_id"] for r in rows})
    dates = session.run(_DATED_CLAUSES, owners=matched_owners,
                        date_pattern=r"(?is)^\s*nghị định này có hiệu lực(?: thi hành)? (?:kể )?từ ngày\s+.*")
    rows.extend(dict(r) for r in dates)
    if references:
        # Check if another document in the matched transitional set repeals a
        # referenced article (generic graph text lookup, no hardcoded IDs).
        for ref in references:
            other_owners = [o for o in matched_owners if o != ref["document_id"]]
            if other_owners:
                pat = rf"(?is).*bãi bỏ[^;\n]*(?:^|[^0-9a-zđ])điều\s+{re.escape(str(ref['article_number']))}(?![0-9a-zđ]).*"
                try:
                    repeals = [dict(r) for r in session.run(_REPEALS_ARTICLE_TEXT, owners=other_owners, patterns=[pat])]
                    for rep in repeals:
                        if not any(r.get("clause_id") == rep.get("clause_id") for r in rows):
                            rows.append(rep)
                except Exception:
                    pass
        rows.extend(dict(r) for r in session.run(PROVISION_LOOKUP, provisions=references))
    return rows


def recording_deadline(text):
    text = text.casefold()
    return bool(re.search(r"video|clip|camera|ghi hình|hình ảnh|ghi âm", text)
                and re.search(r"vi phạm|xử phạt|xử lý", text)
                and re.search(r"thời hạn|thời hiệu|bao lâu|đến khi nào", text)
                and re.search(r"sử dụng|dùng làm (?:căn cứ|bằng chứng)|giá trị", text))


_RECORDING_CLAUSES = """
MATCH (d:Document)-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)-[:HAS_CLAUSE]->(rule:Clause)
WHERE ($owners IS NULL OR d.id IN $owners)
  AND ch.document_id=d.id AND a.document_id=d.id AND rule.document_id=d.id
  AND toLower(rule.text) CONTAINS 'thời hạn sử dụng kết quả'
  AND toLower(rule.text) CONTAINS 'thiết bị' AND toLower(rule.text) CONTAINS 'vi phạm'
MATCH (a)-[:HAS_CLAUSE]->(c:Clause)
WHERE c.document_id=d.id AND (c=rule OR (toLower(rule.text) CONTAINS 'thời hiệu xử phạt'
  AND toLower(c.text) STARTS WITH 'thời hiệu xử phạt'))
RETURN DISTINCT d.id AS document_id,ch.id AS chapter_id,a.id AS article_id,c.id AS clause_id
ORDER BY document_id,article_id,clause_id
"""


def focused_evidence(blocks, trace, understanding):
    """Keep literal requests and suppress substitutes for narrowly scoped source questions."""
    named_targets = set(understanding.get("target_document_ids") or [])
    proved_target = trace.get("verified_pair_target")
    source_ids = understanding.get("source_document_ids") or []
    source_survives = any(b.get("query_reference_match") and b.get("text_source") == "neo4j"
                          and b.get("law_document_id") in source_ids for b in blocks)
    contested = (source_survives and trace.get("amendment_identity_question")
                 and proved_target and named_targets and proved_target not in named_targets
                 and not understanding.get("comparison_query") and not understanding.get("target_provisions"))
    exclusive = trace.get("recording_deadline") and not trace.get("mixed_deadline_query")
    if not exclusive and not contested:
        return blocks
    units = {tuple(pair) for pair in trace.get("deadline_units", [])}
    kept = []
    for block in blocks:
        meta = block["pinecone_meta"]
        owner = block["law_document_id"]
        unit = (owner, meta.get("clause_id") or meta.get("article_id"))
        literal = block.get("query_reference_match") or block.get("query_title_match")
        if exclusive and unit not in units and not literal:
            reason = "NO_RECORDING_DEADLINE_SOURCE"
        elif contested and owner in named_targets and not literal:
            reason = "NAMED_TARGET_WITHOUT_AMENDMENT_PROOF"
        else:
            kept.append(block)
            continue
        trace["dropped"].append({"id": block["vector_id"], "reason": reason})
    return kept


def documentary_rows(engine, question, understanding, owners, diagnostics, reference_rows=()):
    if owners == []:
        return []
    text = question.casefold()
    month = re.search(r"\btháng\s+(0?[1-9]|1[0-2])\s+năm\s+(\d{4})\b", text)
    asks_commencement = bool(_COMMENCEMENT_REQUEST.search(text))
    try:
        if recording_deadline(text):
            diagnostics["recording_deadline"] = True
            diagnostics["mixed_deadline_query"] = bool(re.search(
                r"mức phạt|phạt bao nhiêu|ngoài ra|đồng thời|và (?:có bị|tôi còn|cho hỏi)", text))
            with engine.neo_session() as session:
                rows = [dict(r) for r in session.run(_RECORDING_CLAUSES, owners=owners)]
            diagnostics["deadline_units"] = [[r["document_id"], r["clause_id"]] for r in rows]
            if rows or not diagnostics["mixed_deadline_query"]:
                return rows
        if "cấp trước" in text and re.search(r"\bgiấy\s+(?:cho\s+)?phép\b", text):
            with engine.neo_session() as session:
                rows = transitional_rows(session, text, owners)
            if rows:
                diagnostics["transitional_source_ids"] = [r.get("clause_id") or r["article_id"] for r in rows]
                return rows
        if not owners:
            return []
        if month and re.search(r"hiệu lực|thi hành", text):
            pattern = r"(?is).*\btháng\s+0?" + str(int(month[1])) + r"\s+năm\s+" + month[2] + r"\b.*"
            with engine.neo_session() as session:
                rows = [dict(r) for r in session.run(_DATED_CLAUSES, owners=owners, date_pattern=pattern)]
            diagnostics["dated_clauses_matched"] = len(rows)
            return rows[:20]
        sources = understanding.get("source_document_ids") or []
        articles = [r["article_id"] for r in reference_rows if r.get("document_id") in sources
                    and not r.get("clause_id")]
        targets = understanding.get("target_provisions") or []
        implicit = len(owners) == 1 and len(set(articles)) == 1 and not any(
            ref.get("role") == "target" for ref in understanding.get("document_references", []))
        if (len(owners) >= 2 or implicit) and sources and re.search(r"\bsửa\b|bổ sung", text):
            historical = historical_amendment_comparison(text)
            target_owners = None
            if historical and not implicit:
                named_targets = any(ref.get("role") == "target"
                                    for ref in understanding.get("document_references", []))
                target_owners = (understanding.get("target_document_ids") or []) if named_targets else owners
            if historical and understanding.get("source_provisions") and not articles:
                return []
            with engine.neo_session() as session:
                lookup = dict(sources=sources, owners=owners, terms=query_tokens(text),
                              articles=articles if implicit or (historical and articles) else None,
                              target_owners=target_owners)
                scoped_targets = targets if implicit or asks_commencement or historical else []
                pairs = list(session.run(_AMENDMENT_PAIR, **lookup, targets=scoped_targets))
                unambiguous = len(pairs) == 1
                if not pairs and scoped_targets and not (implicit or historical):
                    pairs = list(session.run(_AMENDMENT_PAIR, **lookup, targets=[]))
                pair = pairs[0] if pairs and (unambiguous or not (implicit or historical)) else None
            if pair:
                target = pair["target"]
                if historical:
                    target = {**target, "historical_target": True}
                diagnostics["amendment_identity_question"] = bool(re.search(
                    r"có phải|có sửa|sửa (?:đổi )?văn bản nào|có đúng", text))
                diagnostics["verified_pair_target"] = target["document_id"]
                in_scope = implicit or target["document_id"] in owners
                rows = [pair["source"]] + ([target] if in_scope else [])
                if asks_commencement and unambiguous and in_scope:
                    rows.extend(_commencement_rows(engine, pair["source"]["document_id"], diagnostics))
                return rows
        if (asks_commencement and len(owners) == 1 and not targets
                and not understanding.get("source_provisions") and not understanding.get("amendment_query")):
            return _commencement_rows(engine, owners[0], diagnostics)
    except Exception as exc:
        diagnostics["documentary_lookup_error"] = type(exc).__name__
    return []


def historical_amendment_comparison(question):
    text = question.casefold()
    return bool(re.search(r"\bsửa\b|bổ sung", text) and re.search(
        r"\bbản gốc\b|\b(?:nội dung|quy định|điều khoản)\s+"
        r"(?:gốc|trước khi (?:được )?(?:sửa đổi|bổ sung))\b", text))


def asks_current_applicability(question):
    # Asking for legal effect at a date or a decision in a particular case is
    # different from requesting what the document says.
    return bool(re.search(
        r"còn hiệu lực|còn áp dụng|đang áp dụng|(?:có(?:\s+thể)?|được|còn(?:\s+được)?) áp dụng|"
        r"quyết định áp dụng|áp dụng (?:cho|với|tại|mức|quy định|nội dung|phần)|"
        r"có hiệu lực (?:hay|không|áp dụng|chưa)|hiện hành|hiện nay|hôm nay",
        question.casefold(),
    ))


def source_reading(cleaned, question):
    text = question + "\n" + (cleaned.get("original") or "")
    historical = bool(re.search(r"nguyên văn|bản gốc|nguyên bản|văn bản cũ", text, re.I))
    if asks_current_applicability(text) or cleaned.get("as_of_date") and not historical:
        return False
    return historical or cleaned.get("intent") == "rule_lookup" or bool(
        (cleaned.get("query_understanding") or {}).get("comparison_query"))


def mark_source_only(block, as_of):
    block["applicability"] = {
        "document_state": block.get("verification_state", "unknown"),
        "provision_state": "unverified", "as_of_date": as_of,
        "use": "source_only", "conclusion_allowed": False,
    }


def temporal_position(block, as_of):
    if not as_of:
        return "UNSPECIFIED"
    dates = [str(block.get(key) or "") for key in ("law_date_enacted", "law_date_effective", "effective_from")]
    known = [value for value in dates if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)]
    if any(value > as_of for value in known):
        return "LATER_SOURCE"
    start = str(block.get("effective_from") or block.get("law_date_effective") or "")
    end = str(block.get("effective_to") or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
        return "OUTSIDE_WINDOW" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", end) and as_of > end else "WITHIN_DOCUMENT_DATES"
    return "DATES_UNVERIFIED"


def allow_status(block, strict, reading, as_of):
    state = block.get("verification_state", "unknown")
    if (reading and block.get("amendment_passages") and block.get("text_source") == "neo4j"
            and state != "active"):
        mark_source_only(block, as_of)
        block["applicability"]["temporal_position"] = temporal_position(block, as_of)
        return True
    position = temporal_position(block, as_of)
    if position in {"LATER_SOURCE", "OUTSIDE_WINDOW"}:
        if reading and block.get("text_source") == "neo4j":
            mark_source_only(block, as_of)
            block["applicability"]["temporal_position"] = position
            return True
        return False
    if as_of and block.get("text_source") == "neo4j":
        mark_source_only(block, as_of)
        block["applicability"]["temporal_position"] = position
        if position == "WITHIN_DOCUMENT_DATES":
            return True
    if state == "active":
        return True
    verified_source = (block.get("text_source") == "neo4j" and block.get("law_document_id")
                       and not block.get("enrichment_missing"))
    documentary = bool(reading and verified_source and state == "partial")
    if state == "partial":
        mark_source_only(block, as_of)
    return not strict or documentary
