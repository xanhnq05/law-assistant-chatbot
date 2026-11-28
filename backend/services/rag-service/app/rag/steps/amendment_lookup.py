"""Bounded, owner-scoped reads of amendment endpoints from the serving graph."""
import re

from app.rag.steps.lexical import query_tokens


_OPERATIONS = {"AMENDS", "ADDS", "REPLACES", "REPEALS"}
_LIMIT = 4
_CHANGE_REQUEST = re.compile(r"\bsửa\b|bổ sung|bãi bỏ|thay thế|trước và sau|hợp nhất", re.I)
_DATE_REQUEST = re.compile(r"hiệu lực|tính đến|tại thời điểm|hiện hành|hợp nhất|trước và sau|\bqua\b", re.I)
_TOPIC_STOP = {
    "nghị", "định", "luật", "thông", "tư", "khoản", "điểm", "điều", "văn", "bản",
    "sửa", "đổi", "sung", "bãi", "bỏ", "thay", "thế", "quy", "trước", "sau",
    "nào", "những", "khác", "biệt", "số", "hợp", "nhất", "đầy", "đủ",
}

# Starting at a named document or an already confirmed endpoint supports either
# direction without treating the reverse copy of an edge as independent proof.
_LINKS = """
MATCH (owner:Document)-[:HAS_CHAPTER]->(sch:Chapter)-[:HAS_ARTICLE]->(sa:Article)
MATCH (sa)-[:HAS_CLAUSE|HAS_POINT*0..2]->(seed)
WHERE owner.id IN $owners AND sch.document_id=owner.id AND sa.document_id=owner.id
  AND seed.document_id=owner.id
  AND (size($seeds)=0 OR any(s IN $seeds WHERE s.owner=owner.id
    AND ((s.node IS NOT NULL AND seed.id=s.node)
      OR (s.descendants AND seed.clause_id=s.node)
      OR (s.node IS NULL AND sa.id=s.article))))
MATCH (seed)-[r:AMENDS|ADDS|REPLACES|REPEALS]-(other)
WITH DISTINCT r, startNode(r) AS src, endNode(r) AS dst
WHERE src.document_id<>dst.document_id
  AND (size($named)<2 OR (src.document_id IN $named AND dst.document_id IN $named))
  AND (size($operations)=0 OR type(r) IN $operations)
MATCH (d:Document {id:src.document_id})-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)
MATCH (a)-[:HAS_CLAUSE|HAS_POINT*0..2]->(src)
MATCH (t:Document {id:dst.document_id})-[:HAS_CHAPTER]->(tc:Chapter)-[:HAS_ARTICLE]->(ta:Article)
MATCH (ta)-[:HAS_CLAUSE|HAS_POINT*0..2]->(dst)
WHERE ch.document_id=d.id AND a.document_id=d.id AND tc.document_id=t.id AND ta.document_id=t.id
OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(sc:Clause)-[:HAS_POINT]->(src)
WHERE sc.document_id=d.id
OPTIONAL MATCH (ta)-[:HAS_CLAUSE]->(dc:Clause)-[:HAS_POINT]->(dst)
WHERE dc.document_id=t.id
WITH r,src,dst,d,ch,a,t,tc,ta,sc,dc,[a.title,ta.title,src.text,dst.text] AS bodies
WITH r,src,dst,d,ch,a,t,tc,ta,sc,dc,
  size([w IN $terms WHERE any(text IN bodies WHERE toLower(coalesce(text,'')) CONTAINS w)])
  + 3 * size([w IN $phrases WHERE any(text IN bodies WHERE toLower(coalesce(text,'')) CONTAINS w)]) AS hits
WHERE (NOT src:Point OR sc IS NOT NULL) AND (NOT dst:Point OR dc IS NOT NULL)
  AND (size($seeds)>0 OR hits>=2 OR (size($named)>1 AND size($operations)=1 AND size($terms)<2))
RETURN type(r) AS operation,hits,
       r.proof_status AS proof_status,r.proof_kind AS proof_kind,r.basis AS basis,
       r.source_ref AS source_ref,r.target_ref AS target_ref,
       r.source_text AS source_text,r.target_text AS target_text,
       r.source_instruction AS source_instruction,r.source_document_title AS source_document_title,
       {document_id:d.id,chapter_id:ch.id,article_id:a.id,
        clause_id:CASE WHEN src:Clause THEN src.id ELSE sc.id END,
        point_id:CASE WHEN src:Point THEN src.id END,node_id:src.id,
        verified_text:src.text,article_title:a.title,document_title:d.title,document_number:d.number,
        article_number:a.number,clause_number:CASE WHEN src:Clause THEN src.number ELSE sc.number END,
        current_hash:d.source_json_sha256,source_json_sha256:r.source_json_sha256} AS source,
       {document_id:t.id,chapter_id:tc.id,article_id:ta.id,
        clause_id:CASE WHEN dst:Clause THEN dst.id ELSE dc.id END,
        point_id:CASE WHEN dst:Point THEN dst.id END,node_id:dst.id,
        verified_text:dst.text,article_title:ta.title,document_title:t.title,
        article_number:ta.number,clause_number:CASE WHEN dst:Clause THEN dst.number ELSE dc.number END,
        current_hash:t.source_json_sha256,source_json_sha256:r.target_json_sha256} AS target
ORDER BY hits DESC, (proof_status='valid') DESC, source.node_id, target.node_id
LIMIT 24
"""

