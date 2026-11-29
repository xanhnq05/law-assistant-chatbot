"""B7.1 inputs derived from what B6 actually sent, lossless spans, and three-tier evidence linking."""

from dataclasses import dataclass, field, replace
import hashlib
import re
import unicodedata


INDEX = re.compile(r"\[\s*(\d+)\s*\]|【\s*(\d+)\s*】")
DOC = re.compile(r"(?<!\w)\d{1,5}\s*/\s*\d{4}\s*/\s*[a-zđ]+(?:\s*[-/]\s*[a-zđ\d]+)*", re.I)
DOC_SHORT = re.compile(
    r"(?:\b(?:nghị định|nđ|thông tư|tt|luật|quyết định|qđ|văn bản)\s*(?:số\s*)?)(\d{1,5}\s*/\s*\d{4})(?!\s*/\s*[a-zđ])",
    re.I,
)
ADDRESS = re.compile(
    r"(?:\bđiểm\s+(?P<p1>[a-zđ])\s+)?\bkhoản\s+(?P<c1>\d+\w*)\s+(?:của\s+)?điều\s+(?P<a1>\d+\w*)"
    r"|\bđiều\s+(?P<a2>\d+\w*)(?:\s*[,;]?\s*khoản\s+(?P<c2>\d+\w*))?(?:\s*[,;]?\s*\(?điểm\s+(?P<p2>[a-zđ])\b)?",
    re.I,
)
CONDITION = re.compile(
    r"\b(?:chỉ khi|chỉ áp dụng khi|nếu|trong trường hợp|trừ trường hợp|trừ khi|trừ xe|trừ dữ liệu|trừ cơ sở dữ liệu|trừ những|trừ các|ngoại lệ|ngoại trừ|với điều kiện|không áp dụng|không phù hợp với quy định)\b",
    re.I,
)
EXCEPTION = re.compile(
    r"\b(?:trừ trường hợp|trừ khi|trừ xe|trừ dữ liệu|trừ cơ sở dữ liệu|trừ những|trừ các|ngoại lệ|ngoại trừ|không áp dụng đối với)\b",
    re.I,
)
LIMITATION = re.compile(
    r"^(?:(?:giới hạn(?: dữ liệu)?|lưu ý)\s*[:.]\s*)?(?:chưa đủ (?:căn cứ|dữ liệu|thông tin)|không thể (?:khẳng định|kết luận|xác định)|không đủ (?:căn cứ|dữ liệu|thông tin)|chưa xác minh|các (?:trích dẫn|đoạn trích|quy định|kết luận) (?:dưới đây|ở đây|được cung cấp|hiện có) (?:chỉ (?:dựa trên|bao gồm một phần)|chưa được xác minh)|kho dữ liệu (?:hiện có|có thể) (?:chưa|chỉ)|các nguồn hiện có chỉ là|các thay đổi này được ghi nhận trong các nguồn đã trích dẫn\s*;\s*do một số nguồn chưa được xác minh)(?:\b|$)",
    re.I,
)
USER_FACT_PROMPT = re.compile(
    r"^(?:vui lòng cung cấp|để biết cụ thể trường hợp của bạn|để xác định ngày hết hạn chính xác,\s*vui lòng|để đưa ra câu trả lời cuối cùng cho trường hợp cụ thể của bạn|để xác định chính xác liệu bạn|bạn có thể bổ sung|cần bổ sung các thông tin sau)\b",
    re.I,
)
CLARIFICATION_HEADING = re.compile(
    r"^(?:\d+[.)]\s*)?(?:yêu cầu bổ sung thông tin|thông tin cần bổ sung|cần làm rõ(?: thêm)?)\s*:?$",
    re.I,
)
NUMBERED_BOLD_HEADING = re.compile(r"^\s*\d+[.)]\s+\*\*[^*\r\n]{1,90}\*\*\s*:?\s*$")
BULLET_LABEL_HEADING = re.compile(r"^\s*[-*+]\s+\*\*[^*\r\n]{1,60}\*\*\s*:\s*$")
CITATION_INTRO_PREAMBLE = re.compile(
    r"^(?:khoản|điểm|điều|nghị định|luật|thông tư)\b[^:]{0,120}\bquy định\s*:$",
    re.I,
)
SOURCE = re.compile(r"^(?:nguyên văn|(?:đoạn|văn bản|điều|khoản)\s+(?:trích|ghi)|(?:theo )?nội dung (?:đã )?trích)\s*(?:[:：]|ghi rằng)", re.I)
MATERIAL = re.compile(
    r"\b(?:phạt|tịch thu|trừ điểm|điểm|tước|đình chỉ|thu hồi|nghĩa vụ|phải|không được|được phép|không cần|chịu trách nhiệm|thẩm quyền|hiệu lực|áp dụng|bãi bỏ|sửa đổi|thay thế|hợp nhất|quy định|thời hạn|thời hiệu|thủ tục|ngoại lệ|ngày|tháng|năm|đồng|vnđ|gplx|đăng kiểm|đăng ký|giấy phép|cơ sở dữ liệu|csdl)\b",
    re.I,
)
COMPLETENESS = re.compile(
    r"\b(?:bản hợp nhất đầy đủ|đã hợp nhất toàn bộ|toàn bộ quy định|không có bất kỳ quy định|bao quát mọi quy định)\b",
    re.I,
)
AMEND = re.compile(
    r"\b(?:bãi bỏ|thay thế|sửa đổi|(?<!xử phạt )(?<!hình thức )(?<!quy định )(?<!chế tài )(?<!yêu cầu )(?<!cần )(?<!vui lòng )bổ sung(?!\s+(?:thông tin|dữ kiện|tài liệu|hồ sơ)\b))\b",
    re.I,
)
TEMPORAL = re.compile(
    r"\b(?:đang áp dụng|áp dụng vào|áp dụng tại|hiện hành|còn hiệu lực|đang có hiệu lực|vẫn có hiệu lực|chưa có hiệu lực|hết hiệu lực|có hiệu lực|vào ngày|kể từ|cho đến|thời hạn|thời hiệu|chuyển tiếp)\b",
    re.I,
)
DEPENDENT = re.compile(
    r"^(?:do đó|vì vậy|như vậy|mức (?:này|trên|phạt này)|trường hợp (?:này|trên)|quy định (?:này|trên)|điều khoản (?:này|trên)|nghị định (?:này|trên)|thời hạn (?:này|trên)|kết quả (?:này|trên)|hai mục (?:này|trên)|các (?:quy định|mục|khoản) (?:này|trên)|trong trường hợp đó|khi đó|theo (?:đó|trên)|ngoại lệ (?:này|trên))\b",
    re.I,
)
ANAPHORIC_DEPENDENCY = re.compile(
    r"\b(?:trong thời hạn trên|trong thời hạn này|trước ngày hết hạn này|mức phạt trên|mức phạt này|quy định trên|các quy định trên|điều khoản trên|trường hợp trên|kết quả trên|hành vi trên)\b",
    re.I,
)
STRUCTURE = re.compile(r"^(?:\s*#{1,6}\s+|\s*(?:[-*+]|\d+[.)])\s+|\s*>\s*)")
SEPARATOR = re.compile(r"^[\s|:\-–]+$")
DIVIDER = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
BOLD_HEADING = re.compile(r"^\s*\*\*[^*\r\n]{1,90}\*\*\s*:?\s*$")
SENTENCE = re.compile(r"(?<=[.!?])(?:[”\"])?[ \t]+(?=[\"“*]*[A-ZÀ-ỸĐ])")
ATTACHED = re.compile(r"\s+(?=(?:[-+*]\s*)?(?:\[\s*\d+\s*\]|【\s*\d+\s*】))")
PREDICATE = re.compile(
    r"\b(?:phạt|bị phạt|trừ\s+(?:\d+\s+)?điểm|tịch thu|tước|thu hồi|đình chỉ|phải|không được|được phép|không cần|chịu trách nhiệm|có thẩm quyền|không có thẩm quyền|có hiệu lực|chưa có hiệu lực|hết hiệu lực|đang áp dụng|hiện hành|bãi bỏ|sửa đổi|bổ sung|thay thế|quy định|thời hạn|thời hiệu|mất giá trị|được sử dụng)\b",
    re.I,
)
HEADING_CONCLUSION = re.compile(
    r"\d+\s*(?:đồng|triệu|nghìn|ngàn|tỷ|điểm)\b|\b(?:bị phạt|trừ\s+\d+\s+điểm|tịch thu|tước|thu hồi ngay|chịu trách nhiệm|có thẩm quyền|không có thẩm quyền|đang áp dụng|(?<!thực\s)hiện hành(?!\s+vi\b)|có hiệu lực\s+(?:từ|đến|vào|ngày|\d)|chưa có hiệu lực|hết hiệu lực|hợp nhất đầy đủ|bãi bỏ toàn bộ|không được phép|bắt buộc phải)\b",
    re.I,
)
CAVEAT_ASSERTION = re.compile(
    r"(?:\b(?:nhưng|tuy nhiên|vẫn|song|do đó|vì vậy)\b(?!.{0,100}\bkhông\s+(?:khẳng định|kết luận|xác định)\b).{0,120}\b(?:phải|bị|đang|áp dụng|chịu trách nhiệm|phạt|trừ điểm|tịch thu|có hiệu lực|hiện hành)\b)"
    r"|(?:\b(?:có hiệu lực từ|áp dụng cho|áp dụng từ|bị phạt|trừ\s+\d*\s*điểm|tịch thu|tước|thu hồi)\b)",
    re.I,
)
STOPWORDS = frozenset({
    'của', 'và', 'các', 'cho', 'với', 'trong', 'theo', 'tại', 'đến', 'từ', 'khi', 'nếu', 'thì', 'như',
    'được', 'là', 'có', 'về', 'này', 'đó', 'những', 'một', 'trên', 'dưới', 'sau', 'trước', 'hoặc', 'hay',
    'bởi', 'vào', 'ra', 'để', 'cần', 'đã', 'sẽ', 'đang', 'vì', 'nên', 'nhưng', 'tuy', 'nhiên', 'rằng',
    'không', 'chưa', 'cũng', 'chỉ', 'lại', 'qua', 'cùng', 'ngoài', 'khác', 'theo', 'quy', 'định', 'nội', 'dung',
})
AGENCIES = (
    'bộ công an', 'bộ xây dựng', 'bộ giao thông vận tải', 'bộ gtvt',
    'bộ tài chính', 'bộ quốc phòng', 'cảnh sát giao thông', 'chính phủ',
    'ủy ban nhân dân', 'ubnd',
)
LEGAL_OPS = re.compile(
    r"\b(?:phạt tiền|phạt|trừ điểm|tịch thu|tước|thu hồi|đình chỉ|bãi bỏ|sửa đổi|bổ sung|thay thế|thời hiệu|thời hạn|hiệu lực|đăng kiểm|đăng ký|giấy phép|cấp mới|chuyển tiếp|quá tốc độ|cơ sở dữ liệu|csdl|hợp nhất|xử phạt)\b",
    re.I,
)
CANDIDATE_MONEY = re.compile(r"\b\d+(?:[.,]\d+)*\s*(?:triệu|nghìn|ngàn|tỷ|đồng|vnđ|vnd)\b", re.I)
CANDIDATE_DATE = re.compile(r"\b\d{1,2}[/.]\d{1,2}[/.]\d{4}\b|\b\d{4}-\d{1,2}-\d{1,2}\b|\bngày\s+\d{1,2}\s+tháng\s+\d{1,2}\s+năm\s+\d{4}\b", re.I)
CANDIDATE_VEHICLES = ('xe đạp', 'xe ô tô', 'ô tô', 'xe mô tô', 'mô tô', 'xe máy chuyên dùng', 'xe máy', 'xe cơ giới', 'xe quân sự', 'xe công an', 'xe ưu tiên')


