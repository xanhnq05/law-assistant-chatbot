"""Recorded live corpus diagnostics (pending labels) plus synthetic contracts."""
from pathlib import Path
import copy,gzip,json
from types import SimpleNamespace
import pytest
from ._support import make_block
from app.rag.steps.context_builder import build_legal_context,build_sources_from_legal_context
from app.rag.steps.generator import step_generate_answer
from app.rag.admission import admit

with gzip.open(Path(__file__).with_name('fixtures') / 'selection07f_replay.json.gz', 'rt', encoding='utf-8') as fixture:
 RUNS=json.load(fixture)['runs']

def build(blocks,cap=10):
 return build_legal_context(question='SYNTHETIC',cleaned={'intent':'rule_lookup'},retrieved_blocks=copy.deepcopy(blocks),max_evidence=cap)
def capture(ctx):
 class LLM:
  def invoke(self,messages,**kw):self.messages=messages;return SimpleNamespace(content='CAPTURE_ONLY')
 llm=LLM();step_generate_answer(llm,question=ctx.request.original_query,context_text='',legal_context=ctx)
 return '\n'.join(m.content for m in llm.messages)

@pytest.mark.parametrize('run',RUNS,ids=[r['case_id'] for r in RUNS])
def test_real_proposed_source_passages_delivered(run):
 blocks=copy.deepcopy(run['B4']['output_blocks'])
 ctx=build_legal_context(question=run['query'],cleaned=copy.deepcopy(run['B2']['output']),retrieved_blocks=blocks)
 requested=[b for b in blocks if b.get('query_reference_match') or b.get('query_title_match')]
 assert requested
 messages=capture(ctx)
 for b in requested:
  assert b['article_text'] in messages
 assert ctx.stats['b6_admission']['context_chars']<=6000
 assert len(build_sources_from_legal_context(ctx))==sum(i['sent'] for i in ctx.stats['b6_admission']['items'])
 assert len({e.stable_id.dedup_key() for e in ctx.evidence})==len(ctx.evidence)

def test_required_beats_low_relevance_and_cap():
 noise=[make_block(i,score=1) for i in range(1,12)]
 required=make_block(99,score=0);required.update(query_reference_match=True,text_source='neo4j')
 ctx=build(noise+[required]);assert ctx.evidence[0].stable_id.clause_id.endswith('K99')
 assert ctx.stats['selection']['state']=='SOURCE_RELATIVE_COVERAGE_ONLY'

def test_parent_child_overlap_and_parent_context_preserved():
 child=make_block(1);child.update(text_source='neo4j',verification_state='unknown')
 parent=copy.deepcopy(child);parent.update(type='article',clause_number='',clause_text='',article_text='PARENT_CONTEXT',
  article_clauses=[{'id':child['pinecone_meta']['clause_id'],'number':'1','text':child['clause_text']}],
  article_points=[{'id':'P1','text':child['clause_points'][0]['text']}],query_reference_match=True,
  context_block='PARENT_CONTEXT\n'+child['context_block'])
 parent['pinecone_meta']['clause_id']=None;parent['vector_id']='PARENT'
 child['clause_points'][0]['id']='P1'
 ctx=build([child,parent]);assert len(ctx.evidence)==1
 assert 'PARENT_CONTEXT' in capture(ctx)
 assert 'chưa được xác minh' in ctx.evidence[0].context_block
 assert ctx.stats['selection']['redundant'][0]['covered_by']=='PARENT'

def test_required_too_long_truthful_incomplete():
 b=make_block();b.update(query_reference_match=True,text_source='neo4j',context_block='X'*16000)
 ctx=build([b]);assert admit(ctx)==''
 receipt=ctx.stats['b6_admission'];assert receipt['required_coverage']['state']=='INCOMPLETE'
 assert receipt['items'][0]['citation_index'] is None

def test_multiple_owners_never_dedup_by_identical_text():
 rows=[make_block(document=d) for d in ('D-A','D-B')]
 for b in rows:b.update(query_reference_match=True,text_source='neo4j')
 ctx=build(rows);assert len(ctx.evidence)==2
 assert {e.stable_id.document_id for e in ctx.evidence}=={'D-A','D-B'}

def test_missing_source_not_complete():
 ctx=build_legal_context(question='Q',cleaned={'retrieval_trace':{'scope':{'document_ids':[],'unresolved_references':[{'number':'999'}]}}},retrieved_blocks=[])
 assert ctx.stats['selection']['state']=='UNRESOLVED'

def test_required_selection_loss_recorded():
 rows=[make_block(i,document='D-A') for i in (1,2)]
 for b in rows:b.update(query_reference_match=True,text_source='neo4j')
 ctx=build(rows,cap=1);assert ctx.stats['selection']['state']=='INCOMPLETE'
 assert ctx.stats['selection']['missing_required_units']

def test_deterministic_tied_requested_order():
 rows=[make_block(i,score=.5) for i in (2,1)]
 for b in rows:b.update(query_reference_match=True,text_source='neo4j')
 a=build(rows);b=build(list(reversed(rows)))
 assert [e.stable_id for e in a.evidence]==[e.stable_id for e in b.evidence]

def test_unverified_flag_is_not_required_proof():
 b=make_block();b.update(query_reference_match=True,text_source='pinecone_metadata')
 ctx=build([b]);assert ctx.stats['selection']['state']=='SOURCE_UNVERIFIED'
