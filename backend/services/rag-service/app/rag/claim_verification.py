"""B7.4–B7.5 claim decisions, selective correction, bounded deterministic replacement, and final revalidation."""

from collections import Counter
from dataclasses import dataclass, replace
from enum import StrEnum
import re

from app.core.config import VERIFIER_LLM_ENABLED
from app.core.models import VerificationResult, VerificationStatus
from app.rag.grounding import (
    CLARIFICATION_SOURCE_LIMIT,
    OFF_TOPIC_SOURCE_LIMIT,
    RESTRICTED_SOURCE_LIMIT,
    clarification_request,
)

from .verification_inputs import (
    CONDITION,
    INDEX,
    SOURCE,
    claim_aspects,
    content_text,
    extract_claims,
    from_context,
    link_evidence,
    question_aspects,
)
from .verification_judge import MAX_USER_CHARS, run_judge
from .verification_rules import (
    ANCHOR,
    DURATION,
    SUBJECTS,
    VEHICLE_GROUPS,
    Verdict,
    _dates,
    _parent_and_related_bodies,
    _points,
    _scope_terms,
    _source_restricted,
    assess_claim,
    money,
)


PARTIAL_NOTICE = 'Dưới đây là phần có căn cứ từ các nguồn đã cung cấp. Một số nội dung chưa đủ căn cứ để kết luận.'
SOURCE_NOTICE = 'Chỉ có thể đối chiếu nguyên văn nguồn. Chưa đủ căn cứ xác định phạm vi áp dụng.'
CLARIFICATION = 'Chưa đủ dữ kiện để xác định trường hợp áp dụng. Bạn có thể bổ sung thông tin liên quan không?'
WITHHELD = 'Chưa đủ căn cứ để đưa ra kết luận pháp lý cho câu hỏi này.'
SAFE_LIMITATION = 'Chưa đủ căn cứ để trả lời.'
INVALID_GENERATED_CITATION = 'Câu trả lời có trích dẫn ngoài danh sách nguồn được cung cấp. Chưa thể đưa ra kết luận.'

REPLACEABLE_CODES = frozenset({
    'AMOUNT_MISMATCH',
    'POINTS_MISMATCH',
    'DATE_MISMATCH',
    'DEADLINE_MISMATCH',
    'DEADLINE_ANCHOR_MISMATCH',
    'APPLICABILITY_CONDITION_OMITTED',
})


class Action(StrEnum):
    RETAIN = 'RETAIN'
    REPLACE_SPAN = 'REPLACE_SPAN'
    DROP_SPAN = 'DROP_SPAN'
    SOURCE_ONLY = 'SOURCE_ONLY'
    CLARIFY = 'CLARIFY'
    WITHHOLD = 'WITHHOLD'


class OutcomeClass(StrEnum):
    FULL_USEFUL_ANSWER = 'FULL_USEFUL_ANSWER'
    USEFUL_PARTIAL_ANSWER = 'USEFUL_PARTIAL_ANSWER'
    RELEVANT_SOURCE_ONLY = 'RELEVANT_SOURCE_ONLY'
    CLARIFICATION = 'CLARIFICATION'
    WITHHELD_OR_UNHELPFUL = 'WITHHELD_OR_UNHELPFUL'


@dataclass(frozen=True)
class Decision:
    verification: VerificationResult
    final_answer: str
    trace: dict
    withheld: bool = False


def _amendment_or_coverage_omission(request):
    coverage = request.coverage
    return bool(coverage.get('state') == 'INCOMPLETE' and any(coverage.get(key) for key in
                ('missing_units', 'missing_source_roles', 'missing_aspects')))


def _has_conflicting_evidence(request, target_ev, target_passage, code):
    """Ensure no other admitted passage in receipt presents conflicting facts for the same provision/scope."""
    target_body = content_text(target_passage.text)
    target_veh = _scope_terms(target_body, VEHICLE_GROUPS)
    for ev in request.evidence:
        for p in ev.passages:
            if ev.evidence_id == target_ev.evidence_id and p.node_id == target_passage.node_id:
                continue
            same_prov = (
                ev.document_id == target_ev.document_id
                and p.article == target_passage.article
                and p.clause == target_passage.clause
                and p.point == target_passage.point
            )
            if not same_prov:
                continue
            other_body = content_text(p.text)
            other_veh = _scope_terms(other_body, VEHICLE_GROUPS)
            if target_veh and other_veh and target_veh.isdisjoint(other_veh):
                continue
            if code == 'AMOUNT_MISMATCH' and money(other_body) and money(other_body) != money(target_body):
                return True
            if code == 'POINTS_MISMATCH' and _points(other_body) and _points(other_body) != _points(target_body):
                return True
            if code == 'DATE_MISMATCH' and _dates(other_body) and _dates(other_body) != _dates(target_body):
                return True
            if code in ('DEADLINE_MISMATCH', 'DEADLINE_ANCHOR_MISMATCH') and DURATION.search(other_body) and other_body != target_body:
                return True
    return False