def normalize(text):
    text = unicodedata.normalize('NFKC', text).casefold()
    return re.sub(r'\s+', ' ', text.translate(str.maketrans('‐‑‒–—−', '------'))).strip()


def document_numbers(text):
    return tuple(dict.fromkeys(re.sub(r'\s+', '', match.group()) for match in DOC.finditer(normalize(text))))


def doc_shorthand_numbers(text):
    """Extract full document numbers plus explicit decree/circular year-number shorthands (e.g. 151/2024)."""
    norm = normalize(text)
    full = list(document_numbers(norm))
    short = [re.sub(r'\s+', '', m.group(1)) for m in DOC_SHORT.finditer(norm)]
    return tuple(dict.fromkeys([*full, *short]))


def _doc_matches(mentioned, actual_doc):
    if not actual_doc:
        return False
    return mentioned == actual_doc or actual_doc.startswith(mentioned + '/')


def addresses(text):
    return tuple(tuple(m.group(one) or m.group(two) for one, two in
                       (('a1', 'a2'), ('c1', 'c2'), ('p1', 'p2'))) for m in ADDRESS.finditer(normalize(text)))


def content_text(text):
    without_indices = INDEX.sub('', text)
    without_markup = STRUCTURE.sub('', without_indices, count=1)
    return normalize(re.sub(r'[*_`|“”"«»]', '', without_markup)).strip(' .:;')


def content_tokens(text):
    return frozenset(
        tok for tok in re.findall(r'[a-zà-ỹđ\d]+', content_text(text))
        if len(tok) >= 2 and tok not in STOPWORDS
    )


def question_aspects(text):
    """Infer core legal aspects requested by the user question (runtime-only, no ledger access)."""
    norm = normalize(text)
    aspects = set()
    if re.search(r'\b(?:mức phạt|phạt tiền|phạt bao nhiêu|muc phat|xử phạt|trừ điểm|tước|tịch thu|chế tài)\b', norm):
        aspects.add('sanction_amount')
    if re.search(r'\b(?:thời hạn|thời hiệu|bao lâu|hết hạn|sử dụng kết quả|mất giá trị)\b', norm):
        aspects.add('deadline')
    if re.search(r'\b(?:sửa đổi|bãi bỏ|thay thế|bổ sung|hợp nhất|khác biệt|trước và sau)\b', norm):
        aspects.add('amendment')
    if re.search(r'\b(?:cơ quan nào|bộ nào|chịu trách nhiệm|thẩm quyền|quản lý cơ sở dữ liệu)\b', norm):
        aspects.add('authority')
    if re.search(r'\b(?:chuyển tiếp|đổi ngay|cấp mới|thu hồi giấy phép|còn hạn ghi trên giấy)\b', norm):
        aspects.add('transition')
    if re.search(r'\b(?:hiện hành|tại ngày|tính đến|vào ngày|còn hiệu lực|có hiệu lực)\b', norm):
        aspects.add('temporal')
    return frozenset(aspects)


