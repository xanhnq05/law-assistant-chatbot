import pytest
from unittest.mock import Mock
from tests.b2_b5_test._support import cleaned_query,make_row,make_engine,make_match
from app.rag.steps import expansion,retrieval,context_builder,generator

@pytest.mark.parametrize("state,intent,query,keep,source_only",[
 ("partial_expired","rule_lookup","Quy định màu sơn của xe chở trẻ em?",True,True),
 ("partial_expired","penalty_lookup","Tôi bị phạt bao nhiêu hôm nay?",False,False),
 ("partial_expired","rule_lookup","Quy định này còn hiệu lực không?",False,False),
 ("partial_expired","general_info","Trích nguyên văn bản gốc.",True,True),
 ("unknown","rule_lookup","Quy định màu sơn của xe chở trẻ em?",False,False),
 ("partial_expired","rule_lookup","Quy định này có áp dụng với trường hợp của tôi không?",False,False),
 ("repealed","rule_lookup","Quy định màu sơn của xe chở trẻ em?",False,False),
 ("active","rule_lookup","Quy định màu sơn của xe chở trẻ em?",True,False),
])
def test_source_only_admission(state,intent,query,keep,source_only):
    row=make_row();match=make_match(row)
    engine=make_engine(rows=[row],matches=[match])
    session=engine.neo_session().__enter__();orig=session.run.side_effect
    def run(q,**params):
        if q==expansion.CYPHER_DOCUMENT_META:
            cursor=Mock();cursor.single.return_value={"document_id":row["document_id"],"status":state,"date_effective":"2020-01-01"};return cursor
        return orig(q,**params)
    session.run.side_effect=run
    c=cleaned_query(query=query);c["intent"]=intent;c["retrieval_policy"]["filters"]["require_active"]=True
    blocks=retrieval.step_retrieve_hybrid(engine,c,[.1,.2],query_text=query)
    ctx=context_builder.build_legal_context(question=query,cleaned=c,retrieved_blocks=blocks)
    llm=Mock();llm.invoke.return_value.content="capture"
    generator.step_generate_answer(llm,query,ctx.formatted_context,legal_context=ctx)
    assert llm.invoke.called==keep
    if source_only:
        assert not blocks[0]["is_active"] and blocks[0]["verification_state"]=="partial"
        assert "chỉ dùng để đối chiếu" in llm.invoke.call_args.args[0][-1].content.lower() or any("chỉ dùng để đối chiếu" in m.content.lower() for m in llm.invoke.call_args.args[0])
        assert ctx.evidence[0].metadata["applicability"]["conclusion_allowed"] is False
