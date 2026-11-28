"""Synthetic TASK05A: mocks/query contract assertions, not a Cypher interpreter."""
import copy
import json
from unittest.mock import MagicMock, Mock
import pytest
from tests.b2_b5_test._support import make_engine, make_row, make_match, cleaned_query
from app.rag.steps import retrieval, expansion, lexical
from app.rag import context

def status(meta=None, error=False):
    session=MagicMock()
    if error: session.run.side_effect=RuntimeError("SYNTHETIC_DB_ERROR")
    else: session.run.return_value.single.return_value=meta
    session.__enter__.return_value=session
    return expansion.check_document_status(lambda:session,"D1","2026-11-16"),session

@pytest.mark.parametrize("namespace",["","configured"])
def test_query_passes_configured_namespace(monkeypatch,namespace):
    monkeypatch.setattr(retrieval,"PINECONE_NAMESPACE",namespace,raising=False)
    e=make_engine();retrieval.step_retrieve_hybrid(e,cleaned_query(),[0.1,0.2])
    assert e.get_pinecone_index().query.call_args.kwargs["namespace"]==namespace

def test_lexical_clause_without_points_query():
    assert "OPTIONAL MATCH (c)-[:HAS_POINT]->(p:Point)" in lexical.NEO4J_LEXICAL_SEARCH
    assert "coalesce(c.text" in lexical.NEO4J_LEXICAL_SEARCH

def test_duplicate_raw_identity_union_keeps_both_channels():
    r=make_row();a=make_match(r);b=copy.deepcopy(a);b.id="opaque-vector-alias"
    e=make_engine(rows=[r],matches=[a,b],lexical=[{**r,"hits":3}])
    blocks=retrieval.step_retrieve_hybrid(e,cleaned_query(),[0.1,0.2],top_k=5)
    assert len(blocks)==1
    assert set(blocks[0]["retrieval_channels"])=={"vector","lexical"}
    assert set(blocks[0]["source_vector_ids"])=={a.id,b.id}

def test_duplicate_trace_names_discarded_lower_score_alias():
    row=make_row();low=make_match(row,score=.1);high=make_match(row,score=.9);high.id="HIGH-ALIAS"
    q=cleaned_query();blocks=retrieval.step_retrieve_hybrid(make_engine(rows=[row],matches=[low,high]),q,[0.1,0.2])
    assert blocks[0]["vector_id"]==high.id
    dropped=[d["id"] for d in q["retrieval_trace"]["dropped"] if d["reason"]=="DUPLICATE_RAW_IDENTITY"]
    assert dropped==[low.id]

@pytest.mark.parametrize("kind",["missing_document","missing_clause","conflicting_raw_id"])
def test_invalid_metadata_is_dropped_with_reason(kind):
    r=make_row();m=make_match(r)
    if kind=="missing_document":m.metadata.pop("document_id")
    if kind=="missing_clause":m.metadata.pop("clause_id")
    if kind=="conflicting_raw_id":m.metadata["raw_node_id"]="WRONG"
    e=make_engine(rows=[r],matches=[m]); q=cleaned_query()
    assert retrieval.step_retrieve_hybrid(e,q,[0.1,0.2])==[]
    assert q["retrieval_trace"]["dropped"][0]["reason"].startswith("METADATA_IDENTITY")

def test_opaque_vector_key_enriches_by_raw_metadata():
    r=make_row();m=make_match(r);m.id="opaque-key"
    e=make_engine(rows=[r],matches=[m]);blocks=retrieval.step_retrieve_hybrid(e,cleaned_query(),[0.1,0.2])
    assert blocks[0]["clause_text"]==r["clause_text"]

@pytest.mark.parametrize("level",["Article","Clause","Point"])
@pytest.mark.parametrize("op",["AMENDS","ADDS","REPLACES","REPEALS"])
def test_amendment_level_and_operation_provenance(level,op):
    edges=[{"type":op,"source_id":"S1","source_document_id":"D1","source_label":level,
        "target_id":"T","target_document_id":"D2","target_label":"Point","reason":"SYNTHETIC"},
        {"type":op,"source_id":"S2","source_document_id":"D1","source_label":level,
        "target_id":"T","target_document_id":"D2","target_label":"Point","reason":"SYNTHETIC"}]
    got=context.collect_amendments({"forward_amendments":edges})
    assert len(got)==2 and got[0]["source_id"]=="S1" and got[0]["target_document_id"]=="D2"
    assert "HAS_CLAUSE|HAS_POINT*0..2" in context.NEO4J_CONTEXT_BATCH_QUERY
    assert op in context.NEO4J_CONTEXT_BATCH_QUERY

@pytest.mark.parametrize("meta,expected",[(None,"unknown"),({},"unknown"),({"status":"partial_expired"},"partial"),
    ({"status":"active","date_effective":"2027-01-01"},"inactive"),
    ({"status":"active","date_effective":"2020-01-01"},"active"),
    ({"status":"repealed"},"inactive"),({"status":"active","date_effective":"invalid"},"unknown")])
