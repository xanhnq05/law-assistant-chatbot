"""Synthetic marker-only integrity checks, no legal facts or remote services."""
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from tests.b2_b5_test._support import make_row,make_match,make_engine,make_block,cleaned_query
from app.rag.context import NEO4J_CONTEXT_BATCH_QUERY
from app.rag.steps import retrieval,context_builder,generator,expansion

def article_row(long=False):
 r=make_row(article='3a');r.update(clause_id=None,clause_number=None,clause_text='',clause_points=[])
 r['article_text']='SYNTHETIC_A_HEAD\n'+('x '*2200 if long else '')+'\nSYNTHETIC_A_TAIL'
 r['article_clauses']=[{'id':r['article_id']+'-K1','number':'1','text':'SYNTHETIC_K1'},
                       {'id':r['article_id']+'-K2','number':'2','text':'SYNTHETIC_K2'}]
 r['article_points']=[{'id':r['article_id']+'-K2-Pđ','clause_id':r['article_id']+'-K2',
                       'clause':'2','number':'đ','text':'SYNTHETIC_Pđ'}]
 return r

def run(rows,*,matches=None,error=False,required=False,state='active',cap=10,top_k=5,policy='none',override=None):
 e=make_engine(rows=rows,matches=matches if matches is not None else [make_match(r) for r in rows],enrich_error=error)
 s=e.neo_session().__enter__();old=s.run.side_effect
 def routed(query,**params):
  if query==expansion.CYPHER_DOCUMENT_META:
   cursor=Mock();cursor.single.return_value=None if state=='unknown' else {'document_id':params['document_id'],'status':state}
   return cursor
  if override is not None and query==NEO4J_CONTEXT_BATCH_QUERY:
   return [{**override,'vector_id':p['vector_id']} for p in params['matches']]
  return old(query,**params)
 s.run.side_effect=routed
 q=cleaned_query(expansion=policy);q['retrieval_policy']['filters']['require_active']=required
 b=retrieval.step_retrieve_hybrid(e,q,[.1,.2],top_k=top_k)
 lc=context_builder.build_legal_context(question='SYNTHETIC_QUERY',cleaned=q,retrieved_blocks=b,max_evidence=cap)
 llm=Mock();llm.invoke.return_value=SimpleNamespace(content='SYNTHETIC_ANSWER')
 answer=generator.step_generate_answer(llm,'SYNTHETIC_QUERY',lc.formatted_context,legal_context=lc)
 prompt=llm.invoke.call_args.args[0][-1].content if llm.invoke.called else ''
 return q,b,lc,prompt,answer

@pytest.mark.parametrize('long',[False,True])
def test_article_all_segments_reach_real_prompt(long):
    row = article_row(long)
    _, blocks, context, prompt, _ = run([row])
    block, = blocks
    evidence, = context.evidence
    # B4 keeps raw graph text alongside a length-limited display block.
    assert block['article_text'] == row['article_text']
    if block['text_integrity']['display_truncated']:
        assert evidence.metadata['text_integrity']['b5_display_restored']
    else:
        assert row['article_text'] in block['context_block']
    for marker in ('SYNTHETIC_A_HEAD', 'SYNTHETIC_K1', 'SYNTHETIC_K2', 'SYNTHETIC_Pđ'):
        assert marker in block['context_block']

    for text in (evidence.content, evidence.context_block, context.formatted_context):
        assert row['article_text'] in text
        for marker in ('SYNTHETIC_K1', 'SYNTHETIC_K2', 'SYNTHETIC_Pđ'):
            assert marker in text
    receipt = context.stats['b6_admission']
    item, = receipt['items']
    source, = context_builder.build_sources_from_legal_context(context)
    assert item['evidence_id'] == evidence.evidence_id
    assert item['state'] == 'full' and item['sent'] and item['citation_index'] == 1
    assert item['text'] == evidence.context_block == source['context_block']
    assert prompt.endswith('Các điều luật liên quan:\n[1] ' + item['text'])

