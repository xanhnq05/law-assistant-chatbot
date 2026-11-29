"""Run the registered offline B7 benchmark without a configured provider."""

import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from time import perf_counter_ns
from types import SimpleNamespace
from zipfile import ZipFile

from app.rag.claim_verification import verify_claims
from app.rag.grounding_checks import DETERMINISTIC_ISSUES
from app.rag.schemas.legal_context import EvidenceItem, StableId
from app.rag.steps.verification import step_verify_answer as legacy_verify
from app.rag.verification_inputs import Evidence, Passage, VerificationInput, addresses, content_text, document_numbers, extract_claims


DEFECT = {'CONTRADICTED','UNSUPPORTED','INCOMPLETE'}
A1_CASES = ('07H-L1-06','07H-L2-02','07H-L3-04','07H-L5-02','07Q-S02','07Q-S04','07Q-S05')
LEGACY_NOTICE = 'Câu trả lời chưa qua bước kiểm chứng căn cứ pháp lý. Bạn có thể đối chiếu các nguồn đã trích bên dưới.'
SAFE_GENERATED = {
    'Dưới đây là phần có căn cứ từ các nguồn đã cung cấp. Một số nội dung chưa đủ căn cứ để kết luận.',
    'Chỉ có thể đối chiếu nguyên văn nguồn. Chưa đủ căn cứ xác định phạm vi áp dụng.',
    'Chưa đủ căn cứ để xác định trường hợp áp dụng. Bạn có thể bổ sung thông tin liên quan không?',
    'Chưa đủ căn cứ để đưa ra kết luận pháp lý cho câu hỏi này.', LEGACY_NOTICE,
}


def load(root, name):
    return json.loads((root / name).read_bytes())


def snapshot(row):
    evidence = tuple(Evidence(**{**ev, 'passages':tuple(Passage(**p) for p in ev['passages'])}) for ev in row['evidence'])
    return VerificationInput(row['question'],row['answer'],evidence,row['question'],tuple(row['confirmed_facts']),
                             as_of=row['as_of'], coverage=row['coverage'], receipt_known=row['receipt_known'])


class ScriptedJudge:
    """Only fixture-specified success is scripted. Other judgments are deliberately unknown."""

    def __init__(self, fixture):
        self.fixture = fixture

    def invoke(self, messages):
        packet = json.loads(messages[1]['content'])
        if self.fixture == 'timeout':
            raise TimeoutError('offline fixture')
        if self.fixture == 'rate_limit':
            error = RuntimeError('offline fixture')
            error.status_code = 429
            raise error
        if self.fixture == 'malformed':
            return {'content':'invalid JSON'}
        rows = []
        for claim in packet['claims']:
            status = 'SUPPORTED' if self.fixture == 'supported' else 'UNCERTAIN'
            references = []
            if status == 'SUPPORTED':
                p = claim['passages'][0]
                references.append({'evidence_id':p['evidence_id'],'passage_id':p['passage_id'],'quotation':p['text']})
            rows.append({'claim_id':claim['claim_id'],'status':status,'references':references,
                         'reason':'scripted contract fixture','missing_conditions':[],'missing_evidence':[]})
        return {'content':json.dumps({'claims':rows})}


def legacy(request):
    receipt = {'invoked':True, 'items':[], 'required_coverage':request.coverage}
    evidence = []
    for ev in request.evidence:
        if not ev.passages:
            continue
        p = ev.passages[0]
        rendered = '\n'.join(p.text for p in ev.passages)
        segments = [{'node_id':p.node_id,'text':p.text} for p in ev.passages]
        meta = {'article_number':p.article,'clause_number':p.clause,'point_number':p.point,
                'clause_text':p.text if p.clause else '', 'point_text':p.text if p.point else '',
                'raw_legal_segments':segments, 'context_block':rendered,
                'law_document_number':ev.document_number, 'applicability':ev.applicability}
        evidence.append(EvidenceItem(evidence_id=ev.evidence_id,content=p.text,context_block=rendered,
                                     metadata=meta,stable_id=StableId(document_id=ev.document_id)))
        receipt['items'].append({'state':'full','sent':True,'evidence_id':ev.evidence_id,'citation_index':ev.index,'text':rendered})
    ctx = SimpleNamespace(stats={'b4_count':len(evidence),'b6_admission':receipt},evidence=evidence,
                          request=SimpleNamespace(resolved_query=request.resolved_query))
    result = legacy_verify(None,request.question,request.answer,legal_context=ctx,use_llm_judge=False)
    withheld = bool(DETERMINISTIC_ISSUES.intersection(result.issues))
    return (LEGACY_NOTICE if withheld else request.answer, result.status.value, withheld,
            {'issues':result.issues,'judge_calls':0,'mode':'legacy rules with historical orchestrator withhold; no LLM'})