def claim_aspects(text, kind):
    """Classify which core question aspects a claim addresses."""
    norm = content_text(text)
    aspects = set()
    if kind in ('amount', 'sanction') or re.search(r'\b(?:phạt|trừ\s+\d*\s*điểm|tước|tịch thu|đình chỉ)\b', norm):
        aspects.add('sanction_amount')
    if re.search(r'\b(?:thời hạn|thời hiệu|ngày cuối|tính từ|kể từ|mất giá trị|hết hạn|tính lại)\b', norm):
        aspects.add('deadline')
    if kind == 'amendment' or AMEND.search(norm) or re.search(r'\b(?:trước|sau)\s+(?:khi\s+có\s+)?(?:nghị định|nđ|nd)\b', norm):
        aspects.add('amendment')
    if re.search(r'\b(?:bộ công an|bộ xây dựng|bộ giao thông|bộ gtvt|bộ tài chính|bộ quốc phòng|cảnh sát giao thông|chịu trách nhiệm|thẩm quyền|quản lý)\b', norm):
        aspects.add('authority')
    if re.search(r'\b(?:giấy phép|đổi ngay|cấp mới|thu hồi|chuyển tiếp|thời hạn ghi trên giấy)\b', norm):
        aspects.add('transition')
    if kind == 'temporal' or TEMPORAL.search(norm):
        aspects.add('temporal')
    return frozenset(aspects)


@dataclass(frozen=True)
class Passage:
    node_id: str
    text: str
    article: str | None = None
    clause: str | None = None
    point: str | None = None

    @property
    def address(self):
        return self.article, self.clause, self.point


@dataclass(frozen=True)
class Evidence:
    index: int
    evidence_id: str
    document_id: str | None
    document_number: str | None
    passages: tuple[Passage, ...]
    applicability: dict = field(default_factory=dict)
    provenance: str = 'UNKNOWN'
    revision: str | None = None
    amendments: tuple[dict, ...] = ()
    role: str | None = None
    related_conditions: tuple[str, ...] = ()


@dataclass(frozen=True)
class VerificationInput:
    question: str
    answer: str
    evidence: tuple[Evidence, ...]
    resolved_query: str = ''
    confirmed_facts: tuple[str, ...] = ()
    blocking_facts: tuple[str, ...] = ()
    as_of: str | None = None
    coverage: dict = field(default_factory=dict)
    receipt_known: bool = True
    invalid_b6_citations: bool = False
    vehicle_groups: tuple[str, ...] = ()


@dataclass(frozen=True)
class Claim:
    id: str
    start: int
    end: int
    text: str
    kind: str
    citations: tuple[int, ...]
    material: bool
    conditions: tuple[str, ...]
    dependencies: tuple[str, ...]
    layout: str
    section_id: int = 0
    paragraph_id: int = 0
    list_group_id: int | None = None
    indent: int = 0
    parent_id: str | None = None
    edit_unit_id: str | None = None
    segmentation_notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvidenceLink:
    """Internal B7.1 evidence attribution kept separate from rendered citations."""
    claim_id: str
    link_type: str  # EXPLICIT | INHERITED | CANDIDATE | AMBIGUOUS | NONE
    link_reason: str
    indices: tuple[int, ...] = ()
    candidates: tuple = ()
    source_claim_id: str | None = None
    ambiguous_indices: tuple[int, ...] = ()


def _locations(item):
    """Use explicit addresses keyed by actual segment node. Missing values stay unknown."""
    meta, stable = item.metadata, item.stable_id
    article = meta.get('article_number')
    clause = meta.get('clause_number')
    point = meta.get('point_number')
    entries = {stable.article_id or meta.get('article_id'): (article, None, None),
               stable.clause_id or meta.get('clause_id'): (article, clause, None),
               stable.point_id or meta.get('point_id'): (article, clause, point)}
    for c in meta.get('article_clauses') or ():
        if c and c.get('id'):
            entries[c['id']] = (article, c.get('number'), None)
    for p in meta.get('article_points') or ():
        if p and p.get('id'):
            entries[p['id']] = (article, p.get('clause'), p.get('number'))
    for p in meta.get('clause_points') or ():
        if p and p.get('id'):
            entries[p['id']] = (article, clause, p.get('number'))
    return {key: tuple(normalize(str(v)) if v is not None and v != '' else None for v in values)
            for key, values in entries.items() if key}


def from_context(question, answer, context, cleaned=None):
    cleaned = cleaned or {}
    request = getattr(context, 'request', None)
    stats = getattr(context, 'stats', {}) or {}
    receipt = stats.get('b6_admission')
    known = isinstance(receipt, dict)
    receipt = receipt if known else {}
    actual = {ev.evidence_id: ev for ev in (getattr(context, 'evidence', ()) or ())}
    sent = [item for item in receipt.get('items', ()) if receipt.get('invoked')
            and item.get('state') == 'full' and item.get('sent') is True]
    duplicate_indices = {i['citation_index'] for i in sent if isinstance(i.get('citation_index'), int)
                         and sum(other.get('citation_index') == i['citation_index'] for other in sent) > 1}
    result = []
    for row in sent:
        ev = actual.get(row.get('evidence_id'))
        index, rendered = row.get('citation_index'), row.get('text')
        if ev is None or type(index) is not int or index < 1 or index in duplicate_indices or not isinstance(rendered, str):
            continue
        locations = _locations(ev)
        segments = tuple(Passage(s['node_id'], s['text'], *locations.get(s['node_id'], (None, None, None)))
                         for s in row.get('legal_segments', ()) if s.get('node_id') and s.get('text') and s['text'] in rendered)
        meta = ev.metadata
        app = meta.get('applicability') or {}
        attestation = meta.get('artifact_verification') or {}
        owner = ev.stable_id.document_id
        if owner and meta.get('law_document_id') and owner != meta['law_document_id']:
            continue
        doc = document_numbers(str(meta.get('law_document_number') or ''))
        related_conds = tuple(str(x) for x in (meta.get('parent_conditions') or meta.get('related_conditions') or ()) if x)
        result.append(Evidence(index, ev.evidence_id, owner, doc[0] if len(doc) == 1 else None,
                               segments, app, attestation.get('status') or 'UNKNOWN',
                               meta.get('revision_id') or attestation.get('revision_id'),
                               tuple(meta.get('amendment_context') or ev.amendments), meta.get('source_role'),
                               related_conds))
    facts = getattr(request, 'missing_fact_classification', {}) or {}
    handoff = getattr(request, 'grounding', {}) or {}
    scope = cleaned.get('explicit_vehicle_scope') or getattr(request, 'vehicle_scope', {}) or {}
    return VerificationInput(question, answer, tuple(result),
                             cleaned.get('resolved_query') or getattr(request, 'resolved_query', '') or question,
                             tuple(cleaned.get('confirmed_facts') or facts.get('confirmed') or ()),
                             tuple(handoff.get('blocking_facts') or facts.get('blocking') or ()),
                             cleaned.get('as_of_date'), receipt.get('required_coverage') or {}, known,
                             bool(receipt.get('invalid_citation_indices')), tuple(scope.get('groups') or ()))


def _kind(plain):
    if COMPLETENESS.search(plain) and not LIMITATION.match(plain):
        return 'completeness'
    if AMEND.search(plain):
        return 'amendment'
    if TEMPORAL.search(plain):
        return 'temporal'
    if re.search(r'\d\s*(?:triệu|nghìn|ngàn|đồng|vnd|vnđ)|\b(?:mức tiền|phạt tiền)\b', plain):
        return 'amount'
    if re.search(r'\b(?:trừ\s+(?:\d+\s+)?điểm|tước|tịch thu|đình chỉ|thu hồi)\b', plain):
        return 'sanction'
    if CONDITION.search(plain):
        return 'applicability'
    return 'legal'


