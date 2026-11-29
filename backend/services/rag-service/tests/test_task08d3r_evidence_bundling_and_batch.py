"""TASK08D3R mandatory offline tests: hierarchical evidence bundling (14 checks),
complete batch response contract, validated citation rendering, and source-only fallback."""

import json
from pathlib import Path
from types import SimpleNamespace

from app.core.models import VerificationStatus
from app.rag.claim_verification import Action, OutcomeClass, SOURCE_NOTICE, verify_claims
from app.rag.schemas.legal_context import EvidenceItem, StableId
from app.rag.verification_inputs import (
    Evidence,
    Passage,
    VerificationInput,
    extract_claims,
    from_context,
    link_evidence,
    select_candidates,
)
from app.rag.verification_rules import Verdict


K5 = Passage('D168-2024-ND-CP-A-6-K5', 'Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:', '6', '5', None)
K5_PD = Passage('D168-2024-ND-CP-A-6-K5-Pđ', 'Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h.', '6', '5', 'đ')
K5_PA = Passage('D168-2024-ND-CP-A-6-K5-Pa', 'Điều khiển xe đi ngược chiều của đường một chiều.', '6', '5', 'a')
K5_PB = Passage('D168-2024-ND-CP-A-6-K5-Pb', 'Không chấp hành hiệu lệnh của đèn tín hiệu giao thông.', '6', '5', 'b')
K5_PE = Passage('D168-2024-ND-CP-A-6-K5-Pe', 'Trừ trường hợp xe ưu tiên đang đi làm nhiệm vụ khẩn cấp chạy quá tốc độ quy định.', '6', '5', 'e')
K7 = Passage('D168-2024-ND-CP-A-6-K7', 'Phạt tiền từ 12.000.000 đồng đến 14.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:', '6', '7', None)
K7_PA = Passage('D168-2024-ND-CP-A-6-K7-Pa', 'Điều khiển xe chạy quá tốc độ quy định trên 35 km/h.', '6', '7', 'a')


class CapturingJudge:
    def __init__(self, handler=None):
        self.handler = handler
        self.raw_messages = []
        self.packets = []

    def invoke(self, messages):
        self.raw_messages.append(messages)
        packet = json.loads(messages[1]['content'])
        self.packets.append(packet)
        if self.handler is None:
            rows = [{
                'claim_id': c['claim_id'],
                'status': 'SUPPORTED',
                'references': [{'evidence_id': p['evidence_id'], 'passage_id': p['passage_id'], 'quotation': p['text']} for p in c['passages'][:2]],
                'reason': 'scripted full bundle support',
                'missing_conditions': [],
                'missing_evidence': [],
            } for c in packet['claims']]
            return {'content': json.dumps({'claims': rows})}
        out = self.handler(packet)
        return {'content': out if isinstance(out, str) else json.dumps({'claims': out})}


def make_ev(index, eid, passages, *, doc_id='doc:168/2024/nđ-cp', doc_num='168/2024/nđ-cp', revision=None, applicability=None):
    return Evidence(
        index=index, evidence_id=eid, document_id=doc_id, document_number=doc_num,
        passages=tuple(passages), applicability=applicability if applicability is not None else {'conclusion_allowed': True},
        provenance='UNVERIFIED', revision=revision,
    )


def _load_d3_fixture(fid):
    p = Path(__file__).resolve().parents[4] / 'evaluation/scripts/b7/fixtures/d3_live/fixtures.json'
    rows = json.loads(p.read_bytes())
    row = next(r for r in rows if r['id'] == fid)
    evs = tuple(
        Evidence(
            e['index'], e['evidence_id'], e['document_id'], e['document_number'],
            tuple(Passage(**pg) for pg in e['passages']),
            e.get('applicability') or {}, e.get('provenance') or 'UNKNOWN',
        ) for e in row['evidence']
    )
    return VerificationInput(
        row['question'], row['answer'], evs, row.get('resolved_query') or row['question'],
        tuple(row.get('confirmed_facts') or ()), tuple(row.get('blocking_facts') or ()),
        row.get('as_of'), row.get('coverage') or {}, row.get('receipt_known', True),
    )


