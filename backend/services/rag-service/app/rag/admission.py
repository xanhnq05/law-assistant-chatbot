"""Internal B6 delivery receipt, stored in existing LegalContext.stats.

Whole evidence only: partial is a reserved state, never emitted by this policy.
No public model changes; no retrieval. Scope: Nhan review before merge.
"""

from app.rag.evidence_integrity import legal_segments

OMISSION_NOTICE = '[Một số evidence không được cung cấp do ngân sách context; không dùng phần thiếu làm căn cứ.]'

GRANULAR_NOTICE = '[Chỉ các đơn vị được trích dưới đây đã được cung cấp. Phạm vi căn cứ có thể chưa đầy đủ.]'

def _citation_body(ev):
    body = ev.context_block
    check = ev.metadata.get("artifact_verification") or {}
    if check.get("status") != "UNVERIFIED" or not body.strip():
        return body
    if ev.metadata.get("granular"):
        # The granular renderer places its version claim immediately after the citation.
        lines = body.split("\n")
        indexed = ev.metadata.get("pinecone_meta") or {}
        note = " | ".join(str(v) for v in (ev.metadata.get("source_version") or indexed.get("source_version"),
                                           ev.metadata.get("source_json_sha256") or indexed.get("source_json_sha256")) if v)
        citation = ev.metadata.get("citation")
        if note and citation in lines:
            index = lines.index(citation) + 1
            if index < len(lines) and lines[index] == note:
                del lines[index]
                body = "\n".join(lines)
    return "[Chưa xác minh phiên bản của nguồn trích dẫn.]\n" + body


def _evidence_omission(ev, from_b5):
    meta = ev.metadata
    if (meta.get("artifact_verification") or {}).get("status") == "MISMATCH":
        return "SOURCE_ARTIFACT_MISMATCH"
    if not ev.context_block.strip():
        return "EMPTY_CONTEXT"
    # Older standalone callers supply only a rendered block. B5 and typed
    # evidence have a separate legal payload and document identity.
    if not from_b5 and getattr(ev, "node_type", "Unknown") == "Unknown":
        return None
    segments = meta.get("raw_legal_segments") or legal_segments(meta)
    passages = [ev.content, *(segment["text"] for segment in segments)]
    if not any(text.strip() and text.strip() in ev.context_block for text in passages):
        return "STRUCTURAL_CONTEXT_ONLY"
    owner = ev.stable_id.document_id
    graph_owner = meta.get("law_document_id")
    indexed_owner = (meta.get("pinecone_meta") or {}).get("document_id")
    if not owner or not owner.strip() or any(
        claimed and claimed != owner for claimed in (graph_owner, indexed_owner)
    ):
        return "SOURCE_IDENTITY_UNRESOLVED"
    return None


