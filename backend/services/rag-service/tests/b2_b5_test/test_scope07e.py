"""Synthetic offline contracts; legal labels are not inferred from these tests."""
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from ._support import make_row, make_match, make_engine
from app.rag.steps import cleaner, retrieval, lexical, embedding

def understand(q, missing=None):
    llm=Mock()
    llm.invoke.return_value=SimpleNamespace(content=json.dumps({
        'cleaned_query':q,'intent':'missing_fact_query' if missing else 'rule_lookup',
        'missing_facts':missing or [],'key_legal_terms':[]}))
    return cleaner.step_clean_query(llm,q)

def engine_for(rows, *, lexical_rows=(), reference_rows=(), matches=None, documents=None):
    engine=make_engine(rows=rows,matches=matches if matches is not None else [make_match(r) for r in rows],lexical=lexical_rows)
    session=engine.neo_session.return_value.__enter__.return_value
    original=session.run.side_effect
    def run(query,**params):
        if '07E_DOCUMENT_RESOLUTION' in query:
            return documents if documents is not None else [{'document_id':'D-SOURCE','reference_index':0}]
        if '07E_PROVISION_LOOKUP' in query:return reference_rows
        return original(query,**params)
    session.run.side_effect=run
    return engine

def article(document='D-SOURCE',number='7'):
    row=make_row(document=document,article=number)
    row.update(clause_id=None,clause_number=None,clause_text=None,clause_points=[],article_title='Trách nhiệm thi hành',article_text='SYNTHETIC_SOURCE_TEXT')
    return row

def test_explicit_scope_filters_vector_lexical_and_output():
    q=understand('Điều 7 Nghị định 900/2030 quy định gì?')
    src=article();foreign=make_row(document='D-OTHER')
    engine=engine_for([src,foreign],lexical_rows=[{**foreign,'hits':9}],reference_rows=[src])
    blocks=retrieval.step_retrieve_hybrid(engine,q,[.1],query_text=q['original'])
    assert {b['law_document_id'] for b in blocks}=={'D-SOURCE'}
    assert engine.get_pinecone_index().query.call_args.kwargs['filter']=={'document_id':{'$in':['D-SOURCE']}}
    call=next(c for c in engine.neo_session.return_value.__enter__.return_value.run.call_args_list if c.args[0]==lexical.NEO4J_LEXICAL_SEARCH)
    assert call.kwargs['document_ids']==['D-SOURCE']

def test_article_only_exact_reference_recovered_without_vector():
    row=article();q=understand('Điều 7 Nghị định 900/2030 quy định gì?')
    e=engine_for([row],matches=[],reference_rows=[row])
    blocks=retrieval.step_retrieve_hybrid(e,q,[.1],query_text=q['original'])
    assert len(blocks)==1 and blocks[0]['pinecone_meta']['article_id']==row['article_id']
    assert blocks[0]['text_source']=='neo4j' and 'reference' in blocks[0]['retrieval_channels']

def test_article_only_title_recovery_without_numeric_reference():
    row=article();q=understand('Trách nhiệm thi hành Nghị định 900/2030 thuộc cơ quan nào?')
    others=[make_row(i,document='D-SOURCE') for i in range(1,9)]
    e=engine_for([row,*others],lexical_rows=[{**row,'hits':4,'title_hits':4}],matches=[make_match(r,score=.9) for r in others])
    blocks=retrieval.step_retrieve_hybrid(e,q,[.1],top_k=5,query_text=q['original'])
    assert row['article_id'] in [b['pinecone_meta']['article_id'] for b in blocks]
    assert not q['query_understanding']['source_provisions']

def test_source_and_target_provisions_are_distinct_requested_fact_not_missing():
    q=understand('Khoản 2 Điều 8 của văn bản nào được Điều 3a Nghị định 900/2030 sửa đổi?', ['document_scope'])
    u=q['query_understanding']
    assert [p['article_number'] for p in u['source_provisions']]==['3a']
    assert u['target_provisions'][0]['article_number']=='8'
    assert u['target_provisions'][0]['clause_number']=='2'
    assert u['target_document_requested'] is True
    assert q['missing_facts']==[] and q['intent']=='rule_lookup'