def _in_quotes(row, pos):
    prefix = row[:pos]
    if prefix.count('“') > prefix.count('”'):
        return True
    if prefix.count('"') % 2 == 1:
        return True
    return False


def _safe_split_bounds(row, layout):
    """Split standalone prose sentences and safe independent semicolon clauses without breaking conditions/negations/quotes."""
    if layout not in ('paragraph', 'list'):
        return [(0, len(row), ())]
    if SOURCE.match(content_text(row)):
        return [(0, len(row), ())]
    list_prefix_end = 0
    if layout == 'list':
        m_prefix = STRUCTURE.match(row)
        if m_prefix:
            list_prefix_end = m_prefix.end()
    cuts = []
    for m in SENTENCE.finditer(row):
        if m.start() < list_prefix_end:
            continue
        if _in_quotes(row, m.start()):
            continue
        tail = normalize(row[m.end():])
        if (CONDITION.match(tail) or EXCEPTION.match(tail) or DEPENDENT.match(tail)
                or ATTACHED.match(row[m.start():]) or re.match(r'^không\s+(?:áp dụng|được|cần|bắt buộc)\b', tail)):
            continue
        cuts.append((m.start(), m.end(), 'SENTENCE_SPLIT'))
    # Bounded semicolon splitting only for independent legal propositions, never noun lists or subjectless clauses.
    if not cuts:
        semis = [m for m in re.finditer(r';[ \t]+', row) if not _in_quotes(row, m.start())]
        if len(semis) == 1:
            m = semis[0]
            left_plain = content_text(row[:m.start()])
            right_plain = content_text(row[m.end():])
            if (len(left_plain.split()) >= 5 and len(right_plain.split()) >= 5
                    and PREDICATE.search(left_plain) and PREDICATE.search(right_plain)
                    and not CONDITION.match(left_plain)
                    and not CONDITION.match(right_plain)
                    and not EXCEPTION.match(right_plain)
                    and not DEPENDENT.match(right_plain)
                    and not re.match(r'^(?:và|hoặc|nhưng|tuy nhiên|không áp dụng|trừ|đồng thời|cũng như|ngoài ra|bên cạnh đó)\b', right_plain)):
                cuts.append((m.start(), m.end(), 'COMPOUND_SEMICOLON_SPLIT'))
    if not cuts:
        return [(0, len(row), ())]
    bounds = []
    starts = [0, *(end for _, end, _ in cuts)]
    stops = [*(start for start, _, _ in cuts), len(row)]
    note = tuple(dict.fromkeys(tag for _, _, tag in cuts))
    for low, high in zip(starts, stops):
        bounds.append((low, high, note))
    return bounds


def extract_claims(answer):
    """Keep conditions/negations with the statement. Preserve lossless offsets and structure."""
    raw_lines = []
    prev_end = 0
    for match in re.finditer(r'[^\r\n]+', answer):
        text = match.group()
        if not text.strip():
            continue
        gap = answer[prev_end:match.start()]
        blank_before = bool(raw_lines) and (gap.count('\n') >= 2)
        prev_end = match.end()
        if raw_lines and INDEX.search(text) and not INDEX.sub('', text).strip(' .,:;*_-()'):
            start, _, kind, b_before, indent = raw_lines[-1]
            raw_lines[-1] = (start, match.end(), kind, b_before, indent)
            continue
        indent = len(text) - len(text.lstrip(' \t'))
        stripped = text.lstrip()
        if DIVIDER.fullmatch(text):
            kind = 'divider'
        elif '|' in text and SEPARATOR.fullmatch(text):
            kind = 'table_rule'
        elif stripped.startswith('|'):
            kind = 'table'
        elif (
            stripped.startswith('#')
            or (BOLD_HEADING.fullmatch(text) and not INDEX.search(text))
            or (NUMBERED_BOLD_HEADING.fullmatch(text) and not INDEX.search(text))
            or (BULLET_LABEL_HEADING.fullmatch(text) and not INDEX.search(text))
        ):
            kind = 'heading'
        elif STRUCTURE.match(text):
            kind = 'list'
        else:
            kind = 'paragraph'
        raw_lines.append((match.start(), match.end(), kind, blank_before, indent))

    claims = []
    prior = None
    prior_section = None
    prior_indent = 0
    section_id = 0
    paragraph_id = 0
    list_group_id = 0
    in_list = False
    in_clarification_section = False
    list_stack = []  # list of (indent, claim_id, conditions, is_condition_preamble)

    for offset, stop, layout, blank_before, indent in raw_lines:
        row = answer[offset:stop]
        if layout in ('heading', 'divider'):
            section_id += 1
            in_list = False
            list_stack = []
            paragraph_id += 1
            cur_list_group = None
            in_clarification_section = bool(
                layout == 'heading' and CLARIFICATION_HEADING.match(content_text(row))
            )
        elif layout == 'list':
            if not in_list or (blank_before and indent == 0):
                list_group_id += 1
                list_stack = []
            in_list = True
            paragraph_id += 1
            cur_list_group = list_group_id
        else:
            in_list = False
            list_stack = []
            paragraph_id += 1
            cur_list_group = None

        edit_unit_id = 'U' + hashlib.sha256(f'{offset}:{stop}:{row}'.encode()).hexdigest()[:12]
        bounds = _safe_split_bounds(row, layout)

        parent_id = None
        inherited_parent_conds = ()
        if layout == 'list':
            while list_stack and list_stack[-1][0] >= indent:
                list_stack.pop()
            if list_stack:
                parent_id = list_stack[-1][1]
                inherited_parent_conds = list_stack[-1][2]

        first_claim_in_row = None
        for low, high, split_notes in bounds:
            start, end = offset + low, offset + high
            while start < end and answer[start].isspace():
                start += 1
            while end > start and answer[end - 1].isspace():
                end -= 1
            text = answer[start:end]
            if not text:
                continue
            plain = content_text(text)
            refs = tuple(dict.fromkeys(int(m.group(1) or m.group(2)) for m in INDEX.finditer(text)))
            notes = list(split_notes)

            row_layout = layout
            heading_name = False
            if row_layout == 'heading':
                has_legal_conclusion = bool(
                    refs
                    or HEADING_CONCLUSION.search(plain)
                    or (':' in plain and PREDICATE.search(plain.split(':', 1)[1]))
                )
                heading_name = not has_legal_conclusion
                if has_legal_conclusion:
                    notes.append('HEADING_WITH_LEGAL_CONCLUSION')

            table_header = row_layout == 'table' and stop + 1 < len(answer) and bool(
                re.match(r'\r?\n\s*\|[\s|:\-–]+(?:\r?\n|$)', answer[stop:]))
            if table_header:
                row_layout = 'table_header'

            is_caveat_prefix = bool(re.match(r'^(?:giới hạn(?: dữ liệu)?|lưu ý)\s*[:.]', plain))
            caveat_assertive = bool(CAVEAT_ASSERTION.search(plain))
            limitation = (
                (bool(LIMITATION.match(plain)) or (is_caveat_prefix and not caveat_assertive and not PREDICATE.search(plain)))
                and not refs
                and not caveat_assertive
            )
            if is_caveat_prefix and (caveat_assertive or refs):
                notes.append('CAVEAT_WITH_MATERIAL_ASSERTION')

            user_prompt = (
                (bool(USER_FACT_PROMPT.match(plain)) and not HEADING_CONCLUSION.search(plain))
                or (in_clarification_section and row_layout == 'list')
            ) and not refs
            citation_intro = (
                bool(CITATION_INTRO_PREAMBLE.match(normalize(re.sub(r'[*_`|]', '', STRUCTURE.sub('', text, count=1)))))
                and not refs
                and not HEADING_CONCLUSION.search(plain)
            )
            if citation_intro:
                notes.append('CITATION_INTRO_PREAMBLE')

            non_structural = (
                heading_name or table_header or row_layout in ('table_rule', 'divider')
                or limitation or user_prompt or citation_intro or (text.endswith('?') and not refs)
            )
            material = bool(refs or MATERIAL.search(plain)) and not non_structural
            if not material and not non_structural:
                material = len(plain.split()) >= 3 and not SEPARATOR.fullmatch(plain)

            identifier = 'C' + hashlib.sha256(f'{start}:{end}:{text}'.encode()).hexdigest()[:16]
            independent_reentry = bool(refs and row_layout == 'list' and indent < prior_indent)
            has_dep_marker = bool(DEPENDENT.match(plain) or ANAPHORIC_DEPENDENCY.search(plain[:90]))
            dependency = (
                (prior,)
                if material and prior and prior_section == section_id and has_dep_marker and not independent_reentry
                else ()
            )
            own_clauses = tuple(m.group() for m in CONDITION.finditer(plain))
            if inherited_parent_conds:
                clauses = tuple(dict.fromkeys((*inherited_parent_conds, *own_clauses)))
                notes.append('INHERITED_PARENT_CONDITION')
            else:
                clauses = own_clauses

            claim_obj = Claim(
                identifier, start, end, text, _kind(plain), refs, material, clauses, dependency, row_layout,
                section_id=section_id, paragraph_id=paragraph_id, list_group_id=cur_list_group,
                indent=indent, parent_id=parent_id, edit_unit_id=edit_unit_id,
                segmentation_notes=tuple(dict.fromkeys(notes)),
            )
            claims.append(claim_obj)
            if first_claim_in_row is None:
                first_claim_in_row = claim_obj
            if material and row_layout != 'heading':
                prior = identifier
                prior_section = section_id
                prior_indent = indent

        if layout == 'list' and first_claim_in_row is not None:
            is_preamble = row.rstrip().endswith(':')
            parent_conds = first_claim_in_row.conditions if is_preamble else ()
            list_stack.append((indent, first_claim_in_row.id, parent_conds, is_preamble))

    return tuple(claims)