# 1. Parent selected -> relevant child automatically included in serialized Judge message
def test_01_parent_selected_includes_relevant_child_in_judge_packet():
    req = VerificationInput(
        'Mức phạt tiền chạy quá tốc độ 15 km/h?',
        'Người điều khiển xe chịu khung phạt từ 4 triệu đến 6 triệu đồng khi chạy vượt giới hạn tốc độ 10 đến 20 km/h.',
        (make_ev(1, 'E168-6-5', [K5, K5_PD]),),
    )
    judge = CapturingJudge()
    out = verify_claims(req, judge)
    assert out.verification.status == VerificationStatus.PASS
    pids = [p['passage_id'] for p in judge.packets[0]['claims'][0]['passages']]
    assert K5.node_id in pids and K5_PD.node_id in pids


# 2. Child selected -> parent automatically included in serialized Judge message
def test_02_child_selected_includes_parent_in_judge_packet():
    req = VerificationInput(
        'Hành vi chạy quá tốc độ 12 km/h bị xử lý thế nào?',
        'Lái xe vượt tốc độ từ 10 km/h đến 20 km/h thuộc mức phạt quy định tại khoản 5.',
        (make_ev(1, 'E168-6-5', [K5, K5_PD]),),
    )
    judge = CapturingJudge()
    verify_claims(req, judge)
    pids = [p['passage_id'] for p in judge.packets[0]['claims'][0]['passages']]
    assert K5.node_id in pids and K5_PD.node_id in pids


# 3. Multiple child points -> ONLY relevant child point(s) selected, unrelated points excluded
def test_03_multiple_child_points_selects_only_relevant_ones():
    req = VerificationInput(
        'Mức phạt chạy quá tốc độ 15 km/h?',
        'Người lái vượt quá tốc độ 15 km/h bị phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng.',
        (make_ev(1, 'E168-6-5', [K5, K5_PA, K5_PB, K5_PD]),),
    )
    judge = CapturingJudge()
    verify_claims(req, judge)
    pids = [p['passage_id'] for p in judge.packets[0]['claims'][0]['passages']]
    assert K5.node_id in pids and K5_PD.node_id in pids
    assert K5_PA.node_id not in pids and K5_PB.node_id not in pids


# 4. Same monetary amount but different conduct (ADV01)
def test_04_same_amount_different_conduct_stays_judgeable_and_rejectable():
    req = _load_d3_fixture('ADV01')
    judge = CapturingJudge(lambda pkt: [{
        'claim_id': pkt['claims'][0]['claim_id'],
        'status': 'UNSUPPORTED',
        'references': [],
        'reason': 'overweight load, not speeding',
        'missing_conditions': ['quá tốc độ 15 km/h'],
        'missing_evidence': ['speeding fine provision'],
    }])
    out = verify_claims(req, judge)
    assert out.withheld is True
    assert judge.packets[0]['claims'][0]['passages'][0]['passage_id'] == 'D168-2024-ND-CP-A-34-K2'


# 5. Wrong vehicle group is blocked deterministically / never falsely supported
def test_05_wrong_vehicle_group_contradicted():
    moto_ev = make_ev(1, 'E-MOTO', [Passage('p1', 'Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe mô tô chạy quá tốc độ.', '7', '5')])
    req = VerificationInput(
        'Mức phạt xe ô tô chạy quá tốc độ?',
        'Người điều khiển xe ô tô chạy quá tốc độ bị phạt từ 4.000.000 đồng đến 6.000.000 đồng [1].',
        (moto_ev,),
        vehicle_groups=('ô tô',),
    )
    judge = CapturingJudge()
    out = verify_claims(req, judge)
    assert not judge.packets
    assert out.trace['claims'][0]['verdict'] == Verdict.CONTRADICTED.value


# 6. Cross-clause amount/conduct mixing blocked (clause 5 amount never bundled with clause 7 conduct!)
def test_06_cross_clause_amount_conduct_mixing_blocked():
    mixed_ev = make_ev(1, 'E168-MIX', [K5, K7_PA])  # K5 is clause 5; K7_PA is clause 7!
    req = VerificationInput(
        'Mức phạt?',
        'Người lái vượt quá tốc độ trên 35 km/h bị phạt 4.000.000 đồng đến 6.000.000 đồng.',
        (mixed_ev,),
    )
    claim = extract_claims(req.answer)[0]
    cands = select_candidates(claim, req, max_passages=1)
    # Neither K5 nor K7_PA was merged into a cross-clause bundle
    assert len(cands) == 1
    assert {p.clause for _, p in cands} in ({'5'}, {'7'})


