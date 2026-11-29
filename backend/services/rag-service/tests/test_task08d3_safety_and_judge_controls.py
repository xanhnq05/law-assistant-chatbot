"""TASK08D3 offline preflight characterization tests & negative Judge controls (0 Groq calls)."""

import json
from unittest.mock import MagicMock

import pytest

from app.core.models import VerificationStatus
from app.rag import claim_verification as b7
from app.rag.claim_verification import verify_claims
from app.rag.verification_inputs import Evidence, Passage, VerificationInput
from app.rag.verification_rules import Verdict


FINE_168 = 'Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:'
SPEED_168 = 'Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h.'
DB_151_EXC = 'Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng, trừ xe quân sự, xe công an.'


def ev(index, text, *, doc_id='doc:168/2024/nđ-cp', doc_num='168/2024/nđ-cp', article='6', clause='5', point=None, applicability=None, passages=None):
    segs = passages or (Passage(f'p{index}', text, article, clause, point),)
    return Evidence(
        index=index, evidence_id=f'e{index}', document_id=doc_id, document_number=doc_num,
        passages=segs, applicability=applicability if applicability is not None else {'conclusion_allowed': True},
        provenance='UNVERIFIED',
    )


class ScriptedJudge:
    def __init__(self, fn):
        self.fn = fn
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        packet = json.loads(messages[1]['content'])
        out = self.fn(packet['claims'])
        return {'content': out if isinstance(out, str) else json.dumps({'claims': out})}


def test_concern_e_trailing_empty_heading_removed_after_selective_drop():
    answer = (
        '### 1. Mức phạt tiền\n\n'
        f'- {FINE_168} [1]\n'
        f'  - {SPEED_168}\n\n'
        '### 2. Chế tài bổ sung\n\n'
        'Người điều khiển xe còn bị trừ 4 điểm giấy phép lái xe. [1]'
    )
    source = ev(1, FINE_168, passages=(Passage('k5', FINE_168, '6', '5'), Passage('k5-pd', SPEED_168, '6', '5', 'đ')))
    out = verify_claims(VerificationInput('Mức phạt quá tốc độ 15 km/h?', answer, (source,)))
    assert out.verification.status == VerificationStatus.WARN
    assert '### 2. Chế tài bổ sung' not in out.final_answer
    assert 'trừ 4 điểm' not in out.final_answer
    assert '4.000.000 đồng đến 6.000.000 đồng' in out.final_answer


def test_concern_f_parent_condition_dropped_blocks_unqualified_child_survival():
    # Parent condition bullet has a wrong date (CONTRADICTED) -> child MUST NOT survive stripped of its governing condition!
    answer = (
        '- Nếu giấy phép cấp trước ngày 01/01/2020 theo quy định chuyển tiếp [1], thì:\n'
        '  - Cơ quan cấp lại giấy phép theo thủ tục mới [1].'
    )
    source = ev(
        1,
        'Nếu giấy phép cấp trước ngày 01/01/2025, cơ quan cấp lại giấy phép theo thủ tục mới.',
        doc_id='doc:151/2024/nđ-cp', doc_num='151/2024/nđ-cp', article='37', clause='1',
    )
    judge = ScriptedJudge(lambda items: [{
        'claim_id': c['claim_id'], 'status': 'SUPPORTED',
        'references': [{'evidence_id': 'e1', 'passage_id': 'p1', 'quotation': source.passages[0].text}],
        'reason': 'scripted', 'missing_conditions': [], 'missing_evidence': [],
    } for c in items])
    out = verify_claims(VerificationInput('Giấy phép có phải đổi không?', answer, (source,)), judge)
    assert 'Cơ quan cấp lại giấy phép theo thủ tục mới' not in out.final_answer
    assert out.withheld is True