def admit(context, soft_limit=6000, hard_limit=15000):
    limit = min(soft_limit, hard_limit)
    items, parts, used = [], [], 0
    # Reserve a notice only if the complete numbered context will not fit.
    bodies = [_citation_body(e) for e in context.evidence]
    ineligible = [_evidence_omission(ev, "b4_count" in context.stats) for ev in context.evidence]
    eligible_bodies = (
        body for body, reason in zip(bodies, ineligible) if reason is None
    )
    all_text = '\n\n---\n\n'.join(f'[{i}] {body}' for i, body in enumerate(eligible_bodies, 1))
    notice = OMISSION_NOTICE if len(all_text) > limit else ''
    selection = context.stats.get('selection') or {}
    omissions = selection.get('granular_omissions', [])
    if omissions or selection.get('missing_required_units'):
        notice = GRANULAR_NOTICE
    budget = limit - (len(notice)+2 if notice else 0)
    for original_index, (ev, body, reason) in enumerate(zip(context.evidence, bodies, ineligible), 1):
        number = len(parts)+1
        rendered = f'[{number}] {body}'
        cost = len(rendered)+(7 if parts else 0)
        if reason is None:
            if len(rendered) > hard_limit:
                reason = "HARD_CONTEXT_LIMIT"
            elif used + cost > budget:
                reason = "CONTEXT_BUDGET"
            else:
                reason = "FULL_EVIDENCE"
        full = reason == 'FULL_EVIDENCE'
        if full:
            parts.append(rendered);used+=cost
        items.append({'evidence_id':ev.evidence_id,'original_citation_index':original_index,
            'citation_index':number if full else None,'state':'full' if full else 'omitted',
            'original_chars':len(body),'provided_chars':len(body) if full else 0,
            'omitted_chars':0 if full else len(body),'reason':reason,
            'text':body if full else '', 'sent':False,
            'legal_segments':[s for s in ev.metadata.get("raw_legal_segments") or []
                              if s.get("node_id") and s.get("text") and s["text"] in body] if full else []})
    text='\n\n---\n\n'.join(parts)
    if text and notice:text=notice+'\n\n'+text
    receipt={'items':items,'context_text':text,'context_chars':len(text),'soft_limit':soft_limit,
        'hard_limit':hard_limit,'invoked':False,'no_context_reasons':[]}
    if not parts:
        reasons=[x['reason'] for x in items]
        trace=context.stats.get('retrieval_trace') or {}
        reasons += [x['reason'] for x in trace.get('dropped',[]) if x.get('reason')]
        reasons += [x['reason'] for x in (context.stats.get('status_filter') or {}).get('dropped',[]) if x.get('reason')]
        reasons += [x['reason'] for x in context.stats.get('text_integrity_dropped',[]) if x.get('reason')]
        receipt['no_context_reasons']=list(dict.fromkeys(reasons)) or ['NO_CANDIDATES']
    context.stats['b6_admission']=receipt
    from app.rag.selection import rendered_units
    selection=context.stats.get('selection') or {}
    required={tuple(x) for x in selection.get('required_units',[])}
    full_ids={i['evidence_id'] for i in items if i['state']=='full'}
    bodies_by_id = {item["evidence_id"]: item["text"] for item in items if item["state"] == "full"}
    covered = set().union(*(rendered_units({**e.metadata, "context_block": bodies_by_id[e.evidence_id]})
                            for e in context.evidence if e.evidence_id in full_ids))
    missing=required-covered
    addresses = {(row[0], row[1]) for row in covered}
    missing_roles = [role for role in selection.get("required_source_roles", [])
                     if (role["document_id"], role["node_id"]) not in addresses]
    if 'granular_omissions' in selection:
        receipt['pre_admission_omissions'] = omissions
        receipt['missing_facts'] = selection.get('missing_facts', [])
    none_fit = bool(items) and not parts and any(i['reason'] in ('HARD_CONTEXT_LIMIT', 'CONTEXT_BUDGET') for i in items)
    receipt['required_coverage']={'state':'INCOMPLETE' if missing or missing_roles or none_fit or bool((context.stats.get('aspect_coverage') or {}).get('missing_aspects')) else
        'SOURCE_RELATIVE_COVERAGE_ONLY' if required else 'UNKNOWN_REQUIREMENTS',
        'missing_units':[list(x) for x in sorted(missing)],'covered_units':[list(x) for x in sorted(required&covered)],
        'missing_aspects':list((context.stats.get('aspect_coverage') or {}).get('missing_aspects') or []),
        'missing_source_roles': missing_roles,
        'basis':'admitted text; delivery requires receipt.invoked and item.sent'}
    return text

def grounded_receipt_items(receipt):
    """Sources used by generation or explicitly cited by the controlled renderer."""
    return [
        item for item in receipt.get("items", ())
        if item.get("state") == "full"
        and ((receipt.get("invoked") and item.get("sent") is True) or item.get("rendered") is True)
    ]