def _deterministic_replacement(claim, finding, request, dependents_map):
    """Build a strictly bounded deterministic replacement directly from the verified operative passage.
    Never performs blind string substitution or new legal reasoning."""
    if finding.code not in REPLACEABLE_CODES:
        return None
    if finding.link_type not in ('EXPLICIT', 'INHERITED'):
        return None
    if len(finding.candidates) != 1:
        return None
    if claim.layout == 'table' or claim.dependencies or dependents_map.get(claim.id):
        return None
    if request.blocking_facts:
        return None

    ev, passage = finding.candidates[0]
    # Strict identity & applicability scope verification
    if not ev.document_id or not ev.document_number or not passage.article:
        return None
    if _source_restricted(ev) or ev.applicability.get('conclusion_allowed') is not True:
        return None
    if request.as_of and ev.applicability.get('as_of_date') != request.as_of:
        return None
    if '\n' in passage.text or INDEX.search(passage.text) or not passage.text.strip():
        return None

    plain = content_text(claim.text)
    body = content_text(passage.text)
    # Legal subject and vehicle scope must match
    for terms in (VEHICLE_GROUPS, SUBJECTS):
        c_terms, p_terms = _scope_terms(plain, terms), _scope_terms(body, terms)
        if c_terms and p_terms and c_terms.isdisjoint(p_terms):
            return None
    if request.vehicle_groups:
        p_veh = _scope_terms(body, VEHICLE_GROUPS)
        if p_veh and p_veh.isdisjoint(set(request.vehicle_groups)):
            return None

    # Parent conditions must not be missing from the replacement passage itself
    parent_bodies = _parent_and_related_bodies(ev, passage)
    if any(CONDITION.search(pb) for pb in parent_bodies) and not CONDITION.search(body):
        return None

    # Direct proof check for the specific defect code
    if finding.code == 'AMOUNT_MISMATCH' and not money(body):
        return None
    if finding.code == 'POINTS_MISMATCH' and not _points(body):
        return None
    if finding.code == 'DATE_MISMATCH' and not _dates(body):
        return None
    if finding.code in ('DEADLINE_MISMATCH', 'DEADLINE_ANCHOR_MISMATCH') and not (DURATION.search(body) or ANCHOR.search(body)):
        return None
    if finding.code == 'APPLICABILITY_CONDITION_OMITTED' and not CONDITION.search(body):
        return None

    if _has_conflicting_evidence(request, ev, passage, finding.code):
        return None

    # Preserve list prefix if replacing a list item, otherwise use exact operative text + verified [index]
    prefix = ''
    if claim.layout == 'list':
        m = re.match(r'^(\s*(?:[-*+]|\d+[.)])\s+)', claim.text)
        if m:
            prefix = m.group(1)
    core = passage.text.strip()
    if core.endswith('.'):
        replacement_text = f'{prefix}{core} [{ev.index}]'
    else:
        replacement_text = f'{prefix}{core}. [{ev.index}]'
    return {
        'claim_id': claim.id,
        'before': claim.text,
        'after': replacement_text,
        'evidence_id': ev.evidence_id,
        'passage_id': passage.node_id,
        'index': ev.index,
        'reason': finding.code,
    }


def _attach_citation_text(text, indices):
    """Attach validated admitted citation marker(s) to an uncited retained claim without altering claim text."""
    markers = ''.join(f'[{i}]' for i in indices)
    stripped = text.rstrip()
    trailing_ws = text[len(stripped):]
    if stripped and stripped[-1] in '.!?:;':
        return f'{stripped[:-1]} {markers}{stripped[-1]}{trailing_ws}'
    return f'{stripped} {markers}{trailing_ws}'


