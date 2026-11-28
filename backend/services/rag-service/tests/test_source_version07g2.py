import pytest
from app.rag.steps import context_builder,expansion,retrieval
from app.rag.context import NEO4J_CONTEXT_BATCH_QUERY

PROV={'source_version':'07G2-canonical-v1','source_json_sha256':'a'*64,'source_artifact':'D168/structured/versions/v1/law.json','source_doc_sha256':'b'*64}

def block():
    return {'type':'clause','vector_id':'clause:D168:A1K1','score':1.0,'citation':'Điều1 Khoản1',
        'law_document_id':'D168','law_document_number':'168/2024/NĐ-CP','article_number':'1','clause_number':'1',
        'clause_text':'Căn cứ đầy đủ','context_block':'Căn cứ đầy đủ','is_active':True,
        'pinecone_meta':{'document_id':'D168','article_id':'A1','clause_id':'A1K1',**PROV}}

def test_response_sources_keep_version_and_hash():
    ctx=context_builder.build_legal_context(question='q',cleaned={'cleaned_query':'q'},retrieved_blocks=[block()])
    result=context_builder.build_sources_from_legal_context(ctx)
    assert result[0]['source_provenance']=={**PROV,'raw_node_id':'A1K1'}

def test_graph_provenance_query_is_projected():
    assert 'd.source_version' in NEO4J_CONTEXT_BATCH_QUERY and 'd.source_json_sha256' in NEO4J_CONTEXT_BATCH_QUERY

def test_parent_chapter_query_keeps_own_provenance():
    assert 'c.source_version AS source_version' in expansion.CYPHER_UP_ARTICLE_TO_CHAPTER
    assert 'c.source_json_sha256 AS source_json_sha256' in expansion.CYPHER_UP_ARTICLE_TO_CHAPTER

@pytest.mark.parametrize('kind',['clause','article'])
def test_expansion_preserves_actual_graph_source_version(kind):
    row={'document_id':'D168','article_id':'A1','article_number':'1','article_text':'full','clause_id':'A1K1','clause_number':'1','clause_text':'full',**PROV}
    result=expansion._build_block_from_clause_row(row,'anchor','D168') if kind=='clause' else expansion._build_block_from_article_row(row,'anchor','D168',kind='up')
    assert all(result[k]==v for k,v in PROV.items())

@pytest.mark.parametrize('key',['source_version','source_json_sha256'])
def test_mixed_source_versions_are_rejected(key):
    assert retrieval._source_version_mismatch(PROV,{**PROV,key:'old'})
    assert not retrieval._source_version_mismatch(PROV,PROV)

def test_legacy_source_does_not_invent_version():
    b=block()
    for key in PROV:b['pinecone_meta'].pop(key)
    ctx=context_builder.build_legal_context(question='q',cleaned={'cleaned_query':'q'},retrieved_blocks=[b])
    assert 'source_provenance' not in context_builder.build_sources_from_legal_context(ctx)[0]