def test_no_scope_does_not_invent_filter():
    q=understand('Mức phạt vượt đèn đỏ là gì?');row=make_row()
    e=engine_for([row]);retrieval.step_retrieve_hybrid(e,q,[.1])
    assert e.get_pinecone_index().query.call_args.kwargs['filter'] is None
    assert q['query_understanding']['document_references']==[]

def test_multi_document_scope_retains_both_verified_owners():
    q=understand('So sánh Điều 7 Nghị định 900/2030 và Điều 8 Nghị định 901/2031')
    rows=[article('D-SOURCE','7'),article('D-SECOND','8')]
    e=engine_for(rows,documents=[{'document_id':'D-SOURCE','reference_index':0},{'document_id':'D-SECOND','reference_index':1}],reference_rows=rows)
    blocks=retrieval.step_retrieve_hybrid(e,q,[.1])
    assert {b['law_document_id'] for b in blocks}=={'D-SOURCE','D-SECOND'}

def test_unknown_explicit_document_fails_closed():
    q=understand('Điều 7 Nghị định 999/2099 quy định gì?');e=engine_for([make_row()],documents=[])
    assert retrieval.step_retrieve_hybrid(e,q,[.1])==[]
    assert not e.get_pinecone_index().query.called
    assert q['retrieval_trace']['scope']['unresolved_references']

def test_unknown_target_is_not_substituted_with_source_owner():
    q=understand('Điều 8 của văn bản nào được Điều 7 Nghị định 900/2030 sửa đổi?')
    e=engine_for([article()],reference_rows=[article()])
    retrieval.step_retrieve_hybrid(e,q,[.1])
    assert q['retrieval_trace']['scope']['target_resolution']=='UNRESOLVED_TARGET_SOURCE'
    assert q['query_understanding']['target_provisions'][0]['document_reference_index'] is None

def test_duplicate_reference_lexical_vector_preserves_identity_and_citation():
    row=article();q=understand('Điều 7 Nghị định 900/2030 quy định gì?')
    e=engine_for([row],lexical_rows=[{**row,'hits':3}]*2,reference_rows=[row]*2)
    blocks=retrieval.step_retrieve_hybrid(e,q,[.1])
    assert len(blocks)==1
    assert blocks[0]['law_document_id']==row['document_id']
    assert 'Điều 7' in blocks[0]['citation']
    assert set(blocks[0]['retrieval_channels'])=={'vector','lexical','reference'}

def test_other_metadata_filters_composed():
    value=retrieval._build_pinecone_filter('rule_lookup',document_ids=['D-X'],metadata_filter={'status':{'$eq':'active'}})
    assert value=={'$and':[{'status':{'$eq':'active'}},{'document_id':{'$in':['D-X']}}]}

def test_lexical_cypher_has_optional_clause_and_owner_guards():
    query=lexical.NEO4J_LEXICAL_SEARCH
    assert 'OPTIONAL MATCH (a)-[:HAS_CLAUSE]' in query
    assert '$document_ids' in query and 'a.document_id = d.id' in query
    assert 'a.text' in query and 'c.document_id' in query

def test_unicode_reference_point_and_clause_stay_with_source():
    q=understand('Điểm đ khoản 2 Điều 3a Nghị định 900/2030 quy định gì?')
    p=q['query_understanding']['source_provisions'][0]
    assert (p['article_number'],p['clause_number'],p['point_number'])==('3a','2','đ')

def test_quoted_target_article_is_not_used_as_source():
    q=understand('Điều 12 Nghị định 900/2030 bổ sung “Điều 25a. Quy định mới” vào văn bản nào?')
    u=q['query_understanding']
    assert [p['article_number'] for p in u['source_provisions']]==['12']
    assert [p['article_number'] for p in u['target_provisions']]==['25a']

def test_scope_guard_rejects_expansion_foreign_owner(monkeypatch):
    row=make_row(document='D-SOURCE');q=understand('Điều 1 Nghị định 900/2030 quy định gì?')
    q['retrieval_policy']['expansion']='siblings'
    from ._support import make_block
    monkeypatch.setattr(retrieval,'expand_all',lambda *a:([make_block(document='D-OTHER')],{}))
    e=engine_for([row],reference_rows=[row])
    blocks=retrieval.step_retrieve_hybrid(e,q,[.1])
    assert all(b['law_document_id']=='D-SOURCE' for b in blocks)