def _render_with_replacements(answer, claims, actions, replacements=None, attach_citations=None):
    replacements = replacements or {}
    attach_citations = attach_citations or {}
    removed = {c.id for c in claims if actions[c.id] not in (Action.RETAIN, Action.REPLACE_SPAN)}

    # Drop orphan condition-preamble parent bullets whose children were all removed.
    children_by_parent = {}
    for c in claims:
        if c.parent_id:
            children_by_parent.setdefault(c.parent_id, []).append(c)
    for c in claims:
        kids = children_by_parent.get(c.id)
        if kids and c.text.rstrip().endswith(':') and all(k.id in removed for k in kids):
            removed.add(c.id)

    # Drop orphan citation-intro preambles ("1. Khoản 2, điểm d... quy định:") when their following quote/claim was dropped.
    for idx_c, c in enumerate(claims):
        if 'CITATION_INTRO_PREAMBLE' in c.segmentation_notes:
            nxt = claims[idx_c + 1] if idx_c + 1 < len(claims) else None
            if nxt is None or not nxt.material or nxt.id in removed:
                removed.add(c.id)

    # Table header/separator without a surviving row would be an empty or malformed table.
    table = []
    for claim in (*claims, None):
        if claim and claim.layout in ('table_header', 'table_rule', 'table'):
            table.append(claim)
            continue
        if table and (not any(c.layout == 'table' and c.id not in removed for c in table)
                      or any(c.layout == 'table_header' and c.id in removed for c in table)):
            removed.update(c.id for c in table)
        table = []

    surviving_material = [c for c in claims if c.material and c.id not in removed]
    if not surviving_material:
        return '', (), ()

    # If all claims inside a split line (same edit_unit_id) were removed, drop the entire line span including separators (e.g. '; ').
    by_unit = {}
    for c in claims:
        if c.edit_unit_id:
            by_unit.setdefault(c.edit_unit_id, []).append(c)
    fully_removed_units = {
        uid for uid, grp in by_unit.items()
        if any(c.material for c in grp) and all((not c.material) or (c.id in removed) for c in grp)
    }

    pieces = []
    cursor = 0
    applied_replacements = []
    idx_loop = 0
    while idx_loop < len(claims):
        claim = claims[idx_loop]
        if claim.edit_unit_id and claim.edit_unit_id in fully_removed_units:
            grp = by_unit[claim.edit_unit_id]
            pieces.append(answer[cursor:grp[0].start])
            cursor = grp[-1].end
            idx_loop += len(grp)
            continue
        if claim.id in removed:
            pieces.append(answer[cursor:claim.start])
            cursor = claim.end
        elif actions[claim.id] == Action.REPLACE_SPAN and claim.id in replacements:
            pieces.append(answer[cursor:claim.start])
            pieces.append(replacements[claim.id]['after'])
            cursor = claim.end
            applied_replacements.append(replacements[claim.id])
        elif claim.id in attach_citations:
            pieces.append(answer[cursor:claim.start])
            pieces.append(_attach_citation_text(claim.text, attach_citations[claim.id]))
            cursor = claim.end
        idx_loop += 1
    pieces.append(answer[cursor:])
    rendered = ''.join(pieces)
    rendered = re.sub(r'(?m)^[ \t]+(?=\r?$)', '', rendered)
    # Remove stray punctuation-only lines (e.g. lone ';' left by compound split)
    rendered = re.sub(r'(?m)^[ \t]*[;,:.\-–]+[ \t]*$', '', rendered)
    # Collapse blank lines inside surviving Markdown tables so headers/rows stay contiguous.
    rendered = re.sub(r'(?m)(^\|[^\n]*\|)[ \t]*\n(?:[ \t]*\n)+(?=\|)', r'\1\n', rendered)
    rendered = re.sub(r'\n\s*\n\s*\n+', '\n\n', rendered).strip()
    # Iteratively prune headings/dividers left empty after selective drops (including nested empty headings).
    for _ in range(4):
        prev_r = rendered
        rendered = re.sub(r'(?m)^#{1,6}[^\n]*(?:\n[ \t]*)*(?=^(?:#{1,6}|\*\*[^*\r\n]{1,90}\*\*\s*:?\s*$|---|\*\*\*|___)|\Z)', '', rendered).strip()
        rendered = re.sub(r'(?m)^\*\*[^*\r\n]{1,90}\*\*\s*:?\s*(?:\n[ \t]*)*(?=^(?:#{1,6}|\*\*[^*\r\n]{1,90}\*\*\s*:?\s*$|---|\*\*\*|___)|\Z)', '', rendered).strip()
        rendered = re.sub(r'(?m)^\s*\d+[.)]\s+\*\*[^*\r\n]{1,90}\*\*\s*:?\s*(?:\n[ \t]*)*(?=^(?:#{1,6}|\d+[.)]\s+\*\*|\*\*[^*\r\n]{1,90}\*\*\s*:?\s*$|---|\*\*\*|___)|\Z)', '', rendered).strip()
        rendered = re.sub(r'(?m)^\s*[-*+]\s+\*\*[^*\r\n]{1,60}\*\*\s*:\s*(?:\n[ \t]*)*(?=^(?:#{1,6}|[-*+]\s+\*\*|\*\*[^*\r\n]{1,90}\*\*\s*:?\s*$|---|\*\*\*|___)|\Z)', '', rendered).strip()
        rendered = re.sub(r'(?m)^(?:---|\*\*\*|___)\s*(?:\n\s*)*(?=(?:---|\*\*\*|___)|\Z)', '', rendered).strip()
        rendered = re.sub(r'^(?:---|\*\*\*|___)\s*\n+', '', rendered).strip()
        rendered = re.sub(r'\n\s*\n\s*\n+', '\n\n', rendered).strip()
        if rendered == prev_r:
            break
    return rendered, tuple(surviving_material), tuple(applied_replacements)


def _render_original(answer, claims, actions):
    rendered, surviving, _ = _render_with_replacements(answer, claims, actions, {})
    return rendered, surviving


def _source_quotes(claims, findings, actions, fallback_candidates=()):
    quotes = []
    proofs = set()

    def _add(ev, passage):
        if (ev.index, passage.node_id) in proofs or '\n' in passage.text or INDEX.search(passage.text):
            return
        if not ev.document_id or not passage.text.strip():
            return
        proofs.add((ev.index, passage.node_id))
        quotes.append(f'Nguyên văn: “{passage.text.strip()}” [{ev.index}]')

    def _add_operative_pair_or_passage(pairs):
        if not pairs:
            return
        # Never show ONLY a bare header ending in ':' without its operative child point.
        operative = [(ev, p) for ev, p in pairs if not p.text.strip().endswith(':')]
        headers = [(ev, p) for ev, p in pairs if p.text.strip().endswith(':')]
        if operative:
            for ev, p in operative:
                # If an operative child has a penalty preamble header in the same clause, include header first then child.
                for hev, hp in headers:
                    if hev.index == ev.index and hp.article == p.article and hp.clause == p.clause and _BARE_PENALTY_HEADER.search(hp.text.strip()):
                        _add(hev, hp)
                        break
                _add(ev, p)
                break
        elif headers:
            # Bare header with no operative child -> do not emit an unhelpful header-only sanction quote.
            return

    for claim in claims:
        if actions[claim.id] != Action.SOURCE_ONLY:
            continue
        f = findings[claim.id]
        if f.support:
            _add_operative_pair_or_passage(f.support)
        elif f.candidates:
            _add_operative_pair_or_passage(f.candidates)

    for ev, passage in fallback_candidates:
        _add(ev, passage)
        if len(quotes) >= 3:
            break
    return quotes