@pytest.mark.parametrize('empty',[False,True])
def test_clause_points_have_no_parent_body_fallback(empty):
 r=make_row(article='3a');r['clause_text']='' if empty else 'SYNTHETIC_K_HEAD'
 r['clause_points']=[{'id':r['clause_id']+'-Pđ','number':'đ','text':'SYNTHETIC_POINT_đ'},
                     {'id':r['clause_id']+'-Pb','number':'b','text':'SYNTHETIC_POINT_b'}]
 _,b,lc,prompt,_=run([r]);ev=lc.evidence[0]
 assert 'SYNTHETIC_ARTICLE_BODY' not in ev.content
 for marker in ('SYNTHETIC_POINT_đ','SYNTHETIC_POINT_b'):
  assert marker in ev.content and marker in prompt
 assert ev.stable_id.article_id.endswith('3a')

@pytest.mark.parametrize('mode',['success','no_row','error','empty_row'])
def test_enrichment_text_fallback(mode):
 r=make_row();m=make_match(r);m.metadata['metadata_truncated']=False
 override={**r,'clause_text':'','clause_points':[],'article_text':''} if mode=='empty_row' else None
 _,b,lc,prompt,_=run([] if mode=='no_row' else [r],matches=[m],error=mode=='error',override=override)
 assert 'SYNTHETIC_CLAUSE_1' in lc.evidence[0].content
 assert 'SYNTHETIC_POINT_1' in prompt
 if mode!='success':assert lc.evidence[0].metadata['text_source']=='pinecone_metadata'

@pytest.mark.parametrize('mode',['no_row','error','empty_row'])
def test_truncated_metadata_is_not_citable_full_evidence(mode):
 r=make_row();m=make_match(r);m.metadata.update(metadata_truncated=True,raw_node_id=r['clause_id'],
  source_json_sha256='1'*64,embedding_text_sha256='2'*64,source_text_lookup='clause_id')
 override={**r,'clause_text':'','clause_points':[],'article_text':''} if mode=='empty_row' else None
 q,b,lc,prompt,_=run([] if mode=='no_row' else [r],matches=[m],error=mode=='error',override=override)
 assert not lc.evidence and not lc.citations and not prompt
 assert any(d['reason']=='TRUNCATED_METADATA_UNVERIFIED' for d in q['retrieval_trace']['dropped'])

def test_full_graph_preferred_over_truncated_metadata_and_keeps_hash_diagnostics():
 r=make_row();m=make_match(r);m.metadata.update(metadata_truncated=True,clause_text='SYNTHETIC_METADATA_PREFIX',
  source_json_sha256='1'*64,embedding_text_sha256='2'*64,raw_node_id=r['clause_id'])
 _,b,lc,prompt,_=run([r],matches=[m]);meta=lc.evidence[0].metadata
 assert 'SYNTHETIC_CLAUSE_1' in prompt and 'SYNTHETIC_METADATA_PREFIX' not in prompt
 assert meta.get('text_integrity',{}).get('source_hash_comparison')=='unavailable'

@pytest.mark.parametrize('field',['document_id','article_id','clause_id'])
def test_wrong_graph_identity_rejected(field):
 r=make_row();bad={**r,field:'FOREIGN_NODE'}
 q,b,lc,prompt,_=run([r],override=bad)
 assert not b and not lc.citations and not prompt
 assert q['retrieval_trace']['dropped'][0]['reason']=='GRAPH_IDENTITY_MISMATCH'

def test_article_query_returns_raw_clause_bodies_and_owners():
 assert 'AS article_clauses' in NEO4J_CONTEXT_BATCH_QUERY
 assert 'ac.document_id = a.document_id' in NEO4J_CONTEXT_BATCH_QUERY
 assert 'pt.document_id = a.document_id' in NEO4J_CONTEXT_BATCH_QUERY

@pytest.mark.parametrize('state,warning',[('unknown','chưa được xác minh'),('partial_expired','một phần'),('repealed','hết hiệu lực')])
def test_status_warning_reaches_actual_b6_message(state,warning):
 _,_,lc,prompt,_=run([make_row()],state=state)
 assert warning in lc.formatted_context and warning in lc.evidence[0].context_block and warning in prompt

