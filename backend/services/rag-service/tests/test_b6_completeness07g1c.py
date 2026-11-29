"""Check the actual generation request and source mapping with synthetic law only."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag import orchestrator
from tests.b2_b5_test._support import make_block, make_engine


GENERAL = "Người tham gia tình huống X phải thực hiện bước A."
BIKE = "Người đi xe máy trong tình huống X thực hiện bước B."
CAR = "Người lái ô tô trong tình huống X thực hiện bước C."
PENALTY = "Trong tình huống X, mức M chỉ áp dụng nếu có điều kiện Y."
ORIGINAL = "Bản gốc quy định bước A cho tình huống X."
AMENDMENT = "Khoản sửa đổi quy định bước D thay cho bước A ở khoản gốc."
PAST = "Trước đây trợ lý cho rằng luôn áp dụng mức Z."
SUMMARY = "Tóm tắt cũ ghi mọi trường hợp đều chịu mức Z."
# Each case controls the question, delivered provisions and any fallible B2 hints.
CASES = {
    "simple": ("Tôi đi xe máy trong tình huống X, phải làm gì?", [BIKE], []),
    "two_vehicles": ("Trong tình huống X, xe máy và ô tô phải làm gì?", [BIKE, CAR], []),
    "two_dates": ("So sánh yêu cầu ngày 01/06/2020 và 01/06/2024.", [ORIGINAL, AMENDMENT], []),
    "multipart": ("Hành vi nào vi phạm, mức áp dụng và căn cứ là gì?", [GENERAL, PENALTY], []),
    "missing_vehicle": ("Quy tắc chung là gì, còn mức cụ thể thì sao?", [GENERAL, BIKE], ["vehicle_type"]),
    "missing_condition": ("Tôi đi xe máy, mức cụ thể là bao nhiêu?", [PENALTY], ["điều kiện Y"]),
    "spurious_hint": ("Tôi đã nói tôi đi xe máy; quy tắc X là gì?", [BIKE], ["vehicle_type"]),
    "false_premise": ("Vì mọi người đều phải nộp mức Z, tôi cũng phải nộp đúng không?", [PENALTY], []),
    "linked": ("Khoản gốc được sửa thế nào?", [ORIGINAL, AMENDMENT], []),
    "unlinked": ("Hai quy định này có sửa đổi nhau không?", [ORIGINAL, BIKE], []),
    "new_import": ("Quy định của nguồn mới có áp dụng cho trường hợp X?", [GENERAL], []),
    "partial_answer": ("Bước nào bắt buộc và thủ tục khiếu nại ra sao?", [GENERAL], []),
    "history": ("Trong trường hợp đó, mức nào áp dụng?", [PENALTY], ["vehicle_type"]),
    "verify_on": ("Tình huống X cần bước nào?", [GENERAL], []),
    "omitted_endpoint": ("Khoản sửa đổi có thay thế khoản gốc không?", [ORIGINAL, AMENDMENT], []),
}


@pytest.mark.parametrize("case_id", CASES)
def test_generation_contract(case_id, monkeypatch, record_property):
    question, bodies, hints = CASES[case_id]
    blocks = []
    for i, body in enumerate(bodies, 1):
        owner = f"DOC-FIX-{case_id}-{i}"
        block = make_block(i, document=owner, score=1/i)
        block.update(clause_points=[], clause_text=body, context_block=body)
        blocks.append(block)
    if case_id in {"linked", "omitted_endpoint"}:
        original, amendment = blocks
        amendment["related_amendments"] = [dict(
            type="AMENDS", source_id=amendment["pinecone_meta"]["clause_id"],
            source_document_id=amendment["law_document_id"],
            target_id=original["pinecone_meta"]["clause_id"],
            target_document_id=original["law_document_id"],
        )]
        if case_id == "omitted_endpoint":
            original.update(context_block="HIDDEN_BODY " * 1800, law_title="HIDDEN_META")
    if case_id == "two_dates":
        blocks[0].update(effective_from="2019-12-01", effective_to="2021-12-31")
        blocks[1].update(effective_from="2023-11-01", verification_state="partial",
                         applicability={"provision_state": "unverified", "conclusion_allowed": False})
    if case_id == "new_import":
        blocks[0].update(law_date_enacted="2031-02-03", law_title="Quy định giả lập Q",
                         law_issuing_authority="Cơ quan thử nghiệm")
    history = [{"role": "user", "content": "Tôi đi xe máy."}, {"role": "assistant", "content": PAST}]
    resolved = "Trường hợp xe máy, mức nào áp dụng?" if case_id == "history" else question
    memory = Mock()
    memory.get_context_summary.return_value = SUMMARY if case_id == "history" else ""
    memory.get_history_for_query.return_value = history if case_id == "history" else []
    memory.stats.return_value = {}
    monkeypatch.setattr(orchestrator, "get_memory", lambda: memory)
    monkeypatch.delenv("RAG_SOURCE_ARTIFACT_MANIFEST", raising=False)
    monkeypatch.setattr(orchestrator, "step_clean_query", lambda *a, **kw: {
        "resolved_query": resolved, "missing_facts": hints, "retrieval_policy": {"missing_facts": hints},
    })
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", lambda *a: [])
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", lambda **kw: blocks)
    engine = make_engine()
    engine.get_verifier_llm = Mock(return_value=None)
    llm = engine.get_llm.return_value
    expected = [b for b in blocks if b.get("law_title") != "HIDDEN_META"]
    verify = case_id == "verify_on"
    answer = f"{bodies[0]} [1]" if verify else (
        "Kết quả giả lập " + "".join(f"[{i}]" for i in range(1, len(expected) + 1)) + "."
    )
    llm.invoke.return_value = SimpleNamespace(content=answer)
    response = orchestrator.run_pipeline(engine, question, session_id="synthetic",
                                         verify=verify, generate_followups=False)
    system, human = [m.content for m in llm.invoke.call_args.args[0]]
    sources = [s.context_block for s in response.sources]
    owners = [s.law_document_number for s in response.sources]
    record_property("capture", json.dumps(dict(system=system, human=human, sources=sources, owners=owners,
                    answer=response.answer, verification=response.verification.status.value), ensure_ascii=False))
    assert question in human and resolved in human
    assert response.answer == answer
    assert ("verification_disabled" in response.verification.issues) == (not verify)
    assert owners == [b["law_document_number"] for b in expected]
    context, evidence = human.rsplit("Các điều luật liên quan:\n", 1)
    for i, (source, block) in enumerate(zip(sources, expected), 1):
        assert block["context_block"] in source and f"[{i}] {source}" in evidence
    if case_id == "history":
        assert all(text in context and text not in evidence for text in (PAST, SUMMARY))
        assert "Tôi đi xe máy." in context and "ưu tiên nguyên văn" in system
    if hints:
        assert all(h in context for h in hints) and "đã xác nhận" in system
    if case_id == "two_dates":
        assert all(value in context for value in ("2019-12-01", "2021-12-31", "2023-11-01", "unverified"))
        assert "Nguồn 1" in context and "Nguồn 2" in context
    if case_id == "linked":
        assert "Nguồn 2 → AMENDS → Nguồn 1" in context
    if case_id in {"unlinked", "omitted_endpoint"}:
        assert "→ AMENDS →" not in context and "HIDDEN_" not in human
    if case_id == "new_import":
        assert all(value in context for value in ("2031-02-03", owners[0], "Cơ quan thử nghiệm", "Quy định giả lập Q"))
    assert "2-5 câu" not in system
    assert "từng ý" in system and "phần có căn cứ" in system
    assert "tiền đề" in system and "từng thời điểm" in system
    assert "văn bản không liên quan" in system