def _revalidate_detailed(request, rendered, retained, applied_replacements, quotes, findings, removed_claims, attach_citations=None):
    """B7.5 final revalidation with localized failure diagnostics.

    Returns `(ok, failed_claim_ids, fatal_structural)` so isolated per-claim defects can be dropped
    deterministically in a single bounded pass without collapsing unrelated verified siblings, while any
    corrupted/injected unrecognized claim or broken quote immediately triggers full safe fallback."""
    attach_citations = attach_citations or {}
    by_index = {ev.index: ev for ev in request.evidence}
    replaced_by_id = {r['claim_id']: r for r in applied_replacements}

    expected_retained = Counter(
        (content_text(c.text), attach_citations.get(c.id, c.citations))
        for c in retained
        if c.id not in replaced_by_id
    )
    retained_pool = {}
    for c in retained:
        if c.id not in replaced_by_id:
            exp_cits = attach_citations.get(c.id, c.citations)
            retained_pool.setdefault((content_text(c.text), exp_cits), []).append((c, findings[c.id], c.id in attach_citations))
    expected_replaced = Counter(
        (content_text(r['after']), (r['index'],))
        for r in applied_replacements
    )
    removed_keys = {
        content_text(c.text)
        for c in removed_claims
        if c.material and content_text(c.text) not in {k for k, _ in expected_retained}
        and content_text(c.text) not in {k for k, _ in expected_replaced}
    }

    failed_claim_ids = []
    if rendered:
        reparsed = extract_claims(rendered)
        reparsed_links = link_evidence(reparsed, replace(request, answer=rendered))
        obs_retained = Counter()
        obs_replaced = Counter()
        for claim in reparsed:
            if not claim.material:
                continue
            plain = content_text(claim.text)
            if plain in removed_keys:
                return False, (), True
            key = (plain, claim.citations)
            now = assess_claim(claim, replace(request, answer=rendered), reparsed_links[claim.id])

            if key in expected_replaced and obs_replaced[key] < expected_replaced[key]:
                # Deterministic replacement MUST be directly SUPPORTED on actual evidence.
                if now.verdict != Verdict.SUPPORTED:
                    return False, (), True
                obs_replaced[key] += 1
                continue

            if key in expected_retained and obs_retained[key] < expected_retained[key]:
                pool = retained_pool.get(key, [])
                matched_idx = None
                now_cand_keys = {(ev.evidence_id, p.node_id) for ev, p in now.candidates}
                for idx_p, (orig_c, prior, was_attached) in enumerate(pool):
                    # Structural conditions from original claim must not be stripped away by editing.
                    if not set(orig_c.conditions) <= set(claim.conditions):
                        continue
                    if was_attached:
                        # Attached citations must be admitted indices matching validated prior support.
                        if not claim.citations or not set(claim.citations) <= set(by_index):
                            continue
                        if not prior.support or {ev.index for ev, _ in prior.support} != set(claim.citations):
                            continue
                    if now.verdict == Verdict.SUPPORTED:
                        matched_idx = idx_p
                        break
                    if (
                        now.judgeable
                        and prior.code == 'JUDGE_SUPPORTED'
                        and prior.support
                        and {(ev.evidence_id, p.node_id) for ev, p in prior.support} <= now_cand_keys
                        and (SOURCE.match(plain) or not any(_source_restricted(ev) for ev, _ in prior.support))
                    ):
                        matched_idx = idx_p
                        break
                if matched_idx is None:
                    if pool:
                        failed_claim_ids.append(pool[0][0].id)
                        pool.pop(0)
                        obs_retained[key] += 1
                        continue
                    return False, (), True
                pool.pop(matched_idx)
                obs_retained[key] += 1
                continue

            # Unrecognized or newly introduced material claim -> block immediately (fatal)!
            return False, (), True

        if obs_retained != expected_retained or obs_replaced != expected_replaced:
            return False, (), True

    for quote in quotes:
        parsed = [c for c in extract_claims(quote) if c.material]
        if len(parsed) != 1:
            return False, (), True
        q_claim = parsed[0]
        if not SOURCE.match(content_text(q_claim.text)):
            return False, (), True
        q_links = link_evidence((q_claim,), request)
        if assess_claim(q_claim, request, q_links[q_claim.id]).verdict != Verdict.SUPPORTED:
            return False, (), True
        # Verify exact substring quotation from an admitted passage
        m = re.search(r'“(.+)”', quote)
        if not m or not q_claim.citations:
            return False, (), True
        ev = by_index.get(q_claim.citations[0])
        if ev is None or not any(m.group(1) in p.text for p in ev.passages):
            return False, (), True

    if failed_claim_ids:
        return False, tuple(dict.fromkeys(failed_claim_ids)), False
    return True, (), False


def _revalidate(request, rendered, retained, applied_replacements, quotes, findings, removed_claims, attach_citations=None):
    ok, _, _ = _revalidate_detailed(
        request, rendered, retained, applied_replacements, quotes, findings, removed_claims, attach_citations
    )
    return ok