@pytest.mark.parametrize('state,reason',[('unknown','STATUS_UNKNOWN'),('partial_expired','STATUS_PARTIAL'),('repealed','STATUS_INACTIVE')])
def test_strict_status_empty_diagnostics(state,reason):
    _, blocks, context, prompt, answer = run([make_row()], state=state, required=True)
    assert not blocks and not context.evidence and not prompt
    assert context.stats['status_filter']['dropped'][0]['reason'] == reason
    receipt = context.stats['b6_admission']
    assert receipt['no_context_reasons'] == [reason]
    assert not receipt['invoked'] and not receipt['items']
    assert context_builder.build_sources_from_legal_context(context) == []

    expected_detail = {
        'STATUS_UNKNOWN': 'Chưa xác minh được hiệu lực',
        'STATUS_PARTIAL': 'Hiệu lực của điều khoản liên quan chưa được xác minh',
        'STATUS_INACTIVE': 'ngoài thời gian hiệu lực cần đối chiếu',
    }
    assert answer.startswith('Chưa đủ căn cứ để trả lời câu hỏi này.')
    assert expected_detail[reason] in answer
    if reason != 'STATUS_INACTIVE':
        assert 'hết hiệu lực' not in answer

def test_b5_preserves_anchor_priority_and_reports_cap_reason():
 anchor=make_block(1,score=.1);expanded=make_block(2,score=.99,kind='horizontal')
 lc=context_builder.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=[expanded,anchor],max_evidence=1)
 assert lc.evidence[0].vector_id==anchor['vector_id']
 assert any(d['id']==expanded['vector_id'] and d['reason']=='MAX_EVIDENCE' for d in lc.stats.get('dropped',[]))

def test_b5_dependency_priority_and_reason():
 a=make_block(1,score=.9);a['context_block']='SYNTHETIC khoản 2 Điều 1'
 d=make_block(2,score=0,kind='neighbor');d['expanded_from']=[a['vector_id']]
 other=make_block(3,score=.8,kind='horizontal')
 lc=context_builder.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=[a,other,d],max_evidence=2)
 assert [e.vector_id for e in lc.evidence]==[a['vector_id'],d['vector_id']]

def test_duplicate_merges_provenance_and_reports_discarded_alias():
 a=make_block(1,score=.9);b=deepcopy(a);b.update(vector_id='alias',score=.8,expanded_from=['anchor_other'])
 lc=context_builder.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=[a,b])
 assert len(lc.evidence)==len(lc.citations)==1
 assert 'anchor_other' in lc.evidence[0].expanded_from
 assert any(d['id']=='alias' and d['reason']=='DUPLICATE_IDENTITY' for d in lc.stats.get('dropped',[]))

def test_same_display_citation_different_document_and_node_level_kept():
 a=make_block(1);b=deepcopy(a);b['law_document_id']='OTHER';b['pinecone_meta']['document_id']='OTHER';b['vector_id']='other'
 c=deepcopy(a);c.update(type='article',clause_number='',clause_text='');c['pinecone_meta']['clause_id']='';c['vector_id']='article'
 lc=context_builder.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=[a,b,c])
 assert len(lc.evidence)==len(lc.citations)==3
 assert [c.evidence_id for c in lc.citations]==[e.evidence_id for e in lc.evidence]

def test_point_content_is_point_not_its_parent():
 b=make_block();b.update(type='point',point_text='SYNTHETIC_POINT_ONLY',point_id='Pđ',point_number='đ')
 b['pinecone_meta']['point_id']='Pđ'
 lc=context_builder.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=[b])
 assert lc.evidence[0].content=='SYNTHETIC_POINT_ONLY'

@pytest.mark.parametrize('target_present',[False,True])
def test_amendment_completeness_uses_existing_blocks_only(target_present):
 r=make_row();t=make_row(document='TARGET',article='3a')
 r['forward_amendments']=[{'type':'AMENDS','source_id':r['clause_id'],'source_document_id':r['document_id'],
  'target_id':t['clause_id'],'target_document_id':t['document_id'],'target_label':'Clause'}]
 _,b,lc,prompt,_=run([r,t] if target_present else [r])
 rel=lc.evidence[0].metadata.get('amendment_context',[])
 assert rel and rel[0]['target_text_available'] is target_present
 if target_present:assert rel[0]['target_evidence_id']==lc.evidence[1].evidence_id
 else:assert rel[0]['reason']=='TARGET_TEXT_NOT_IN_SELECTED_EVIDENCE'