def _compatible_with_docs(claim_docs, indices, by_index, is_amendment):
    """Reject inheriting indices whose known document number contradicts the claim's named document."""
    if not claim_docs:
        return indices
    if is_amendment:
        # In an amendment sentence, any cited source matching one of the named docs (or source prefix) is allowed.
        return indices
    matched = tuple(
        idx for idx in indices
        if idx in by_index and (
            by_index[idx].document_number is None
            or any(_doc_matches(d, by_index[idx].document_number) for d in claim_docs)
        )
    )
    return matched


_ADDR_STOPWORDS = frozenset({'điều', 'khoản', 'điểm', 'nghị', 'định', 'luật', 'thông', 'tư', 'văn', 'bản', 'nđ', 'cp'})
_COMMENCEMENT_CLAUSE = re.compile(r'^nghị định này có hiệu lực thi hành từ ngày\b', re.I)
_GENERIC_TEMPORAL_WORDS = frozenset({'hiệu', 'lực', 'ngày', 'tháng', 'năm', 'thi', 'hành'})


def _score_candidate(claim, plain, claim_docs, claim_addrs, claim_toks, query_toks, ev, passage):
    body = content_text(passage.text)
    p_toks = content_tokens(body)
    score = 0.0
    structured_hits = 0

    # Non-address lexical overlap prevents cross-document article-number collisions (e.g. Art 18 ND 151 vs Art 18 ND 236).
    non_addr_claim_toks = frozenset(t for t in claim_toks if t not in _ADDR_STOPWORDS and not t.isdigit())
    non_addr_overlap = len(non_addr_claim_toks & p_toks)
    is_commencement_passage = bool(_COMMENCEMENT_CLAUSE.match(body))
    claim_asks_commencement = bool(re.search(r'\bhiệu lực thi hành\b|\b\d{1,2}[/.]\d{1,2}[/.]\d{4}\b', plain))
    substantive_overlap = (
        len((non_addr_claim_toks - _GENERIC_TEMPORAL_WORDS) & p_toks)
        if (is_commencement_passage and not claim_asks_commencement)
        else non_addr_overlap
    )

    # Document match
    doc_matched = False
    if claim_docs and ev.document_number:
        if any(_doc_matches(d, ev.document_number) for d in claim_docs):
            score += 6.0
            structured_hits += 1
            doc_matched = True
        elif claim.kind != 'amendment' and not any(
            any(_doc_matches(d, pd) for pd in doc_shorthand_numbers(body)) for d in claim_docs
        ):
            score -= 4.0

    # Provision address match (with cross-document collision guard + embedded cross-reference recognition)
    if claim_addrs:
        matched_full = False
        matched_art = False
        mismatch_same_doc = False
        for wanted in claim_addrs:
            if all(w is None or w == obs for w, obs in zip(wanted, passage.address)):
                matched_full = True
            elif wanted[0] and passage.article and wanted[0] == passage.article:
                matched_art = True
                if (wanted[1] and passage.clause and wanted[1] != passage.clause) or (
                    wanted[2] and passage.point and wanted[2] != passage.point
                ):
                    mismatch_same_doc = True
        if matched_full:
            if doc_matched or substantive_overlap >= 1 or not non_addr_claim_toks:
                score += 5.0
                structured_hits += 1
            else:
                score += 0.5
        elif matched_art and not mismatch_same_doc:
            if doc_matched or substantive_overlap >= 1:
                score += 2.0
                structured_hits += 1
            else:
                score += 0.25
        elif mismatch_same_doc:
            score -= 2.5

        # Embedded statutory cross-reference inside passage text (e.g. Art 37 ND 151 citing clauses of Art 18)
        body_addrs = addresses(body)
        if body_addrs and non_addr_overlap >= 2:
            if any(
                all(w is None or w == obs for w, obs in zip(wanted, b_addr))
                or (wanted[0] is not None and wanted[0] == b_addr[0])
                for wanted in claim_addrs
                for b_addr in body_addrs
            ):
                score += 4.5
                structured_hits += 1

    # Money / date / points overlap
    c_money = set(CANDIDATE_MONEY.findall(plain))
    p_money = set(CANDIDATE_MONEY.findall(body))
    if c_money and p_money:
        if c_money & p_money:
            score += 4.0
            structured_hits += 1
        else:
            score += 1.5
            structured_hits += 1

    c_dates = set(CANDIDATE_DATE.findall(plain))
    p_dates = set(CANDIDATE_DATE.findall(body))
    if c_dates and p_dates:
        if c_dates & p_dates:
            score += 3.5
            structured_hits += 1
        else:
            score += 1.0

    # Vehicle / agency / subject overlap
    c_veh = {v for v in CANDIDATE_VEHICLES if v in plain}
    p_veh = {v for v in CANDIDATE_VEHICLES if v in body}
    if c_veh and p_veh:
        if c_veh & p_veh:
            score += 2.5
            structured_hits += 1
        else:
            score -= 1.5

    c_ag = {a for a in AGENCIES if a in plain}
    p_ag = {a for a in AGENCIES if a in body}
    if c_ag & p_ag:
        score += min(5.0, 2.5 * len(c_ag & p_ag))
        structured_hits += 1

    # Legal operation overlap (normalize "phạt tiền" -> "phạt" so fine clauses match fine claims)
    def _norm_op(op):
        op = op.casefold()
        return 'phạt' if op == 'phạt tiền' else op
    c_ops = {_norm_op(op) for op in LEGAL_OPS.findall(plain)}
    p_ops = {_norm_op(op) for op in LEGAL_OPS.findall(body)}
    op_overlap = c_ops & p_ops
    if is_commencement_passage and not claim_asks_commencement and substantive_overlap == 0:
        op_overlap = op_overlap - {'hiệu lực'}
    if op_overlap:
        score += min(4.0, 2.0 * len(op_overlap))
        structured_hits += 1

    # Lexical relevance (for ranking ONLY — never semantic proof!)
    p_toks = content_tokens(body)
    overlap = claim_toks & p_toks
    recall = len(overlap) / len(claim_toks) if claim_toks else 0.0
    if overlap:
        score += min(3.0, recall * 4.5)

    # Resolved query / confirmed facts tie-breaker
    if query_toks and p_toks:
        q_overlap = len(query_toks & p_toks) / max(1, len(query_toks))
        score += min(1.0, q_overlap * 1.5)

    return score, structured_hits, recall, len(overlap)