def _prevalidate_attached_citation(claim, idxs, prior, request):
    """Pre-validate an attached citation on an uncited CANDIDATE claim strictly against `idxs`
    before committing it to rendering (never expanding evidence beyond `idxs`)."""
    attached_text = _attach_citation_text(claim.text, idxs)
    probe_claim = replace(claim, text=attached_text, citations=idxs)
    by_index = {ev.index: ev for ev in request.evidence}
    if not set(idxs) <= set(by_index):
        return False, 'CITATION_NOT_ADMITTED'
    probe_link = link_evidence((probe_claim,), request)[probe_claim.id]
    now = assess_claim(probe_claim, request, probe_link)
    if now.verdict == Verdict.SUPPORTED:
        return True, now.code
    now_cand_keys = {(ev.evidence_id, p.node_id) for ev, p in now.candidates}
    plain = content_text(probe_claim.text)
    if (
        now.judgeable
        and prior.code == 'JUDGE_SUPPORTED'
        and prior.support
        and {(ev.evidence_id, p.node_id) for ev, p in prior.support} <= now_cand_keys
        and (SOURCE.match(plain) or not any(_source_restricted(ev) for ev, _ in prior.support))
    ):
        return True, now.code
    return False, now.code


def _cascade_drop_dependents(claims, actions, by_id):
    """Drop any claim whose dependency or parent condition preamble was dropped."""
    changed = True
    while changed:
        changed = False
        for c in claims:
            if actions[c.id] not in (Action.RETAIN, Action.REPLACE_SPAN):
                continue
            parent_dropped = bool(
                c.parent_id
                and c.parent_id in actions
                and actions[c.parent_id] not in (Action.RETAIN, Action.REPLACE_SPAN)
                and by_id[c.parent_id].conditions
                and by_id[c.parent_id].text.rstrip().endswith(':')
            )
            dep_dropped = any(actions[dep] not in (Action.RETAIN, Action.REPLACE_SPAN) for dep in c.dependencies)
            if parent_dropped or dep_dropped:
                actions[c.id] = Action.DROP_SPAN
                changed = True


_EXCEPTION_CLAUSE_SPLIT = re.compile(r'\b(?:trừ trường hợp|ngoại trừ|trừ khi)\b', re.I)
_BARE_PENALTY_HEADER = re.compile(r'phạt tiền\b.*\bsau đây\s*:\s*$', re.I | re.S)
_SPEEDING_ASK = re.compile(r'(?:quá|vượt(?:\s+quá)?)\s+tốc độ', re.I)
_SLOW_SPEED_CONDUCT = re.compile(r'tốc độ thấp hơn', re.I)


def _relevant_fallback_candidates(material, findings, q_aspects, question_text=''):
    """Collect exact admitted passages genuinely relevant to the question when no applied claim survives."""
    from .verification_inputs import content_tokens as _ctoks
    q_toks = _ctoks(question_text) if question_text else frozenset()
    asks_speeding = bool(_SPEEDING_ASK.search(question_text))
    asks_speed = asks_speeding or ('tốc độ' in question_text.casefold())
    cands = []
    deferred_headers = []
    accepted_child_clauses = set()

    for c in material:
        f = findings[c.id]
        if f.code in ('CITATION_NOT_ADMITTED', 'DOCUMENT_IDENTITY_MISMATCH', 'AMENDMENT_SOURCE_IDENTITY_MISMATCH'):
            continue
        if f.code not in ('SOURCE_ONLY_APPLICABILITY', 'APPLICABILITY_METADATA_UNKNOWN', 'JUDGE_UNSUPPORTED', 'JUDGE_CONTRADICTED') and not q_aspects:
            continue
        is_judge_rejected = f.code in ('JUDGE_UNSUPPORTED', 'JUDGE_CONTRADICTED')
        for ev, p in (f.support or f.candidates):
            if not ev.document_id or '\n' in p.text or INDEX.search(p.text):
                continue
            # Strip trailing exception clauses when judging whether the operative rule matches the question.
            operative_text = _EXCEPTION_CLAUSE_SPLIT.split(p.text, maxsplit=1)[0].strip() if is_judge_rejected else p.text
            op_lower = operative_text.casefold()
            is_bare_header = bool(_BARE_PENALTY_HEADER.search(p.text.strip()))
            if is_judge_rejected and is_bare_header:
                deferred_headers.append((ev, p))
                continue
            # Conduct-alignment guard: never surface overweight-load or slow-lane passages for speeding questions,
            # and never qualify solely via exception-clause text.
            if asks_speed and 'tốc độ' not in op_lower and 'tải trọng' in op_lower:
                continue
            if is_judge_rejected and asks_speeding:
                if _SLOW_SPEED_CONDUCT.search(operative_text) or not _SPEEDING_ASK.search(operative_text):
                    continue
            if is_judge_rejected:
                op_aspects = claim_aspects(operative_text, 'legal')
                op_toks = _ctoks(operative_text)
                aspect_ok = bool(q_aspects and (q_aspects & op_aspects))
                # Child conduct points under a sanction clause may omit the word "phạt" in their own text;
                # allow them when the question asks sanction_amount AND operative conduct matches strongly.
                conduct_child_ok = bool(p.point and 'sanction_amount' in q_aspects and len(q_toks & op_toks) >= 3)
                if not (aspect_ok or conduct_child_ok):
                    continue
                if q_toks and len(q_toks & op_toks) < 2:
                    continue
                if p.point and p.article and p.clause:
                    accepted_child_clauses.add((ev.index, p.article, p.clause))
            elif q_aspects and not (q_aspects & claim_aspects(p.text, c.kind)):
                continue
            cands.append((ev, p))

    # Only include a bare penalty-range preamble if a genuinely relevant child conduct point in the same clause passed.
    final_cands = []
    for ev, p in deferred_headers:
        if p.article and p.clause and (ev.index, p.article, p.clause) in accepted_child_clauses:
            final_cands.append((ev, p))
    final_cands.extend(cands)
    return tuple(final_cands)


