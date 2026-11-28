"""Source-relative selection only. Never infers legal completeness or new text."""
import hashlib
import re

def units(block):
    owner=block.get('law_document_id') or (block.get('pinecone_meta') or {}).get('document_id')
    indexed = block.get('pinecone_meta') or {}
    version = block.get('source_version') or indexed.get('source_version') or ''
    fingerprint = block.get('source_json_sha256') or indexed.get('source_json_sha256') or ''
    return {(owner,s['node_id'],hashlib.sha256(s['text'].encode()).hexdigest(),version,fingerprint)
        for s in block.get('raw_legal_segments',[]) if owner and s.get('node_id') and s.get('text')}

def rendered_units(block):
    copy=dict(block)
    copy['raw_legal_segments']=[s for s in block.get('raw_legal_segments',[])
        if s.get('text') and s['text'] in (block.get('context_block') or '')]
    return units(copy)

def select_order(blocks, cleaned):
    """Requested graph evidence first; remove only proven hierarchical overlap.

    No body slicing, no parent synthesis, no budget increase. Oversized parents
    remain available with diagnostics; their children precede them when present.
    """
    required=set();requested=[];unverified=[]
    for b in blocks:
        if b.get('query_reference_match') or b.get('query_title_match'):
            if b.get('text_source')=='neo4j' and units(b):
                requested.append(b);required |= units(b)
            else:unverified.append(b.get('vector_id'))
    scope=(cleaned.get('retrieval_trace') or {}).get('scope') or {}
    diagnostic={'required_units':[list(x) for x in sorted(required)],'redundant':[],
        'unverified_requested':unverified,'unresolved':bool(scope.get('unresolved_references') or scope.get('ambiguous_references')),
        'basis':'B4 graph-verified query reference/title matches; source-relative only'}
    if not requested:return blocks,diagnostic
    # Match coverage to IDs+hashes, not substrings or cross-document numbers.
    for b in blocks:
        b['selection_required']=bool(units(b)&required)
        b['dependency_required']=False # textual mentions are not mandatory evidence
    has_transitional = bool((cleaned.get('retrieval_trace') or {}).get('transitional_source_ids'))
    def rank(b):
        direct=any(b is x for x in requested)
        oversized=len(b.get('context_block') or '')>5800
        whole_article_after_clauses = has_transitional and not b.get('clause_number')
        return (not b['selection_required'], oversized, whole_article_after_clauses, not direct,
            -len(units(b)&required), -float(b.get('score') or 0),
            str((b.get('pinecone_meta') or {}).get('document_id') or ''),
            str(b.get('vector_id') or ''))
    ordered=sorted(blocks,key=rank);kept=[]
    for b in ordered:
        tokens=units(b)
        cover=next((p for p in kept if tokens and tokens<=rendered_units(p)
            and p.get('text_source')==b.get('text_source')=='neo4j'
            and p.get('verification_state')==b.get('verification_state')
            and p.get('is_active')==b.get('is_active')
            and p.get('effective_from')==b.get('effective_from')
            and p.get('effective_to')==b.get('effective_to')
            and p.get('related_amendments',[])==b.get('related_amendments',[])
            and len(p.get('context_block') or '')<=5800),None)
        if cover:
            diagnostic['redundant'].append({'id':b.get('vector_id'),'reason':'RAW_UNITS_COVERED_BY_SELECTED_PARENT',
                'covered_by':cover.get('vector_id'),'units':[list(x) for x in sorted(tokens)]})
        else:kept.append(b)
    for index,b in enumerate(kept):b['selection_order']=index
    return kept,diagnostic

def _compact_amendment_passage(block):
    """Keep the citation and complete legal units while omitting repeated display headers."""
    from app.rag.evidence_integrity import status_warning

    segments = block.get("raw_legal_segments") or []
    lines = [status_warning(block), block.get("citation")]
    points = {p["id"]: p["number"] for p in (block.get("clause_points") or []) + (block.get("article_points") or [])
              if p.get("id") and p.get("number")}
    if block.get("point_id") and block.get("point_number"):
        points[block["point_id"]] = block["point_number"]
    for unit in segments:
        text = unit["text"]
        if any(text in prev for prev in lines if prev):
            continue
        point = points.get(unit.get("node_id"))
        lines.append(f"{point}) {text}" if point else text)
    body = "\n".join(line for line in lines if line)
    if segments and 0 < len(body) < len(block.get("context_block") or ""):
        block["context_block"] = body
    return block


def data_subject(text):
    """Use the named database type as an operative term in a data-governance query."""
    match = re.search(r"cơ sở dữ liệu (?:về )?(.+?)(?:\s+xe\b|[?.,;]|$)", text, re.I)
    return match[1].casefold() if match and len(match[1].split()) >= 2 else ""