def test_ambiguous_document_identity_fails_closed():
    q=understand('Điều 7 Nghị định 900/2030 quy định gì?')
    e=engine_for([article()],documents=[{'document_id':'D-A','reference_index':0},{'document_id':'D-B','reference_index':0}])
    assert retrieval.step_retrieve_hybrid(e,q,[.1])==[]
    assert not e.get_pinecone_index().query.called

def test_explicit_amendment_target_kept_only_when_graph_resolves_it():
    q=understand('Điều 7 Nghị định 900/2030 sửa đổi khoản 2 Điều 8 Nghị định 901/2031 như thế nào?')
    rows=[article('D-SOURCE','7'),make_row(2,document='D-TARGET',article='8')]
    e=engine_for(rows,documents=[{'document_id':'D-SOURCE','reference_index':0},{'document_id':'D-TARGET','reference_index':1}],reference_rows=rows)
    blocks=retrieval.step_retrieve_hybrid(e,q,[.1])
    u=q['query_understanding']
    assert u['source_document_ids']==['D-SOURCE'] and u['target_document_ids']==['D-TARGET']
    assert {b['law_document_id'] for b in blocks}=={'D-SOURCE','D-TARGET'}

def test_missing_explicit_target_preserves_source_and_unresolved_diagnostic():
    q=understand('Điều 7 Nghị định 900/2030 sửa đổi khoản 2 Điều 8 Nghị định 999/2099 như thế nào?')
    row=article();e=engine_for([row],documents=[{'document_id':'D-SOURCE','reference_index':0}],reference_rows=[row])
    blocks=retrieval.step_retrieve_hybrid(e,q,[.1])
    assert len(blocks)==1 and q['query_understanding']['target_document_ids']==[]
    assert q['retrieval_trace']['scope']['target_resolution']=='UNRESOLVED_TARGET_SOURCE'

def test_b3_resolves_existing_ids_and_b4_reuses_same_scope():
    q=understand('Điều 7 Nghị định 900/2030 quy định gì?');row=article()
    e=engine_for([row],reference_rows=[row])
    vector=embedding.step_embed_cleaned_query(e,q)
    assert q['query_understanding']['source_document_ids']==['D-SOURCE']
    retrieval.step_retrieve_hybrid(e,q,vector)
    calls=e.neo_session.return_value.__enter__.return_value.run.call_args_list
    assert sum('07E_DOCUMENT_RESOLUTION' in c.args[0] for c in calls)==1

def test_mismatched_graph_owner_rejects_reference_candidate():
    row=article();bad={**row,'document_id':'D-OTHER'}
    e=engine_for([bad],matches=[],reference_rows=[row])
    q=understand('Điều 7 Nghị định 900/2030 quy định gì?')
    assert retrieval.step_retrieve_hybrid(e,q,[.1])==[]

def test_original_literal_scope_survives_llm_paraphrase():
    qtext='Điều 7 Nghị định 900/2030 quy định gì?'
    llm=Mock();llm.invoke.return_value=SimpleNamespace(content=json.dumps({'cleaned_query':'Nội dung quy định','intent':'rule_lookup','missing_facts':[]}))
    q=cleaner.step_clean_query(llm,qtext)
    assert q['query_understanding']['document_references'][0]['number']=='900'

def test_exact_multi_document_scope_not_excluded_by_inferred_intent_type():
    q=understand('So sánh trách nhiệm thi hành Luật 900/2030 và Nghị định 901/2031')
    e=engine_for([],documents=[{'document_id':'D-LAW','reference_index':0},{'document_id':'D-DECREE','reference_index':1}])
    retrieval.step_retrieve_hybrid(e,q,[.1])
    calls=e.neo_session.return_value.__enter__.return_value.run.call_args_list
    lexical_call=next(c for c in calls if c.args[0]==lexical.NEO4J_LEXICAL_SEARCH)
    assert lexical_call.kwargs['document_ids']==['D-DECREE','D-LAW']
    assert lexical_call.kwargs['doc_types'] is None