def verify_claims(request, client=None, *, max_user_chars=MAX_USER_CHARS):
    if request.invalid_b6_citations:
        verification = VerificationResult(
            status=VerificationStatus.FAIL, confidence=0.0,
            issues=['B6_REJECTED_CITATION'], grounding_basis='admitted_claims',
        )
        trace = {
            'version': 'b7-claims/2', 'action': Action.WITHHOLD.value,
            'outcome_class': OutcomeClass.WITHHELD_OR_UNHELPFUL.value,
            'judge_status': 'NOT_NEEDED', 'judge_calls': 0,
            'final_revalidation': 'SAFE_FALLBACK',
            'material_claim_count': 0, 'retained_claim_count': 0, 'replaced_claim_count': 0,
            'omission_detected': False, 'omission_reasons': [],
            'link_type_counts': {}, 'replacements': [], 'claims': [],
        }
        return Decision(verification, INVALID_GENERATED_CITATION, trace, withheld=True)

    claims = extract_claims(request.answer)
    material = tuple(c for c in claims if c.material)
    links = link_evidence(claims, request)
    findings = {claim.id: assess_claim(claim, request, links[claim.id]) for claim in claims}
    judge = run_judge(request, material, findings, client, max_user_chars=max_user_chars)

    dependents_map = {}
    for c in claims:
        for dep in c.dependencies:
            dependents_map.setdefault(dep, []).append(c.id)

    by_id = {c.id: c for c in claims}
    actions = {}
    replacements = {}
    for claim in claims:
        finding = findings[claim.id]
        parent_dropped_cond = bool(
            claim.parent_id
            and claim.parent_id in actions
            and actions[claim.parent_id] not in (Action.RETAIN, Action.REPLACE_SPAN)
            and by_id[claim.parent_id].conditions
            and by_id[claim.parent_id].text.rstrip().endswith(':')
        )
        if parent_dropped_cond or any(actions[dep] not in (Action.RETAIN, Action.REPLACE_SPAN) for dep in claim.dependencies):
            actions[claim.id] = Action.DROP_SPAN
        elif finding.verdict == Verdict.SUPPORTED:
            actions[claim.id] = Action.RETAIN
        elif finding.code == 'SOURCE_ONLY_APPLICABILITY' and (finding.support or (finding.link_type == 'EXPLICIT' and finding.candidates)) and not claim.dependencies:
            actions[claim.id] = Action.SOURCE_ONLY
        else:
            rep = _deterministic_replacement(claim, finding, request, dependents_map)
            if rep is not None:
                actions[claim.id] = Action.REPLACE_SPAN
                replacements[claim.id] = rep
            else:
                actions[claim.id] = Action.DROP_SPAN

    # Compute and pre-validate rendered citation attachments ONLY for uncited retained CANDIDATE claims
    # backed by admitted evidence verified by Judge (never expanding evidence beyond Judge-cited indices).
    admitted_indices = {ev.index for ev in request.evidence}
    attach_citations = {}
    localized_reval_dropped = []
    for c in material:
        if actions[c.id] != Action.RETAIN or c.citations or c.layout == 'table':
            continue
        f = findings[c.id]
        if f.verdict != Verdict.SUPPORTED or not f.support:
            continue
        lk = links[c.id]
        if lk.link_type == 'CANDIDATE':
            idxs = tuple(dict.fromkeys(ev.index for ev, _ in f.support if ev.index in admitted_indices))
            if idxs:
                ok_attach, attach_reason = _prevalidate_attached_citation(c, idxs, f, request)
                if ok_attach:
                    attach_citations[c.id] = idxs
                else:
                    actions[c.id] = Action.DROP_SPAN
                    localized_reval_dropped.append({'claim_id': c.id, 'stage': 'prevalidate_attachment', 'reason': attach_reason})

    if localized_reval_dropped:
        _cascade_drop_dependents(claims, actions, by_id)
        for cid in list(attach_citations):
            if actions[cid] != Action.RETAIN:
                attach_citations.pop(cid, None)

    def _build_and_quote():
        if replacements or attach_citations:
            r_txt, s_mat, a_rep = _render_with_replacements(
                request.answer, claims, actions, replacements, attach_citations
            )
        else:
            r_txt, s_mat = _render_original(request.answer, claims, actions)
            a_rep = ()
        q_txt = request.resolved_query or request.question
        q_asp = question_aspects(q_txt)
        s_map = {r['claim_id']: r['after'] for r in a_rep}
        r_asp = set()
        for c in s_mat:
            r_asp.update(claim_aspects(s_map.get(c.id, c.text), c.kind))

        ot_blocked = False
        fb_cands = ()
        if s_mat and q_asp and not (q_asp & r_asp):
            dropped_core = [
                c for c in material
                if c not in s_mat and (q_asp & claim_aspects(c.text, c.kind))
            ]
            if dropped_core:
                ot_blocked = True
                r_txt, s_mat, a_rep = '', (), ()
                attach_citations.clear()
                fb_cands = _relevant_fallback_candidates(dropped_core, findings, q_asp, q_txt)

        if not r_txt and not any(actions[c.id] == Action.SOURCE_ONLY for c in material) and not fb_cands:
            if any(
                findings[c.id].code in ('APPLICABILITY_METADATA_UNKNOWN', 'SOURCE_ONLY_APPLICABILITY', 'JUDGE_UNSUPPORTED', 'JUDGE_CONTRADICTED')
                for c in material
            ):
                fb_cands = _relevant_fallback_candidates(material, findings, q_asp, q_txt)

        qts = _source_quotes(material, findings, actions, fb_cands)
        return r_txt, s_mat, a_rep, q_asp, r_asp, ot_blocked, qts

    rendered, surviving, applied_replacements, q_aspects, retained_aspects, off_topic_partial_blocked, quotes = _build_and_quote()
    coverage_omission = _amendment_or_coverage_omission(request)
    claim_omissions = sorted({
        'MATERIAL_EXCEPTION_OMITTED' if findings[c.id].omitted_exception else findings[c.id].code
        for c in material
        if findings[c.id].verdict == Verdict.INCOMPLETE or findings[c.id].omitted_exception
    })
    omission_reasons = list(claim_omissions)
    if coverage_omission:
        omission_reasons.append('REQUIRED_EVIDENCE_COVERAGE_INCOMPLETE')
    omission_detected = bool(omission_reasons)

    surviving_ids = {c.id for c in surviving}
    removed_claims = tuple(c for c in material if c.id not in surviving_ids)
    revalidated, failed_reval_ids, fatal_reval = _revalidate_detailed(
        request, rendered, surviving, applied_replacements, quotes, findings, removed_claims, attach_citations
    )
    # Bounded 1-pass localized removal: ONLY if isolated attached-citation claim(s) failed B7.5 (never fatal corruption
    # or broken explicit-citation evidence binding), drop ONLY those claims + dependents, re-render once deterministically,
    # and require surviving content + full B7.5 revalidation PASS; otherwise keep full SAFE_FALLBACK.
    if (
        not revalidated
        and not fatal_reval
        and failed_reval_ids
        and all(fcid in attach_citations for fcid in failed_reval_ids)
    ):
        for fcid in failed_reval_ids:
            if actions.get(fcid) == Action.RETAIN:
                actions[fcid] = Action.DROP_SPAN
                attach_citations.pop(fcid, None)
                localized_reval_dropped.append({'claim_id': fcid, 'stage': 'post_render_localized_drop', 'reason': 'REVALIDATION_CLAIM_FAILED'})
        _cascade_drop_dependents(claims, actions, by_id)
        for cid in list(attach_citations):
            if actions[cid] != Action.RETAIN:
                attach_citations.pop(cid, None)
        rendered, surviving, applied_replacements, q_aspects, retained_aspects, off_topic_partial_blocked, quotes = _build_and_quote()
        if rendered or quotes:
            surviving_ids = {c.id for c in surviving}
            removed_claims = tuple(c for c in material if c.id not in surviving_ids)
            revalidated, _, _ = _revalidate_detailed(
                request, rendered, surviving, applied_replacements, quotes, findings, removed_claims, attach_citations
            )

    withheld = False
    if not revalidated:
        final, status, action, outcome_class = (
            WITHHELD, VerificationStatus.FAIL, Action.WITHHOLD, OutcomeClass.WITHHELD_OR_UNHELPFUL
        )
        surviving, applied_replacements, quotes, attach_citations, withheld = (), (), [], {}, True
    elif (
        rendered
        and len(surviving) == len(material)
        and not applied_replacements
        and not quotes
        and not coverage_omission
        and judge.status in ('NOT_NEEDED', 'COMPLETED')
    ):
        final = rendered if attach_citations else request.answer
        status, action, outcome_class = (
            VerificationStatus.PASS, Action.RETAIN, OutcomeClass.FULL_USEFUL_ANSWER
        )
    elif rendered or quotes:
        pieces = ([PARTIAL_NOTICE, rendered] if rendered else []) + ([SOURCE_NOTICE, *quotes] if quotes else [])
        final = '\n\n'.join(pieces)
        status = VerificationStatus.WARN
        if rendered:
            action = Action.REPLACE_SPAN if applied_replacements else Action.DROP_SPAN
            outcome_class = OutcomeClass.USEFUL_PARTIAL_ANSWER
        else:
            action = Action.SOURCE_ONLY
            outcome_class = OutcomeClass.RELEVANT_SOURCE_ONLY
    elif request.blocking_facts:
        targeted = clarification_request(
            {"blocking": list(request.blocking_facts)}, question=request.resolved_query or request.question,
        )
        limitation = ""
        if not request.evidence:
            limitation = (
                OFF_TOPIC_SOURCE_LIMIT if request.answer.startswith(OFF_TOPIC_SOURCE_LIMIT)
                else CLARIFICATION_SOURCE_LIMIT
            )
        elif all(_source_restricted(evidence) for evidence in request.evidence):
            limitation = RESTRICTED_SOURCE_LIMIT
        final, status, action, outcome_class = (
            " ".join(filter(None, (limitation, targeted or CLARIFICATION))),
            VerificationStatus.WARN, Action.CLARIFY, OutcomeClass.CLARIFICATION
        )
    elif not material and request.answer.strip() and any(
        content_text(c.text).startswith(('chưa đủ ', 'không đủ ', 'không thể ', 'chưa xác minh')) for c in claims
    ):
        final, status, action, outcome_class = (
            SAFE_LIMITATION, VerificationStatus.WARN, Action.RETAIN, OutcomeClass.CLARIFICATION
        )
    else:
        final, status, action, outcome_class = (
            WITHHELD, VerificationStatus.FAIL, Action.WITHHOLD, OutcomeClass.WITHHELD_OR_UNHELPFUL
        )
        withheld = True

    retained_ids = {c.id for c in surviving}
    replaced_ids = {r['claim_id'] for r in applied_replacements}
    codes = sorted({f.code for c in material if (f := findings[c.id]).verdict != Verdict.SUPPORTED})
    if any(actions[c.id] == Action.DROP_SPAN and findings[c.id].verdict == Verdict.SUPPORTED for c in material):
        codes.append('DEPENDENT_MATERIAL_REMOVED')
    if any(findings[c.id].omitted_exception for c in material):
        codes.append('MATERIAL_EXCEPTION_OMITTED')
    if coverage_omission:
        codes.append('REQUIRED_EVIDENCE_COVERAGE_INCOMPLETE')
    if off_topic_partial_blocked:
        codes.append('OFF_TOPIC_PARTIAL_BLOCKED')
    if judge.status not in ('NOT_NEEDED', 'DISABLED', 'COMPLETED'):
        codes.append('JUDGE_' + judge.status)
    if not revalidated:
        codes.append('FINAL_REVALIDATION_FAILED')
    if localized_reval_dropped:
        codes.append('LOCALIZED_REVALIDATION_DROPPED')
    if withheld and not codes:
        codes.append('NO_VERIFIED_MATERIAL_ANSWER')

    final_indices = {int(m.group(1) or m.group(2)) for m in INDEX.finditer(final)}
    link_counts = dict(Counter(findings[c.id].link_type for c in material))
    trace = {
        'version': 'b7-claims/2',
        'action': action.value,
        'outcome_class': outcome_class.value,
        'judge_status': judge.status,
        'judge_contract_version': judge.contract_version,
        'judge_schema_mode': judge.schema_mode,
        'judge_contract_category': judge.contract_category,
        'judge_calls': judge.calls,
        'judge_expected_ids': judge.expected_claim_ids,
        'judge_missing_ids': judge.missing_claim_ids,
        'judge_invalid_assessment_ids': judge.invalid_assessment_ids,
        'judge_invalid_assessment_reasons': dict(judge.invalid_assessment_reasons),
        'judge_invalid_reference_ids': judge.invalid_reference_claim_ids,
        'judge_deduplicated_ids': judge.deduplicated_claim_ids,
        'judge_unit_selections': {cid: list(uids) for cid, uids in judge.unit_selections},
        'judge_evaluated': judge.evaluated,
        'judge_deferred': judge.deferred,
        'judge_selected_order': judge.selected_order,
        'attached_citations': {cid: list(idxs) for cid, idxs in attach_citations.items()},
        'localized_revalidation_dropped': localized_reval_dropped,
        'final_revalidation': 'PASS' if revalidated else 'SAFE_FALLBACK',
        'coverage_state': 'INCOMPLETE' if coverage_omission else 'UNKNOWN' if not request.coverage else request.coverage.get('state', 'UNKNOWN'),
        'omission_detected': omission_detected,
        'omission_reasons': omission_reasons,
        'question_aspects': sorted(q_aspects),
        'retained_aspects': sorted(retained_aspects),
        'off_topic_partial_blocked': off_topic_partial_blocked,
        'link_type_counts': link_counts,
        'verdict_counts': dict(Counter(findings[c.id].verdict.value for c in material)),
        'material_claim_count': len(material),
        'retained_claim_count': len(surviving),
        'replaced_claim_count': len(applied_replacements),
        'replacements': list(applied_replacements),
        'claims': [
            {
                'id': c.id,
                'start': c.start,
                'end': c.end,
                'kind': c.kind,
                'layout': c.layout,
                'material': c.material,
                'verdict': findings[c.id].verdict.value,
                'reason': findings[c.id].code,
                'link_type': findings[c.id].link_type,
                'link_reason': findings[c.id].link_reason,
                'judgeable': findings[c.id].judgeable,
                'omitted_exception': findings[c.id].omitted_exception,
                'segmentation_notes': c.segmentation_notes,
                'dependencies': c.dependencies,
                'citations': c.citations,
                'action': (
                    Action.REPLACE_SPAN.value if c.id in replaced_ids
                    else Action.RETAIN.value if c.id in retained_ids
                    else actions[c.id].value if actions[c.id] not in (Action.RETAIN, Action.REPLACE_SPAN)
                    else Action.DROP_SPAN.value
                ),
                'support': [
                    {
                        'index': ev.index,
                        'evidence_id': ev.evidence_id,
                        'passage_id': p.node_id,
                        'source_provenance': ev.provenance,
                    }
                    for ev, p in findings[c.id].support
                ],
                'candidate_count': len(findings[c.id].candidates),
            }
            for c in material
        ],
    }
    verification = VerificationResult(
        status=status,
        confidence=1.0 if status == VerificationStatus.PASS else 0.0,
        has_citation=bool(final_indices),
        citation_count=len(final_indices),
        cites_valid_doc=bool(final_indices) and final_indices <= {ev.index for ev in request.evidence},
        context_grounded=bool(surviving or quotes),
        issues=codes,
        llm_judge_used=bool(judge.calls),
        grounding_basis='admitted_claims',
        grounded_reasons=['admitted_passage_support'] if surviving or quotes else [],
    )
    return Decision(verification, final, trace, withheld)


def step_verify_claims(verifier_llm, question, answer, *, legal_context, cleaned=None):
    request = from_context(question, answer, legal_context, cleaned)
    return verify_claims(request, verifier_llm if VERIFIER_LLM_ENABLED else None)
