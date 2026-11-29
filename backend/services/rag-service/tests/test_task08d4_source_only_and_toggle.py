"""TASK08D4 — SOURCE_ONLY Operative-Conduct Relevance Guard & B7 Feature Toggle Tests.

Covers:
1. SUP02 (speeding 12 km/h vs K3 + K3-Pp slow-left-lane exception mentioning 'chạy quá tốc độ'):
   Judge UNSUPPORTED/CONTRADICTED -> WITHHOLD (NEVER misleading SOURCE_ONLY with 800k-1M fine).
2. Bare penalty header ('Phạt tiền ... sau đây:') never surfaces alone in SOURCE_ONLY on rejected claim.
3. ADV01 (speeding 15 km/h vs overweight load 10-20%) -> WITHHOLD.
4. ADV02 (military priority vehicles vs all priority vehicles) -> valid RELEVANT_SOURCE_ONLY preserved.
5. VERIFICATION_ENABLED feature toggle:
   - Default/false -> DISABLED, zero Judge calls, B8 eligible.
   - True -> runs B7.1-B7.5; deterministic-resolvable -> zero Judge calls; semantic uncertainty -> <=1 Judge call;
     provider error -> fail-closed; ON->OFF->ON transitions cleanly; B8 respects existing status policy.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.models import VerificationStatus
from app.rag import orchestrator
from app.rag.claim_verification import verify_claims
from app.rag.verification_inputs import Evidence, Passage, VerificationInput


def _load_d3r_fixture(case_id: str) -> VerificationInput:
    root = Path(__file__).resolve().parents[4]
    rows = json.loads((root / 'evaluation/scripts/b7/fixtures/d3r_live/fixtures.json').read_bytes())
    row = next(r for r in rows if r['id'] == case_id)
    evs = tuple(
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
        evidence=evs,
        resolved_query=row.get('resolved_query') or row['question'],
    )


class _StaticJudge:
    def __init__(self, status: str, reason: str = 'Conduct mismatch', include_refs: bool = False):
        self.status = status
        self.reason = reason
        self.include_refs = include_refs
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        payload = json.loads(messages[1]['content'])
        claims_out = []
        for cl in payload['claims']:
            refs = []
            if self.include_refs and cl['passages']:
                p = cl['passages'][0]
                refs.append({'evidence_id': p['evidence_id'], 'passage_id': p['passage_id'], 'quotation': p['text']})
            claims_out.append({
                'claim_id': cl['claim_id'],
                'status': self.status,
                'references': refs,
                'reason': self.reason,
                'missing_conditions': [],
                'missing_evidence': [],
            })
        return {'content': json.dumps({'claims': claims_out}, ensure_ascii=False)}


@pytest.mark.parametrize('judge_status', ['UNSUPPORTED', 'CONTRADICTED'])
def test_sup02_exception_keyword_match_never_triggers_misleading_source_only(judge_status):
    req = _load_d3r_fixture('SUP02')
    judge = _StaticJudge(judge_status, 'Slow-lane rule does not apply to speeding 12 km/h', include_refs=(judge_status == 'CONTRADICTED'))
    decision = verify_claims(req, judge)
    assert judge.calls == 1
    assert decision.trace['judge_status'] == 'COMPLETED'
    assert decision.withheld is True
    assert decision.trace['action'] == 'WITHHOLD'
    assert decision.trace['outcome_class'] == 'WITHHELD_OR_UNHELPFUL'
    assert '800.000' not in decision.final_answer
    assert 'tốc độ thấp hơn' not in decision.final_answer


def test_bare_penalty_header_never_surfaces_alone_in_source_only():
    ev = Evidence(
        index=1,
        evidence_id='E168-6-3',
        document_id='doc:168/2024/nđ-cp',
        document_number='168/2024/nđ-cp',
        passages=(
            Passage(
                node_id='D168-2024-ND-CP-A-6-K3',
                text='Phạt tiền từ 800.000 đồng đến 1.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:',
                article='6',
                clause='3',
                point=None,
            ),
        ),
        applicability={'conclusion_allowed': True},
    )
    req = VerificationInput(
        question='Người điều khiển xe vượt đèn đỏ bị phạt tiền bao nhiêu?',
        answer='Hành vi vượt đèn đỏ bị phạt tiền từ 800.000 đồng đến 1.000.000 đồng [1].',
        evidence=(ev,),
    )
    decision = verify_claims(req, _StaticJudge('UNSUPPORTED', 'No conduct point matches red light'))
    assert decision.withheld is True
    assert decision.trace['action'] == 'WITHHOLD'
    assert '800.000' not in decision.final_answer


def test_adv01_overweight_load_still_withheld_for_speeding_question():
    req = _load_d3r_fixture('ADV01')
    decision = verify_claims(req, _StaticJudge('CONTRADICTED', 'Weight vs speed', include_refs=True))
    assert decision.withheld is True
    assert decision.trace['action'] == 'WITHHOLD'


def test_adv02_valid_relevant_source_only_preserved():
    req = _load_d3r_fixture('ADV02')
    decision = verify_claims(req, _StaticJudge('UNSUPPORTED', 'Applies only to military vehicles', include_refs=False))
    assert decision.withheld is False
    assert decision.trace['action'] == 'SOURCE_ONLY'
    assert decision.trace['outcome_class'] == 'RELEVANT_SOURCE_ONLY'
    assert 'quân đội' in decision.final_answer
    assert 'cứu thương' not in decision.final_answer


def test_verification_enabled_env_toggle_contract(monkeypatch):
    monkeypatch.setenv('VERIFICATION_ENABLED', 'false')
    assert orchestrator._is_verification_enabled() is False
    monkeypatch.setenv('VERIFICATION_ENABLED', 'true')
    assert orchestrator._is_verification_enabled() is True
    monkeypatch.setenv('VERIFICATION_ENABLED', ' TRUE ')
    assert orchestrator._is_verification_enabled() is True
    monkeypatch.setenv('VERIFICATION_ENABLED', '0')
    assert orchestrator._is_verification_enabled() is False


def test_pipeline_b7_toggle_off_on_off_and_judge_and_b8_policy(monkeypatch):
    """Validates toggle requirements 1-7 and 10 offline via production run_pipeline()."""
    from tests.b2_b5_test._support import make_block

    passage_text = (
        'Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm.'
    )
    block = make_block(1, document='D168-2024-ND-CP', score=0.95)
    block.update(
        text_source='neo4j',
        clause_points=[],
        clause_text=passage_text,
        context_block=f'Nghị định 168/2024/NĐ-CP · {passage_text}',
        law_title='Nghị định 168/2024/NĐ-CP',
        law_number='168/2024/NĐ-CP',
        law_status='active',
        law_date_effective='2025-01-01',
    )

    b6_answer_box = {'text': f'{passage_text} [1]'}
    judge_calls = {'count': 0, 'mode': 'ok'}
    b8_calls = {'count': 0}

    class _FakeJudge:
        def invoke(self, messages):
            judge_calls['count'] += 1
            if judge_calls['mode'] == 'error':
                raise RuntimeError('provider error')
            payload = json.loads(messages[1]['content'])
            return {
                'content': json.dumps({
                    'claims': [{
                        'claim_id': payload['claims'][0]['claim_id'],
                        'status': 'SUPPORTED',
                        'references': [{
                            'evidence_id': payload['claims'][0]['passages'][0]['evidence_id'],
                            'passage_id': payload['claims'][0]['passages'][0]['passage_id'],
                            'quotation': passage_text,
                        }],
                        'reason': 'Exact match',
                        'missing_conditions': [],
                        'missing_evidence': [],
                    }]
                }, ensure_ascii=False)
            }

    class _FakeB8:
        def invoke(self, messages):
            b8_calls['count'] += 1
            return SimpleNamespace(content='{"followups": [{"question": "Thời hạn sử dụng kết quả ghi hình là bao lâu?", "type": "explore"}]}')

    class _FakeB6:
        def invoke(self, messages):
            return SimpleNamespace(content=b6_answer_box['text'])

    engine = MagicMock()
    engine.get_cleaner_llm.return_value = MagicMock()
    engine.get_llm.return_value = _FakeB6()
    engine.get_verifier_llm.return_value = _FakeJudge()
    engine.get_followup_llm.return_value = _FakeB8()

    fake_mem = MagicMock()
    fake_mem.stats.return_value = {}
    fake_mem.get_history_for_query.return_value = []
    fake_mem.get_context_summary.return_value = ''
    monkeypatch.setattr(orchestrator, 'get_memory', lambda: fake_mem)
    monkeypatch.setattr(orchestrator, 'step_clean_query', lambda *a, **kw: {
        'cleaned_query': 'thời hiệu xử phạt giao thông',
        'resolved_query': 'Thời hiệu xử phạt hành chính về trật tự an toàn giao thông là bao lâu?',
        'intent': 'rule_lookup',
        'history_dependent': False,
        'retrieval_policy': {'intensity': 'default', 'expansion': 'none', 'filters': {}},
    })
    monkeypatch.setattr(orchestrator, 'step_embed_cleaned_query', lambda *a, **kw: [0.1] * 384)
    monkeypatch.setattr(orchestrator, 'step_retrieve_hybrid', lambda **kw: [block])
    monkeypatch.setattr(orchestrator, 'step_generate_followups', lambda **kw: (
        [] if kw['verification'].status not in (VerificationStatus.PASS, VerificationStatus.DISABLED, VerificationStatus.SKIPPED)
        else (b8_calls.__setitem__('count', b8_calls['count'] + 1) or [{'question': 'Follow-up hợp lệ?', 'type': 'explore'}])
    ))

    # 1. B7 OFF -> DISABLED, 0 Judge calls, B8 eligible
    monkeypatch.setenv('VERIFICATION_ENABLED', 'false')
    r_off = orchestrator.run_pipeline(engine, 'Thời hiệu xử phạt là bao lâu?', verify=True, generate_followups=True)
    assert r_off.verification.status == VerificationStatus.DISABLED
    assert judge_calls['count'] == 0
    assert b8_calls['count'] == 1

    # 2 & 3. B7 ON + deterministic-resolvable exact quote -> PASS, 0 Judge calls, B8 eligible
    monkeypatch.setenv('VERIFICATION_ENABLED', 'true')
    r_det = orchestrator.run_pipeline(engine, 'Thời hiệu xử phạt là bao lâu?', verify=True, generate_followups=True)
    assert r_det.verification.status == VerificationStatus.PASS
    assert judge_calls['count'] == 0
    assert b8_calls['count'] == 2

    # 4. B7 ON + semantic paraphrase -> <=1 Judge call, PASS, B8 eligible
    b6_answer_box['text'] = 'Cơ quan chức năng có thời hiệu xử phạt vi phạm giao thông đường bộ là 01 năm [1].'
    r_sem = orchestrator.run_pipeline(engine, 'Thời hiệu xử phạt là bao lâu?', verify=True, generate_followups=True)
    assert r_sem.verification.status == VerificationStatus.PASS
    assert judge_calls['count'] == 1
    assert b8_calls['count'] == 3

    # 5. B7 ON + provider error -> FAIL closed, B8 skipped per policy
    judge_calls['mode'] = 'error'
    r_err = orchestrator.run_pipeline(engine, 'Thời hiệu xử phạt là bao lâu?', verify=True, generate_followups=True)
    assert r_err.verification.status == VerificationStatus.FAIL
    assert judge_calls['count'] == 2
    assert b8_calls['count'] == 3  # B8 skipped on FAIL

    # 6. B7 ON -> OFF restores baseline DISABLED & 0 new Judge calls
    monkeypatch.setenv('VERIFICATION_ENABLED', 'false')
    r_off2 = orchestrator.run_pipeline(engine, 'Thời hiệu xử phạt là bao lâu?', verify=True, generate_followups=True)
    assert r_off2.verification.status == VerificationStatus.DISABLED
    assert judge_calls['count'] == 2
    assert b8_calls['count'] == 4

    # 7. B7 OFF -> ON activates B7 again
    judge_calls['mode'] = 'ok'
    monkeypatch.setenv('VERIFICATION_ENABLED', 'true')
    r_on2 = orchestrator.run_pipeline(engine, 'Thời hiệu xử phạt là bao lâu?', verify=True, generate_followups=True)
    assert r_on2.verification.status == VerificationStatus.PASS
    assert judge_calls['count'] == 3
    assert b8_calls['count'] == 5
