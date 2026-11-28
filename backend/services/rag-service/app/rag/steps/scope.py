"""Conservative, literal source/target normalization and graph identity resolution.

No document/provision IDs are constructed from a citation. Only IDs returned by
the owning graph path may constrain retrieval. Unresolved explicit scope closes
retrieval; an absent scope leaves the existing open retrieval contract intact.
"""
from __future__ import annotations
import re
import unicodedata
from datetime import date
from typing import Any, TypedDict


class DocumentReference(TypedDict):
    document_type: str
    number: str
    year: str | None
    literal: str
    role: str


class ProvisionReference(TypedDict):
    article_number: str
    clause_number: str | None
    point_number: str | None
    document_reference_index: int | None


_DOCUMENT = re.compile(
    r'(?P<kind>nghị\s+định|bộ\s+luật|luật|thông\s+tư|quyết\s+định|pháp\s+lệnh|nghị\s+quyết|văn\s+bản)'
    r'\s+(?:số\s+)?(?P<num>\d+)\b(?:\s*/\s*(?P<year>\d{4})\b(?:\s*/[\wĐđ-]+)?)?(?!\s*/)',
    re.I,
)
_ARTICLE = re.compile(r'\bđiều\s+(\d+[a-zđ]?)(?!\w)', re.I)
_AMENDMENT = re.compile(r'\bsửa(?:\s+đổi)?\b|bổ\s+sung|bãi\s+bỏ|thay\s+thế', re.I)
_UNIT_GUARD = r'(?!\s*(?:/\s*\d{1,3}\b|\b(?:km(?:/h)?|mg(?:/l)?|cm|mm|%|triệu|nghìn|đồng|giờ|phút|giây|ngày|tháng|năm|tuổi|bánh|chỗ|tấn|kg)\b))'
_SHORTHAND_AFTER_PROVISION = re.compile(
    rf'\bđiều\s+\d+[a-zđ]?\s+của\s+(?P<num>\d+)\b{_UNIT_GUARD}',
    re.I,
)
_SHORTHAND_AFTER_CUE = re.compile(
    rf'(?:(?:sửa(?:\s+đổi)?(?:\s*,\s*bổ\s+sung)?|bổ\s+sung|bãi\s+bỏ|thay\s+thế)\s+'
    rf'(?:(?:các\s+|những\s+)?(?:khoản|điều|điểm|quy\s+định|nội\s+dung)\s+(?:nào\s+)?)?của'
    rf'|(?:ngày\s+)?(?:có\s+)?hiệu\s+lực(?:\s+thi\s+hành)?\s+của)\s+(?P<num>\d+)\b{_UNIT_GUARD}',
    re.I,
)
_SHORTHAND_PAIR = re.compile(
    rf'\b(?:từ|giữa)\s+(?P<num1>\d+)\b{_UNIT_GUARD}\s+và\s+(?P<num2>\d+)\b{_UNIT_GUARD}',
    re.I,
)
# TASK07G4P2 - a coordinated document list continuation:
# "Nghị định 151/2024, 184/2025 và 236/2026 ..." -> two more citations.
# STRICT: the pair must be separated from the previous citation by only a
# list conjunction (", " / " và " / ", và "), and the year must be present.
_DOCUMENT_LIST_CONTINUATION = re.compile(
    r'\s*(?:,|,\s*và|\s+và)\s*(?P<num>\d{1,4})\s*/\s*(?P<year>\d{4})\b(?!\s*/)',
    re.I,
)
_WRITTEN_EFFECTIVE_RE = re.compile(
    r'\b(?:có\s+hiệu\s+lực(?:\s+thi\s+hành)?\s+(?:kể\s+)?(?:từ\s+)?(?:ngày\s+nào|khi\s+nào|bao\s+giờ)'
    r'|ngày\s+(?:có\s+)?hiệu\s+lực(?:\s+thi\s+hành)?(?:\s+của|\s+là)'
    r'|hết\s+hiệu\s+lực\s+(?:kể\s+)?(?:từ\s+)?(?:ngày\s+nào|khi\s+nào))\b',
    re.I,
)
_SCOPE_METADATA_RE = re.compile(
    r'\b(?:quy\s+định\s+(?:về\s+)?lĩnh\s+vực\s+gì|phạm\s+vi\s+điều\s+chỉnh|đối\s+tượng\s+áp\s+dụng)\b',
    re.I,
)
_CURRENT_OR_TEMPORAL_APPLICABILITY_RE = re.compile(
    r'còn\s+hiệu\s+lực|còn\s+áp\s+dụng|đang\s+áp\s+dụng|(?:có(?:\s+thể)?|được|còn(?:\s+được)?)\s+áp\s+dụng'
    r'|quyết\s+định\s+áp\s+dụng|áp\s+dụng\s+(?:cho|với|tại|mức|quy\s+định|nội\s+dung|phần)'
    r'|có\s+hiệu\s+lực\s+(?:hay|không|áp\s+dụng|chưa)|hiện\s+hành|hiện\s+nay|hôm\s+nay',
    re.I,
)