def test_expanded_article_uses_full_enriched_text():
 r=make_row(article='3a');a=article_row();a['article_text']='SYNTHETIC_EXPANDED_ARTICLE'
 _,b,lc,prompt,_=run([r,a],matches=[make_match(r)],policy='parent')
 ev=next(e for e in lc.evidence if e.node_type=='Article')
 assert 'SYNTHETIC_EXPANDED_ARTICLE' in ev.content
 assert 'SYNTHETIC_K2' in ev.context_block and 'SYNTHETIC_K2' in prompt

def test_cross_document_expansion_dedup_keeps_both_owners(monkeypatch):
 anchors=[make_block(document=d) for d in ('LEFT','RIGHT')]
 def children(session,anchor,kind):
  child=make_block(2,document=anchor['law_document_id'],kind='horizontal')
  child['pinecone_meta']['clause_id']='SHARED_RAW_K2'
  child['expanded_from']=[anchor['vector_id']]
  return [child]
 monkeypatch.setattr(expansion,'expand_anchor',children)
 engine=make_engine();blocks,_=expansion.expand_all(engine.neo_session,anchors,{'expansion':'siblings'})
 assert len(blocks)==2

def test_expanded_graph_identity_mismatch_does_not_attach_foreign_edge():
 r=make_row();sibling=make_row(2);engine=make_engine(rows=[r,sibling],matches=[make_match(r)])
 session=engine.neo_session().__enter__();old=session.run.side_effect
 def routed(query,**params):
  rows=old(query,**params)
  if query==NEO4J_CONTEXT_BATCH_QUERY and params['matches'][0]['vector_id'].startswith('expanded:'):
   for row in rows:
    row['document_id']='FOREIGN';row['forward_amendments']=[{'type':'AMENDS','source_id':'FOREIGN','target_id':'FOREIGN_TARGET'}]
  return rows
 session.run.side_effect=routed;q=cleaned_query(expansion='siblings')
 blocks=retrieval.step_retrieve_hybrid(engine,q,[.1,.2])
 assert not any(e.get('target_id')=='FOREIGN_TARGET' for b in blocks for e in b.get('related_amendments',[]))
 assert any(d['reason']=='EXPANDED_GRAPH_IDENTITY_MISMATCH' for d in q['retrieval_trace']['dropped'])

def test_untruncated_metadata_fallback_citation_reports_real_source():
 r=make_row();_,b,lc,prompt,_=run([],matches=[make_match(r)])
 assert lc.citations[0].source=='pinecone' and lc.evidence[0].source=='pinecone'
 assert 'metadata Pinecone' in prompt

def test_empty_graph_and_metadata_do_not_make_header_only_citation():
 r=make_row();m=make_match(r);m.metadata.update(clause_text='',points_text='')
 q,b,lc,prompt,_=run([],matches=[m])
 assert not lc.citations and not lc.evidence
 assert q['retrieval_trace']['dropped'][0]['reason']=='EMPTY_LEGAL_TEXT'

@pytest.mark.parametrize('field',['document_id','article_id','clause_id'])
def test_missing_graph_identity_is_rejected(field):
 r=make_row();bad=deepcopy(r);bad.pop(field)
 q,b,lc,prompt,_=run([r],override=bad)
 assert not b and not lc.evidence and not prompt

def test_b5_rejects_truncated_fallback_even_for_direct_call():
 b=make_block();b['pinecone_meta']['metadata_truncated']=True;b['text_source']='pinecone_metadata'
 lc=context_builder.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=[b])
 assert not lc.evidence and not lc.citations
 assert lc.stats['text_integrity_dropped'][0]['reason']=='TRUNCATED_METADATA_UNVERIFIED'

def test_b5_preserves_rerank_order_and_source_numbering():
 a=make_block(1,score=.99);b=make_block(2,score=.1)
 a['rerank_score']=.1;b['rerank_score']=.9
 lc=context_builder.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=[a,b])
 assert [e.vector_id for e in lc.evidence]==[b['vector_id'],a['vector_id']]
 sources=context_builder.build_sources_from_legal_context(lc)
 assert [s['citation'] for s in sources]==[c.short for c in lc.citations]

