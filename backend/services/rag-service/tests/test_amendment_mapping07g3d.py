"""Verify amendment notes against evidence in the actual B6 request."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag import orchestrator
from tests.b2_b5_test._support import make_block, make_engine


PASSAGE = "Đoạn gốc quy định tình huống X."


def clause(owner, text, score):
    block = make_block(document=owner, score=score)
    block.update(clause_text=text, clause_points=[], context_block=text, text_source="neo4j")
    return block


def parent(clause_block, body):
    owner = clause_block["law_document_id"]
    block = make_block(document=owner, score=0.2)
    meta = block["pinecone_meta"]
    clause_id = meta.pop("clause_id")
    meta.update(type="article", clause_number="")
    block.update(
        vector_id=meta["article_id"],
        type="article",
        clause_number="",
        context_block=body,
        article_text=body,
        article_clauses=[{"id": clause_id, "number": "1", "text": PASSAGE}],
        text_source="neo4j",
    )
    return block


def link(source, target, relation="AMENDS"):
    return dict(type=relation, source_document_id=source["law_document_id"],
                source_id=source["pinecone_meta"]["clause_id"],
                target_document_id=target["law_document_id"],
                target_id=target["pinecone_meta"]["clause_id"])


@pytest.fixture
def run(monkeypatch):
    monkeypatch.delenv("RAG_SOURCE_ARTIFACT_MANIFEST", raising=False)
    monkeypatch.setattr(orchestrator, "step_clean_query", lambda _, q, **kw: {"resolved_query": q})
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", lambda *_: [])
    monkeypatch.setattr(orchestrator, "get_memory", Mock(return_value=Mock(stats=lambda: {})))
    engine = make_engine()
    engine.get_verifier_llm = Mock(return_value=None)
    llm = engine.get_llm.return_value
    llm.invoke.return_value = SimpleNamespace(content="Kết quả kiểm thử [1].")

    def capture(blocks, verify=False):
        monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", lambda **kw: blocks)
        response = orchestrator.run_pipeline(
            engine, "Đối chiếu các nguồn?", verify=verify, generate_followups=False,
        )
        receipt = response.debug["legal_context"]["stats"]["b6_admission"]
        notes, evidence = llm.invoke.call_args.args[0][-1].content.rsplit("Các điều luật liên quan:\n", 1)
        assert receipt["context_text"] == evidence
        sent = [i for i in receipt["items"] if i["sent"]]
        assert [i["citation_index"] for i in sent] == list(range(1, len(sent) + 1))
        assert [source.context_block for source in response.sources] == [i["text"] for i in sent]
        assert ("verification_disabled" in response.verification.issues) == (not verify)
        return [line for line in notes.splitlines() if " → " in line], receipt

    return capture


@pytest.mark.parametrize("verify", [False, True])
def test_budget_omitted_parent_cannot_shadow_exact_clause(run, verify):
    revised = clause("DOC-REVISED", "Nội dung sửa đổi.", 1.0)
    original = clause("DOC-ORIGINAL", PASSAGE, 0.8)
    revised["related_amendments"] = [link(revised, original)]
    original["related_amendments"] = [link(original, revised, "AMENDED_BY")]
    oversized = parent(original, PASSAGE + "x" * 6100)
    later = clause("DOC-LATER", "Điều khoản độc lập.", 0.1)
    notes, receipt = run([revised, original, oversized, later], verify=verify)
    assert [item["citation_index"] for item in receipt["items"]] == [1, 2, None, 3]
    assert receipt["items"][2]["reason"] == "CONTEXT_BUDGET"
    assert notes == ["Nguồn 1 → AMENDS → Nguồn 2", "Nguồn 2 → AMENDED_BY → Nguồn 1"]


def test_exact_clause_preferred_even_when_parent_is_sent(run):
    revised = clause("DOC-REVISED", "Nội dung sửa đổi.", 1.0)
    original = clause("DOC-ORIGINAL", PASSAGE, 0.8)
    revised["related_amendments"] = [link(revised, original)]
    notes, receipt = run([revised, original, parent(original, PASSAGE + "\nPhần còn lại của điều.")])
    assert all(i["sent"] for i in receipt["items"])
    assert notes == ["Nguồn 1 → AMENDS → Nguồn 2"]


def test_attested_passage_in_parent_can_supply_endpoint(run):
    revised = clause("DOC-REVISED", "Nội dung sửa đổi.", 1.0)
    original = clause("DOC-ORIGINAL", PASSAGE, 0.8)
    revised["related_amendments"] = [link(revised, original)]
    notes, _ = run([revised, parent(original, PASSAGE + "\nPhần còn lại của điều.")])
    assert notes == ["Nguồn 1 → AMENDS → Nguồn 2"]


def test_exact_point_preferred_over_parent_clause(run):
    revised = clause("DOC-REVISED", "Nội dung sửa đổi.", 1.0)
    original = clause("DOC-ORIGINAL", "Lời dẫn của khoản.", 0.7)
    point_id = original["pinecone_meta"]["clause_id"] + "-Pa"
    point = clause("DOC-ORIGINAL", PASSAGE, 0.8)
    point.update(type="point", point_id=point_id, point_number="a", point_text=PASSAGE)
    point["pinecone_meta"].update(type="point", point_id=point_id)
    original["clause_points"] = [{"id": point_id, "number": "a", "text": PASSAGE}]
    original["context_block"] += "\na) " + PASSAGE
    revised["related_amendments"] = [{**link(revised, original), "target_id": point_id}]
    notes, receipt = run([revised, point, original])
    assert all(item["sent"] for item in receipt["items"])
    assert notes == ["Nguồn 1 → AMENDS → Nguồn 2"]


def test_metadata_for_passage_absent_from_rendered_parent_cannot_supply_endpoint(run):
    revised = clause("DOC-REVISED", "Nội dung sửa đổi.", 1.0)
    original = clause("DOC-ORIGINAL", PASSAGE, 0.8)
    revised["related_amendments"] = [link(revised, original)]
    notes, receipt = run([revised, parent(original, "Phần khác của điều.")])
    assert all(item["sent"] for item in receipt["items"])
    assert notes == []


def test_same_passage_in_another_document_does_not_replace_omitted_endpoint(run):
    revised = clause("DOC-REVISED", "Nội dung sửa đổi.", 1.0)
    original = clause("DOC-ORIGINAL", PASSAGE, 0.8)
    original["context_block"] += "x" * 6100
    revised["related_amendments"] = [link(revised, original)]
    same_text = parent(clause("DOC-OTHER", PASSAGE, 0.1), PASSAGE)
    same_text["article_clauses"][0]["id"] = original["pinecone_meta"]["clause_id"]
    notes, receipt = run([revised, original, same_text])
    assert receipt["items"][1]["reason"] == "CONTEXT_BUDGET"
    assert receipt["items"][1]["sent"] is False
    assert notes == []


def test_multiple_declared_edges_keep_direction_and_are_deduplicated(run):
    revised = clause("DOC-REVISED", "Nội dung sửa đổi.", 1.0)
    original = clause("DOC-ORIGINAL", PASSAGE, 0.8)
    second = clause("DOC-SECOND", "Quy định thứ hai.", 0.7)
    first_edge = link(revised, original)
    revised["related_amendments"] = [first_edge, link(revised, second), first_edge]
    second["related_amendments"] = [link(second, revised, "AMENDED_BY")]
    notes, _ = run([revised, original, second, parent(original, PASSAGE + "\nPhần còn lại.")])
    assert notes == ["Nguồn 1 → AMENDS → Nguồn 2", "Nguồn 1 → AMENDS → Nguồn 3",
                     "Nguồn 3 → AMENDED_BY → Nguồn 1"]