def data_subject_rank(text, subject):
    if not subject:
        return (False, False, 0)
    text = text.casefold()
    match = re.search(r"cơ sở dữ liệu (?:về )?" + re.escape(subject), text)
    if not match:
        return (False, False, 0)
    # Prefer the governing assignment of responsibility over an inventory or
    # cross-reference that only repeats the database name and its operator.
    assignment = bool(re.search(r"có trách nhiệm (?:xây dựng|quản lý|vận hành)", text[:match.start()]))
    return (True, assignment, -match.start())


def prioritize_amendment_passages(blocks, requested, cleaned, question, diagnostic, limit):
    """Preserve independent endpoints ahead of duplicates and unrelated candidates."""
    from app.rag.granular import projections
    from app.rag.steps.lexical import query_tokens

    resolved = cleaned.get("resolved_query") or question
    query = set(query_tokens(resolved))
    subject = data_subject(resolved)
    required = {tuple(row) for row in diagnostic["required_units"]}
    leaders, roles, rejections = [], {}, []
    role_priority = {"amendment": 0, "original": 1, "repeal": 1, "repeal_text": 1,
                     "amendment_text": 0, "commencement": 2, "commencement_exception": 2}

    def topic_score(unit):
        text = (unit.get("point_text") or unit.get("clause_text") or unit.get("article_text") or "").casefold()
        words = set(query_tokens(text))
        return (*data_subject_rank(text, subject), len(query & words))
    diagnostic["projection_rejections"] = rejections
    diagnostic["required_source_roles"] = []
    for block in blocks:
        # A reasonably sized whole clause preserves each of its points and their
        # governing conditions. Prefer the owning Point when available.
        children = list(projections(block, rejections)) if any(
            p.get("point_id") for p in block["amendment_passages"]
        ) or len(block["context_block"]) + 200 > limit else []
        _compact_amendment_passage(block)
        for passage in block["amendment_passages"]:
            node = passage.get("node_id") or passage.get("clause_id") or passage["article_id"]
            owner, role = passage["document_id"], passage["amendment_role"]
            matches = [child for child in children if any(key[1] == node for key in rendered_units(child))]
            if matches:
                selected = min(matches, key=lambda child: len(child["context_block"]))
            elif children and len(block["context_block"]) + 200 > limit and not passage.get("point_id"):
                selected = max(children, key=lambda child: len(query & set(query_tokens(child.get("raw_legal_text") or ""))))
                # A projection of an oversized source is useful, but does not
                # satisfy a requirement for the full original provision.
            else:
                selected = block
            _compact_amendment_passage(selected)
            selected["selection_required"] = True
            if selected is not block:
                actual_edges = selected.setdefault("amendment_passages", [])
                if passage not in actual_edges:
                    actual_edges.append(passage)
            role_key = (owner, role)
            diagnostic["required_source_roles"].append({"document_id": owner, "role": role, "node_id": node})
            required.update(key for key in units(block) if key[1] == node)
            previous = roles.get(role_key)
            if previous is None or role == "original" and topic_score(selected) > topic_score(previous):
                roles[role_key] = selected
            if not any(selected is old for old in leaders):
                leaders.append(selected)
    diagnostic["required_units"] = [list(row) for row in sorted(required)]
    # Independent comparison endpoints first, then one operative instruction
    # per owner/role before repeated hits or commencement details.
    with_successor_text = {owner for owner, role in roles if role == "amendment_text"}
    def priority(item):
        (owner, role), block = item
        if role == "amendment" and owner in with_successor_text:
            overlap = len(query & set(query_tokens(block.get("raw_legal_text") or "")))
            successor = roles[(owner, "amendment_text")]
            if overlap < 4 or (subject and topic_score(block) < topic_score(successor)):
                return 3
        return role_priority[role]

    role_leaders = [value for _, value in sorted(roles.items(), key=priority)]
    blocks_in_order = role_leaders + requested + leaders
    return list({id(block): block for block in blocks_in_order}.values())


def finish_selection(context, diagnostic):
    covered=set().union(*(rendered_units(e.metadata) for e in context.evidence)) if context.evidence else set()
    required={tuple(x) for x in diagnostic['required_units']}
    missing=required-covered
    diagnostic.update(selected_units=[list(x) for x in sorted(covered)],
        missing_required_units=[list(x) for x in sorted(missing)],
        state='UNRESOLVED' if diagnostic['unresolved'] else 'SOURCE_UNVERIFIED' if diagnostic['unverified_requested'] else
            'INCOMPLETE' if missing else 'SOURCE_RELATIVE_COVERAGE_ONLY' if required else 'UNKNOWN_REQUIREMENTS')
    diagnostic['ordering']=[{'evidence_id':e.evidence_id,'stable_id':e.stable_id.model_dump(),
        'reason':'REQUESTED_SOURCE_COVERAGE' if e.metadata.get('selection_required') else 'SUPPORTING_EVIDENCE'} for e in context.evidence]
    context.stats['selection']=diagnostic