def snapshot():
 scenarios={}
 def pack(rows,**kwargs):
  q,b,lc,prompt,answer=run(rows,**kwargs)
  b6ctx,dropped=generator._build_context_from_evidence([{'evidence_id':e.evidence_id,'context_block':e.context_block} for e in lc.evidence])
  return {'raw_input':rows,'b4':b,'legal_context':lc.model_dump(),'b6_prompt':prompt,'b6_context':b6ctx,'b6_dropped':dropped,'b6_answer':answer,'trace':q['retrieval_trace']}
 for name,r in [('article',article_row()),('article_long',article_row(True)),('clause',make_row())]:
  q,b,lc,prompt,answer=run([r]);scenarios[name]={'raw_input':r,'b4':b,'legal_context':lc.model_dump(),'b6_prompt':prompt,'b6_answer':answer,'trace':q['retrieval_trace']}
 for state in ('unknown','partial_expired','repealed','active'):
  for required in (True,False):
   q,b,lc,prompt,answer=run([make_row()],state=state,required=required)
   scenarios[f'status:{state}:{required}']={'legal_context':lc.model_dump(),'b6_prompt':prompt,'b6_answer':answer,'trace':q['retrieval_trace']}
 q,b,lc,prompt,answer=run([]);scenarios['no_candidate']={'legal_context':lc.model_dump(),'b6_prompt':prompt,'b6_answer':answer,'trace':q['retrieval_trace']}
 for size in (7000,16000):
  r=article_row();r['article_clauses']=[];r['article_points']=[];r['article_text']='SYNTHETIC_HEAD '+('x'*size)+' SYNTHETIC_END'
  q,b,lc,prompt,answer=run([r]);text,dropped=generator._build_context_from_evidence([{'evidence_id':e.evidence_id,'context_block':e.context_block} for e in lc.evidence])
  scenarios[f'b6_budget:{size}']={'legal_context':lc.model_dump(),'b6_prompt':prompt,'b6_dropped':dropped,'b6_context':text}
 r=make_row(article='3a');r['clause_text']='';r['clause_points']=[{'id':r['clause_id']+'-Pđ','number':'đ','text':'SYNTHETIC_POINT_ONLY_đ'}]
 scenarios['points_only']=pack([r])
 for mode in ('no_row','error','empty_row','truncated','graph_over_truncated'):
  r=make_row();m=make_match(r);m.metadata.update(metadata_truncated=mode in ('truncated','graph_over_truncated'),
   source_json_sha256='1'*64,embedding_text_sha256='2'*64,raw_node_id=r['clause_id'],source_text_lookup='SYNTHETIC_LOCATOR')
  scenarios['fallback:'+mode]=pack([] if mode in ('no_row','truncated') else [r],matches=[m],error=mode=='error',
   override={**r,'clause_text':'','clause_points':[],'article_text':''} if mode=='empty_row' else None)
 a=make_row();d=make_row(2,article='2');a['clause_text']+=' khoản 2 Điều 2'
 scenarios['dependency']=pack([a,d],top_k=1)
 a=make_row();t=make_row(document='TARGET');a['forward_amendments']=[{'type':'AMENDS','source_id':a['clause_id'],
  'source_document_id':a['document_id'],'target_id':t['clause_id'],'target_document_id':t['document_id'],'target_label':'Clause'}]
 scenarios['amendment_missing']=pack([a]);scenarios['amendment_present']=pack([a,t])
 scenarios['expanded_article']=pack([make_row(article='3a'),article_row()],matches=[make_match(make_row(article='3a'))],policy='parent')
 scenarios['b4_pruning']=pack([make_row(i) for i in range(1,13)],matches=[make_match(make_row(1))],policy='siblings')
 blocks=[make_block(i,score=.9-i*.01) for i in range(1,13)]
 alias=deepcopy(blocks[0]);alias.update(vector_id='SYNTHETIC_ALIAS',score=.01)
 lc=context_builder.build_legal_context(question='SYNTHETIC',cleaned={},retrieved_blocks=blocks+[alias])
 llm=Mock();llm.invoke.return_value=SimpleNamespace(content='SYNTHETIC_ANSWER')
 generator.step_generate_answer(llm,'SYNTHETIC',lc.formatted_context,legal_context=lc)
 scenarios['b5_dedup_cap']={'raw_b5_input':blocks+[alias],'legal_context':lc.model_dump(),'b6_prompt':llm.invoke.call_args.args[0][-1].content}
 return scenarios

def test_trace_snapshot(tmp_path):
 data=snapshot();out=tmp_path/'05B_trace.json'
 out.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
 assert data['no_candidate']['b6_prompt']==''
