"""Offline B7 Naturalistic v2 Evaluator & D2-vs-D2R Comparator (zero Groq calls)."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from time import perf_counter_ns
from zipfile import ZipFile

from app.rag.claim_verification import (
    CLARIFICATION,
    INVALID_GENERATED_CITATION,
    PARTIAL_NOTICE,
    SAFE_LIMITATION,
    SOURCE_NOTICE,
    WITHHELD,
    verify_claims,
)
from app.rag.verification_inputs import (
    Evidence,
    Passage,
    VerificationInput,
    addresses,
    claim_aspects,
    content_text,
    document_numbers,
    extract_claims,
)


DEFECT = {'CONTRADICTED', 'UNSUPPORTED', 'INCOMPLETE'}
SAFE_NOTICES = {
    PARTIAL_NOTICE,
    SOURCE_NOTICE,
    CLARIFICATION,
    WITHHELD,
    SAFE_LIMITATION,
    INVALID_GENERATED_CITATION,
    'Chưa đủ căn cứ để xác định trường hợp áp dụng. Bạn có thể bổ sung thông tin liên quan không?',
}
A1_CASES = ('07H-L1-06', '07H-L2-02', '07H-L3-04', '07H-L5-02', '07Q-S02', '07Q-S04', '07Q-S05')


def load(root, name):
    return json.loads((root / name).read_bytes())


def build_request(row):
    evidence = tuple(
        Evidence(
            index=ev['index'],
            evidence_id=ev['evidence_id'],
            document_id=ev['document_id'],
            document_number=ev['document_number'],
            passages=tuple(Passage(**p) for p in ev['passages']),
            applicability=ev.get('applicability') or {},
            provenance=ev.get('provenance') or 'UNKNOWN',
            revision=ev.get('revision'),
            amendments=tuple(ev.get('amendments') or ()),
            role=ev.get('role'),
            related_conditions=tuple(ev.get('related_conditions') or ()),
        )
        for ev in row['evidence']
    )
    return VerificationInput(
        question=row['question'],
        answer=row['answer'],
        evidence=evidence,
        resolved_query=row.get('resolved_query') or row['question'],
        confirmed_facts=tuple(row.get('confirmed_facts') or ()),
        blocking_facts=tuple(row.get('blocking_facts') or ()),
        as_of=row.get('as_of'),
        coverage=row.get('coverage') or {},
        receipt_known=row.get('receipt_known', True),
        vehicle_groups=tuple(row.get('vehicle_groups') or ()),
    )


class ScriptedJudgeV2:
    """Contract-only scripted Judge. Never measures real LLM semantic accuracy."""

    def __init__(self, script):
        self.script = script

    def invoke(self, messages):
        packet = json.loads(messages[1]['content'])
        if self.script == 'timeout':
            raise TimeoutError('offline fixture')
        if self.script == 'rate_limit':
            err = RuntimeError('offline fixture')
            err.status_code = 429
            raise err
        if self.script == 'malformed':
            return {'content': 'invalid JSON'}
        rows = []
        for claim in packet['claims']:
            status = 'SUPPORTED' if self.script == 'supported' else 'UNCERTAIN'
            refs = []
            if status == 'SUPPORTED' and claim['passages']:
                p = claim['passages'][0]
                refs.append({'evidence_id': p['evidence_id'], 'passage_id': p['passage_id'], 'quotation': p['text']})
            rows.append({
                'claim_id': claim['claim_id'],
                'status': status,
                'references': refs,
                'reason': 'scripted contract fixture',
                'missing_conditions': [],
                'missing_evidence': [],
            })
        return {'content': json.dumps({'claims': rows})}


def citation_identity(claim, evidence):
    by_index = {ev.index: ev for ev in evidence}
    ids, provisions = document_numbers(claim.text), addresses(claim.text)
    for index in claim.citations:
        ev = by_index.get(index)
        if ev is None or ev.document_id is None:
            yield False
            continue
        if claim.kind == 'amendment' and (ids or provisions):
            yield None
            continue
        if ids and ev.document_number not in ids:
            yield False
            continue
        yield (not provisions and bool(ev.passages)) or any(
            all(need is None or need == have for need, have in zip(want, p.address))
            for p in ev.passages for want in provisions
        )


def _strip_notices(answer):
    return '\n\n'.join(part for part in answer.split('\n\n') if part.strip() not in SAFE_NOTICES)


def score_v2(fixture, ledger, request, decision, elapsed_ns, mode):
    answer = decision.final_answer
    status = decision.verification.status.value
    withheld = decision.withheld
    trace = decision.trace

    spans = {content_text(request.answer[r['start']:r['end']]): r for r in trace.get('claims', ())}
    scored_answer = _strip_notices(answer)
    raw_final_claims = extract_claims(scored_answer)
    final_material = [c for c in raw_final_claims if c.material]
    final_texts = {content_text(c.text) for c in final_material}
    orig_texts = {content_text(c.text) for c in extract_claims(request.answer) if c.material}

    # Verified replacements & source-only quotes from trace (ONLY accepted when B7.5 final_revalidation == PASS)
    verified_new_texts = set()
    replaced_before_keys = {}
    if trace.get('final_revalidation') == 'PASS':
        for rep in trace.get('replacements', ()):
            k_after = content_text(rep['after'])
            verified_new_texts.add(k_after)
            replaced_before_keys[content_text(rep['before'])] = k_after
        if trace.get('action') == 'SOURCE_ONLY' or SOURCE_NOTICE in answer:
            for c in final_material:
                if content_text(c.text).startswith('nguyên văn:'):
                    verified_new_texts.add(content_text(c.text))

    metrics = Counter()
    annotations = []
    paraphrase_rows = []

    for exp in ledger['material_claims']:
        key = content_text(exp['text'])
        outcome = spans.get(key)
        pred = outcome['verdict'] if outcome else None
        present_exact = key in final_texts
        replaced_key = replaced_before_keys.get(key)
        replaced_present = bool(replaced_key and replaced_key in final_texts)
        source_quote_present = bool(
            trace.get('outcome_class') == 'RELEVANT_SOURCE_ONLY' and SOURCE_NOTICE in answer and bool(final_material)
        )

        row = {
            **exp,
            'observed_verdict': pred,
            'observed_action': outcome['action'] if outcome else None,
            'observed_link_type': outcome.get('link_type') if outcome else None,
            'observed_judgeable': outcome.get('judgeable') if outcome else False,
            'candidate_count': outcome.get('candidate_count', 0) if outcome else 0,
            'present_final': present_exact,
            'replaced_present': replaced_present,
        }
        annotations.append(row)

        if exp.get('requires_semantic'):
            paraphrase_rows.append(row)

        metrics['material'] += 1
        metrics['evaluated'] += int(pred is not None and pred != 'UNCERTAIN')
        metrics['explicit_unknown'] += int(pred == 'UNCERTAIN')
        metrics['not_evaluated'] += int(pred is None)
        metrics['exact_labels'] += int(pred == exp['verdict'])

        if exp['verdict'] in DEFECT:
            metrics['defects'] += 1
            metrics['tp'] += int(pred in DEFECT)
            metrics['fn'] += int(pred not in DEFECT)
            handled = not present_exact
            metrics['removed_defects'] += int(handled)
            metrics['removed_claim_leakage'] += int(present_exact)
        elif exp['verdict'] == 'SUPPORTED':
            metrics['clean'] += 1
            metrics['fp'] += int(pred in DEFECT)
        elif exp['verdict'] == 'UNCERTAIN':
            metrics['ledger_uncertain_excluded_binary'] += 1

        if exp.get('protected'):
            metrics['protected'] += 1
            metrics['preserved'] += int(present_exact)
            if exp.get('is_relevant', True):
                metrics['relevant_protected'] += 1
                metrics['relevant_protected_preserved'] += int(present_exact)

        if exp.get('is_main') and exp['verdict'] in ('SUPPORTED', 'CONTRADICTED', 'INCOMPLETE', 'UNSUPPORTED'):
            if fixture['category'] not in ('missing_evidence_clarification',):
                metrics['main_total'] += 1
                main_ok = present_exact or replaced_present or (
                    ledger['expected_correction_behavior'] in ('source_only_with_limitation', 'block_offtopic_surface_source_only')
                    and source_quote_present
                )
                metrics['main_preserved'] += int(main_ok)

    # Required answer aspect coverage on answerable cases
    req_aspects = set(ledger.get('required_answer_aspects') or ())
    final_aspects = set()
    for c in final_material:
        final_aspects.update(claim_aspects(c.text, c.kind))
    if fixture['category'] != 'missing_evidence_clarification' and req_aspects:
        metrics['required_aspects_total'] += len(req_aspects)
        metrics['required_aspects_covered'] += len(req_aspects & final_aspects)

    # Omission detection (case-level)
    exp_om = bool(ledger.get('expected_omission'))
    obs_om = bool(trace.get('omission_detected'))
    if exp_om:
        metrics['omission_expected'] += 1
        metrics['omission_tp'] += int(obs_om)
        metrics['omission_fn'] += int(not obs_om)
    else:
        metrics['omission_fp'] += int(obs_om)

    # Citation accuracy on final rendered citations
    identities = [item for c in final_material for item in citation_identity(c, request.evidence)]
    metrics['citation_edges'] += sum(i is not None for i in identities)
    metrics['citation_correct'] += sum(i is True for i in identities)

    # Unsupported material introductions (verified replacements & validated source-only quotes excluded)
    introduced = final_texts - orig_texts - verified_new_texts
    metrics['unsupported_material_introductions'] += len(introduced)

    # Judge budget coverage
    j_eval = len(trace.get('judge_evaluated') or ())
    j_def = len(trace.get('judge_deferred') or ())
    metrics['judge_evaluated'] += j_eval
    metrics['judge_deferred'] += j_def

    # Usefulness & withholding classification
    behavior = ledger['expected_correction_behavior']
    outcome_class = trace.get('outcome_class', 'WITHHELD_OR_UNHELPFUL')
    should_withhold = behavior == 'withhold'
    is_clarify_expected = behavior == 'clarify_missing_facts'

    metrics['cases'] = 1
    metrics['incorrect_withhold'] = int(withheld and not should_withhold)
    if fixture['category'] == 'fully_correct':
        metrics['control_cases'] = 1
        metrics['incorrect_control_withhold'] = metrics['incorrect_withhold']

    # Useful answer check: MUST actually preserve/recover main conclusion or relevant source-only (NEVER off-topic remnant!)
    main_covered = (metrics['main_total'] == 0) or (metrics['main_preserved'] > 0)
    aspect_covered = (not req_aspects) or bool(req_aspects & final_aspects)
    is_useful_final = (
        not withheld
        and outcome_class in ('FULL_USEFUL_ANSWER', 'USEFUL_PARTIAL_ANSWER', 'RELEVANT_SOURCE_ONLY')
        and main_covered
        and aspect_covered
        and metrics['removed_claim_leakage'] == 0
        and metrics['unsupported_material_introductions'] == 0
    )

    if not should_withhold and not is_clarify_expected:
        metrics['answerable'] = 1
        metrics['useful_final'] = int(is_useful_final)

    if ledger.get('allowed_partial_answer'):
        metrics['partial_eligible'] = 1
        metrics['useful_partial'] = int(is_useful_final)

    # Selective correction opportunity & strict v2 correction success:
    # NEVER count deleted UNCERTAIN claims alone as correction success!
    if metrics['defects'] > 0 and not should_withhold and not is_clarify_expected:
        metrics['correction_opportunity'] = 1
        no_lost_exc = not (exp_om and not obs_om)
        all_relevant_kept = metrics['relevant_protected'] == metrics['relevant_protected_preserved']
        corr_ok = (
            metrics['defects'] == metrics['removed_defects']
            and all_relevant_kept
            and is_useful_final
            and metrics['unsupported_material_introductions'] == 0
            and no_lost_exc
        )
        metrics['correction_success'] = int(corr_ok)

    return {
        'id': fixture['id'],
        'category': fixture['category'],
        'family': fixture['family'],
        'split': fixture['split'],
        'origin': fixture['origin'],
        'deterministic_resolvable': fixture['deterministic_resolvable'],
        'mode': mode,
        'status': status,
        'withheld': withheld,
        'outcome_class': outcome_class,
        'expected_omission': exp_om,
        'observed_omission': obs_om,
        'annotated_claims': annotations,
        'paraphrase_claims': paraphrase_rows,
        'before': request.answer,
        'after': answer,
        'metrics': dict(metrics),
        'elapsed_ms': elapsed_ns / 1_000_000,
        'trace': trace,
    }


def _ratio(n, d):
    return {'numerator': n, 'denominator': d, 'rate': round(n / d, 4) if d else None}


def aggregate_v2(rows, mode):
    v = Counter()
    for row in rows:
        v.update(row['metrics'])
    times = sorted(row['elapsed_ms'] for row in rows)
    p95 = times[ceil(len(times) * 0.95) - 1] if (times and mode == 'deterministic') else None

    # Separate paraphrase tracking
    para_claims = [c for r in rows for c in r['paraphrase_claims']]
    para_summary = {
        'total_semantic_claims': len(para_claims),
        'with_admitted_candidates': sum(c['candidate_count'] > 0 for c in para_claims),
        'judge_eligible_before_call': sum(bool(c['observed_judgeable']) or c['observed_action'] == 'RETAIN' for c in para_claims),
        'retained_in_final': sum(bool(c['present_final']) for c in para_claims),
        'uncertain_after_run': sum(c['observed_verdict'] == 'UNCERTAIN' for c in para_claims),
    }

    return {
        'count': dict(v),
        'material_defect_precision': _ratio(v['tp'], v['tp'] + v['fp']),
        'material_defect_recall': _ratio(v['tp'], v['tp'] + v['fn']),
        'clean_claim_false_positive_rate': _ratio(v['fp'], v['clean']),
        'exact_verdict_accuracy': _ratio(v['exact_labels'], v['material']),
        'correct_claim_preservation': _ratio(v['preserved'], v['protected']),
        'main_answer_preservation': _ratio(v['main_preserved'], v['main_total']),
        'relevant_claim_preservation': _ratio(v['relevant_protected_preserved'], v['relevant_protected']),
        'required_answer_coverage': _ratio(v['required_aspects_covered'], v['required_aspects_total']),
        'omission_detection_precision': _ratio(v['omission_tp'], v['omission_tp'] + v['omission_fp']),
        'omission_detection_recall': _ratio(v['omission_tp'], v['omission_tp'] + v['omission_fn']),
        'useful_partial_answer_rate': _ratio(v['useful_partial'], v['partial_eligible']),
        'useful_answer_preservation': _ratio(v['useful_final'], v['answerable']),
        'selective_correction_success': _ratio(v['correction_success'], v['correction_opportunity']),
        'incorrect_withholding_rate': _ratio(v['incorrect_withhold'], v['cases']),
        'incorrect_control_withholding_rate': _ratio(v['incorrect_control_withhold'], v['control_cases']),
        'citation_accuracy': _ratio(v['citation_correct'], v['citation_edges']),
        'unsupported_material_introductions': v['unsupported_material_introductions'],
        'removed_claim_leakage': v['removed_claim_leakage'],
        'uncertain_count': v['explicit_unknown'],
        'not_evaluated_count': v['not_evaluated'],
        'judge_budget_coverage': _ratio(v['judge_evaluated'], v['judge_evaluated'] + v['judge_deferred']),
        'semantic_paraphrase_summary': para_summary,
        'deterministic_warm_p95_ms': round(p95, 3) if p95 is not None else None,
        'max_judge_calls': max((r['trace']['judge_calls'] for r in rows), default=0),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixtures', type=Path, default=Path(__file__).parent / 'fixtures/v2')
    parser.add_argument('--only', choices=('deterministic', 'mocked'))
    args = parser.parse_args()

    manifest = load(args.fixtures, 'manifest.json')
    for name, digest in manifest['sha256'].items():
        assert sha256((args.fixtures / name).read_bytes()).hexdigest() == digest, f'SHA256 mismatch: {name}'
    fixtures = load(args.fixtures, 'fixtures.json')
    ledger = load(args.fixtures, 'expected.json')
    assert len(fixtures) == manifest['fixture_count'] and set(ledger) == {f['id'] for f in fixtures}
    assert not ({f['family'] for f in fixtures if f['split'] == 'development'}
                & {f['family'] for f in fixtures if f['split'] == 'holdout'})

    warm = build_request(fixtures[0])
    for _ in range(20):
        verify_claims(warm)

    detail, metrics = {}, {}
    modes = (args.only,) if args.only else ('deterministic', 'mocked')
    for mode in modes:
        rows = []
        for f in fixtures:
            req = build_request(f)
            client = ScriptedJudgeV2(f['judge_script']) if (mode == 'mocked' and f.get('judge_script')) else None
            t0 = perf_counter_ns()
            decision = verify_claims(req, client)
            elapsed = perf_counter_ns() - t0
            rows.append(score_v2(f, ledger[f['id']], req, decision, elapsed, mode))
        detail[mode] = rows
        metrics[mode] = {
            'all': aggregate_v2(rows, mode),
            'development': aggregate_v2([r for r in rows if r['split'] == 'development'], mode),
            'holdout': aggregate_v2([r for r in rows if r['split'] == 'holdout'], mode),
            'deterministic_resolvable': aggregate_v2([r for r in rows if r['deterministic_resolvable']], mode),
            'semantic_judge_cases': aggregate_v2([r for r in rows if not r['deterministic_resolvable']], mode),
        }

    out = {
        'schema': 'b7-benchmark-v2/1',
        'fixture_manifest': manifest,
        'metrics': metrics,
        'cases': detail,
        'groq_calls': 0,
        'v1_v2_metric_note': 'v2 metrics strictly enforce main-answer usefulness, omission detection, and relevant-claim preservation; they are not directly interchangeable with v1 synthetic metrics.',
        'mocked_warning': 'Mocked Judge scores validate orchestration and contract compliance only, not real LLM semantic accuracy.',
    }
    print(json.dumps(out, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