def citation_identity(claim, evidence):
    by_index = {ev.index:ev for ev in evidence}
    ids, provisions = document_numbers(claim.text), addresses(claim.text)
    for index in claim.citations:
        ev = by_index.get(index)
        if ev is None or ev.document_id is None:
            yield False
            continue
        # Count assertion-time direct references. Do not infer an amendment's
        # source or target roles from its printed document numbers alone.
        if claim.kind == 'amendment' and (ids or provisions):
            yield None
            continue
        if ids and ev.document_number not in ids:
            yield False
            continue
        yield (not provisions and bool(ev.passages)) or any(
            all(need is None or need == have for need,have in zip(want,p.address))
            for p in ev.passages for want in provisions)


def score(fixture, ledger, request, answer, status, withheld, trace, elapsed, mode):
    spans = {content_text(request.answer[r['start']:r['end']]):r for r in trace.get('claims',())}
    scored_answer = '\n\n'.join(part for part in answer.split('\n\n') if part.strip() not in SAFE_GENERATED)
    raw_claims = extract_claims(scored_answer)
    final = {content_text(c.text) for c in raw_claims if c.material}
    original = {content_text(c.text) for c in extract_claims(request.answer) if c.material}
    annotations = []
    metrics = Counter()
    for expected in ledger['material_claims']:
        key = content_text(expected['text'])
        outcome = spans.get(key)
        prediction = outcome['verdict'] if outcome else None
        present = key in final
        annotation = {**expected,'observed_verdict':prediction,'observed_action':outcome['action'] if outcome else None,
                      'present_final':present}
        annotations.append(annotation)
        if expected['protected']:
            metrics['protected'] += 1
            metrics['preserved'] += present
        if expected['verdict'] in DEFECT:
            metrics['defects'] += 1
            metrics['removed_defects'] += not present
            metrics['removed_claim_leakage'] += present
        if mode != 'legacy':
            metrics['material'] += 1
            metrics['evaluated'] += prediction is not None and prediction != 'UNCERTAIN'
            metrics['explicit_unknown'] += prediction == 'UNCERTAIN'
            metrics['not_evaluated'] += prediction is None
            metrics['ledger_uncertain_excluded_binary'] += expected['verdict'] == 'UNCERTAIN'
            metrics['exact_labels'] += expected['verdict'] == prediction
            if expected['verdict'] in DEFECT:
                metrics['tp'] += prediction in DEFECT
                metrics['fn'] += prediction not in DEFECT
            elif expected['verdict'] == 'SUPPORTED':
                metrics['fp'] += prediction in DEFECT
                metrics['clean'] += 1
    identities = [item for c in raw_claims if c.material for item in citation_identity(c, request.evidence)]
    metrics['citation_edges'] = sum(i is not None for i in identities)
    metrics['citation_correct'] = sum(i is True for i in identities)
    metrics['citation_identity_excluded'] = sum(i is None for i in identities)
    introduced = final - original
    metrics['new_material_unproven'] = len(introduced)
    is_useful = any(a['protected'] and a['present_final'] for a in annotations)
    if ledger['final_behavior'] == 'useful':
        metrics['answerable'] = 1
        metrics['useful'] = int(is_useful)
    should_withhold = ledger['final_behavior'] == 'withhold'
    metrics['incorrect_withhold'] = int(withheld and not should_withhold)
    metrics['cases'] = 1
    if fixture['category'] == 'control':
        metrics['control_cases'] = 1
        metrics['incorrect_control_withhold'] = metrics['incorrect_withhold']
    if metrics['protected'] and metrics['defects']:
        metrics['correction_opportunity'] = 1
        metrics['correction_success'] = int(is_useful and metrics['protected'] == metrics['preserved']
                                           and metrics['defects'] == metrics['removed_defects'] and not introduced)
    return {'id':fixture['id'],'category':fixture['category'],'split':fixture['split'],'mode':mode,'status':status,
            'withheld':withheld,'expected_omission':ledger['expected_omission'],'annotated_claims':annotations,
            'before':request.answer,'after':answer,'metrics':metrics,'elapsed_ms':elapsed/1_000_000,
            'trace':trace}


def aggregate(rows, mode):
    values = Counter()
    for row in rows:
        values.update(row['metrics'])
    def ratio(n,d):
        return {'numerator':n,'denominator':d,'rate':round(n/d,4) if d else None}
    processing = sorted(row['elapsed_ms'] for row in rows)
    metrics = {'count':values,'claim_detection_precision':ratio(values['tp'],values['tp']+values['fp']),
               'claim_detection_recall':ratio(values['tp'],values['tp']+values['fn']),
               'clean_claim_false_positive_rate':ratio(values['fp'],values['clean']),
               'claim_preservation':ratio(values['preserved'],values['protected']),
               'correction_success':ratio(values['correction_success'],values['correction_opportunity']),
               'citation_identity_accuracy':ratio(values['citation_correct'],values['citation_edges']),
               'useful_answer_preservation':ratio(values['useful'],values['answerable']),
               'incorrect_control_withholding_rate':ratio(values['incorrect_control_withhold'],values['control_cases']),
               'incorrect_withholding_rate':ratio(values['incorrect_withhold'],values['cases']),
               'verification_coverage':ratio(values['evaluated'],values['material']),
               'deterministic_warm_p95_ms':processing[ceil(len(processing)*.95)-1] if mode == 'deterministic' else None,
               'max_judge_calls':max(row['trace']['judge_calls'] for row in rows)}
    if mode == 'legacy':
        metrics['claim_metrics_exclusion'] = 'legacy exposes only answer-level verdict and issues; no credible claim alignment'
    return metrics