# Importers may have only the instruction and a pending target. That text is
# still a lawful quotation when its named owner and the request both match.
_INSTRUCTIONS = """
MATCH (d:Document)-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)
MATCH (a)-[:HAS_CLAUSE*0..1]->(n)
WHERE ($owners IS NULL OR d.id IN $owners) AND ch.document_id=d.id AND a.document_id=d.id AND n.document_id=d.id
  AND (n:Clause OR NOT (n)-[:HAS_CLAUSE]->())
OPTIONAL MATCH (n)-[:HAS_POINT]->(p:Point)
WHERE n:Clause AND p.document_id=d.id
WITH d,ch,a,n, toLower(coalesce(n.text,'')+' '+reduce(body='',text IN collect(p.text) | body+' '+text)) AS operative
WITH d,ch,a,n,operative, toLower(coalesce(a.title,''))+' '+operative AS body
WITH d,ch,a,n,operative,body,
  size([w IN $terms WHERE body CONTAINS w]) + 3 * size([w IN $phrases WHERE body CONTAINS w]) AS hits
WITH d,ch,a,n,operative,body,hits,
    any(u IN $linked WHERE d.id<>u.owner AND operative CONTAINS u.number
      AND operative CONTAINS u.article AND (u.clause IS NULL OR operative CONTAINS u.clause)) AS linked,
    any(w IN $numbers WHERE NOT toLower(d.number) STARTS WITH w AND body CONTAINS w) AS names_another
WHERE any(w IN $verbs WHERE operative CONTAINS w)
  AND (linked OR (size($linked)=0 AND names_another AND hits >= 3))
WITH d,ch,a,n,hits,linked,CASE WHEN operative STARTS WITH 'bãi bỏ' THEN 'repeal_text' ELSE 'amendment_text' END AS role
ORDER BY linked DESC,hits DESC,(n:Clause) DESC,n.id
WITH d,role,collect({document_id:d.id,chapter_id:ch.id,article_id:a.id,
      clause_id:CASE WHEN n:Clause THEN n.id END,article_title:a.title,
      node_id:n.id,verified_text:n.text,amendment_role:role,linked_quotation:linked})[0] AS candidate
RETURN candidate ORDER BY candidate.linked_quotation DESC,d.id,role LIMIT 12
"""

_RELATED_COMMENCEMENT = """
MATCH (d:Document {id:$owner})-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)-[:HAS_CLAUSE]->(c:Clause)
WHERE ch.document_id=d.id AND a.document_id=d.id AND c.document_id=d.id
  AND toLower(c.text) CONTAINS 'hiệu lực'
  AND EXISTS { MATCH (a)-[:HAS_CLAUSE]->(general:Clause) WHERE general.id IN $general }
  AND (c.id IN $general OR any(ref IN $addresses WHERE toLower(c.text) CONTAINS ref))
RETURN d.id AS document_id,ch.id AS chapter_id,a.id AS article_id,c.id AS clause_id,
       c.id AS node_id,c.text AS verified_text
ORDER BY (c.id IN $general) DESC,c.id LIMIT 3
"""

_RELATED_INSTRUCTIONS = """
MATCH (d:Document)-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)-[:HAS_CLAUSE]->(c:Clause)
WHERE d.id IN $owners AND ch.document_id=d.id AND a.document_id=d.id AND c.document_id=d.id
  AND any(u IN $targets WHERE toLower(a.title) =~ u.article AND toLower(c.text) =~ u.clause)
WITH d,ch,a,c,size([w IN $terms WHERE toLower(c.text) CONTAINS w]) AS hits
WHERE hits>=2
RETURN d.id AS document_id,ch.id AS chapter_id,a.id AS article_id,c.id AS clause_id,
       c.id AS node_id,c.text AS verified_text,'amendment_text' AS amendment_role,
       a.number AS article_number,c.number AS clause_number
ORDER BY hits DESC,c.id LIMIT 3
"""