# 7. Cross-document bundling blocked
def test_07_cross_document_bundling_blocked():
    e1 = make_ev(1, 'E-DOC1', [K5], doc_id='doc:168/2024/nđ-cp', doc_num='168/2024/nđ-cp')
    e2 = make_ev(2, 'E-DOC2', [Passage('other-pd', K5_PD.text, '6', '5', 'đ')], doc_id='doc:999/2025/nđ-cp', doc_num='999/2025/nđ-cp')
    req = VerificationInput(
        'Mức phạt theo Nghị định 168/2024/NĐ-CP?',
        'Theo Nghị định 168/2024/NĐ-CP, người lái chạy quá tốc độ 15 km/h bị phạt 4-6 triệu đồng.',
        (e1, e2),
    )
    claim = extract_claims(req.answer)[0]
    cands = select_candidates(claim, req)
    assert all(ev_i.document_id == 'doc:168/2024/nđ-cp' for ev_i, _ in cands)
    assert not any(p.node_id == 'other-pd' for _, p in cands)


# 8. Missing child metadata remains unknown — no synthetic hierarchy inferred from node_id strings!
def test_08_missing_metadata_not_inferred_from_node_id():
    p_parent = Passage('D168-2024-ND-CP-A-6-K5', K5.text, article=None, clause=None, point=None)
    p_child = Passage('D168-2024-ND-CP-A-6-K5-Pđ', K5_PD.text, article=None, clause=None, point=None)
    req = VerificationInput(
        'Mức phạt?',
        'Người lái chịu khung phạt 4 triệu đến 6 triệu đồng theo quy định.',
        (make_ev(1, 'E-NOMETA', [p_parent, p_child]),),
    )
    claim = extract_claims(req.answer)[0]
    cands = select_candidates(claim, req)
    # Without article/clause metadata, selecting parent does NOT synthetically infer child from node_id string!
    assert [p.node_id for _, p in cands] == ['D168-2024-ND-CP-A-6-K5']


# 9. Required exception preserved in bundle
def test_09_required_exception_preserved_in_bundle():
    req = VerificationInput(
        'Mức phạt quá tốc độ 15 km/h và ngoại lệ xe ưu tiên?',
        'Người lái xe chạy quá tốc độ 15 km/h bị phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng, trừ xe ưu tiên.',
        (make_ev(1, 'E168-6-5', [K5, K5_PA, K5_PD, K5_PE]),),
    )
    judge = CapturingJudge()
    verify_claims(req, judge)
    pids = [p['passage_id'] for p in judge.packets[0]['claims'][0]['passages']]
    assert K5.node_id in pids and K5_PD.node_id in pids and K5_PE.node_id in pids
    assert K5_PA.node_id not in pids


# 10. Budget overflow cannot silently split mandatory parent-child bundle
def test_10_budget_overflow_never_splits_mandatory_bundle():
    req = VerificationInput(
        'Mức phạt quá tốc độ 15 km/h?',
        'Người lái vượt quá tốc độ 15 km/h bị phạt từ 4 triệu đến 6 triệu đồng.',
        (make_ev(1, 'E168-6-5', [K5, K5_PD]),),
    )
    claim = extract_claims(req.answer)[0]
    # max_passages=1 cannot fit mandatory 2-passage bundle (K5 + K5_PD) -> returns empty rather than parent-only stub!
    assert select_candidates(claim, req, max_passages=1) == ()

    # And in run_judge: tight max_user_chars defers entire claim atomically instead of stripping K5_PD
    judge = CapturingJudge()
    out = verify_claims(req, judge, max_user_chars=400)
    assert out.trace['judge_status'] == 'BUDGET_EXHAUSTED'
    assert len(out.trace['judge_deferred']) == 1
    assert not judge.packets