def test_concern_f_revalidation_rejects_broken_prior_judge_evidence_binding(monkeypatch):
    # Claim 2 originally inherited [1] from Claim 1 and was approved by Judge on e1/p1.
    # If rendering drops Claim 1 so Claim 2 loses its [1] binding and reparses against a different passage e2/p2,
    # B7.5 revalidation MUST detect the broken evidence identity and trigger SAFE_FALLBACK!
    e1 = ev(1, 'Cơ quan lưu trữ hồ sơ hành chính theo quy định chung.', article='10', clause='1')
    e2 = ev(2, 'Bộ Xây dựng quản lý cơ sở dữ liệu đăng kiểm xe cơ giới.', doc_id='doc:184/2025/nđ-cp', doc_num='184/2025/nđ-cp', article='27', clause='3')
    # Claim 1 has wrong amount (dropped); Claim 2 is paraphrased and originally bound to e1 via paragraph end;
    # we simulate tampered _render_original leaving only Claim 2 whose re-linked candidates no longer contain e1/p1.
    c2_text = 'Bộ Xây dựng chịu trách nhiệm quản lý dữ liệu đăng kiểm.'
    answer = f'Cơ quan phạt 99 triệu đồng [1]. {c2_text}'
    judge = ScriptedJudge(lambda items: [{
        'claim_id': items[0]['claim_id'], 'status': 'SUPPORTED',
        'references': [{'evidence_id': 'e1', 'passage_id': 'p1', 'quotation': e1.passages[0].text}],
        'reason': 'scripted e1 binding', 'missing_conditions': [], 'missing_evidence': [],
    }])
    out = verify_claims(VerificationInput('Quản lý dữ liệu đăng kiểm?', answer, (e1, e2)), judge)
    assert out.trace['final_revalidation'] == 'SAFE_FALLBACK'
    assert out.withheld is True


@pytest.mark.parametrize('scenario', [
    'rate_limit_429',
    'timeout',
    'invalid_json',
    'invalid_ref',
    'missing_claim',
    'wrong_claim_id',
    'duplicate_claim_id',
    'unsupported_quote',
    'source_only_applied',
])
def test_offline_negative_judge_controls_never_pass_and_never_retry(scenario):
    paraphrase = 'Người lái ô tô vượt tốc độ quy định chịu khung phạt tiền từ 4 đến 6 triệu đồng [1].'
    source = ev(
        1, FINE_168,
        applicability={'conclusion_allowed': False} if scenario == 'source_only_applied' else {'conclusion_allowed': True},
    )
    if scenario == 'source_only_applied':
        # Source-only evidence must be caught deterministically and NEVER sent to Judge as applied proof
        runner = MagicMock()
        out = verify_claims(VerificationInput('Mức phạt?', paraphrase, (source,)), runner)
        runner.invoke.assert_not_called()
        assert out.verification.status != VerificationStatus.PASS
        assert out.trace['claims'][0]['reason'] == 'SOURCE_ONLY_APPLICABILITY'
        return

    def handler(items):
        cid = items[0]['claim_id']
        if scenario == 'rate_limit_429':
            err = RuntimeError('429'); err.status_code = 429; raise err
        if scenario == 'timeout':
            raise TimeoutError('8s timeout')
        if scenario == 'invalid_json':
            return '{"claims": [broken'
        if scenario == 'invalid_ref':
            return [{'claim_id': cid, 'status': 'SUPPORTED', 'references': [{'evidence_id': 'e99', 'passage_id': 'p99', 'quotation': FINE_168}], 'reason': 'bad ref', 'missing_conditions': [], 'missing_evidence': []}]
        if scenario == 'missing_claim':
            return []
        if scenario == 'wrong_claim_id':
            return [{'claim_id': 'C_WRONG', 'status': 'SUPPORTED', 'references': [{'evidence_id': 'e1', 'passage_id': 'p1', 'quotation': FINE_168}], 'reason': 'wrong id', 'missing_conditions': [], 'missing_evidence': []}]
        if scenario == 'duplicate_claim_id':
            row = {'claim_id': cid, 'status': 'SUPPORTED', 'references': [{'evidence_id': 'e1', 'passage_id': 'p1', 'quotation': FINE_168}], 'reason': 'dup', 'missing_conditions': [], 'missing_evidence': []}
            return [row, row]
        if scenario == 'unsupported_quote':
            return [{'claim_id': cid, 'status': 'SUPPORTED', 'references': [{'evidence_id': 'e1', 'passage_id': 'p1', 'quotation': 'Đoạn trích không tồn tại trong nguồn.'}], 'reason': 'fake quote', 'missing_conditions': [], 'missing_evidence': []}]
        raise AssertionError(scenario)

    judge = ScriptedJudge(handler)
    out = verify_claims(VerificationInput('Mức phạt?', paraphrase, (source,)), judge)
    assert judge.calls == 1
    assert out.trace['judge_calls'] == 1
    assert out.verification.status != VerificationStatus.PASS


def test_hard_deterministic_contradiction_cannot_be_overridden_by_judge():
    wrong = 'Người điều khiển xe bị phạt tiền 99.000.000 đồng [1].'
    source = ev(1, FINE_168, applicability={})
    judge = MagicMock()
    out = verify_claims(VerificationInput('Mức phạt?', wrong, (source,)), judge)
    judge.invoke.assert_not_called()
    assert out.trace['claims'][0]['verdict'] == Verdict.CONTRADICTED.value
    assert out.withheld is True