def _extract_as_of_date(text: str, quoted_spans: list[tuple[int, int]]) -> str | None:
    def unquoted(pos: int) -> bool:
        return not any(a <= pos < b for a, b in quoted_spans)

    for m in re.finditer(r'(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)', text):
        if unquoted(m.start()):
            try:
                return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
            except ValueError:
                continue
    for m in re.finditer(r'(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4})(?![\d/])', text):
        if unquoted(m.start()):
            try:
                return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
            except ValueError:
                continue
    for m in re.finditer(
        r'\b(?:tại|vào|tính\s+đến|ở\s+thời\s+điểm)?\s*ngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})\b',
        text, re.I,
    ):
        if unquoted(m.start()):
            try:
                return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
            except ValueError:
                continue
    return None


def _collect_documents(text: str, comparison: bool, quoted_spans: list[tuple[int, int]]):
    items: list[tuple[int, int, DocumentReference]] = []
    occupied: list[tuple[int, int]] = list(quoted_spans)

    def overlaps(a: int, b: int) -> bool:
        return any(not (b <= x or a >= y) for x, y in occupied)

    for m in _DOCUMENT.finditer(text):
        if overlaps(m.start(), m.end()):
            continue
        occupied.append(m.span())
        items.append((m.start(), m.end(), {
            'document_type': re.sub(r'\s+', ' ', m['kind']).lower(),
            'number': m['num'],
            'year': m['year'],
            'literal': m[0],
            'role': 'source',
        }))
        # TASK07G4P2 - COORDINATED DOCUMENT LIST.
        #
        # "Nghị định 151/2024, 184/2025 và 236/2026 liên quan ..." names THREE
        # decrees but only repeats the word "nghị định" once. The plain
        # `_DOCUMENT` regex therefore matched only the FIRST one and the
        # request was silently narrowed to a single document, so the other two
        # documents were never retrieved even though they ARE in the corpus.
        #
        # The continuation is read strictly: a bare `number/year` pair that
        # directly follows the first citation, separated by a list
        # conjunction. Nothing else is inferred.
        pos = m.end()
        while True:
            cont = _DOCUMENT_LIST_CONTINUATION.match(text, pos)
            if not cont:
                break
            s, e = cont.span()
            if overlaps(s, e):
                break
            occupied.append((s, e))
            items.append((s, e, {
                'document_type': re.sub(r'\s+', ' ', m['kind']).lower(),
                'number': cont['num'],
                'year': cont['year'],
                'literal': cont[0].strip(' ,và'),
                'role': 'source',
            }))
            pos = e

    has_legal_signal = bool(_ARTICLE.search(text) or _AMENDMENT.search(text) or comparison or _WRITTEN_EFFECTIVE_RE.search(text))
    if has_legal_signal:
        for pat in (_SHORTHAND_AFTER_PROVISION, _SHORTHAND_AFTER_CUE):
            for m in pat.finditer(text):
                s, e = m.span('num')
                if overlaps(s, e) or (s > 0 and text[s - 1] in '/-'):
                    continue
                occupied.append((s, e))
                items.append((s, e, {
                    'document_type': 'văn bản',
                    'number': m['num'],
                    'year': None,
                    'literal': m['num'],
                    'role': 'source',
                }))
        for m in _SHORTHAND_PAIR.finditer(text):
            for gname in ('num1', 'num2'):
                s, e = m.span(gname)
                if overlaps(s, e) or (s > 0 and text[s - 1] in '/-'):
                    continue
                occupied.append((s, e))
                items.append((s, e, {
                    'document_type': 'văn bản',
                    'number': m[gname],
                    'year': None,
                    'literal': m[gname],
                    'role': 'source',
                }))

    items.sort(key=lambda item: item[0])
    return items