def _topic(question):
    terms = [w for w in query_tokens(question) if w not in _TOPIC_STOP and not w.isnumeric()]
    phrases = {phrase for phrase in re.findall(r"(?=(\b[^\W\d_]+\s+[^\W\d_]+\s+[^\W\d_]+\b))",
                                               question.casefold())
               if set(query_tokens(phrase)) <= set(terms) and len(query_tokens(phrase)) >= 2}
    return terms, sorted(phrases)


def _proven(row):
    source, target = row["source"], row["target"]
    if row["operation"] not in _OPERATIONS or source["document_id"] == target["document_id"]:
        return False
    if any(not side.get("verified_text") or not re.fullmatch(r"[a-f0-9]{64}", side.get("source_json_sha256") or "")
           or side.get("current_hash") and side["current_hash"] != side["source_json_sha256"]
           for side in (source, target)):
        return False
    if (row.get("source_ref"), row.get("target_ref"), row.get("source_text"), row.get("target_text")) != (
        source["node_id"], target["node_id"], source["verified_text"], target["verified_text"]
    ):
        return False
    return row.get("proof_status") == "valid" or (
        row["operation"] == "AMENDS" and not source.get("clause_id") and target.get("clause_id")
        and not target.get("point_id") and row.get("source_instruction")
        and row["source_instruction"] == source.get("article_title")
        and row.get("source_document_title") == source.get("document_title")
    )


