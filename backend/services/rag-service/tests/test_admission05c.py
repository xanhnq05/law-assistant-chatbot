"""Offline synthetic handoff regressions; capture actual B6 and B7 messages."""
import json
from types import SimpleNamespace
from unittest.mock import Mock,patch
import pytest
from tests.b2_b5_test._support import make_block
from tests.test_context05b import article_row,run
from app.rag.steps import context_builder as cb,generator as gen,verification as verify

def context(sizes):
 blocks=[]
 for i,size in enumerate(sizes,1):
  b=make_block(i,score=1-i*.01);b['clause_points']=[]
  b['clause_text']=f'SYNTHETIC_HEAD_{i} '+('x'*size)+f' SYNTHETIC_TAIL_{i}'
  b['context_block']=b['clause_text'];blocks.append(b)
 return cb.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=blocks)

def generate(lc):
 llm=Mock();llm.invoke.return_value=SimpleNamespace(content='SYNTHETIC_ANSWER [1]')
 answer=gen.step_generate_answer(llm,'SYNTHETIC',lc.formatted_context,legal_context=lc)
 prompt=llm.invoke.call_args.args[0][-1].content if llm.invoke.called else ''
 return prompt,answer

def test_long_article_tail_in_actual_message():
 _,_,lc,prompt,_=run([article_row(True)])
 assert 'SYNTHETIC_A_TAIL' in prompt
 assert lc.stats['b6_admission']['items'][0]['state']=='full'

@pytest.mark.parametrize('sizes',[[100,7000,100],[16000],[5998],[100,100]])
def test_whole_evidence_admission_and_sources(sizes):
 lc=context(sizes);prompt,_=generate(lc);ad=lc.stats['b6_admission']
 assert len(ad['context_text'])<=6000
 sources=cb.build_sources_from_legal_context(lc)
 included=[x for x in ad['items'] if x['state']=='full']
 assert len(sources)==len(included)
 for item in ad['items']:
  assert item['state'] in ('full','partial','omitted')
  assert item['provided_chars']+item['omitted_chars']==item['original_chars']
  if item['state']=='omitted':assert item['citation_index'] is None
 for i,source in enumerate(sources,1):assert f'[{i}] '+source['context_block'] in prompt

def test_b7_rules_and_judge_only_see_admitted_text():
 lc=context([100,7000,100]);prompt,_=generate(lc)
 judge=Mock();judge.invoke.return_value=SimpleNamespace(content='{}')
 with patch.object(verify,'_rule_based_score',wraps=verify._rule_based_score) as rule:
  verify.step_verify_answer(judge,'SYNTHETIC','SYNTHETIC_TAIL_2 Điều 1 Khoản 2',legal_context=lc,use_llm_judge=True)
  blocks=rule.call_args.args[1]
 assert len(blocks)==2
 assert all('SYNTHETIC_TAIL_2' not in b['context_block'] for b in blocks)
 assert 'SYNTHETIC_TAIL_3' in judge.invoke.call_args.args[0][-1]['content']
 assert 'SYNTHETIC_TAIL_2' not in judge.invoke.call_args.args[0][-1]['content'].split('context_blocks:')[1]

@pytest.mark.parametrize('reason',['STATUS_UNKNOWN','STATUS_PARTIAL','STATUS_INACTIVE','TRUNCATED_METADATA_UNVERIFIED','EMPTY_LEGAL_TEXT'])
def test_no_context_reason_handoff(reason):
 lc=context([]);lc.stats['retrieval_trace']={'dropped':[{'id':'X','reason':reason}]}
 _,answer=generate(lc)
 assert answer!=gen.NO_CONTEXT_MSG
 assert reason in lc.stats['b6_admission']['no_context_reasons']

def test_budget_no_context_and_warnings():
 lc=context([16000]);lc.evidence[0].context_block='[Trạng thái hiệu lực chưa được xác minh.]\n'+lc.evidence[0].context_block
 prompt,answer=generate(lc)
 assert not prompt and 'ngân sách' in answer
 assert not cb.build_sources_from_legal_context(lc)
 lc=context([100]);lc.evidence[0].context_block='[Trạng thái hiệu lực chưa được xác minh.]\n'+lc.evidence[0].context_block
 prompt,_=generate(lc);assert 'chưa được xác minh' in prompt

def test_actual_orchestrator_response_uses_admitted_sources():
 from app.rag import orchestrator as orch
 from tests.b2_b5_test._support import make_engine
 lc=context([100,7000,100]);engine=make_engine();llm=Mock()
 llm.invoke.return_value=SimpleNamespace(content='SYNTHETIC_ANSWER [2]');engine.get_llm.return_value=llm
 with patch.object(orch,'step_clean_query',return_value={'cleaned_query':'SYNTHETIC','resolved_query':'SYNTHETIC','intent':'general_info','missing_facts':[]}),patch.object(orch,'step_embed_cleaned_query',return_value=[.1]),patch.object(orch,'step_retrieve_hybrid',return_value=[]),patch.object(orch,'build_legal_context',return_value=lc):
  response=orch.run_pipeline(engine,'SYNTHETIC',verify=False,generate_followups=False)
 assert len(response.sources)==2
 assert 'SYNTHETIC_TAIL_3' in response.sources[1].context_block
 assert '[2] '+response.sources[1].context_block in llm.invoke.call_args.args[0][-1].content

def test_b7_rejects_unadmitted_numeric_citation():
 lc=context([100,7000,100]);generate(lc)
 result=verify.step_verify_answer(None,'SYNTHETIC','Điều 1 Khoản 1 SYNTHETIC_HEAD_1 SYNTHETIC_TAIL_1 [3]',legal_context=lc,use_llm_judge=False)
 assert any('citation_index_not_admitted' in issue for issue in result.issues)

def test_b7_requires_receipt_when_called_with_b5_context():
 lc=context([100])
 with patch.object(verify,'_rule_based_score',wraps=verify._rule_based_score) as rule:
  result=verify.step_verify_answer(None,'SYNTHETIC','Điều 1 SYNTHETIC_HEAD_1',legal_context=lc,use_llm_judge=False)
 assert not rule.call_args.args[1]

def test_trace_snapshot(tmp_path):
 data={}
 for name,sizes in [('mixed',[100,7000,100]),('hard',[16000]),('full',[100,100])]:
  lc=context(sizes);before=lc.model_dump();prompt,answer=generate(lc)
  judge=Mock();judge.invoke.return_value=SimpleNamespace(content='{}')
  with patch.object(verify,'_rule_based_score',wraps=verify._rule_based_score) as rule:
   verify.step_verify_answer(judge,'SYNTHETIC','SYNTHETIC_ANSWER',legal_context=lc,use_llm_judge=True)
  data[name]={'b5':before,'after':lc.model_dump(),'actual_b6_message':prompt,'answer':answer,
   'b7_blocks':rule.call_args.args[1],'actual_b7_message':judge.invoke.call_args.args[0][-1]['content'] if judge.invoke.called else '',
   'response_sources':cb.build_sources_from_legal_context(lc)}
 p=tmp_path/'05C_trace.json'
 p.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