NUM_UNIT_RANGE = re.compile(
    r'\btừ\s+(\d+(?:[.,]\d+)?)\s*(km/h|%|kg|tấn|m|tuổi|năm|tháng|ngày)?\s*(?:đến|-)\s*(?:dưới\s+)?(\d+(?:[.,]\d+)?)\s*(km/h|%|kg|tấn|m|tuổi|năm|tháng|ngày)\b',
    re.I,
)
NUM_UNIT_GT = re.compile(r'\b(?:trên|vượt quá|lớn hơn)\s+(\d+(?:[.,]\d+)?)\s*(km/h|%|kg|tấn|m|tuổi|năm|tháng|ngày)\b', re.I)
NUM_UNIT_VAL = re.compile(r'\b(\d+(?:[.,]\d+)?)\s*(km/h|%|kg|tấn|m|tuổi|năm|tháng|ngày)\b', re.I)


def _to_float(raw):
    try:
        return float(raw.replace(',', '.'))
    except ValueError:
        return None


def _numeric_threshold_bonus(claim_plain, passage_body):
    """Ranking-only bonus matching numeric values/thresholds with identical units (never semantic proof)."""
    c_ranges = []
    for lo, u1, hi, u2 in NUM_UNIT_RANGE.findall(claim_plain):
        lo_f, hi_f = _to_float(lo), _to_float(hi)
        unit = (u2 or u1 or '').casefold()
        if lo_f is not None and hi_f is not None and unit:
            c_ranges.append((lo_f, hi_f, unit))
    p_ranges = []
    for lo, u1, hi, u2 in NUM_UNIT_RANGE.findall(passage_body):
        lo_f, hi_f = _to_float(lo), _to_float(hi)
        unit = (u2 or u1 or '').casefold()
        if lo_f is not None and hi_f is not None and unit:
            p_ranges.append((lo_f, hi_f, unit))
    p_gts = []
    for lo, unit in NUM_UNIT_GT.findall(passage_body):
        lo_f = _to_float(lo)
        if lo_f is not None:
            p_gts.append((lo_f, unit.casefold()))
    c_vals = []
    for val, unit in NUM_UNIT_VAL.findall(claim_plain):
        vf = _to_float(val)
        if vf is not None:
            c_vals.append((vf, unit.casefold()))

    bonus = 0.0
    hits = 0
    # Exact range match (e.g., 10-20 km/h in claim vs 10-20 km/h in passage)
    if c_ranges and p_ranges:
        for cr in c_ranges:
            if cr in p_ranges:
                bonus += 4.5
                hits += 1
    # Single numeric threshold inside passage range (e.g., 15 km/h inside [10, 20] km/h)
    if c_vals and p_ranges:
        for vf, unit in c_vals:
            if any(lo <= vf <= hi and unit == pu for lo, hi, pu in p_ranges):
                bonus += 3.5
                hits += 1
                break
    # Lower-bound comparison (e.g., 40 km/h > 35 km/h vs 25 km/h <= 35 km/h)
    if c_vals and p_gts:
        matched_gt = any(vf > lo and unit == pu for vf, unit in c_vals for lo, pu in p_gts)
        same_unit_below = any(vf <= lo and unit == pu for vf, unit in c_vals for lo, pu in p_gts)
        if matched_gt:
            bonus += 2.5
            hits += 1
        elif same_unit_below:
            bonus -= 1.5
    return bonus, hits


def _build_evidence_bundle(ev, seed_passage, claim, plain, claim_docs, claim_addrs, claim_toks, query_toks):
    """Build a minimal sufficient hierarchical bundle strictly within ONE admitted Evidence item.
    Never mixes across documents, revisions, or different clauses; missing article/clause is never wildcard."""
    art, cls, pt = seed_passage.article, seed_passage.clause, seed_passage.point
    if art is None or cls is None:
        return (seed_passage,)

    same_clause = [p for p in ev.passages if p.article == art and p.clause == cls]
    parents = [p for p in same_clause if p.point is None]
    children = [p for p in same_clause if p.point is not None]
    # Article-level scope/subject/condition/exception (same article, clause=None, point=None)
    art_scopes = [
        p for p in ev.passages
        if p.article == art and p.clause is None and p.point is None and p is not seed_passage
        and (
            CONDITION.search(content_text(p.text))
            or EXCEPTION.search(content_text(p.text))
            or any(v in content_text(p.text) for v in CANDIDATE_VEHICLES)
        )
    ]

    selected_children = []
    if pt is not None:
        # Child point -> include parent clause + governing article scope + any sibling exception
        selected_children.append(seed_passage)
        for cp in children:
            if cp is not seed_passage and EXCEPTION.search(content_text(cp.text)):
                if content_tokens(cp.text) & claim_toks:
                    selected_children.append(cp)
    else:
        # Parent clause -> include relevant child point(s) (minimal sufficient, never dumping unrelated points)
        if len(children) == 1:
            selected_children.append(children[0])
        elif len(children) > 1:
            ranked_kids = []
            for cp in children:
                cp_body = content_text(cp.text)
                s_base, s_hits, s_rec, s_ov = _score_candidate(
                    claim, plain, claim_docs, claim_addrs, claim_toks, query_toks, ev, cp
                )
                t_bonus, t_hits = _numeric_threshold_bonus(plain, cp_body)
                addr_bonus = 6.0 if any(w[2] == cp.point and (w[1] is None or w[1] == cls) for w in claim_addrs) else 0.0
                exc_bonus = 1.5 if (EXCEPTION.search(cp_body) and (content_tokens(cp_body) & claim_toks)) else 0.0
                tot = s_base + t_bonus + addr_bonus + exc_bonus
                ranked_kids.append((tot, s_hits + t_hits, cp.node_id, cp))
            ranked_kids.sort(key=lambda item: (-item[0], item[2]))
            top_score = ranked_kids[0][0]
            if top_score > 1.5:
                for tot, _, _, cp in ranked_kids:
                    if tot > 1.5 and tot >= top_score * 0.5:
                        selected_children.append(cp)
                    if len(selected_children) >= 2:
                        break
            # Always preserve a material exception child point if it shares content tokens with the claim
            for cp in children:
                if cp not in selected_children and EXCEPTION.search(content_text(cp.text)) and (content_tokens(cp.text) & claim_toks):
                    selected_children.append(cp)
                    break

    ordered = []
    seen_ids = set()
    for grp in (art_scopes, parents, selected_children):
        for p in grp:
            if p.node_id not in seen_ids:
                seen_ids.add(p.node_id)
                ordered.append(p)
    if seed_passage.node_id not in seen_ids:
        ordered.append(seed_passage)
    return tuple(ordered)


