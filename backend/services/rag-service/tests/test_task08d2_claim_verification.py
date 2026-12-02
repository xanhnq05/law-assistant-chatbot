"""Offline contracts for B7's production path and final-answer handoff."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.verification_settings import VerificationSettings
from app.core.models import VerificationStatus
from app.rag.claim_verification import verify_claims
from app.rag.schemas.legal_context import EvidenceItem, StableId
from app.rag.verification_inputs import Evidence, Passage, VerificationInput, extract_claims, from_context
from app.rag.verification_rules import Verdict, assess_claim, money


GOOD = 'Cơ quan tiếp nhận hồ sơ tại bộ phận một cửa.'
FINE = 'Người điều khiển bị phạt từ 2 đến 4 triệu đồng.'
PARAPHRASE = 'Văn bản giao cho cơ quan thẩm quyền tiếp nhận hồ sơ [1].'


def evidence(text=GOOD, index=1, *, clause='1', point='a', doc='101/2025/nđ-cp', applicability=None):
    return Evidence(index, f'e{index}', 'document/' + doc, doc,
                    (Passage(f'p{index}', text, '5', clause, point),), applicability or {}, 'UNVERIFIED')


def request(answer, *sources, **kwargs):
    return VerificationInput('Nội dung văn bản là gì?', answer, sources or (evidence(),), **kwargs)


def claim(result):
    return result.trace['claims'][0]


def reply(entry, status='SUPPORTED', **overrides):
    passage = entry['passages'][0]
    row = {'claim_id': entry['claim_id'], 'status': status, 'references': [
        {'evidence_id': passage['evidence_id'], 'passage_id': passage['passage_id'], 'quotation': passage['text']}],
        'reason': 'scripted verification', 'missing_conditions': [], 'missing_evidence': []}
    return {**row, **overrides}


class Script:
    def __init__(self, script):
        self.script = script
        self.packets = []

    def invoke(self, messages):
        packet = json.loads(messages[1]['content'])
        self.packets.append(packet)
        answer = self.script(packet['claims'])
        return {'content': answer if isinstance(answer, str) else json.dumps({'claims': answer})}


def test_extracts_spans_and_preserves_negation_conditions_and_numeric_only_markers():
    answer = '# Phạm vi\n\nKhông áp dụng nếu giấy đã thu hồi.\n[2]\n\nDo đó, chỉ khi có quyết định mới làm thủ tục [1].'
    heading, first, second = extract_claims(answer)
    assert not heading.material and first.material
    assert answer[first.start:first.end] == first.text
    assert first.citations == (2,) and 'nếu' in first.conditions
    assert second.dependencies == (first.id,)
    assert extract_claims(answer) == (heading, first, second)


@pytest.mark.parametrize(('text','source','code'), [
    ('Theo văn bản 1101/2025/NĐ-CP: '+GOOD+' [1]', evidence(), 'DOCUMENT_IDENTITY_MISMATCH'),
    ('Theo Điều 5 khoản 3: '+GOOD+' [1]', evidence(clause=None), 'PROVISION_IDENTITY_UNKNOWN'),
    ('Theo Điều 5 khoản 3: '+GOOD+' [1]', evidence(), 'PROVISION_IDENTITY_MISMATCH'),
    ('Theo Điều 5 khoản 1 điểm b: '+GOOD+' [1]', evidence(), 'PROVISION_IDENTITY_MISMATCH'),
    (GOOD+' 【9】', evidence(), 'CITATION_NOT_ADMITTED'),
    ('Người điều khiển bị trừ 9 điểm [1].', evidence('Người điều khiển bị trừ 2 điểm.'), 'POINTS_MISMATCH'),
    ('Người điều khiển bị trừ từ 3 đến 6 điểm [1].', evidence('Người điều khiển bị trừ 2 điểm.'), 'POINTS_MISMATCH'),
    ('Có thể kèm theo tịch thu phương tiện [1].', evidence(FINE), 'SANCTION_WITHOUT_SUPPORT'),
    ('Thời hạn là 10 ngày kể từ ghi hình [1].', evidence('Thời hạn là 10 ngày kể từ vi phạm.'), 'DEADLINE_ANCHOR_MISMATCH'),
    ('Cơ quan phải thu hồi giấy phép [1].', evidence('Chỉ khi có quyết định, cơ quan phải thu hồi giấy phép.'), 'APPLICABILITY_CONDITION_OMITTED'),
    ('Văn bản 101/2025/NĐ-CP bãi bỏ toàn bộ văn bản 103/2025/NĐ-CP [1].',
     evidence('Văn bản 101/2025/NĐ-CP bãi bỏ khoản 2 của văn bản 103/2025/NĐ-CP.'), 'REPEAL_SCOPE_MISMATCH'),
])
def test_deterministic_regression_targets(text, source, code):
    result = verify_claims(request(text, source))
    assert claim(result)['reason'] == code
    assert result.verification.status != VerificationStatus.PASS
    assert text not in result.final_answer


def test_range_requires_same_passage_and_handles_unicode_dash():
    assert money('phạt 2-4 triệu đồng') == {(2_000_000, 4_000_000)}
    answer = 'Người điều khiển bị phạt từ 2‑8 triệu đồng [1][2].'
    result = verify_claims(request(answer, evidence(FINE), evidence('Chủ xe bị phạt từ 6 đến 8 triệu đồng.', 2)))
    assert claim(result)['reason'] == 'AMOUNT_RANGE_NOT_IN_ONE_PASSAGE'


def test_numeric_only_supported_citation_and_unverified_provenance():
    result = verify_claims(request(GOOD+' [1]'))
    assert result.verification.status == VerificationStatus.PASS
    assert result.final_answer == GOOD+' [1]'
    assert claim(result)['support'][0]['source_provenance'] == 'UNVERIFIED'


def test_multi_document_provisions_cannot_be_swapped_across_citations():
    first = evidence(doc='101/2025/nđ-cp')
    second = evidence(index=2, doc='102/2025/nđ-cp')
    second = replace(second, passages=(replace(second.passages[0], article='6'),))
    answer = 'Văn bản 101/2025/NĐ-CP Điều 6 và văn bản 102/2025/NĐ-CP Điều 5 có cùng thủ tục [1][2].'
    judge = MagicMock()
    result = verify_claims(request(answer,first,second), judge)
    assert claim(result)['reason'] == 'MULTI_DOCUMENT_PROVISION_UNCONFIRMED'
    assert result.verification.status != VerificationStatus.PASS
    judge.invoke.assert_not_called()


def test_receipt_only_even_when_unadmitted_evidence_is_present():
    item = EvidenceItem(evidence_id='e1', stable_id=StableId(document_id='doc', clause_id='n'),
                        metadata={'law_document_number':'101/2025/NĐ-CP','article_number':'5','clause_number':'1'},
                        context_block=GOOD)
    denied = item.model_copy(update={'evidence_id':'e2'})
    context = SimpleNamespace(evidence=[item, denied], stats={'b6_admission':{'invoked':True,'items':[
        {'evidence_id':'e1','citation_index':1,'state':'full','sent':True,'text':GOOD,
         'legal_segments':[{'node_id':'n','text':GOOD},{'node_id':'n2','text':'Never sent.'}]},
        {'evidence_id':'e2','citation_index':2,'state':'full','sent':False,'text':GOOD,'legal_segments':[]},
    ]}})
    prepared = from_context('Hỏi', GOOD+' [2]', context)
    assert [e.index for e in prepared.evidence] == [1]
    assert [p.node_id for p in prepared.evidence[0].passages] == ['n']
    assert claim(verify_claims(prepared))['reason'] == 'CITATION_NOT_ADMITTED'
    assert not from_context('Hỏi', GOOD+' [1]', SimpleNamespace(evidence=[item],stats={})).evidence


def test_control_and_valid_caveat_are_preserved_but_omission_is_separate():
    answer = 'Không thể khẳng định đây là bản hợp nhất đầy đủ.\n\n'+GOOD+' [1]'
    clean = verify_claims(request(answer))
    partial = verify_claims(request(answer, coverage={'state':'INCOMPLETE','missing_source_roles':['commencement']}))
    assert clean.final_answer == answer and clean.verification.status == VerificationStatus.PASS
    assert partial.verification.status == VerificationStatus.WARN and GOOD in partial.final_answer
    assert 'REQUIRED_EVIDENCE_COVERAGE_INCOMPLETE' in partial.verification.issues


def test_source_only_uses_exact_passage_and_never_certifies_effect():
    text = 'Cơ quan chịu trách nhiệm lưu hồ sơ.'
    case = request(text+' [1]', evidence(text, applicability={'conclusion_allowed':False}), as_of='2025-03-01')
    result = verify_claims(case)
    assert result.trace['action'] == 'SOURCE_ONLY'
    assert result.verification.status == VerificationStatus.WARN
    assert 'Nguyên văn:' in result.final_answer and text in result.final_answer
    assert result.trace['final_revalidation'] == 'PASS'
    quote = verify_claims(request(FINE+' [1]', evidence(FINE, applicability={'conclusion_allowed':False})))
    assert quote.trace['action'] == 'SOURCE_ONLY' and quote.verification.status == VerificationStatus.WARN


def test_selective_removal_preserves_supported_sentence_and_removes_dependency():
    source = 'Do đó, cơ quan lưu hồ sơ.'
    bad = 'Người điều khiển bị phạt 99 triệu đồng [2].'
    answer = GOOD+' [1]\n\n'+bad+'\n\n'+source+' [3]'
    result = verify_claims(request(answer, evidence(), evidence(FINE,2), evidence(source,3)))
    assert GOOD in result.final_answer and bad not in result.final_answer and source not in result.final_answer
    assert '[2]' not in result.final_answer and '[3]' not in result.final_answer
    assert result.trace['final_revalidation'] == 'PASS'


def test_selective_removal_preserves_table_and_list_structure():
    good ='| '+GOOD+' [1] |'
    bad = '| Người điều khiển bị phạt 99 triệu đồng [2]. |'
    answer = f'| Nội dung |\n| --- |\n{good}\n{bad}\n\n1. {GOOD} [1]'
    result = verify_claims(request(answer, evidence(), evidence(FINE, 2)))
    assert '| Nội dung |\n| --- |\n'+good in result.final_answer
    assert '1. '+GOOD+' [1]' in result.final_answer
    assert bad not in result.final_answer


def test_revalidation_blocks_a_recombined_or_new_claim(monkeypatch):
    from app.rag import claim_verification as b7
    actual = b7._render_original

    def corrupted(*args):
        rendered, retained = actual(*args)
        return rendered+'\nNgười điều khiển bị tịch thu phương tiện [1].', retained

    monkeypatch.setattr(b7, '_render_original', corrupted)
    result = b7.verify_claims(request(GOOD+' [1]'))
    assert result.withheld and 'tịch thu' not in result.final_answer
    assert result.trace['final_revalidation'] == 'SAFE_FALLBACK'


@pytest.mark.parametrize(('outcome','expected'), [('timeout','TIMEOUT'),('429','RATE_LIMITED'),('503','PROVIDER_ERROR'),
                                               ('bad_json','MALFORMED_RESPONSE'),('wrong_types','MALFORMED_RESPONSE'),
                                               ('missing','PARTIAL'),('fake_quote','INVALID_REFERENCES'),
                                               ('invalid_ref','INVALID_REFERENCES'),('duplicate','INVALID_CLAIM_IDS'),
                                               ('unknown','INVALID_CLAIM_IDS')])
def test_judge_errors_are_not_pass_and_do_not_retry(outcome, expected):
    def script(items):
        if outcome == 'timeout':
            raise TimeoutError
        if outcome in ('429','503'):
            error = RuntimeError('scripted provider error')
            error.status_code = int(outcome)
            raise error
        if outcome == 'bad_json':
            return '{malformed'
        if outcome == 'wrong_types':
            return [reply(items[0], status=False)]
        if outcome == 'missing':
            return []
        if outcome == 'fake_quote':
            return [reply(items[0], references=[{'evidence_id':'e1','passage_id':'p1','quotation':'Văn bản không có đoạn này.'}])]
        if outcome == 'invalid_ref':
            return [reply(items[0], references=[{'evidence_id':'e2','passage_id':'p1','quotation':GOOD}])]
        if outcome == 'duplicate':
            return [reply(items[0]),reply(items[0])]
        return [reply(items[0], claim_id='not-in-request')]

    runner = Script(script)
    result = verify_claims(request(PARAPHRASE), runner)
    assert result.trace['judge_status'] == expected
    assert result.verification.status != VerificationStatus.PASS
    assert len(runner.packets) == result.trace['judge_calls'] == 1


def test_batch_calls_once_judge_negative_does_not_become_pass_and_last_claim_is_reviewed():
    long = '# Phạm vi\n\n' + ('Không thể kết luận về nguồn chưa xác minh.\n' * 52)
    last = 'Chủ thể được giao công việc tiếp nhận hồ sơ theo văn bản [1].'
    answer = long + PARAPHRASE+'\n\n'+last
    runner = Script(lambda items:[reply(items[0]), reply(items[1], 'CONTRADICTED')])
    result = verify_claims(request(answer), runner)
    assert len(runner.packets) == 1 and len(runner.packets[0]['claims']) == 2
    assert runner.packets[0]['claims'][1]['start'] > 1500
    assert PARAPHRASE in result.final_answer and last not in result.final_answer
    assert result.verification.status == VerificationStatus.WARN


def test_budget_marks_uncertain_and_does_not_send_truncated_claim():
    answer = PARAPHRASE+'\n\n'+('Phát biểu về thủ tục '+('nội dung ' * 900)+'[1].')
    runner = Script(lambda items:[reply(items[0])])
    out = verify_claims(request(answer), runner, max_user_chars=2500)
    assert len(runner.packets[0]['claims']) == 1
    assert out.trace['judge_status'] == 'PARTIAL' and len(out.trace['judge_deferred']) == 1
    assert out.verification.status == VerificationStatus.WARN


def test_mock_cannot_override_hard_contradiction():
    runner = MagicMock()
    out = verify_claims(request('Người điều khiển bị phạt 99 triệu đồng [1].', evidence(FINE)), runner)
    runner.invoke.assert_not_called()
    assert claim(out)['verdict'] == Verdict.CONTRADICTED
    wrong_vehicle = 'Người điều khiển ô tô bị phạt từ 2 đến 4 triệu đồng.'
    out = verify_claims(request(wrong_vehicle+' [1]', evidence(wrong_vehicle), vehicle_groups=('mô tô',)), runner)
    assert claim(out)['reason'] == 'CONFIRMED_VEHICLE_SCOPE_MISMATCH'
    out = verify_claims(request(FINE+' [1]', evidence(FINE), blocking_facts=('thời điểm vi phạm',)), runner)
    assert out.trace['action'] == 'CLARIFY' and FINE not in out.final_answer
    runner.invoke.assert_not_called()


def test_memory_summary_transcript_has_only_the_corrected_reply():
    from app.rag.memory import ConversationMemory

    bad = 'Người điều khiển bị phạt 99 triệu đồng [2].'
    final = verify_claims(request(GOOD+' [1]\n\n'+bad, evidence(), evidence(FINE,2))).final_answer
    memory = ConversationMemory(mongo_uri=None)
    try:
        memory.add_exchange('b7-offline','Hỏi',final,verification_status='warn')
        session = memory.get('b7-offline')
        transcript = memory._summarizer._build_transcript(session)
        summary = memory._summarizer._heuristic_summarize(session)
        assert final in transcript and GOOD in summary
        assert '99 triệu' not in transcript and '99 triệu' not in summary
    finally:
        memory.shutdown()


@pytest.mark.parametrize('enabled',[True,False])
def test_orchestrator_shares_only_final_answer_with_memory_b8_and_json(monkeypatch, enabled):
    from app.rag import orchestrator as orch
    from app.rag.steps import followup_generator

    bad = 'Cơ quan phải tịch thu hồ sơ [2].'
    answer = GOOD+' [1]\n\n'+bad
    memory = MagicMock()
    memory.stats.return_value = {}
    memory.get_history_for_query.return_value = []
    memory.get_context_summary.return_value = ''
    context = SimpleNamespace(evidence=[], citations=[], hierarchy=SimpleNamespace(documents=[]),
                              formatted_context='', stats={})
    engine = MagicMock()
    monkeypatch.setattr("app.core.verification_settings.settings", VerificationSettings(enabled))
    monkeypatch.setattr(orch, 'get_memory', lambda:memory)
    monkeypatch.setattr(orch, 'step_embed_cleaned_query', lambda *a,**k:[0.0])
    monkeypatch.setattr(orch, 'step_retrieve_hybrid', lambda *a,**k:[])
    monkeypatch.setattr(orch, 'build_legal_context', lambda *a,**k:context)
    monkeypatch.setattr(orch, 'step_generate_answer', lambda *a,**k:answer)
    out = verify_claims(request(answer,evidence(),evidence(FINE,2)))
    verify = MagicMock(return_value=out)
    monitor = MagicMock(wraps=followup_generator.step_generate_followups)
    monkeypatch.setattr(orch,'step_verify_answer',verify)
    monkeypatch.setattr(orch,'step_generate_followups',monitor)
    response = orch.run_pipeline(engine=engine,question='Hỏi',session_id='offline',verify=True)
    if enabled:
        assert verify.call_count == 1 and bad not in response.answer
        assert response.verification.status == VerificationStatus.WARN
        assert not response.followups and response.debug['b8']['reason'] == 'verification_warn'
    else:
        verify.assert_not_called()
        assert response.answer == answer and response.verification.status == VerificationStatus.DISABLED
        assert 'b7' not in response.debug
    assert monitor.call_args.kwargs['answer'] == memory.add_exchange.call_args.kwargs['assistant_message'] == response.answer
    assert json.loads(response.model_dump_json())['answer'] == response.answer