def _build_query_aspects(
    text: str,
    doc_spans: list[tuple[int, int, DocumentReference]],
    provisions: list[tuple[int, int, ProvisionReference]],
) -> list[dict[str, Any]]:
    raw_parts = [p.strip() for p in re.split(r'[?;!](?:\s+|$)|\.\s+(?=[A-ZÀ-ỸĐ0-9])', text) if p.strip()]
    segments: list[tuple[int, int, str]] = []
    cursor = 0
    for part in raw_parts:
        idx = text.find(part, cursor)
        if idx < 0:
            idx = cursor
        end = idx + len(part)
        cursor = end
        # Split coordinated multi-intent clauses ("Cho biết X và nội dung mới của Y")
        sub_splits = list(re.finditer(
            r'\s+(?:và\s+(?=(?:cho\s+biết|trích|đọc|nội\s+dung|ngày\s+(?:có\s+)?hiệu\s+lực|hiện\s+nay|điều\s+\d+|khoản\s+\d+|đối\s+chiếu|so\s+sánh))|đồng\s+thời\s+|ngoài\s+ra\s+)',
            part, re.I,
        ))
        if not sub_splits:
            segments.append((idx, end, part))
        else:
            last = 0
            for sm in sub_splits:
                sub = part[last:sm.start()].strip()
                if sub:
                    segments.append((idx + last, idx + sm.start(), sub))
                last = sm.end()
            tail = part[last:].strip()
            if tail:
                segments.append((idx + last, end, tail))

    aspects: list[dict[str, Any]] = []
    for a_idx, (s, e, seg) in enumerate(segments):
        seg_docs = [i for i, (ds, de, _) in enumerate(doc_spans) if not (de <= s or ds >= e)]
        if not seg_docs and len(doc_spans) == 1:
            seg_docs = [0]
        seg_provs = [
            {
                'article_number': p['article_number'],
                'clause_number': p['clause_number'],
                'point_number': p['point_number'],
                'document_reference_index': p['document_reference_index'],
            }
            for ps, pe, p in provisions if not (pe <= s or ps >= e)
        ]
        if _CURRENT_OR_TEMPORAL_APPLICABILITY_RE.search(seg):
            kind = 'applicability'
        elif _WRITTEN_EFFECTIVE_RE.search(seg) or re.search(r'\bcó\s+giới\s+hạn\s+nào\b', seg, re.I):
            kind = 'written_effective_date'
        elif _AMENDMENT.search(seg) or re.search(r'so\s+sánh|đối\s+chiếu|trước\s+và\s+sau|nội\s+dung\s+mới', seg, re.I):
            kind = 'amendment_comparison'
        elif _SCOPE_METADATA_RE.search(seg):
            kind = 'document_scope'
        else:
            kind = 'provision_or_rule'
        aspects.append({
            'aspect_id': f'aspect_{a_idx + 1}',
            'text': seg,
            'kind': kind,
            'document_reference_indices': seg_docs,
            'provisions': seg_provs,
        })
    return aspects