def amendment_evidence(engine, question, owners, refs, diagnostics, is_ready):
    """Return separately citable passages and distinguish quotation from proof."""
    if not owners or not _CHANGE_REQUEST.search(question):
        return []
    owners = [owner for owner in owners if is_ready({"document_id": owner})]
    if not owners:
        return []
    # Literal provision lookups use seed identity rather than a topic guess.
    seeds = []
    for row in refs:
        if row.get("document_id") in owners:
            point = row.get("referenced_point_id") or row.get("point_id")
            seeds.append({"owner": row["document_id"], "article": row["article_id"],
                          "node": point or row.get("clause_id"), "descendants": bool(not point and row.get("clause_id"))})
    terms, phrases = _topic(question)
    repeal_only = bool(re.search(r"bãi bỏ", question, re.I) and not re.search(r"sửa|bổ sung|thay thế|hợp nhất", question, re.I))
    roles = {"REPEALS": "repeal", "AMENDS": "amendment", "ADDS": "amendment", "REPLACES": "amendment"}
    diagnostics["amendment_lookup"] = report = {"pairs": [], "physical_only": [], "text_only": []}
    evidence, seen, frontier, linked, target_addresses = [], set(), [], [], []
    try:
        with engine.neo_session() as session:
            for hop in range(2):
                # Follow only a confirmed endpoint on hop two. Unproved links
                # cannot cross scope or become a starting point for chaining.
                rows = [dict(row) for row in session.run(
                    _LINKS, owners=owners if hop == 0 else sorted({s["owner"] for s in frontier}),
                    named=owners, seeds=seeds if hop == 0 else frontier,
                    terms=terms, phrases=phrases, operations=["REPEALS"] if repeal_only else [],
                )]
                diverse = []
                if hop == 0 and len(owners) >= 3 and not seeds and not repeal_only:
                    # An independent verified source for a different amendment
                    # layer gets a bounded slot ahead of sibling edges.
                    by_owner = {}
                    for row in rows:
                        if _proven(row) and row["hits"] >= 3:
                            by_owner.setdefault(row["source"]["document_id"], row)
                    diverse = list(by_owner.values())
                    rows = diverse + [r for r in rows if r not in diverse]
                frontier = []
                best = None
                for row in rows:
                    if (best is not None and hop == 0 and not seeds and not repeal_only and row not in diverse
                            and row["hits"] < 0.72 * best):
                        continue
                    source, target = row["source"], row["target"]
                    record = {"type": row["operation"], "source_id": source["node_id"], "target_id": target["node_id"],
                              "source_document_id": source["document_id"], "target_document_id": target["document_id"]}
                    key = tuple(record.values())
                    if key in seen or not all(is_ready(s) for s in (source, target)):
                        continue
                    seen.add(key)
                    if not _proven(row):
                        report["physical_only"].append(record)
                        role = "repeal_text" if row["operation"] == "REPEALS" else "amendment_text"
                        if (len(report["text_only"]) < _LIMIT and source["document_id"] in owners
                                and source.get("verified_text") and source["node_id"] not in report["text_only"]):
                            report["text_only"].append(source["node_id"])
                            evidence.append({**source, "source_json_sha256": source.get("current_hash"),
                                             "amendment_role": role})
                        continue
                    if row.get("proof_kind"):
                        record["proof_kind"] = row["proof_kind"]
                    report["pairs"].append(record)
                    best = row["hits"] if best is None else best
                    if target.get("article_number") and target.get("clause_number"):
                        article, clause = (re.escape(str(target[field])) for field in ("article_number", "clause_number"))
                        address = {"article": rf"(?s).*(?:^|\s)điều\s+{article}(?![0-9a-zđ]).*",
                                   "clause": rf"(?s)^\s*(?:sửa đổi|bổ sung|thay thế)[^:\n]*\bkhoản\s+{clause}\b.*"}
                        if address not in target_addresses:
                            target_addresses.append(address)
                    if source.get("document_number") and source.get("article_number"):
                        link = {"owner": source["document_id"], "number": source["document_number"].casefold(),
                                "article": f"điều {source['article_number']}",
                                "clause": f"khoản {source['clause_number']}" if source.get("clause_number") else None}
                        if link not in linked:
                            linked.append(link)
                    for side, role in ((source, roles[row["operation"]]), (target, "original")):
                        evidence.append({**side, "amendment_role": role, "verified_edge": record, "proof_required": True})
                        frontier.append({"owner": side["document_id"], "article": side["article_id"], "node": side["node_id"]})
                    if len(report["pairs"]) == _LIMIT:
                        break
                if not frontier or len(report["pairs"]) == _LIMIT:
                    break
            lookups = []
            if len(owners) > 1 and not seeds and not (repeal_only and report["pairs"]):
                lookups.append({"owners": owners, "linked": []})
            if linked and not repeal_only and _DATE_REQUEST.search(question):
                lookups.append({"owners": owners if len(owners) > 1 else None, "linked": linked[:2]})
            if lookups:
                numbers = re.findall(r"\b\d+\s*/\s*\d{4}\b", question)
                numbers = [re.sub(r"\s+", "", number) for number in numbers]
                verbs = ["bãi bỏ"] if repeal_only else ["sửa đổi", "bổ sung", "bãi bỏ", "thay thế"]
                for scope in lookups:
                    for record in session.run(_INSTRUCTIONS, numbers=numbers, terms=terms, phrases=phrases, verbs=verbs, **scope):
                        row = record["candidate"]
                        if not row.get("verified_text") or not is_ready(row):
                            continue
                        existing = next((r for r in evidence if r.get("node_id") == row["node_id"]), None)
                        if existing is not None:
                            if row.get("linked_quotation"):
                                existing["linked_quotation"] = True
                            continue
                        if row["amendment_role"] == "amendment_text" and not row.get("linked_quotation") and any(
                                r["document_id"] == row["document_id"] and r["amendment_role"] == "amendment" for r in evidence):
                            continue
                        report["text_only"].append(row["node_id"])
                        evidence.append(row)
                successors = sorted({row["document_id"] for row in evidence if row.get("linked_quotation")})
                if successors and target_addresses:
                    for record in session.run(_RELATED_INSTRUCTIONS, owners=successors, targets=target_addresses[:3], terms=terms):
                        row = dict(record)
                        if is_ready(row) and not any(r.get("node_id") == row["node_id"] for r in evidence):
                            report["text_only"].append(row["node_id"])
                            evidence.append({**row, "linked_quotation": True})
    except Exception as exc:
        report["error"] = type(exc).__name__
    report["relationship_proof_missing"] = bool(report["physical_only"] or report["text_only"])
    if evidence and _DATE_REQUEST.search(question):
        from app.rag.steps.source_lookup import _commencement_rows

        for owner in dict.fromkeys(row["document_id"] for row in evidence if row["amendment_role"] != "original"):
            general = _commencement_rows(engine, owner, diagnostics)
            if not general:
                continue
            general_ids = {row["clause_id"] for row in general}
            addresses = [f"khoản {row['clause_number']} điều {row['article_number']}" for row in evidence
                         if row["document_id"] == owner and row.get("article_number") and row.get("clause_number")]
            try:
                with engine.neo_session() as session:
                    candidates = [dict(r) for r in session.run(_RELATED_COMMENCEMENT, owner=owner,
                                                               general=sorted(general_ids), addresses=addresses)]
            except Exception:
                candidates = general
            cross_scope = owner not in owners and any(r.get("linked_quotation") and r["document_id"] == owner for r in evidence)
            evidence.extend({**row, "amendment_role": "commencement" if row["clause_id"] in general_ids else "commencement_exception",
                             "linked_quotation": cross_scope}
                            for row in candidates if is_ready(row))
    return evidence