# 11. N17 main claim serialized Judge packet contains BOTH K5 and K5-Pđ
def test_11_n17_main_claim_serialized_judge_packet_has_k5_and_k5_pd():
    req = _load_d3_fixture('N17')
    judge = CapturingJudge()
    out = verify_claims(req, judge)
    assert out.verification.status == VerificationStatus.PASS
    pkt = judge.packets[0]
    assert pkt['claim_count'] == 2 and len(pkt['expected_claim_ids']) == 2
    main_entry = next(c for c in pkt['claims'] if '4 triệu đến 6 triệu' in c['text'])
    pids = [p['passage_id'] for p in main_entry['passages']]
    assert 'D168-2024-ND-CP-A-6-K5' in pids and 'D168-2024-ND-CP-A-6-K5-Pđ' in pids
    # Validated citation [1] attached to uncited CANDIDATE main conclusion!
    assert '[1]' in out.final_answer


# 12 & 13. ADV04 claim 1 has BOTH K5 & K5-Pđ; claim 2 does NOT acquire unrelated K5/K3 as proof
def test_12_and_13_adv04_packets_and_selective_correction():
    req = _load_d3_fixture('ADV04')

    def mock_adv04(pkt):
        rows = []
        for c in pkt['claims']:
            if '15 km/h' in c['text']:
                rows.append({
                    'claim_id': c['claim_id'], 'status': 'SUPPORTED',
                    'references': [
                        {'evidence_id': 'E168-6-5', 'passage_id': 'D168-2024-ND-CP-A-6-K5', 'quotation': K5.text},
                        {'evidence_id': 'E168-6-5', 'passage_id': 'D168-2024-ND-CP-A-6-K5-Pđ', 'quotation': K5_PD.text},
                    ],
                    'reason': '15 km/h is within 10-20 km/h -> 4-6M VND',
                    'missing_conditions': [], 'missing_evidence': [],
                })
            else:
                rows.append({
                    'claim_id': c['claim_id'], 'status': 'CONTRADICTED',
                    'references': [
                        {'evidence_id': 'E168-6-7', 'passage_id': 'D168-2024-ND-CP-A-6-K7', 'quotation': K7.text},
                        {'evidence_id': 'E168-6-7', 'passage_id': 'D168-2024-ND-CP-A-6-K7-Pa', 'quotation': K7_PA.text},
                    ],
                    'reason': '25 km/h does not match >35 km/h bracket',
                    'missing_conditions': [], 'missing_evidence': [],
                })
        return rows

    judge = CapturingJudge(mock_adv04)
    out = verify_claims(req, judge)
    pkt = judge.packets[0]
    c1 = next(c for c in pkt['claims'] if '15 km/h' in c['text'])
    c2 = next(c for c in pkt['claims'] if '25 km/h' in c['text'])
    c1_pids = [p['passage_id'] for p in c1['passages']]
    c2_pids = [p['passage_id'] for p in c2['passages']]
    assert 'D168-2024-ND-CP-A-6-K5' in c1_pids and 'D168-2024-ND-CP-A-6-K5-Pđ' in c1_pids
    assert set(c2_pids) == {'D168-2024-ND-CP-A-6-K7', 'D168-2024-ND-CP-A-6-K7-Pa'}
    assert 'D168-2024-ND-CP-A-6-K5' not in c2_pids and 'D168-2024-ND-CP-A-6-K3' not in c2_pids
    # Selective correction retains 15 km/h with validated [1], drops 25 km/h [3], passes revalidation!
    assert out.verification.status == VerificationStatus.WARN
    assert out.trace['outcome_class'] == OutcomeClass.USEFUL_PARTIAL_ANSWER.value
    assert out.trace['final_revalidation'] == 'PASS'
    assert '15 km/h' in out.final_answer and '[1]' in out.final_answer
    assert '25 km/h' not in out.final_answer and '[3]' not in out.final_answer