def normalize_query_scope(query: str) -> dict[str, Any]:
    text = unicodedata.normalize('NFC', query or '')
    quoted = [m.span() for m in re.finditer(r'“[^”]*”|"[^"\n]*"', text)]
    comparison = bool(re.search(r'so\s+sánh|đối\s+chiếu|khác\s+nhau|giữa|nội\s+dung\s+mới', text, re.I))
    doc_items = _collect_documents(text, comparison, quoted)
    refs: list[DocumentReference] = [item[2] for item in doc_items]
    articles = list(_ARTICLE.finditer(text))
    amendment_present = bool(_AMENDMENT.search(text) or re.search(r'nội\s+dung\s+mới\s+của', text, re.I))

    if _AMENDMENT.search(text) and not comparison:
        for i, (d_start, d_end, _) in enumerate(doc_items):
            before = text[doc_items[i - 1][1]:d_start] if i else ''
            after = text[d_end:doc_items[i + 1][0]] if i + 1 < len(doc_items) else ''
            if ((i and _AMENDMENT.search(before) and not re.search(r'\bbởi\b', before, re.I))
                    or re.search(r'được\s+(?:điều|khoản)', after, re.I)):
                refs[i]['role'] = 'target'

    raw_provisions: list[tuple[int, int, ProvisionReference, bool]] = []
    for i, match in enumerate(articles):
        start = articles[i - 1].end() if i else 0
        prefix = text[start:match.start()]
        clause = re.search(r'khoản\s+(\d+[a-zđ]?)\s*$', prefix, re.I)
        point = re.search(r'điểm\s+([a-zđ])\s*(?:khoản\s+\d+[a-zđ]?\s*)?$', prefix, re.I)
        following = next(((j, ds, de) for j, (ds, de, _) in enumerate(doc_items) if ds >= match.end()), None)
        previous = next(((j, ds, de) for j, (ds, de, _) in reversed(list(enumerate(doc_items))) if de <= match.start()), None)
        next_article = articles[i + 1].start() if i + 1 < len(articles) else len(text)
        doc_index = None
        if following and following[1] < next_article:
            gap = text[match.end():following[1]]
            if len(gap) < 80 and not re.search(r'văn\s+bản\s+nào|được.+bởi', gap, re.I):
                doc_index = following[0]
        elif previous and not _AMENDMENT.search(text[previous[2]:match.start()]):
            # Prefix citations, e.g. "Nghị định ...: Điều 7". Do not attach an
            # operative/quoted amendment target to the preceding source owner.
            if match.start() - previous[2] < 80:
                doc_index = previous[0]
        is_quoted = any(a <= match.start() < b for a, b in quoted)
        if is_quoted:
            doc_index = None
        p_start = point.start() + start if point else (clause.start() + start if clause else match.start())
        provision: ProvisionReference = {
            'article_number': match[1].lower(),
            'clause_number': clause[1].lower() if clause else None,
            'point_number': point[1].lower() if point else None,
            'document_reference_index': doc_index,
        }
        raw_provisions.append((p_start, match.end(), provision, is_quoted))

    # Propagate shared trailing document owner across coordinated provisions (e.g., "khoản 2 Điều 7 và khoản 1 Điều 9 của 151")
    for idx in range(len(raw_provisions) - 2, -1, -1):
        _, curr_end, curr_prov, curr_quoted = raw_provisions[idx]
        _, _, next_prov, next_quoted = raw_provisions[idx + 1]
        if (not curr_quoted and not next_quoted
                and curr_prov['document_reference_index'] is None
                and next_prov['document_reference_index'] is not None):
            between = text[curr_end:articles[idx + 1].start()]
            if re.fullmatch(
                r'\s*(?:,|và|hoặc|cùng)\s*(?:điểm\s+[a-zđ]\s*)?(?:khoản\s+\d+[a-zđ]?\s*)?',
                between, re.I,
            ):
                curr_prov['document_reference_index'] = next_prov['document_reference_index']

    source: list[ProvisionReference] = []
    target: list[ProvisionReference] = []
    for _, _, provision, _ in raw_provisions:
        doc_index = provision['document_reference_index']
        target_role = (
            (doc_index is not None and refs[doc_index]['role'] == 'target')
            or (doc_index is None and bool(_AMENDMENT.search(text)))
        )
        (target if target_role else source).append(provision)

    as_of_date = _extract_as_of_date(text, quoted)
    written_effective = bool(_WRITTEN_EFFECTIVE_RE.search(text))
    scope_metadata = bool(_SCOPE_METADATA_RE.search(text))
    historical = bool(re.search(r'nguyên\s+văn|bản\s+gốc|nguyên\s+bản|văn\s+bản\s+cũ|trước\s+và\s+sau\s+khi\s+sửa|trước\s+khi\s+(?:được\s+)?sửa\s+đổi', text, re.I))
    temporal_or_current = bool(
        _CURRENT_OR_TEMPORAL_APPLICABILITY_RE.search(text)
        or (as_of_date is not None and not historical)
    )
    if temporal_or_current:
        requested_capability = 'TEMPORAL_OR_CURRENT_APPLICABILITY'
    elif amendment_present or (comparison and len(refs) >= 2):
        requested_capability = 'SCOPED_AMENDMENT_COMPARISON'
    else:
        requested_capability = 'QUOTATION_ONLY'

    aspects = _build_query_aspects(
        text,
        doc_items,
        [(s, e, p) for s, e, p, q in raw_provisions if not q],
    )
    requested = bool(re.search(r'văn\s+bản\s+nào', text, re.I) and _AMENDMENT.search(text))
    return {
        'version': 1,
        'document_references': refs,
        'source_provisions': source,
        'target_provisions': target,
        'target_document_requested': requested,
        'amendment_query': amendment_present,
        'comparison_query': comparison,
        'as_of_date': as_of_date,
        'asks_written_effective_date': written_effective,
        'asks_scope_metadata': scope_metadata,
        'requested_capability': requested_capability,
        'query_aspects': aspects,
        'source_document_ids': [],
        'target_document_ids': [],
        'identity_resolution': 'PENDING_GRAPH_LOOKUP' if refs else 'UNSCOPED',
        'normalization_source': 'literal_resolved_user_query',
    }