def select_candidates(claim, request, *, allowed_indices=None, max_passages=4, section_docs=()):
    """Select bounded atomic hierarchical candidate bundles strictly from admitted receipt.
    Never silently splits a mandatory parent-child bundle when it overflows max_passages."""
    if not request.evidence or max_passages < 1:
        return ()
    plain = content_text(claim.text)
    claim_docs = doc_shorthand_numbers(plain)
    effective_docs = tuple(dict.fromkeys((*claim_docs, *section_docs))) if section_docs else claim_docs
    claim_addrs = addresses(plain)
    claim_toks = content_tokens(plain)
    query_toks = content_tokens(' '.join((request.resolved_query or request.question, *request.confirmed_facts)))

    pool = [ev for ev in request.evidence if allowed_indices is None or ev.index in allowed_indices]
    if effective_docs and claim.kind != 'amendment':
        doc_matched = [ev for ev in pool if ev.document_number and any(_doc_matches(d, ev.document_number) for d in effective_docs)]
        if doc_matched:
            pool = doc_matched
        elif claim_docs and all(ev.document_number is not None for ev in pool):
            # Claim explicitly names a decree absent from admitted receipt: never rebind to another decree.
            return ()

    bundles = {}
    for ev in pool:
        for passage in ev.passages:
            bundle = _build_evidence_bundle(
                ev, passage, claim, plain, claim_docs, claim_addrs, claim_toks, query_toks
            )
            b_key = (ev.evidence_id, tuple(p.node_id for p in bundle))
            if b_key in bundles:
                continue
            combined_body = ' '.join(content_text(p.text) for p in bundle)
            # Score individual passages + combined bundle complementarity (e.g., parent fine + child conduct)
            best_p_score = -999.0
            best_hits = 0
            best_rec = 0.0
            best_ov = 0
            for p in bundle:
                ps, ph, pr, po = _score_candidate(
                    claim, plain, claim_docs, claim_addrs, claim_toks, query_toks, ev, p
                )
                tb, th = _numeric_threshold_bonus(plain, content_text(p.text))
                ps += tb
                ph += th
                if ps > best_p_score:
                    best_p_score, best_hits, best_rec, best_ov = ps, ph, pr, po
            # Combined bundle score captures parent-amount + child-conduct complementarity within ONE clause
            c_score, c_hits, c_rec, c_ov = _score_candidate(
                claim, plain, claim_docs, claim_addrs, claim_toks, query_toks,
                ev, Passage(bundle[0].node_id, combined_body, bundle[0].article, bundle[0].clause, None),
            )
            tb_comb, th_comb = _numeric_threshold_bonus(plain, combined_body)
            c_score += tb_comb
            c_hits += th_comb
            # Complementarity bonus when bundle combines parent + child matching distinct claim features
            comp_bonus = 2.5 if (len(bundle) >= 2 and c_hits > best_hits) else 0.0
            final_score = max(best_p_score, c_score) + comp_bonus
            total_hits = max(best_hits, c_hits)
            total_rec = max(best_rec, c_rec)
            total_ov = max(best_ov, c_ov)
            if final_score >= 3.0 and (total_hits >= 1 or (total_rec >= 0.25 and total_ov >= 2)):
                bundles[b_key] = (final_score, ev.index, b_key[1], ev, bundle)

    ranked = sorted(bundles.values(), key=lambda item: (-item[0], item[1], item[2]))
    chosen = []
    seen = set()
    seen_clauses = set()
    for _, _, _, ev, bundle in ranked:
        # At most ONE minimal sufficient bundle per (evidence_id, article, clause) to prevent dumping unrelated sibling points.
        clause_keys = {(ev.evidence_id, p.article, p.clause) for p in bundle if p.article is not None and p.clause is not None}
        if clause_keys and clause_keys <= seen_clauses:
            continue
        new_items = [(ev, p) for p in bundle if (ev.evidence_id, p.node_id) not in seen]
        if not new_items:
            continue
        # Atomic bundle budget: never silently split a mandatory multi-passage bundle!
        if len(chosen) + len(new_items) > max_passages:
            continue
        for item in new_items:
            seen.add((item[0].evidence_id, item[1].node_id))
            chosen.append(item)
        seen_clauses.update(clause_keys)
        if len(chosen) >= max_passages:
            break
    return tuple(chosen)