def test_status_requires_evidence(meta,expected):
    got,s=status(meta)
    assert got["verification_state"]==expected
    assert got["is_active"] is (expected=="active")

def test_db_error_not_active():
    got,s=status(error=True)
    assert got["verification_state"]=="unknown" and got["is_active"] is False

def test_repealed_not_reactivated_by_amendment_edge():
    got,s=status({"status":"repealed"})
    assert not got["is_active"] and not got["has_active_amendment"]
    assert s.run.call_count==1

def test_runtime_writer_config_mismatch_fails_before_resources(monkeypatch):
    from app.rag import engine
    monkeypatch.setattr(engine,"EMBEDDING_MODEL","OTHER")
    with pytest.raises(ValueError,match="WRITER_READER"):
        engine.RagEngine().init()

@pytest.mark.parametrize("model_dim,index_dim,expected",[(768,384,"MODEL_DIMENSION"),(384,768,"INDEX_DIMENSION")])
def test_runtime_dimension_mismatch_uses_only_mock_resources(monkeypatch,model_dim,index_dim,expected):
    from app.rag import engine
    monkeypatch.setattr(engine,"GROQ_API_KEY","SYNTHETIC")
    monkeypatch.setattr(engine,"ChatGroq",Mock())
    model=Mock();model.get_sentence_embedding_dimension.return_value=model_dim
    monkeypatch.setattr(engine,"SentenceTransformer",Mock(return_value=model))
    monkeypatch.setattr(engine,"get_neo4j_client",Mock(return_value=Mock()))
    pc=Mock();pc.describe_index.return_value={"dimension":index_dim}
    monkeypatch.setattr(engine,"Pinecone",Mock(return_value=pc))
    with pytest.raises(ValueError,match=expected):engine.RagEngine().init()
    pc.Index.assert_not_called()

@pytest.mark.parametrize("require_active",[True,False])
def test_unknown_status_filter_is_explicit_and_traced(require_active):
    r=make_row();e=make_engine(rows=[r],matches=[make_match(r)])
    session=e.neo_session().__enter__();original=session.run.side_effect
    def run(query,**params):
        if query==expansion.CYPHER_DOCUMENT_META:
            cursor=Mock();cursor.single.return_value=None;return cursor
        return original(query,**params)
    session.run.side_effect=run
    q=cleaned_query();q["retrieval_policy"]["filters"]["require_active"]=require_active
    result=retrieval.step_retrieve_hybrid(e,q,[0.1,0.2])
    if require_active:
        assert result==[] and q["retrieval_trace"]["dropped"][-1]["reason"]=="STATUS_UNKNOWN"
    else:
        assert len(result)==1 and result[0]["verification_state"]=="unknown" and not result[0]["is_active"]

@pytest.mark.parametrize("op,back",[("AMENDS","AMENDED_BY"),("ADDS","ADDED_IN"),("REPLACES","REPLACED_BY"),("REPEALS","REPEALED_BY")])
def test_backward_edges_preserve_traversal_endpoints(op,back):
    source="SOURCE-3a-K1-đ";target="TARGET-2-K3"
    edge={"type":back,"source_id":target,"source_document_id":"TARGET","source_label":"Clause",
          "target_id":source,"target_document_id":"SOURCE","target_label":"Point"}
    got=context.collect_amendments({"backward_amendments":[edge]})
    assert got[0]["source_id"]==target and got[0]["target_id"]==source and got[0]["type"]==back
    assert back in context.NEO4J_CONTEXT_BATCH_QUERY

def test_context_query_keeps_raw_point_ids_for_traceability():
    assert "id: pt.id" in context.NEO4J_CONTEXT_BATCH_QUERY
    assert "id: cp.id" in context.NEO4J_CONTEXT_BATCH_QUERY

def test_trace_lexical_only_and_rerank_bound():
    rows=[make_row(n,article=str(n)) for n in range(1,4)]
    e=make_engine(rows=rows,lexical=[{**r,"hits":4} for r in rows]);q=cleaned_query()
    result=retrieval.step_retrieve_hybrid(e,q,[0.1,0.2],top_k=2)
    t=q["retrieval_trace"]
    assert t["vector_candidates"]==0 and t["lexical_only_candidates"]==3
    assert len(t["union_ids"])==3 and len(t["anchor_ids"])==2 and len(result)==2
    assert any(d["reason"]=="RERANK_TOP_K" for d in t["dropped"])

def test_expanded_clause_amendments_and_provenance_survive():
    a,b=make_row(1),make_row(2)
    b["forward_amendments"]=[{"type":"REPEALS","source_id":b["clause_id"],"source_label":"Clause",
        "source_document_id":b["document_id"],"target_id":"OTHER-K1","target_document_id":"OTHER","target_label":"Clause"}]
    e=make_engine(rows=[a,b],matches=[make_match(a)]);q=cleaned_query(expansion="siblings",query="SYNTHETIC_CLAUSE_2")
    result=retrieval.step_retrieve_hybrid(e,q,[0.1,0.2])
    block=next(x for x in result if x["pinecone_meta"].get("clause_id")==b["clause_id"])
    assert block["related_amendments"][0]["source_id"]==b["clause_id"]
    assert block["expanded_from"]==[make_match(a).id]