def delivered_evidence(context):
    receipt=(getattr(context, 'stats', None) or {}).get('b6_admission')
    if not isinstance(receipt, dict):return context.evidence # standalone source formatting
    by_id={e.evidence_id:e for e in context.evidence}
    result=[]
    for item in grounded_receipt_items(receipt):
        ev=by_id[item['evidence_id']].model_copy(deep=True)
        ev.context_block=item['text'];ev.metadata['context_block']=item['text']
        ev.metadata['citation_index']=item['citation_index']
        result.append(ev)
    return result

def no_context_message(context, default):
    reasons=(context.stats.get('b6_admission') or {}).get('no_context_reasons',[])
    messages=[]
    if any(r in ('CONTEXT_BUDGET','HARD_CONTEXT_LIMIT') for r in reasons):messages.append('Evidence vượt ngân sách context; nội dung chưa được cung cấp cho mô hình.')
    for reason, message in (
        ('RETRIEVAL_BACKEND_UNAVAILABLE', 'Một nguồn truy xuất đang gặp sự cố kỹ thuật; tạm dừng kết luận để tránh trả lời thiếu căn cứ.'),
        ('CAPABILITY_B_REQUIRED', 'Phiên bản hiện tại chỉ được cấp quyền đọc nguyên văn (QUOTATION_ONLY), chưa được phép đối chiếu sửa đổi giữa các văn bản.'),
        ('TEMPORAL_APPLICABILITY_PROVENANCE_REQUIRED', 'Chưa đủ bằng chứng hiệu lực theo thời điểm (temporal provenance) và phê duyệt pháp lý để kết luận áp dụng.'),
        ('PENDING_TARGET_UNRESOLVED', 'Văn bản đích được sửa đổi chưa có bản đối chiếu hợp lệ trong kho dữ liệu; không kết luận nội dung sửa đổi.'),
        ('NO_RECORDING_DEADLINE_SOURCE', 'Chưa tìm được căn cứ xác định thời hạn sử dụng kết quả ghi nhận.'),
        ('SOURCE_ARTIFACT_MISMATCH', 'Nội dung nguồn chưa khớp với bản đối chiếu.'),
        ('STRUCTURAL_CONTEXT_ONLY', 'Nguồn chỉ có thông tin cấu trúc, chưa đủ căn cứ để trả lời.')):
        if reason in reasons: messages.append(message)
    status_messages = {
        'STATUS_UNKNOWN': 'Chưa xác minh được hiệu lực của nguồn tại thời điểm cần áp dụng.',
        'STATUS_PARTIAL': (
            'Dữ liệu ghi nhận có văn bản chỉ có hiệu lực một phần. '
            'Hiệu lực của điều khoản liên quan chưa được xác minh.'
        ),
        'STATUS_INACTIVE': (
            'Theo dữ liệu hiện có, có nguồn được ghi nhận đã hết hiệu lực '
            'hoặc nằm ngoài thời gian hiệu lực cần đối chiếu.'
        ),
    }
    status_details = [message for reason, message in status_messages.items() if reason in reasons]
    if status_details:
        messages.append('Chưa đủ căn cứ để trả lời câu hỏi này.')
        messages.extend(status_details)
    if any('INTEGRITY' in r or 'IDENTITY' in r or r in ('TRUNCATED_METADATA_UNVERIFIED','EMPTY_LEGAL_TEXT','EMPTY_CONTEXT') for r in reasons):messages.append('Nội dung nguồn thiếu, bị cắt hoặc chưa xác minh tính toàn vẹn; chưa đủ căn cứ để trả lời.')
    if 'EXPLICIT_SCOPE_UNRESOLVED_OR_AMBIGUOUS' in reasons:
        scope=(context.stats.get('retrieval_trace') or {}).get('scope') or {}
        refs=scope.get('unresolved_references', []) + scope.get('ambiguous_references', [])
        names=list(dict.fromkeys(r['literal'] for r in refs if r.get('literal')))
        if names:
            messages.append('Chưa xác định được nguồn trong kho cho ' + ', '.join(names)
                            + '. Chưa đủ căn cứ để kết luận theo toàn bộ các văn bản được hỏi.')
    return ' '.join(messages) or default