# 14. Excluded B6 evidence cannot enter any bundle or Judge packet
def test_14_excluded_b6_evidence_cannot_enter_bundle():
    admitted = EvidenceItem(
        evidence_id='E1', stable_id=StableId(document_id='doc:168/2024/nđ-cp', clause_id=K5.node_id),
        metadata={'law_document_number': '168/2024/NĐ-CP', 'article_number': '6', 'clause_number': '5', 'applicability': {'conclusion_allowed': True}},
        context_block=K5.text,
    )
    excluded = EvidenceItem(
        evidence_id='E2', stable_id=StableId(document_id='doc:168/2024/nđ-cp', point_id=K5_PD.node_id),
        metadata={'law_document_number': '168/2024/NĐ-CP', 'article_number': '6', 'clause_number': '5', 'point_number': 'đ', 'applicability': {'conclusion_allowed': True}},
        context_block=K5_PD.text,
    )
    ctx = SimpleNamespace(
        evidence=[admitted, excluded],
        stats={'b6_admission': {'invoked': True, 'items': [
            {'evidence_id': 'E1', 'citation_index': 1, 'state': 'full', 'sent': True, 'text': K5.text,
             'legal_segments': [{'node_id': K5.node_id, 'text': K5.text}]},
            {'evidence_id': 'E2', 'citation_index': 2, 'state': 'omitted', 'sent': False, 'text': '',
             'legal_segments': [{'node_id': K5_PD.node_id, 'text': K5_PD.text}]},
        ]}},
    )
    prepared = from_context('Mức phạt quá tốc độ 15 km/h?', 'Người lái chạy quá tốc độ 15 km/h bị phạt 4-6 triệu đồng.', ctx)
    assert [e.evidence_id for e in prepared.evidence] == ['E1']
    judge = CapturingJudge()
    verify_claims(prepared, judge)
    all_pids = [p['passage_id'] for c in judge.packets[0]['claims'] for p in c['passages']]
    assert K5_PD.node_id not in all_pids


# 15. Complete batch contract + missing claim detection + N04 citation attachment + ADV02/ADV03 source-only
def test_15_batch_completeness_citation_attachment_and_source_only():
    # N04: Claim 2 (CANDIDATE) gets validated rendered [2] attached and passes B7.5 revalidation!
    n04 = _load_d3_fixture('N04')
    n04_judge = CapturingJudge()
    n04_out = verify_claims(n04, n04_judge)
    assert n04_out.verification.status == VerificationStatus.PASS
    assert n04_out.trace['final_revalidation'] == 'PASS'
    assert '[1]' in n04_out.final_answer and '[2]' in n04_out.final_answer
    assert len(n04_out.trace['attached_citations']) == 1

    # Omitted claim in multi-claim batch -> PARTIAL + missing_claim_ids recorded + zero retry + never PASS
    partial_judge = CapturingJudge(lambda pkt: [{
        'claim_id': pkt['claims'][0]['claim_id'], 'status': 'SUPPORTED',
        'references': [{'evidence_id': pkt['claims'][0]['passages'][0]['evidence_id'],
                        'passage_id': pkt['claims'][0]['passages'][0]['passage_id'],
                        'quotation': pkt['claims'][0]['passages'][0]['text']}],
        'reason': 'only first returned', 'missing_conditions': [], 'missing_evidence': [],
    }])
    p_out = verify_claims(n04, partial_judge)
    assert p_out.trace['judge_status'] == 'PARTIAL'
    assert p_out.trace['judge_contract_category'] == 'PARTIAL'
    assert len(p_out.trace['judge_missing_ids']) == 1
    assert p_out.trace['judge_calls'] == 1
    assert p_out.verification.status != VerificationStatus.PASS

    # ADV02 rejected by Judge -> relevant operative passage surfaced via SOURCE_ONLY (clear limitation)
    adv02 = _load_d3_fixture('ADV02')
    adv02_judge = CapturingJudge(lambda pkt: [{
        'claim_id': pkt['claims'][0]['claim_id'], 'status': 'UNSUPPORTED', 'references': [],
        'reason': 'only military vehicles', 'missing_conditions': [], 'missing_evidence': [],
    }])
    adv02_out = verify_claims(adv02, adv02_judge)
    assert adv02_out.trace['outcome_class'] == OutcomeClass.RELEVANT_SOURCE_ONLY.value
    assert SOURCE_NOTICE in adv02_out.final_answer
    assert 'quân đội' in adv02_out.final_answer
    assert 'cứu thương' not in adv02_out.final_answer