@pytest.mark.parametrize("state",["unknown","partial"])
def test_b5_warning_does_not_claim_expired_for_unverified_status(state):
    from app.rag.steps.context_builder import build_legal_context
    from tests.b2_b5_test._support import make_block
    b=make_block();b.update(is_active=False,verification_state=state)
    lc=build_legal_context(question="SYNTHETIC",cleaned=cleaned_query(),retrieved_blocks=[b])
    assert "hết hiệu lực" not in lc.formatted_context
    assert lc.evidence[0].metadata["verification_state"]==state

def test_enrichment_query_enforces_parent_document_identity():
    query=context.NEO4J_CONTEXT_BATCH_QUERY
    assert "id: m.article_id, document_id: m.document_id" in query
    assert "id: m.clause_id, document_id: m.document_id" in query

def test_structural_expansion_queries_are_bounded():
    for query in (expansion.CYPHER_SIBLINGS_CLAUSES,expansion.CYPHER_DOWN_CHAPTER_TO_ARTICLES):
        assert "LIMIT" in query

def test_reranking_keeps_explicit_dependency_in_existing_expansion_budget():
    a,b=make_row(1,article="1"),make_row(2,article="2")
    a["clause_text"]="SYNTHETIC: khoản 2 Điều 2"
    e=make_engine(rows=[a,b],matches=[make_match(a,score=.9),make_match(b,score=.1)])
    q=cleaned_query()
    result=retrieval.step_retrieve_hybrid(e,q,[0.1,0.2],top_k=1)
    assert {x["pinecone_meta"]["clause_id"] for x in result}=={a["clause_id"],b["clause_id"]}
    dependency=next(x for x in result if x["pinecone_meta"]["clause_id"]==b["clause_id"])
    assert dependency["expanded_from"]==[make_match(a).id] and dependency["expansion_kind"]=="neighbor"
    assert len(q["retrieval_trace"]["anchor_ids"])==1

def test_evidence_snapshot(tmp_path):
    cases={}
    for name in ("vector","lexical","duplicate"):
        r=make_row();m=make_match(r);extra=copy.deepcopy(m);extra.id="alias"
        r["clause_points"][0]["id"]=r["clause_id"]+"-Pa"
        e=make_engine(rows=[r],matches=[] if name=="lexical" else [m,extra] if name=="duplicate" else [m],
            lexical=[{**r,"hits":3}] if name!="vector" else [])
        q=cleaned_query();b=retrieval.step_retrieve_hybrid(e,q,[0.1,0.2])
        cases[name]={"expected_ids":[r["clause_id"]],"actual_ids":[x["pinecone_meta"]["clause_id"] for x in b],
            "text_markers":[x["clause_text"] for x in b],"point_markers":[p["text"] for x in b for p in x["clause_points"]],"trace":q.get("retrieval_trace"),
            "query_namespace":e.get_pinecone_index().query.call_args.kwargs.get("namespace","OMITTED")}
    a,b=make_row(1,article="1"),make_row(2,article="2")
    a["clause_text"]="SYNTHETIC: khoản 2 Điều 2"
    e=make_engine(rows=[a,b],matches=[make_match(a,score=.9),make_match(b,score=.1)])
    q=cleaned_query();blocks=retrieval.step_retrieve_hybrid(e,q,[0.1,0.2],top_k=1)
    cases["dependency"]={"expected_ids":[a["clause_id"],b["clause_id"]],
        "actual_ids":[x["pinecone_meta"]["clause_id"] for x in blocks],"trace":q.get("retrieval_trace"),
        "text_markers":[x["clause_text"] for x in blocks],"point_markers":[p["text"] for x in blocks for p in x["clause_points"]]}
    cases["amendments"]=[]
    for level in ("Article","Clause","Point"):
        for op,back in (("AMENDS","AMENDED_BY"),("ADDS","ADDED_IN"),("REPLACES","REPLACED_BY"),("REPEALS","REPEALED_BY")):
            edges=[{"type":op,"source_id":s,"source_document_id":"D1","source_label":level,
                "target_id":"D2-3a-K1-đ","target_document_id":"D2","target_label":"Point"} for s in ("D1-S1","D1-S2")]
            reverse={"type":back,"source_id":"D2-3a-K1-đ","source_document_id":"D2","source_label":"Point",
                "target_id":"D1-S1","target_document_id":"D1","target_label":level}
            cases["amendments"].append({"level":level,"operation":op,"expected_count":3,
                "expected_edges":edges+[reverse],"actual_edges":context.collect_amendments({"forward_amendments":edges,"backward_amendments":[reverse]})})
    cases["status"]={k:status(v)[0] for k,v in {"missing":None,"repealed":{"status":"repealed"},"partial":{"status":"partial_expired"},"future":{"status":"active","date_effective":"2027-01-01"}}.items()}
    out=tmp_path/"05A_trace.json"
    out.write_text(json.dumps(cases,ensure_ascii=False,indent=2),encoding="utf-8")