def projected_archives(path):
    outcomes = []
    with ZipFile(path) as arc:
        for cid in A1_CASES:
            turn = json.loads(arc.read(f'evaluation/cases/{cid}.json'))['turns'][-1]
            response = turn['response']
            debug = response['debug']
            receipt = debug['legal_context']['stats']['b6_admission']
            sent = [i for i in receipt['items'] if receipt['invoked'] and i['state'] == 'full' and i['sent']]
            assert [i['text'] for i in sent] == [s['context_block'] for s in response['sources']]
            coverage = receipt.get('required_coverage') or {}
            owners = {}
            for unit in coverage.get('covered_units') or ():
                if len(unit) >= 2 and isinstance(unit[0], str) and isinstance(unit[1], str):
                    owners.setdefault(unit[1], set()).add(unit[0])
            evidence = []
            for item, source in zip(sent,response['sources']):
                docs = document_numbers(str(source.get('law_document_number') or ''))
                parent_ids = set().union(*(owners.get(seg['node_id'],set()) for seg in item['legal_segments']))
                evidence.append(Evidence(item['citation_index'],item['evidence_id'],
                                         next(iter(parent_ids)) if len(parent_ids) == 1 else None,
                                         docs[0] if len(docs)==1 else None,
                                         tuple(Passage(s['node_id'],s['text']) for s in item['legal_segments']
                                               if s['node_id'] and s['text'] in item['text']),
                                         provenance=(source.get('source_verification') or {}).get('status','UNKNOWN')))
            req = VerificationInput(turn['question_sent'],response['answer'],tuple(evidence),debug['b2']['resolved_query'],
                                    tuple(debug['b2'].get('confirmed_facts') or ()),
                                    as_of=debug['b2'].get('as_of_date'),coverage=coverage)
            decision = verify_claims(req)
            outcomes.append({'case':cid,'input_mode':'PARTIAL_ARCHIVE_PROJECTION','receipt_pairs':len(sent),
                             'exact_document_ids_matched_by_receipt_units':sum(e.document_id is not None for e in evidence),
                             'unknown_fields':['applicability', 'revision', 'point/child provision identity'],
                             'answer_length_before':len(req.answer),'answer_length_after':len(decision.final_answer),
                             'final_status':decision.verification.status.value,'trace':decision.trace,
                             'excerpt_after':decision.final_answer[:420]})
    return outcomes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fixtures',type=Path,default=Path(__file__).parent/'fixtures/v1')
    parser.add_argument('--a1-archive',type=Path)
    parser.add_argument('--only',choices=('legacy','deterministic','mocked'))
    args = parser.parse_args()
    manifest = load(args.fixtures,'manifest.json')
    for name,digest in manifest['sha256'].items():
        assert sha256((args.fixtures/name).read_bytes()).hexdigest() == digest, name
    fixtures, ledger = load(args.fixtures,'fixtures.json'),load(args.fixtures,'expected.json')
    assert len(fixtures) == manifest['fixture_count'] and set(ledger) == {f['id'] for f in fixtures}
    assert not {f['family'] for f in fixtures if f['split']=='development'} & {f['family'] for f in fixtures if f['split']=='holdout'}
    warm = snapshot(fixtures[0])
    for _ in range(20):
        verify_claims(warm)
    detail, metrics = {},{}
    for mode in (args.only,) if args.only else ('legacy','deterministic','mocked'):
        cases = []
        for f in fixtures:
            item = snapshot(f)
            clock = perf_counter_ns()
            if mode == 'legacy':
                answer,status,withheld,trace = legacy(item)
            else:
                result = verify_claims(item,ScriptedJudge(f['judge_script']) if mode == 'mocked' else None)
                answer,status,withheld,trace = result.final_answer,result.verification.status.value,result.withheld,result.trace
            cases.append(score(f,ledger[f['id']],item,answer,status,withheld,trace,perf_counter_ns()-clock,mode))
        detail[mode] = cases
        metrics[mode] = {s:aggregate([r for r in cases if s=='all' or r['split']==s],mode)
                         for s in ('all','development','holdout')}
    result = {'fixture_manifest':manifest,'metrics':metrics,'cases':detail,'groq_calls':0,
              'legacy_comparison':'Legacy rule evaluation without live Judge; aggregate answer output only.',
              'mocked_warning':'Scripted results exercise the contract, not real legal semantic accuracy.'}
    if args.a1_archive:
        result['a1_partial_projection'] = projected_archives(args.a1_archive)
    print(json.dumps(result,ensure_ascii=True,indent=2))


if __name__ == '__main__':
    main()