def link_evidence(claims, request):
    """Resolve EXPLICIT, INHERITED, and CANDIDATE links for every claim without mutating rendered citations."""
    by_index = {ev.index: ev for ev in request.evidence}
    by_id = {c.id: c for c in claims}
    links = {}

    # Precompute structural groupings for scoped inheritance (never crossing section boundaries).
    by_para = {}
    by_list = {}
    by_section = {}
    children_of = {}
    for c in claims:
        by_para.setdefault(c.paragraph_id, []).append(c)
        if c.list_group_id is not None:
            by_list.setdefault(c.list_group_id, []).append(c)
        by_section.setdefault(c.section_id, []).append(c)
        if c.parent_id:
            children_of.setdefault(c.parent_id, []).append(c)

    # Pass 1: EXPLICIT citations (strictly preserve rendered citations; never silently rebind).
    for c in claims:
        if not c.material:
            links[c.id] = EvidenceLink(c.id, 'NONE', 'NON_MATERIAL')
        elif c.citations:
            cands = tuple((by_index[idx], p) for idx in c.citations if idx in by_index for p in by_index[idx].passages)
            links[c.id] = EvidenceLink(c.id, 'EXPLICIT', 'DIRECT_CITATION', c.citations, cands, c.id)

    # Pass 2: Scoped INHERITED citations (strictly within paragraph, list, table, or subsection boundary).
    for idx_pos, c in enumerate(claims):
        if c.id in links:
            continue
        plain = content_text(c.text)
        claim_docs = doc_shorthand_numbers(plain)
        is_amend = c.kind == 'amendment'

        inherited = None  # (indices, reason, source_claim_id)
        ambiguous = ()

        # 2a. Paragraph-end / same-paragraph citation (sentences explaining the same legal provision).
        para_peers = by_para.get(c.paragraph_id, ())
        if len(para_peers) > 1:
            para_cited = [p for p in para_peers if p.citations]
            para_sets = {p.citations for p in para_cited}
            if len(para_sets) == 1:
                src = para_cited[-1]
                compat = _compatible_with_docs(claim_docs, src.citations, by_index, is_amend)
                if compat:
                    reason = 'PARAGRAPH_END_CITATION' if src.start > c.start else 'PARAGRAPH_CONTINUATION_CITATION'
                    inherited = (compat, reason, src.id)
            elif len(para_sets) > 1:
                ambiguous = tuple(dict.fromkeys(i for p in para_cited for i in p.citations))

        # 2b. Nested bullet / parent-child list citation (trailing citation or parent intro citation).
        if inherited is None and not ambiguous and c.layout == 'list':
            # Check direct children (e.g., parent condition preamble `- Nếu ..., thì:` -> child `[1]`)
            kids = children_of.get(c.id, ())
            if kids:
                kid_cited = [k for k in kids if k.citations]
                kid_sets = {k.citations for k in kid_cited}
                if len(kid_sets) == 1:
                    compat = _compatible_with_docs(claim_docs, kid_cited[-1].citations, by_index, is_amend)
                    if compat:
                        inherited = (compat, 'PARENT_CHILD_LIST', kid_cited[-1].id)
                elif len(kid_sets) > 1:
                    ambiguous = tuple(dict.fromkeys(i for k in kid_cited for i in k.citations))

            # Check parent & siblings under same parent (e.g., trailing `**[1]**` at end of child list)
            if inherited is None and not ambiguous and c.parent_id:
                parent = by_id.get(c.parent_id)
                siblings = children_of.get(c.parent_id, ())
                if parent and parent.citations:
                    compat = _compatible_with_docs(claim_docs, parent.citations, by_index, is_amend)
                    if compat:
                        inherited = (compat, 'INTRO_CITATION_LIST', parent.id)
                else:
                    sib_cited = [s for s in siblings if s.citations]
                    sib_sets = {s.citations for s in sib_cited}
                    if len(sib_sets) == 1 and sib_cited[-1].start >= c.start:
                        compat = _compatible_with_docs(claim_docs, sib_cited[-1].citations, by_index, is_amend)
                        if compat:
                            inherited = (compat, 'TRAILING_LIST_CITATION', sib_cited[-1].id)
                    elif len(sib_sets) > 1:
                        ambiguous = tuple(dict.fromkeys(i for s in sib_cited for i in s.citations))

            # Check introductory paragraph/heading immediately preceding the list group in the same section.
            if inherited is None and not ambiguous and c.list_group_id is not None:
                group = by_list.get(c.list_group_id, ())
                first_in_group = group[0]
                first_pos = claims.index(first_in_group)
                if first_pos > 0:
                    prev = claims[first_pos - 1]
                    if prev.section_id == c.section_id and prev.citations and prev.layout in ('paragraph', 'heading'):
                        if len(prev.citations) == 1:
                            compat = _compatible_with_docs(claim_docs, prev.citations, by_index, is_amend)
                            if compat:
                                inherited = (compat, 'INTRO_CITATION_LIST', prev.id)
                        else:
                            compat = _compatible_with_docs(claim_docs, prev.citations, by_index, is_amend)
                            if len(compat) == 1:
                                inherited = (compat, 'INTRO_CITATION_LIST', prev.id)
                            else:
                                ambiguous = prev.citations

                # Also check trailing citation on a flat contiguous list group when all items share one trailing citation
                if inherited is None and not ambiguous:
                    grp_cited = [g for g in group if g.citations]
                    grp_sets = {g.citations for g in grp_cited}
                    if len(grp_sets) == 1 and grp_cited[-1] is group[-1] and len(group) <= 12:
                        compat = _compatible_with_docs(claim_docs, grp_cited[-1].citations, by_index, is_amend)
                        if compat:
                            inherited = (compat, 'TRAILING_LIST_CITATION', grp_cited[-1].id)

        # 2c. Explicit prior reference (`DEPENDENT`: Do đó, Quy định này, Mức này, ...).
        if inherited is None and not ambiguous and c.dependencies:
            dep = by_id.get(c.dependencies[0])
            dep_link = links.get(dep.id) if dep else None
            if dep and dep_link and dep_link.link_type in ('EXPLICIT', 'INHERITED') and dep_link.indices:
                compat = _compatible_with_docs(claim_docs, dep_link.indices, by_index, is_amend)
                if compat:
                    inherited = (compat, 'EXPLICIT_PRIOR_REFERENCE', dep.id)

        # 2d. Table intro citation (single unambiguous source introducing a table in the same section).
        if inherited is None and not ambiguous and c.layout == 'table':
            sec_claims = by_section.get(c.section_id, ())
            table_idx = sec_claims.index(c)
            # Find the row right before the table header
            pre = None
            for k in range(table_idx - 1, -1, -1):
                if sec_claims[k].layout not in ('table', 'table_header', 'table_rule'):
                    pre = sec_claims[k]
                    break
            if pre and pre.citations and len(pre.citations) == 1:
                compat = _compatible_with_docs(claim_docs, pre.citations, by_index, is_amend)
                if compat:
                    inherited = (compat, 'TABLE_INTRO_CITATION', pre.id)

        # 2e. Subsection heading citation or single unambiguous source within the exact same subsection.
        if inherited is None and not ambiguous:
            sec_claims = by_section.get(c.section_id, ())
            sec_heading = sec_claims[0] if sec_claims and sec_claims[0].layout == 'heading' else None
            if sec_heading and sec_heading.citations and len(sec_heading.citations) == 1:
                compat = _compatible_with_docs(claim_docs, sec_heading.citations, by_index, is_amend)
                if compat:
                    inherited = (compat, 'SUBSECTION_INTRO_CITATION', sec_heading.id)
            elif sec_heading is not None and c.layout in ('list', 'paragraph'):
                sec_explicit = [sc for sc in sec_claims if sc.citations and sc.layout != 'table']
                sec_sets = {sc.citations for sc in sec_explicit}
                if len(sec_sets) == 1 and len(sec_explicit[0].citations) == 1:
                    src = sec_explicit[0]
                    compat = _compatible_with_docs(claim_docs, src.citations, by_index, is_amend)
                    # Require non-trivial lexical/entity alignment or same list/subsection heading scope
                    # so an unrelated uncited hallucination in the same section isn't silently bound as exact support.
                    if compat:
                        ev = by_index.get(compat[0])
                        if ev and (
                            any(content_tokens(plain) & content_tokens(p.text) for p in ev.passages)
                            or c.dependencies
                        ):
                            inherited = (compat, 'SUBSECTION_SINGLE_SOURCE', src.id)

        if inherited is not None:
            indices, reason, src_id = inherited
            cands = tuple((by_index[idx], p) for idx in indices if idx in by_index for p in by_index[idx].passages)
            links[c.id] = EvidenceLink(c.id, 'INHERITED', reason, indices, cands, src_id)
            continue

        # Pass 3: Bounded CANDIDATE selection from admitted receipt (never proof on its own).
        sec_claims_for_doc = by_section.get(c.section_id, ())
        sec_heading_docs = ()
        if sec_claims_for_doc and sec_claims_for_doc[0].layout == 'heading':
            sec_heading_docs = doc_shorthand_numbers(content_text(sec_claims_for_doc[0].text))
        if not sec_heading_docs and c.section_id > 1:
            # Inherit decree from nearest parent markdown heading (e.g. ### 3. ND 236 -> #### a) ...)
            for prev_sec in range(c.section_id - 1, 0, -1):
                psc = by_section.get(prev_sec, ())
                if psc and psc[0].layout == 'heading':
                    h_txt = psc[0].text.lstrip()
                    if h_txt.startswith('### ') or h_txt.startswith('## '):
                        sec_heading_docs = doc_shorthand_numbers(content_text(psc[0].text))
                        break
        if ambiguous:
            cands = (
                select_candidates(c, request, allowed_indices=set(ambiguous), section_docs=sec_heading_docs)
                or select_candidates(c, request, section_docs=sec_heading_docs)
            )
            links[c.id] = EvidenceLink(
                c.id,
                'AMBIGUOUS' if not cands else 'CANDIDATE',
                'AMBIGUOUS_INHERITED_CITATION_CANDIDATES' if cands else 'AMBIGUOUS_INHERITED_CITATION',
                (),
                cands,
                ambiguous_indices=ambiguous,
            )
            continue

        cands = select_candidates(c, request, section_docs=sec_heading_docs)
        if cands:
            links[c.id] = EvidenceLink(
                c.id, 'CANDIDATE', 'ADMITTED_RECEIPT_CANDIDATE',
                tuple(dict.fromkeys(ev.index for ev, _ in cands)),
                cands,
            )
        else:
            links[c.id] = EvidenceLink(c.id, 'NONE', 'CLAIM_WITHOUT_EVIDENCE_LINK')

    return links
