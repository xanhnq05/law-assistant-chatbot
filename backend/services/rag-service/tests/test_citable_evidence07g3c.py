"""Exercise numbered evidence at the B5 → B6 → API boundary without providers."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag import orchestrator
from app.rag.context import build_llm_context
from app.rag.schemas.legal_context import EvidenceItem, StableId
from app.rag.steps.context_builder import build_legal_context
from app.rag.steps.expansion import expand_anchor
from tests.b2_b5_test._support import make_block, make_engine, make_row


def chapter_block(score=0.5):
    return {
        "type": "chapter",
        "score": score,
        "vector_id": "expanded:chapter",
        "law_document_id": "D-TEST",
        "chapter_number": "I",
        "chapter_title": "FIXTURE_HEADING",
        "context_block": "Chương I: FIXTURE_HEADING",
        "citation": "Chương I",
        "pinecone_meta": {"type": "chapter", "document_id": "D-TEST", "chapter_id": "D-TEST-CH-I"},
    }


def article_block(document="D-ARTICLE"):
    row = make_row(document=document)
    row.update(clause_number="", clause_id=None, clause_points=[])
    block = make_block(document=document, score=1)
    block.update(
        type="article",
        article_text=row["article_text"],
        clause_number="",
        clause_text="",
        context_block=build_llm_context(row),
        citation=f"{document}:Điều 1",
    )
    block["pinecone_meta"].update(type="article", clause_id="")
    return block


@pytest.fixture
def run_pipeline(monkeypatch):
    monkeypatch.delenv("RAG_SOURCE_ARTIFACT_MANIFEST", raising=False)
    monkeypatch.setattr(orchestrator, "step_clean_query", lambda _, q, **kw: {"resolved_query": q})
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", lambda *_: [])
    monkeypatch.setattr(orchestrator, "get_memory", Mock(return_value=Mock(stats=lambda: {})))
    engine = make_engine()
    engine.get_verifier_llm = Mock(return_value=None)
    llm = engine.get_llm.return_value

    def run(blocks, *, verify=False, answer="Căn cứ [1].", context=None):
        llm.reset_mock()
        llm.invoke.return_value = SimpleNamespace(content=answer)
        monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", lambda **kw: blocks)
        if context is not None:
            monkeypatch.setattr(orchestrator, "build_legal_context", lambda **kw: context)
        response = orchestrator.run_pipeline(
            engine, "Đối chiếu các căn cứ?", verify=verify, generate_followups=False,
        )
        receipt = response.debug["legal_context"]["stats"]["b6_admission"]
        prompt = llm.invoke.call_args.args[0][-1].content if llm.invoke.called else ""
        return response, receipt, prompt

    return run


@pytest.mark.parametrize("verify", [False, True])
def test_heading_between_article_and_clause_is_not_numbered(run_pipeline, verify):
    clause = make_block(2, document="D-CLAUSE", score=0.1)
    for field in ("law_document_number", "law_document_type", "chapter_title"):
        clause.pop(field)
    article = article_block()
    answer = f'{article["article_text"]} [1]\n\n{clause["clause_text"]} [2]'
    response, receipt, prompt = run_pipeline(
        [article, chapter_block(), clause], verify=verify, answer=answer,
    )
    assert response.answer == answer
    assert [item["citation_index"] for item in receipt["items"]] == [1, None, 2]
    assert receipt["items"][1]["reason"] == "STRUCTURAL_CONTEXT_ONLY"
    assert not receipt["items"][1]["sent"]
    assert "FIXTURE_HEADING" not in prompt
    assert [source.citation for source in response.sources] == ["D-ARTICLE:Điều 1", clause["citation"]]
    for index, source in enumerate(response.sources, 1):
        assert f"[{index}] {source.context_block}" in prompt


@pytest.mark.parametrize("verify", [False, True])
def test_only_structure_returns_fallback_without_invoke(run_pipeline, verify):
    response, receipt, prompt = run_pipeline([chapter_block()], verify=verify)
    assert not receipt["invoked"] and not prompt
    assert receipt["no_context_reasons"] == ["STRUCTURAL_CONTEXT_ONLY"]
    assert response.sources == [] and "chưa đủ căn cứ" in response.answer.lower()


def test_long_clause_uses_whole_evidence_budget_and_heading_uses_none(run_pipeline, monkeypatch):
    from app.rag.steps import generator

    short = make_block(3, score=0.1)
    long = make_block(score=1)
    long.update(clause_text="LONG_BODY " * 700 + "LONG_TAIL", clause_points=[])
    long["context_block"] = long["clause_text"]
    response, receipt, prompt = run_pipeline([long, chapter_block(), short])
    assert [item["reason"] for item in receipt["items"]] == [
        "CONTEXT_BUDGET", "STRUCTURAL_CONTEXT_ONLY", "FULL_EVIDENCE",
    ]
    assert "LONG_TAIL" not in prompt and len(response.sources) == 1

    full_size = (
        len(long["context_block"]) + len(short["context_block"]) + 15
        + 2 * len("[Chưa xác minh phiên bản của nguồn trích dẫn.]\n")
    )
    monkeypatch.setattr(generator, "SOFT_CONTEXT_LIMIT", full_size)
    response, receipt, prompt = run_pipeline([long, chapter_block(), short])
    assert len(response.sources) == 2
    assert "LONG_TAIL" in prompt and "FIXTURE_HEADING" not in prompt
    assert receipt["context_chars"] == full_size


@pytest.mark.parametrize("doc_id, indexed_id", [(None, None), ("D-OWNER", "D-OTHER")])
def test_clause_without_consistent_owner_is_omitted(run_pipeline, doc_id, indexed_id):
    clause = make_block()
    clause["law_document_id"] = doc_id
    clause["pinecone_meta"]["document_id"] = indexed_id
    response, receipt, prompt = run_pipeline([clause])
    assert receipt["items"][0]["reason"] == "SOURCE_IDENTITY_UNRESOLVED"
    assert not prompt and not response.sources


def test_structured_clause_with_content_but_no_segment_list_is_admitted(run_pipeline):
    context = build_legal_context(question="Đối chiếu các căn cứ?", cleaned={}, retrieved_blocks=[])
    context.evidence = [
        EvidenceItem(
            evidence_id="EV-001",
            node_type="Clause",
            stable_id=StableId(document_id="D-ARCHIVE", clause_id="D-ARCHIVE-K1"),
            content="Nguyên văn khoản được lưu trong EvidenceItem.",
            context_block="Khoản 1: Nguyên văn khoản được lưu trong EvidenceItem.",
            metadata={"citation": "D-ARCHIVE Khoản 1", "raw_legal_segments": []},
        ),
    ]
    response, receipt, prompt = run_pipeline([], context=context)
    assert receipt["items"][0]["reason"] == "FULL_EVIDENCE"
    assert "[1] " in prompt and len(response.sources) == 1


def test_rendered_title_cannot_substitute_for_article_text(run_pipeline):
    article = article_block()
    article["context_block"] = "Điều 1: TEST_ARTICLE"
    response, receipt, prompt = run_pipeline([article])
    assert receipt["items"][0]["reason"] == "STRUCTURAL_CONTEXT_ONLY"
    assert not prompt and not response.sources


def test_c06_parent_expansion_pattern_does_not_create_api_source(run_pipeline):
    row = make_row(document="D-AMENDMENT")
    row.update(chapter_title="CHƯƠNG I (implicit)", clause_number="", clause_id=None)
    anchor = article_block(document=row["document_id"])
    session = Mock()
    session.run.return_value = [row]
    blocks = expand_anchor(lambda: nullcontext(session), anchor, "parent")
    assert len(blocks) == 1 and blocks[0]["context_block"] == "Chương I: CHƯƠNG I (implicit)"
    response, receipt, prompt = run_pipeline([anchor, *blocks])
    assert receipt["items"][1]["reason"] == "STRUCTURAL_CONTEXT_ONLY"
    assert "Chương I: CHƯƠNG I (implicit)" not in prompt
    assert len(response.sources) == 1