DOCUMENT_RESOLUTION = """
// 07E_DOCUMENT_RESOLUTION: read-only, exact number/year/type, never an ID template
UNWIND $references AS ref
MATCH (d:Document)
WHERE (ref.document_type = 'văn bản' OR toLower(trim(d.type)) = ref.document_type)
  AND split(replace(d.number, ' ', ''), '/')[0] = ref.number
  AND (ref.year IS NULL OR split(replace(d.number, ' ', ''), '/')[1] = ref.year)
RETURN DISTINCT ref.reference_index AS reference_index, d.id AS document_id
ORDER BY reference_index, document_id
"""


PROVISION_LOOKUP = """
// 07E_PROVISION_LOOKUP: source Article/Clause/Point verified through owner path
UNWIND $provisions AS ref
MATCH (d:Document {id: ref.document_id})-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)
WHERE ch.document_id = d.id AND a.document_id = d.id
  AND toLower(toString(a.number)) = ref.article_number
OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(c:Clause)
WHERE ref.clause_number IS NOT NULL AND c.document_id = d.id
  AND toLower(toString(c.number)) = ref.clause_number
OPTIONAL MATCH (c)-[:HAS_POINT]->(p:Point)
WHERE ref.point_number IS NOT NULL AND p.document_id = d.id
  AND toLower(toString(p.number)) = ref.point_number
WITH d,ch,a,c,p,ref
WHERE (ref.clause_number IS NULL OR c IS NOT NULL)
  AND (ref.point_number IS NULL OR p IS NOT NULL)
RETURN DISTINCT d.id AS document_id,ch.id AS chapter_id,a.id AS article_id,
  d.status AS document_status,a.number AS article_number,a.title AS article_title,c.id AS clause_id,
  c.number AS clause_number,p.id AS referenced_point_id
ORDER BY document_id,article_id,clause_id
LIMIT 41
"""


