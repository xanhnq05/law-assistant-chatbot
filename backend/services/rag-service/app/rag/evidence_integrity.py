"""Internal B4/B5 text helpers. No fetching, legal inference or public models."""
from __future__ import annotations
from typing import Any

def legal_segments(block: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep source strings and node IDs separate from presentation labels."""
    meta = block.get('pinecone_meta') or {}
    kind = str(block.get('type') or meta.get('type') or '').lower()
    if not kind:
        kind = 'point' if block.get('point_id') else 'clause' if block.get('clause_number') else 'article'
    segments = []
    def add(label, node_id, text):
        if text:
            segments.append({'kind': label, 'node_id': node_id, 'text': str(text)})
    if block.get("granular"):
        add("ArticleOpening", block["article_id"], block.get("article_opening"))
        if kind == "point":
            add("Clause", block["clause_id"], block.get("clause_text"))
    if kind == 'point':
        add('Point', block.get('point_id') or meta.get('point_id'), block.get('point_text'))
    elif kind == 'clause':
        add('Clause', block.get('clause_id') or meta.get('clause_id'), block.get('clause_text'))
        for point in block.get('clause_points') or []:
            if point: add('Point', point.get('id'), point.get('text'))
        if not block.get('clause_points'):
            add('metadata_points', None, block.get('points_text'))
    elif kind == 'article':
        add('Article', block.get('article_id') or meta.get('article_id'), block.get('article_text'))
        for clause in block.get('article_clauses') or []:
            if clause: add('Clause', clause.get('id'), clause.get('text'))
        for point in block.get('article_points') or []:
            if point: add('Point', point.get('id'), point.get('text'))
    return segments

def legal_content(block: dict[str, Any]) -> str:
    texts = []
    for segment in legal_segments(block):
        text = segment['text']
        # An importer may already aggregate descendants into Article.text.
        if not any(text in prior for prior in texts): texts.append(text)
    return '\n'.join(texts)

def status_warning(block: dict[str, Any]) -> str:
    state = block.get('verification_state')
    scope = block.get("applicability") or {}
    if scope.get("temporal_position") == "LATER_SOURCE":
        return "[Nguồn có mốc sau ngày được hỏi. Chỉ dùng để so sánh, không dùng làm căn cứ áp dụng hồi tố.]"
    if state == 'unknown': return '[Trạng thái hiệu lực chưa được xác minh từ nguồn dữ liệu.]'
    if state == 'partial' and block.get("applicability"):
        return "[Văn bản có hiệu lực một phần. Chỉ dùng để đối chiếu nguyên văn; chưa xác minh hiệu lực của điều khoản tại thời điểm áp dụng. Không kết luận điều khoản đang áp dụng.]"
    if state == 'partial': return '[Văn bản có trạng thái hiệu lực một phần; cần kiểm tra phạm vi điều khoản.]'
    if block.get('is_active') is False:
        end = block.get('effective_to')
        return '[Văn bản có thể đã hết hiệu lực' + (f' {end}' if end else '') + '.]'
    return ''

def prepare_block(block: dict[str, Any]) -> dict[str, Any]:
    """Copy input; warnings belong to the presentation B6 actually consumes."""
    out = dict(block)
    out['raw_legal_segments'] = legal_segments(out)
    out['raw_legal_text'] = '\n'.join(s['text'] for s in out['raw_legal_segments'])
    warning = status_warning(out)
    body = str(out.get('context_block') or '')
    if (out.get('text_integrity') or {}).get('display_truncated'):
        # Recover only the exact raw Article supplied by B4. B6 owns admission.
        import re
        article = str(out.get('article_text') or '')
        prefix = article[:4000].rstrip()
        pattern = re.escape(prefix) + r"\n    \[\.\.\. \(còn \d+ ký tự\)\]"
        body, restored = re.subn(pattern, lambda _: article, body, count=1)
        out['text_integrity'] = {**out['text_integrity'], 'b5_display_restored': bool(restored)}
        if not restored:
            body = '[Nội dung hiển thị bị cắt; chưa khôi phục được toàn văn.]\n' + body
    if out.get('text_source') == 'pinecone_metadata':
        body = '[Nội dung từ metadata Pinecone; chưa đối chiếu toàn văn với nguồn gốc.]\n' + body
    if warning and warning not in body: body = warning + '\n' + body
    out['context_block'] = body
    return out

def annotate_amendments(context) -> None:
    """Resolve only selected text, preserving edge direction and owner identity."""
    available = {}
    for ev in context.evidence:
        for seg in legal_segments(ev.metadata):
            if seg['node_id'] and seg['text']:
                available[(ev.stable_id.document_id, seg['node_id'])] = ev.evidence_id
    for ev in context.evidence:
        notes = []
        for edge in ev.amendments:
            target = available.get((edge.get('target_document_id'), edge.get('target_id')))
            source = available.get((edge.get('source_document_id'), edge.get('source_id')))
            notes.append({'type':edge.get('type'), 'source_id':edge.get('source_id'),
                'source_document_id':edge.get('source_document_id'), 'source_evidence_id':source,
                'target_id':edge.get('target_id'), 'target_document_id':edge.get('target_document_id'),
                'target_text_available':bool(target), 'target_evidence_id':target,
                'reason':'SELECTED_EVIDENCE_TEXT' if target else 'TARGET_TEXT_NOT_IN_SELECTED_EVIDENCE'})
        if notes:
            ev.metadata['amendment_context'] = notes
            if any(not n['target_text_available'] for n in notes):
                warning = '[Quan hệ sửa đổi chỉ là metadata; thiếu toàn văn provision liên quan trong evidence đã chọn.]'
                ev.context_block = warning + '\n' + ev.context_block
                ev.metadata['context_block'] = ev.context_block
