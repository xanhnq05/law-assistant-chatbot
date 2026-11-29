"""B7.2 deterministic findings. A match is proof only for fields this code compares."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
import re

from app.rag.steps.vehicle_scope import normalise_vehicle_scope

from .verification_inputs import (
    ADDRESS,
    AMEND,
    CONDITION,
    DOC,
    EXCEPTION,
    SOURCE,
    addresses,
    content_text,
    content_tokens,
    document_numbers,
    link_evidence,
    normalize,
)


class Verdict(StrEnum):
    SUPPORTED = 'SUPPORTED'
    CONTRADICTED = 'CONTRADICTED'
    UNSUPPORTED = 'UNSUPPORTED'
    INCOMPLETE = 'INCOMPLETE'
    UNCERTAIN = 'UNCERTAIN'


@dataclass(frozen=True)
class Finding:
    verdict: Verdict
    code: str
    candidates: tuple = ()
    support: tuple = ()
    judgeable: bool = False
    link_type: str = 'NONE'
    link_reason: str = ''
    omitted_exception: bool = False


NUMBER = r'\d+(?:[.,]\d+)*'
MAG = r'triệu|nghìn|ngàn|tỷ'
MONEY = re.compile(rf'(?<![\d./])(?:(?:từ\s+)?({NUMBER})\s*({MAG})?\s*(?:đồng\s*)?(?:đến|-)\s*)?({NUMBER})\s*({MAG})?\s*(?:đồng|vnđ|vnd)\b')
POINTS = re.compile(r'\btrừ\s+(?:(?:từ\s+)?(?:(\d+)\s*(?:-|đến)\s*)?(\d+)\s+)?điểm\b')
SANCTIONS = re.compile(
    r'\b(?:tịch thu|tước quyền sử dụng|tước giấy phép|tước gplx|tước bằng lái|đình chỉ|thu hồi|tạm giữ|buộc khắc phục)\b'
)
DAY = re.compile(r'(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)|(?<!\d)(\d{1,2})\s*[/.]\s*(\d{1,2})\s*[/.]\s*(\d{4})(?!\d)|(?:ngày\s+)?(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})(?!\d)')
DURATION = re.compile(r'\b(\d+|một|hai|ba)\s*(ngày|tháng|năm|giờ)\b')
ANCHOR = re.compile(r'\b(?:kể từ|tính từ|từ thời điểm|đến hết|cho đến|hết ngày cuối cùng của)\s+([^,.;|]+)')
APPLICATION = re.compile(r'\b(?:áp dụng|(?<!thực\s)hiện hành(?!\s+vi\b)|chịu trách nhiệm|có thẩm quyền|bị phạt|phải|được phép|không cần|đang có hiệu lực)\b')
CURRENT_LAW = re.compile(r'\b(?:(?<!thực\s)hiện hành(?!\s+vi\b)|đang áp dụng|đang có hiệu lực|vẫn có hiệu lực)\b')
FULL_REPEAL = re.compile(r'\bbãi bỏ\s+(?:toàn bộ|hoàn toàn|toàn văn|tất cả)\b|\b(?:toàn bộ|toàn văn)\b.{0,70}\bbị bãi bỏ\b')
PARTIAL_REPEAL = re.compile(r'\bbãi bỏ\s+(?:điểm|khoản|điều|cụm từ|một phần)\b')
VEHICLE_GROUPS = ('xe đạp', 'xe ô tô', 'ô tô', 'xe mô tô', 'mô tô', 'xe máy', 'xe quân sự', 'xe công an')
SUBJECTS = ('người điều khiển', 'chủ phương tiện', 'chủ xe', 'cơ quan', 'tổ chức', 'cá nhân')
CONDITION_TEXT = re.compile(
    r'(?:chỉ khi|chỉ áp dụng khi|nếu|trong trường hợp|trừ trường hợp|trừ khi|trừ xe|trừ dữ liệu|trừ cơ sở dữ liệu|trừ những|trừ các|ngoại lệ|ngoại trừ|với điều kiện|không áp dụng|không phù hợp với quy định)\s+[^,;.!|]+'
)
EXCEPTION_TEXT = re.compile(
    r'(?:trừ trường hợp|trừ khi|trừ xe|trừ dữ liệu|trừ cơ sở dữ liệu|trừ những|trừ các|ngoại lệ|ngoại trừ|không áp dụng đối với)\s+[^,;.!|]+'
)
RETRIEVAL_SCOPE_FACTS = frozenset({
    'document_scope', 'specific_article', 'document_number', 'article_number',
    'law_document', 'citation_scope', 'specific_document',
})
DATE_BLOCKING_FACTS = frozenset({
    'incident_date', 'violation_date', 'recording_date', 'issue_date', 'permit_issue_date',
    'effective_date', 'as_of_date', 'thời điểm vi phạm', 'ngày vi phạm', 'ngày cấp', 'ngày ghi hình',
})
EXACT_CALENDAR_DEADLINE = re.compile(
    r'\b(?:hết hạn|hết hiệu lực|đến hết ngày|chậm nhất|cuối cùng là)\s+(?:vào\s+)?(?:ngày\s+)?'
    r'(?:\d{1,2}[/.]\d{1,2}[/.]\d{4}|\d{4}-\d{1,2}-\d{1,2}|ngày\s+\d{1,2}\s+tháng\s+\d{1,2}\s+năm\s+\d{4})',
    re.I,
)
GENERAL_STATUTORY_RULE = re.compile(
    r'^(?:theo\s+(?:điều|khoản|điểm|nghị định|nđ|luật|thông tư)|(?:điều|khoản|điểm|nghị định|nđ|luật|thông tư)\s+\d|'
    r'(?:thời hiệu|thời hạn|mức phạt|phạt tiền|ngoài việc bị phạt tiền|trường hợp)\b)',
    re.I,
)
INDIVIDUALIZED_SUBJECT = re.compile(
    r'\b(?:của bạn|xe của bạn|giấy phép của bạn|trường hợp của bạn|video của bạn|bạn sẽ bị|bạn bị|bạn không cần|bạn phải)\b',
    re.I,
)
CROSS_REF_CONTEXT = re.compile(
    r'(?:quy định tại|nêu tại|nêu ở|dẫn chiếu(?: đến)?|thuộc(?: các đối tượng)?|đối tượng(?: quy định)? tại|'
    r'hành vi(?: quy định)? tại|theo\s+khoản)\s*[^.;]{0,70}$',
    re.I,
)
SOURCE_ATTR_PREFIX = re.compile(r'^(?:theo|tại|căn cứ(?:\s+vào)?)\s+$', re.I)
THIS_ARTICLE_REF = re.compile(
    r'(?:\bđiểm\s+(?P<p>[a-zđ])\s+)?\bkhoản\s+(?P<c>\d+\w*)\s+điều\s+này\b',
    re.I,
)
MULTI_CLAUSE_REF = re.compile(
    r'\bkhoản\s+(?P<clauses>(?:\d+\w*(?:\s*,\s*(?:khoản\s+)?\d+\w*)*))\s+(?:của\s+)?điều\s+(?P<a>\d+\w*)',
    re.I,
)
FABRICATED_LIMITATION_START = re.compile(
    r'\bthời hiệu\b[^.;]{0,90}(?:tính từ|kể từ|hoặc từ)\s+thời điểm ghi hình\b',
    re.I,
)
AUTHORITY_PHRASE = re.compile(r'\b(?:cơ quan|người)\s+có thẩm quyền\b', re.I)
PAREN_EXCEPTION = re.compile(r'\((?:trừ\s+[^)]+)\)', re.I)


def _missing_material_blocking_fact(plain, claim, request, candidates):
    """Distinguish retrieval-scope facts from material applicability facts and general statutory rules."""
    if not request.blocking_facts:
        return False
    norm_facts = tuple(normalize(str(f)) for f in request.blocking_facts if str(f).strip())
    if candidates:
        material_facts = tuple(f for f in norm_facts if f not in RETRIEVAL_SCOPE_FACTS)
    else:
        material_facts = norm_facts
    if not material_facts:
        return False
    # Exact calendar deadline cannot be certified when an incident/issue/recording date is missing.
    if any(f in DATE_BLOCKING_FACTS for f in material_facts) and EXACT_CALENDAR_DEADLINE.search(plain):
        return True
    # Conditional branches explicitly preserving applicability conditions are allowed.
    if claim.conditions:
        return False
    # General statutory explanation without individualized conclusion is allowed unless it is an unconditional sanction/amount.
    if (
        GENERAL_STATUTORY_RULE.search(plain)
        and not INDIVIDUALIZED_SUBJECT.search(plain)
        and claim.kind not in ('amount', 'sanction')
    ):
        return False
    return True


def _embedded_cross_references(passages):
    """Collect statutory addresses explicitly cross-referenced INSIDE admitted passage texts."""
    refs = set()
    for p in passages:
        body = content_text(p.text)
        for addr in addresses(body):
            refs.add(addr)
            if addr[0] is not None:
                refs.add((addr[0], None, None))
        for m in MULTI_CLAUSE_REF.finditer(body):
            art = m.group('a')
            refs.add((art, None, None))
            for cl in re.findall(r'\d+\w*', m.group('clauses')):
                refs.add((art, cl, None))
        if p.article:
            for m in THIS_ARTICLE_REF.finditer(body):
                refs.add((p.article, m.group('c'), m.group('p')))
                refs.add((p.article, m.group('c'), None))
    return refs


def _is_embedded_cross_ref_in_claim(plain, match_obj, wanted, observed, any_direct_match):
    """Return True iff `wanted` is a verified embedded statutory cross-reference inside `observed` passages,
    NOT an explicit wrong source citation (e.g. 'Theo Điều 99 ... [1]')."""
    embedded = _embedded_cross_references(observed)
    if not any(_address_matches(wanted, ref) for ref in embedded):
        return False
    prefix = plain[:match_obj.start()]
    # Explicit wrong source attribution like "Theo Điều 18: ... [1]" when [1] is Điều 37 MUST be rejected.
    if not any_direct_match and SOURCE_ATTR_PREFIX.search(prefix.rstrip() + ' '):
        return False
    if any_direct_match:
        return True
    if CROSS_REF_CONTEXT.search(prefix):
        return True
    # Inside quotation marks in a table or prose quoting the statutory text
    if prefix.count('“') > prefix.count('”') or prefix.count('"') % 2 == 1:
        return True
    return False


_GENERIC_LIST_TOKENS = frozenset({
    'cơ', 'sở', 'dữ', 'liệu', 'xe', 'giao', 'thông', 'đường', 'bộ', 'phương', 'tiện',
    'người', 'bộ', 'công', 'an', 'xây', 'dựng', 'trách', 'nhiệm', 'quản', 'lý',
})


def _exception_applies_to_claim(plain, combined_scope_body):
    """For long semicolon-delimited enumerations (e.g. 10 databases where only 3 carry '(trừ xe quân sự)'),
    check whether an exception is attached to a clause relevant to this claim rather than an unrelated item."""
    items = [seg.strip() for seg in re.split(r'[;\n]+', combined_scope_body) if seg.strip()]
    if len(items) < 3:
        return True
    exc_items = [seg for seg in items if EXCEPTION.search(seg)]
    if not exc_items:
        return False
    # If every exception is only a parenthetical qualifier on specific list items, require distinctive topical overlap.
    if all(PAREN_EXCEPTION.search(seg) for seg in exc_items) and len(exc_items) < len(items):
        c_toks = content_tokens(plain) - _GENERIC_LIST_TOKENS
        for seg in exc_items:
            seg_base = PAREN_EXCEPTION.sub('', seg)
            seg_toks = content_tokens(seg_base) - _GENERIC_LIST_TOKENS
            if len(c_toks & seg_toks) >= 2:
                return True
        return False
    return True


def _amount(number, magnitude):
    if not number:
        return None
    if re.fullmatch(r'\d{1,3}(?:[.,]\d{3})+', number):
        number = re.sub(r'[.,]', '', number)
    else:
        number = number.replace(',', '.')
    if number.count('.') > 1:
        return None
    return Decimal(number) * {None: 1, 'triệu': 10**6, 'nghìn': 1000, 'ngàn': 1000, 'tỷ': 10**9}[magnitude]


def money(text):
    amounts = set()
    for start, start_unit, end, end_unit in MONEY.findall(text):
        lo, hi = _amount(start, start_unit or end_unit or None), _amount(end, end_unit or None)
        if hi is not None and (not start or lo is not None):
            amounts.add((lo, hi))
    return amounts


def _dates(text):
    result = set()
    for groups in DAY.findall(text):
        y, m, d = groups[:3] if groups[0] else (groups[5], groups[4], groups[3]) if groups[3] else (groups[8], groups[7], groups[6])
        try:
            result.add(date(int(y), int(m), int(d)))
        except ValueError:
            continue
    return result


def _points(text):
    return {(int(lo) if lo else None, int(hi) if hi else None) for lo, hi in POINTS.findall(text)}


def _qualifiers(text):
    return tuple(CONDITION_TEXT.findall(text))


def _canonical_sanction(term):
    if term in ('tước quyền sử dụng', 'tước giấy phép', 'tước gplx', 'tước bằng lái'):
        return 'tước giấy phép'
    return term


def _sanctions(text):
    return {_canonical_sanction(t) for t in SANCTIONS.findall(text)}


def _semantic_body(text):
    # Remove stand-alone prefixes/identity only. Keep subject, negation, and
    # conditions attached to the verb they qualify.
    text = re.sub(r'^(?:nguyên văn|đoạn trích|văn bản ghi|khoản ghi|điều ghi)\s*:\s*', '', text)
    text = re.sub(r'^theo\s+(?:(?:văn bản|nghị định|thông tư)\s+\d[^:]*|điều\s+\d\w*(?:\s+khoản\s+\d\w*)?(?:\s+điểm\s+[a-zđ])?)\s*:\s*', '', text)
    text = re.sub(r'^(?:điều\s+\d+\w*\s*[,;]?\s*)?(?:khoản\s+\d+\w*\s*)?(?:điểm\s+[a-zđ]\s*)?[:.]\s*', '', text)
    return re.sub(r'^\d+[.)]\s*', '', text).strip(' .;:')


def _address_matches(requested, actual):
    return all(wanted is None or wanted == observed for wanted, observed in zip(requested, actual))


def _source_restricted(evidence):
    app = evidence.applicability
    return app.get('conclusion_allowed') is False or app.get('temporal_position') in ('LATER_SOURCE', 'OUTSIDE_WINDOW')


def _exact_statement(claim, passage):
    return _semantic_body(claim) == _semantic_body(passage)


def _scope_terms(text, choices):
    return {name.removeprefix('xe ') if name in ('xe ô tô', 'xe mô tô') else name
            for name in choices if re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', text)}


def _parent_and_related_bodies(candidate, passage):
    """Collect operative conditions from parent provisions and related operative clauses on the same Evidence."""
    extras = []
    if passage.point is not None:
        for other in candidate.passages:
            if other is not passage and other.article == passage.article and other.clause == passage.clause and other.point is None:
                extras.append(content_text(other.text))
    if passage.clause is not None:
        for other in candidate.passages:
            if other is not passage and other.article == passage.article and other.clause is None and other.point is None:
                extras.append(content_text(other.text))
    for cond in candidate.related_conditions:
        extras.append(normalize(cond))
    for cond in candidate.applicability.get('required_conditions') or ():
        extras.append(normalize(str(cond)))
    return tuple(extras)


def _durations(text):
    word_map = {'một': 1, 'hai': 2, 'ba': 3}
    out = set()
    for val, unit in DURATION.findall(text):
        num = word_map.get(val)
        if num is None:
            try:
                num = int(val)
            except ValueError:
                continue
        out.add((num, unit))
    return out


def _numeric_issues(plain, passed):
    asserted, proof = money(plain), money(passed)
    if asserted and not asserted <= proof:
        return 'AMOUNT_MISMATCH' if proof else 'AMOUNT_WITHOUT_SUPPORT'
    claimed_points, passage_points = _points(plain), _points(passed)
    if any(high is not None and (low, high) not in passage_points for low, high in claimed_points):
        return 'POINTS_MISMATCH' if passage_points else 'SANCTION_WITHOUT_SUPPORT'
    if claimed_points and not passage_points:
        return 'SANCTION_WITHOUT_SUPPORT'
    if _sanctions(plain) - _sanctions(passed):
        return 'SANCTION_WITHOUT_SUPPORT'
    immediate = re.compile(r'\b(?:phải\s+)?(?:thu hồi|tịch thu|tạm giữ)\s+(?:ngay|ngay lập tức)\b')
    if immediate.search(plain) and not immediate.search(passed):
        return 'IMMEDIATE_SANCTION_WITHOUT_SUPPORT'
    if _dates(plain) - _dates(passed):
        return 'DATE_MISMATCH' if _dates(passed) else 'DATE_WITHOUT_SUPPORT'
    if FABRICATED_LIMITATION_START.search(plain) and not FABRICATED_LIMITATION_START.search(passed):
        return 'DEADLINE_ANCHOR_MISMATCH'
    duration, passed_duration = _durations(plain), _durations(passed)
    anchors, passed_anchors = set(ANCHOR.findall(plain)), set(ANCHOR.findall(passed))
    if duration and anchors and passed_anchors and not all(anchor in passed for anchor in anchors):
        def names(text):
            return {label for label in ('ghi hình', 'ghi nhận', 'vi phạm', 'tiếp nhận', 'ngày cuối', 'chấm dứt') if label in text}
        for anchor in anchors:
            key = names(anchor)
            if key and not any(key <= names(other) for other in passed_anchors):
                return 'DEADLINE_ANCHOR_MISMATCH'
        if not passed_duration or duration <= passed_duration:
            return 'DEADLINE_REQUIRES_REVIEW'
    if duration and duration - passed_duration:
        return 'DEADLINE_MISMATCH' if passed_duration else 'DEADLINE_WITHOUT_SUPPORT'
    return None


def _classify_passage(plain, candidate, passage, claim=None):
    body = content_text(passage.text)
    parent_bodies = _parent_and_related_bodies(candidate, passage)
    combined_scope_body = ' '.join((body, *parent_bodies))
    claim_has_qual = bool(_qualifiers(plain) or (claim is not None and claim.conditions))
    claim_has_exc = bool(EXCEPTION.search(plain) or (claim is not None and any(EXCEPTION.search(c) for c in claim.conditions)))
    passage_has_exc = bool(EXCEPTION.search(combined_scope_body))
    passage_has_cond = bool(CONDITION.search(combined_scope_body))

    if FULL_REPEAL.search(plain) and PARTIAL_REPEAL.search(body) and not FULL_REPEAL.search(body):
        return Verdict.CONTRADICTED, 'REPEAL_SCOPE_MISMATCH', False
    if _source_restricted(candidate) and not SOURCE.match(plain):
        return Verdict.UNSUPPORTED, 'SOURCE_ONLY_APPLICABILITY', False
    # Exact passage equality must NOT bypass parent/related conditions or exceptions omitted from the claim.
    if _exact_statement(plain, body):
        if parent_bodies and any(CONDITION.search(pb) for pb in parent_bodies) and not claim_has_qual:
            return Verdict.INCOMPLETE, 'APPLICABILITY_CONDITION_OMITTED', any(EXCEPTION.search(pb) for pb in parent_bodies)
        return Verdict.SUPPORTED, 'EXACT_OPERATIVE_PASSAGE', False
    # For a child point inside a hierarchical clause bundle, check numeric/sanction rules against the child + its parent clause.
    numeric_scope_body = combined_scope_body if passage.point is not None else body
    if (issue := _numeric_issues(plain, numeric_scope_body)):
        if issue == 'IMMEDIATE_SANCTION_WITHOUT_SUPPORT' and passage_has_cond and not claim_has_qual:
            return Verdict.INCOMPLETE, 'APPLICABILITY_CONDITION_OMITTED', passage_has_exc
        if issue == 'DEADLINE_REQUIRES_REVIEW':
            return Verdict.UNCERTAIN, issue, False
        return (Verdict.CONTRADICTED if 'MISMATCH' in issue else Verdict.UNSUPPORTED), issue, False
    for terms, reason in ((VEHICLE_GROUPS, 'VEHICLE_SCOPE_MISMATCH'), (SUBJECTS, 'LEGAL_SUBJECT_MISMATCH')):
        expected, supplied = _scope_terms(plain, terms), _scope_terms(combined_scope_body, terms)
        if expected and supplied and expected.isdisjoint(supplied):
            if (
                reason == 'LEGAL_SUBJECT_MISMATCH'
                and expected == {'cơ quan'}
                and AUTHORITY_PHRASE.search(plain)
                and AUTHORITY_PHRASE.search(combined_scope_body)
            ):
                continue
            return Verdict.CONTRADICTED, reason, False
    if passage_has_exc and not claim_has_exc and _exception_applies_to_claim(plain, combined_scope_body):
        return Verdict.INCOMPLETE, 'APPLICABILITY_CONDITION_OMITTED', True
    if passage_has_cond and not claim_has_qual:
        if not passage_has_exc or _exception_applies_to_claim(plain, combined_scope_body):
            return Verdict.INCOMPLETE, 'APPLICABILITY_CONDITION_OMITTED', False
    if AMEND.search(plain) and not AMEND.search(numeric_scope_body):
        return Verdict.UNSUPPORTED, 'AMENDMENT_OPERATION_UNSUPPORTED', False
    return Verdict.UNCERTAIN, 'SEMANTIC_REVIEW_REQUIRED', False


def _applicability_unknown(plain, candidates, request):
    if SOURCE.match(plain):
        return False
    asks_as_of = bool(request.as_of and (CURRENT_LAW.search(plain) or APPLICATION.search(plain)))
    asks_current = bool(CURRENT_LAW.search(plain))
    if not (asks_current or asks_as_of):
        return False
    if all(_source_restricted(ev) for ev, _ in candidates):
        return False
    for ev, _ in candidates:
        allowed = ev.applicability.get('conclusion_allowed') is True
        if not allowed:
            continue
        if request.as_of:
            ev_as_of = ev.applicability.get('as_of_date')
            # When as_of is requested, missing as_of_date on a CURRENT_LAW / as_of claim is unknown, not wildcard.
            if ev_as_of == request.as_of or (ev_as_of is None and not asks_current):
                return False
        else:
            return False
    return True


def _resolve_multi_passage_defects(plain, candidates, findings, link):
    """When EVERY candidate passage deterministically fails (even with different defect codes across branches),
    do not fall through to UNCERTAIN; emit a deterministic cross-branch or consensus defect."""
    if not findings:
        return None
    if all(v in (Verdict.CONTRADICTED, Verdict.UNSUPPORTED, Verdict.INCOMPLETE) for _, _, v, _, _ in findings):
        unique_pairs = {(v, code) for _, _, v, code, _ in findings}
        any_exc = any(exc for _, _, _, _, exc in findings)
        if len(unique_pairs) == 1:
            v, code = next(iter(unique_pairs))
            return Finding(v, code, tuple(candidates), (), False, link.link_type, link.link_reason, any_exc)
        # Multiple different deterministic defects across candidate passages: check cross-branch combination
        has_money = bool(money(plain))
        has_sanction = bool(_sanctions(plain) or _points(plain))
        if has_money and has_sanction:
            return Finding(
                Verdict.UNSUPPORTED, 'CROSS_BRANCH_SANCTION_OR_AMOUNT_UNSUPPORTED',
                tuple(candidates), (), False, link.link_type, link.link_reason, any_exc,
            )
        if all(v == Verdict.CONTRADICTED for _, _, v, _, _ in findings):
            # Prefer specific mismatch code deterministically
            code = sorted({c for _, _, _, c, _ in findings})[0]
            return Finding(Verdict.CONTRADICTED, code, tuple(candidates), (), False, link.link_type, link.link_reason, any_exc)
        if all(v == Verdict.INCOMPLETE for _, _, v, _, _ in findings):
            return Finding(
                Verdict.INCOMPLETE, 'APPLICABILITY_CONDITION_OMITTED',
                tuple(candidates), (), False, link.link_type, link.link_reason, any_exc,
            )
        # If a single Evidence contains parent+child passages and the matched child passage reports INCOMPLETE
        # (omitted parent/related condition), report INCOMPLETE rather than cross-branch UNSUPPORTED.
        if len({ev.evidence_id for ev, _, _, _, _ in findings}) == 1 and any(
            v == Verdict.INCOMPLETE for _, _, v, _, _ in findings
        ):
            return Finding(
                Verdict.INCOMPLETE, 'APPLICABILITY_CONDITION_OMITTED',
                tuple(candidates), (), False, link.link_type, link.link_reason, any_exc,
            )
        codes = {c for _, _, _, c, _ in findings}
        if 'SANCTION_WITHOUT_SUPPORT' in codes:
            return Finding(Verdict.UNSUPPORTED, 'SANCTION_WITHOUT_SUPPORT', tuple(candidates), (), False, link.link_type, link.link_reason, any_exc)
        if 'AMOUNT_MISMATCH' in codes or 'POINTS_MISMATCH' in codes:
            code = 'AMOUNT_MISMATCH' if 'AMOUNT_MISMATCH' in codes else 'POINTS_MISMATCH'
            return Finding(Verdict.CONTRADICTED, code, tuple(candidates), (), False, link.link_type, link.link_reason, any_exc)
        return Finding(
            Verdict.UNSUPPORTED, 'CROSS_BRANCH_CLAIM_UNSUPPORTED',
            tuple(candidates), (), False, link.link_type, link.link_reason, any_exc,
        )
    return None


def assess_claim(claim, request, link=None):
    if not claim.material:
        return Finding(Verdict.SUPPORTED, 'NON_MATERIAL', link_type='NONE', link_reason='NON_MATERIAL')
    plain = content_text(claim.text)
    if link is None:
        link = link_evidence((claim,), request)[claim.id]

    if claim.kind == 'completeness':
        return Finding(
            Verdict.UNSUPPORTED, 'CORPUS_COMPLETENESS_NOT_ATTESTED',
            link.candidates, (), False, link.link_type, link.link_reason,
        )

    if link.link_type == 'NONE':
        return Finding(Verdict.UNCERTAIN, 'CLAIM_WITHOUT_EVIDENCE_LINK', (), (), False, 'NONE', link.link_reason)

    if link.link_type == 'AMBIGUOUS':
        return Finding(
            Verdict.UNCERTAIN, 'AMBIGUOUS_EVIDENCE_ATTRIBUTION',
            link.candidates, (), bool(link.candidates), 'AMBIGUOUS', link.link_reason,
        )

    # CANDIDATE link: bounded admitted candidates, NEVER auto-SUPPORTED deterministically.
    if link.link_type == 'CANDIDATE':
        candidates = link.candidates
        if not candidates:
            return Finding(Verdict.UNCERTAIN, 'CLAIM_WITHOUT_EVIDENCE_LINK', (), (), False, 'CANDIDATE', link.link_reason)
        if not SOURCE.match(plain) and (claim.kind in ('amount', 'sanction') or APPLICATION.search(plain) or EXACT_CALENDAR_DEADLINE.search(plain)):
            if _missing_material_blocking_fact(plain, claim, request, candidates):
                return Finding(Verdict.UNCERTAIN, 'REQUIRED_USER_FACT_MISSING', candidates, (), False, 'CANDIDATE', link.link_reason)
            if request.vehicle_groups and claim.kind in ('amount', 'sanction'):
                claimed_scope = set(normalise_vehicle_scope(plain)['groups'])
                if claimed_scope and claimed_scope.isdisjoint(request.vehicle_groups):
                    return Finding(Verdict.CONTRADICTED, 'CONFIRMED_VEHICLE_SCOPE_MISMATCH', candidates, (), False, 'CANDIDATE', link.link_reason)
        if _applicability_unknown(plain, candidates, request):
            return Finding(Verdict.UNCERTAIN, 'APPLICABILITY_METADATA_UNKNOWN', candidates, (), False, 'CANDIDATE', link.link_reason)
        findings = [(ev, p, *_classify_passage(plain, ev, p, claim)) for ev, p in candidates]
        if all(v == Verdict.UNSUPPORTED and code == 'SOURCE_ONLY_APPLICABILITY' for _, _, v, code, _ in findings):
            quotes = tuple((ev, p) for ev, p in candidates if _exact_statement(plain, content_text(p.text)))
            return Finding(Verdict.UNSUPPORTED, 'SOURCE_ONLY_APPLICABILITY', candidates, quotes, False, 'CANDIDATE', link.link_reason)
        # If the top-ranked candidate is source-only (e.g. ND 151 Art 37 K1) and remaining candidates belong to a different document
        # with lower relevance, do not silently drop the source-only match and send unrelated cross-document distractors to Judge.
        if candidates and _source_restricted(candidates[0][0]) and not SOURCE.match(plain):
            top_doc = candidates[0][0].document_id
            if not any(ev.document_id == top_doc and not _source_restricted(ev) for ev, _ in candidates):
                quotes = tuple((ev, p) for ev, p in candidates if ev.document_id == top_doc and _exact_statement(plain, content_text(p.text)))
                return Finding(Verdict.UNSUPPORTED, 'SOURCE_ONLY_APPLICABILITY', candidates, quotes, False, 'CANDIDATE', link.link_reason)
        if (multi := _resolve_multi_passage_defects(plain, candidates, findings, link)) is not None:
            return multi
        eligible = tuple((ev, p) for ev, p in candidates if SOURCE.match(plain) or not _source_restricted(ev))
        return Finding(
            Verdict.UNCERTAIN, 'CANDIDATE_SEMANTIC_REVIEW_REQUIRED',
            eligible, (), bool(eligible), 'CANDIDATE', link.link_reason,
        )

    # EXPLICIT or INHERITED link: strict admission, document identity, and provision address verification.
    by_index = {ev.index: ev for ev in request.evidence}
    active_indices = link.indices
    if any(index not in by_index for index in active_indices):
        verdict = Verdict.UNSUPPORTED if request.receipt_known else Verdict.UNCERTAIN
        return Finding(
            verdict, 'CITATION_NOT_ADMITTED' if request.receipt_known else 'ADMISSION_RECEIPT_UNAVAILABLE',
            (), (), False, link.link_type, link.link_reason,
        )
    candidates = []
    explicit_docs = document_numbers(plain)
    explicit_addresses = addresses(plain)
    cited = [by_index[index] for index in active_indices]
    if any(not ev.document_id for ev in cited):
        return Finding(Verdict.UNCERTAIN, 'DOCUMENT_IDENTITY_UNKNOWN', (), (), False, link.link_type, link.link_reason)
    # Exact verbatim source quotation ("Nguyên văn: <passage> [n]") directly quotes an admitted operative passage;
    # statutory cross-references appearing inside the quoted law text itself are not citation-identity mismatches.
    if SOURCE.match(plain) and len(cited) == 1:
        ev = cited[0]
        exact_quotes = tuple((ev, p) for p in ev.passages if _exact_statement(plain, content_text(p.text)))
        if exact_quotes:
            return Finding(
                Verdict.SUPPORTED,
                'EXACT_OPERATIVE_PASSAGE' if link.link_type == 'EXPLICIT' else 'INHERITED_EXACT_OPERATIVE_PASSAGE',
                exact_quotes, exact_quotes, False, link.link_type, link.link_reason,
            )
    amendment = claim.kind == 'amendment'
    if explicit_docs and any(ev.document_number is None for ev in cited):
        return Finding(Verdict.UNCERTAIN, 'DOCUMENT_IDENTITY_UNKNOWN', (), (), False, link.link_type, link.link_reason)
    if not amendment and explicit_docs and (set(explicit_docs) != {ev.document_number for ev in cited}):
        return Finding(Verdict.CONTRADICTED, 'DOCUMENT_IDENTITY_MISMATCH', (), (), False, link.link_type, link.link_reason)
    prefix = re.split(r'\b(?:bãi bỏ|sửa đổi|thay thế|bổ sung)\b', plain, maxsplit=1)[0] if amendment else plain
    source_addrs, source_docs = addresses(prefix), document_numbers(prefix)
    if amendment and source_docs and not set(source_docs) <= {ev.document_number for ev in cited}:
        return Finding(Verdict.CONTRADICTED, 'AMENDMENT_SOURCE_IDENTITY_MISMATCH', (), (), False, link.link_type, link.link_reason)
    wanted_addresses = source_addrs if amendment else explicit_addresses
    if not amendment and len(explicit_docs) > 1 and wanted_addresses:
        mentions = list(DOC.finditer(plain))
        if addresses(plain[:mentions[0].start()]):
            return Finding(Verdict.UNCERTAIN, 'MULTI_DOCUMENT_ADDRESS_UNBOUND', (), (), False, link.link_type, link.link_reason)
        for i, mention in enumerate(mentions):
            tail = plain[mention.end():mentions[i + 1].start() if i + 1 < len(mentions) else len(plain)]
            local_addresses = addresses(tail)
            number = document_numbers(mention.group())[0]
            owned = [p for ev in cited if ev.document_number == number for p in ev.passages]
            if not local_addresses:
                return Finding(Verdict.UNCERTAIN, 'MULTI_DOCUMENT_ADDRESS_UNBOUND', (), (), False, link.link_type, link.link_reason)
            if any(not any(_address_matches(wanted, p.address) for p in owned) for wanted in local_addresses):
                return Finding(Verdict.UNCERTAIN, 'MULTI_DOCUMENT_PROVISION_UNCONFIRMED', (), (), False, link.link_type, link.link_reason)
    observed = [p for ev in cited for p in ev.passages]
    addr_scan_text = prefix if amendment else plain
    wanted_matches = [
        (m, tuple(m.group(one) or m.group(two) for one, two in (('a1', 'a2'), ('c1', 'c2'), ('p1', 'p2'))))
        for m in ADDRESS.finditer(addr_scan_text)
    ]
    any_direct_match = any(
        any(_address_matches(w, p.address) for p in observed) for _, w in wanted_matches
    )
    direct_wanted = []
    cross_ref_wanted = []
    for m_obj, wanted in wanted_matches:
        if any(_address_matches(wanted, p.address) for p in observed):
            direct_wanted.append(wanted)
            continue
        if _is_embedded_cross_ref_in_claim(addr_scan_text, m_obj, wanted, observed, any_direct_match):
            cross_ref_wanted.append(wanted)
            continue
        missing = (not observed or any(all(a is None or b is None or a == b for a, b in zip(wanted, p.address))
                                       for p in observed))
        return Finding(
            Verdict.UNCERTAIN if missing else Verdict.CONTRADICTED,
            'PROVISION_IDENTITY_UNKNOWN' if missing else 'PROVISION_IDENTITY_MISMATCH',
            (), (), False, link.link_type, link.link_reason,
        )
    for ev in cited:
        matched_here = []
        for passage in ev.passages:
            if direct_wanted:
                is_match = any(_address_matches(wanted, passage.address) for wanted in direct_wanted)
            elif cross_ref_wanted:
                p_refs = _embedded_cross_references((passage,))
                is_match = any(any(_address_matches(w, ref) for ref in p_refs) for w in cross_ref_wanted)
            else:
                is_match = True
            if is_match:
                matched_here.append((ev, passage))
                # Keep hierarchical parent clause bundled when a specific child point is explicitly cited.
                if passage.point is not None and passage.article is not None and passage.clause is not None:
                    for parent in ev.passages:
                        if parent.article == passage.article and parent.clause == passage.clause and parent.point is None:
                            if (ev, parent) not in matched_here:
                                matched_here.insert(0, (ev, parent))
                            break
        if not matched_here:
            return Finding(Verdict.UNCERTAIN, 'CITED_PASSAGE_OR_IDENTITY_UNKNOWN', (), (), False, link.link_type, link.link_reason)
        for pair in matched_here:
            if pair not in candidates:
                candidates.append(pair)
    if not candidates:
        return Finding(Verdict.UNCERTAIN, 'OPERATIVE_PASSAGE_UNAVAILABLE', (), (), False, link.link_type, link.link_reason)
    if not SOURCE.match(plain) and (claim.kind in ('amount', 'sanction') or APPLICATION.search(plain) or EXACT_CALENDAR_DEADLINE.search(plain)):
        if _missing_material_blocking_fact(plain, claim, request, candidates):
            return Finding(Verdict.UNCERTAIN, 'REQUIRED_USER_FACT_MISSING', tuple(candidates), (), False, link.link_type, link.link_reason)
        if request.vehicle_groups and claim.kind in ('amount', 'sanction'):
            claimed_scope = set(normalise_vehicle_scope(plain)['groups'])
            if claimed_scope and claimed_scope.isdisjoint(request.vehicle_groups):
                return Finding(Verdict.CONTRADICTED, 'CONFIRMED_VEHICLE_SCOPE_MISMATCH', tuple(candidates), (), False, link.link_type, link.link_reason)
    if _applicability_unknown(plain, candidates, request):
        return Finding(Verdict.UNCERTAIN, 'APPLICABILITY_METADATA_UNKNOWN', tuple(candidates), (), False, link.link_type, link.link_reason)
    findings = [(ev, p, *_classify_passage(plain, ev, p, claim)) for ev, p in candidates]
    if amendment and explicit_docs:
        if any(n not in {ev.document_number for ev in cited} and not any(
                n in document_numbers(p.text) for _, p in candidates) for n in explicit_docs):
            return Finding(Verdict.UNSUPPORTED, 'AMENDMENT_TARGET_UNSUPPORTED', tuple(candidates), (), False, link.link_type, link.link_reason)
    operation = AMEND.search(plain) if amendment else None
    if operation and (target_addresses := addresses(plain[operation.end():])):
        same_operation = [(p, end.end()) for _, p in candidates
                          if (end := AMEND.search(normalize(p.text))) and end.group() == operation.group()]
        if same_operation and not any(
            all(any(_address_matches(ta, pa) for pa in addresses(normalize(p.text)[start:])) for ta in target_addresses)
            for p, start in same_operation
        ):
            return Finding(Verdict.UNSUPPORTED, 'AMENDMENT_TARGET_PROVISION_UNSUPPORTED', tuple(candidates), (), False, link.link_type, link.link_reason)
    matches = [(ev, p) for ev, p, verdict, _, _ in findings if verdict == Verdict.SUPPORTED]
    if matches and {ev.index for ev, _ in matches} == set(active_indices):
        code = 'EXACT_OPERATIVE_PASSAGE' if link.link_type == 'EXPLICIT' else 'INHERITED_EXACT_OPERATIVE_PASSAGE'
        return Finding(Verdict.SUPPORTED, code, tuple(candidates), tuple(matches), False, link.link_type, link.link_reason)
    if all(verdict == Verdict.UNSUPPORTED and code == 'SOURCE_ONLY_APPLICABILITY' for _, _, verdict, code, _ in findings):
        quotes = tuple((ev, p) for ev, p in candidates if _exact_statement(plain, content_text(p.text)))
        return Finding(Verdict.UNSUPPORTED, 'SOURCE_ONLY_APPLICABILITY', tuple(candidates), quotes, False, link.link_type, link.link_reason)
    if len(active_indices) > 1 and money(plain) and not any(money(plain) <= money(content_text(p.text)) for _, p in candidates):
        return Finding(Verdict.UNSUPPORTED, 'AMOUNT_RANGE_NOT_IN_ONE_PASSAGE', tuple(candidates), (), False, link.link_type, link.link_reason)
    # Complementary same-document citations (e.g. amendment clause [1] + effective-date clauses [6][7] of the SAME decree)
    # should be judged together rather than deterministically rejected as cross-branch unsupported.
    if (
        len(active_indices) > 1
        and not money(plain)
        and len({ev.document_id for ev in cited}) == 1
        and all(not _source_restricted(ev) for ev in cited)
        and all(
            v in (Verdict.UNSUPPORTED, Verdict.INCOMPLETE) or code == 'DATE_MISMATCH'
            for _, _, v, code, _ in findings
        )
    ):
        combined_doc_body = ' '.join(content_text(p.text) for _, p in candidates)
        if not _numeric_issues(plain, combined_doc_body) and (not AMEND.search(plain) or AMEND.search(combined_doc_body)):
            eligible = tuple((ev, p) for ev, p in candidates if SOURCE.match(plain) or not _source_restricted(ev))
            return Finding(Verdict.UNCERTAIN, 'SEMANTIC_REVIEW_REQUIRED', eligible, (), bool(eligible), link.link_type, link.link_reason)
    if (multi := _resolve_multi_passage_defects(plain, candidates, findings, link)) is not None:
        return multi
    # Do not send source-only material to the judge as proof of applicability.
    eligible = tuple((ev, p) for ev, p in candidates if SOURCE.match(plain) or not _source_restricted(ev))
    return Finding(Verdict.UNCERTAIN, 'SEMANTIC_REVIEW_REQUIRED', eligible, (), bool(eligible), link.link_type, link.link_reason)