def resolve_scope(engine, understanding: dict[str, Any]) -> dict[str, Any]:
    refs=understanding.get('document_references') or []
    result={'document_ids':None,'unresolved_references':[], 'ambiguous_references':[],
        'target_resolution':'UNRESOLVED_TARGET_SOURCE' if understanding.get('target_document_requested') else 'NOT_REQUESTED',
        'resolved_by_reference':{},'reference_rows':[]}
    if not refs:return result
    params=[{**r,'reference_index':i} for i,r in enumerate(refs)]
    try:
        with engine.neo_session() as session:rows=[dict(r) for r in session.run(DOCUMENT_RESOLUTION,references=params)]
    except Exception as exc:
        result.update(document_ids=[],resolution_error=type(exc).__name__)
        result['unresolved_references']=params
        return result
    by_ref={i:sorted({r['document_id'] for r in rows if r.get('reference_index')==i and r.get('document_id')}) for i in range(len(refs))}
    result['resolved_by_reference']=by_ref
    result['unresolved_references']=[params[i] for i,ids in by_ref.items() if not ids]
    result['ambiguous_references']=[params[i] for i,ids in by_ref.items() if len(ids)>1]
    # Unknown amendment targets do not suppress a verified source instruction;
    # a missing/ambiguous source (including comparison inputs) fails closed.
    #
    # TASK07G4O A4 - PARTIAL COVERAGE FALLBACK.
    #
    # The previous behaviour failed closed for the WHOLE request as soon as
    # ONE referenced document was missing. For a comparison request such as
    # "bản hợp nhất từ NĐ 151 qua NĐ 184 và NĐ 236" this made the whole
    # question unanswerable: the answer was "Chưa xác định được nguồn trong
    # kho cho Nghị định 184/2025/NĐ-CP", even though NĐ 151 and NĐ 236
    # ARE in the corpus and CAN be quoted.
    #
    # The safe behaviour is:
    #   * retrieve what DOES exist (so the user still gets the sources they
    #     asked about that are present), and
    #   * record EXPLICITLY which documents are missing, so B5/B6 state the
    #     limitation instead of silently presenting a partial picture as a
    #     complete consolidation.
    #
    # The fallback is only used when AT LEAST ONE reference resolved. When
    # NO reference resolves there is nothing to answer with and the request
    # still fails closed (unchanged behaviour).
    valid={i:ids for i,ids in by_ref.items() if len(ids)==1}
    missing_refs=[r for r in result['unresolved_references']+result['ambiguous_references']
                  if r.get('role')!='target']
    blocking=missing_refs
    if blocking and not valid:
        result['document_ids']=[]
        result['partial_coverage']=False
        result['missing_document_references']=[
            {'literal': r.get('literal'), 'role': r.get('role'),
             'state': 'UNRESOLVED' if r in result['unresolved_references'] else 'AMBIGUOUS'}
            for r in blocking
        ]
        return result
    if blocking:
        # Partial coverage: keep the resolved documents, record the gaps.
        result['partial_coverage']=True
        result['missing_document_references']=[
            {'literal': r.get('literal'), 'role': r.get('role'),
             'state': 'UNRESOLVED' if r in result['unresolved_references'] else 'AMBIGUOUS'}
            for r in blocking
        ]
    result['document_ids']=sorted({owner for ids in valid.values() for owner in ids})
    understanding['source_document_ids']=sorted({owner for i,ids in valid.items() if refs[i].get('role')!='target' for owner in ids})
    understanding['target_document_ids']=sorted({owner for i,ids in valid.items() if refs[i].get('role')=='target' for owner in ids})
    if any(r.get('role')=='target' for r in result['unresolved_references']+result['ambiguous_references']):
        result['target_resolution']='UNRESOLVED_TARGET_SOURCE'
    elif understanding['target_document_ids']:result['target_resolution']='EXPLICIT_TARGET_RESOLVED_FROM_GRAPH'
    understanding['identity_resolution']='RESOLVED_FROM_GRAPH'
    provisions=[{**p,'document_id':by_ref[p['document_reference_index']][0]}
        for p in understanding.get('source_provisions',[])+understanding.get('target_provisions',[]) if p.get('document_reference_index') in valid]
    if provisions:
        try:
            with engine.neo_session() as session:
                result['reference_rows']=[dict(r) for r in session.run(PROVISION_LOOKUP,provisions=provisions)]
            result['provision_lookup']={'requested':provisions,'matched':len(result['reference_rows']),
                'truncated':len(result['reference_rows'])>40}
            result['reference_rows']=result['reference_rows'][:40]
        except Exception as exc:result['provision_lookup']={'error':type(exc).__name__,'requested':provisions}
    return result
