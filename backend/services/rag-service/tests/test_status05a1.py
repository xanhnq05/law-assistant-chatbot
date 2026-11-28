"""Offline status contracts. Synthetic markers, no legal ground truth/Cypher server."""
import json
from unittest.mock import Mock
import pytest
from tests.b2_b5_test._support import make_engine, make_row, make_match, cleaned_query
from app.rag.steps import retrieval, expansion, context_builder, generator

def run_case(state, required):
    row=make_row(); engine=make_engine(rows=[row],matches=[] if state=="no_candidate" else [make_match(row)])
    session=engine.neo_session().__enter__(); original=session.run.side_effect
    def run(query,**params):
        if query==expansion.CYPHER_DOCUMENT_META:
            cursor=Mock()
            if state=="error":raise RuntimeError("SYNTHETIC_DB_FAILURE")
            cursor.single.return_value=None if state=="unknown" else {"document_id":row["document_id"],
                "status":state,"date_effective":"2020-01-01"}
            return cursor
        return original(query,**params)
    session.run.side_effect=run
    q=cleaned_query();q["retrieval_policy"]["filters"]["require_active"]=required
    blocks=retrieval.step_retrieve_hybrid(engine,q,[.1,.2])
    lc=context_builder.build_legal_context(question="SYNTHETIC",cleaned=q,retrieved_blocks=blocks)
    return q,blocks,lc

@pytest.mark.parametrize("state",["active","repealed","unknown","partial_expired","error","no_candidate"])
@pytest.mark.parametrize("required",[True,False])
def test_status_boundary(state,required):
    q,blocks,lc=run_case(state,required)
    expected=0 if state=="no_candidate" or (required and state!="active") else 1
    assert len(blocks)==len(lc.evidence)==len(lc.citations)==expected
    info=lc.stats["status_filter"]
    assert info["before"]==(0 if state=="no_candidate" else 1)
    assert info["after"]==expected
    if blocks:
        actual={"repealed":"inactive","partial_expired":"partial","error":"unknown"}.get(state,state)
        assert blocks[0]["verification_state"]==actual
        assert blocks[0]["is_active"] is (state=="active")
        assert lc.evidence[0].metadata["verification_state"]==actual
        if state!="active":assert any(word in lc.formatted_context for word in ("chưa được xác minh","một phần","hết hiệu lực"))
        if state=="partial_expired":assert blocks[0]["effective_to"] is None
    elif state!="no_candidate":
        reason, detail = {
            "repealed": ("STATUS_INACTIVE", "Theo dữ liệu hiện có"),
            "unknown": ("STATUS_UNKNOWN", "Chưa xác minh được hiệu lực"),
            "partial_expired": ("STATUS_PARTIAL", "chỉ có hiệu lực một phần"),
            "error": ("STATUS_UNKNOWN", "Chưa xác minh được hiệu lực"),
        }[state]
        assert info["dropped"][0]["reason"] == reason
        llm = Mock()
        answer = generator.step_generate_answer(llm, "SYNTHETIC", lc.formatted_context, legal_context=lc)
        llm.invoke.assert_not_called()
        assert detail in answer
        assert "SYNTHETIC_DB_FAILURE" not in answer
        assert lc.stats["b6_admission"]["no_context_reasons"] == [reason]
        assert context_builder.build_sources_from_legal_context(lc) == []

@pytest.mark.parametrize("failure",["model","connect","describe","dimension","index"])
def test_init_failure_cleans_opened_neo_client(monkeypatch,failure):
    from app.rag import engine
    monkeypatch.setattr(engine,"GROQ_API_KEY","SYNTHETIC")
    monkeypatch.setattr(engine,"ChatGroq",Mock())
    model=Mock();model.get_sentence_embedding_dimension.return_value=384
    if failure=="model":model.get_sentence_embedding_dimension.return_value=768
    monkeypatch.setattr(engine,"SentenceTransformer",Mock(return_value=model))
    neo=Mock();monkeypatch.setattr(engine,"get_neo4j_client",Mock(return_value=neo))
    pc=Mock();pc.describe_index.return_value={"dimension":768 if failure=="dimension" else 384}
    if failure=="connect":neo.connect.side_effect=RuntimeError("SYNTHETIC")
    if failure=="describe":pc.describe_index.side_effect=RuntimeError("SYNTHETIC")
    if failure=="index":pc.Index.side_effect=RuntimeError("SYNTHETIC")
    monkeypatch.setattr(engine,"Pinecone",Mock(return_value=pc))
    obj=engine.RagEngine()
    with pytest.raises((RuntimeError,ValueError)):obj.init()
    assert obj._neo_client is None and obj.pinecone_idx is None
    if failure!="model":neo.close.assert_called_once()

def test_status_snapshot(tmp_path):
    data={}
    for state in ("active","repealed","unknown","partial_expired","error","no_candidate"):
        for required in (True,False):
            q,blocks,lc=run_case(state,required)
            data[f"{state}:{required}"]={"count":len(blocks),"ids":[b["vector_id"] for b in blocks],
                "states":[b["verification_state"] for b in blocks],"stats":lc.stats,
                "citations":len(lc.citations),"trace":q.get("retrieval_trace"),"formatted":lc.formatted_context}
    out=tmp_path/"05A1_status.json"
    out.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
