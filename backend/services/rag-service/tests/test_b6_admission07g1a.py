"""B5 → actual B6 messages → API sources, with synthetic documents and no provider."""
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag import orchestrator
from app.rag.steps import generator
from tests.b2_b5_test._support import make_block, make_engine


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    """Keep B5, file attestation, B6, B7 rules and response serialization real."""
    blocks = []
    manifest = {}
    for n, role in enumerate(("ORIGINAL", "SUPPORT", "AMENDMENT"), 1):
        owner = f"D-FIXTURE-{n}"
        block = make_block(n, document=owner, score=1 / n)
        meta = block["pinecone_meta"]
        body = f"{role} · passage {n}"
        block.update(text_source="neo4j", clause_points=[], clause_text=body,
                     context_block=f"{owner} · {body}", law_title=role)
        clause = dict(id=meta["clause_id"], number=str(n), text=body)
        article = dict(id=meta["article_id"], number="1", clauses=[clause])
        chapter = dict(id=meta["chapter_id"], number="I", title=block["chapter_title"],
                       articles=[article])
        document = dict(document=dict(id=owner, number=owner, title=role,
                                      type=block["law_document_type"]), chapters=[chapter])
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        filename = f"{owner}.json"
        (tmp_path / filename).write_bytes(raw)
        manifest[owner] = dict(path=filename, source_json_sha256=hashlib.sha256(raw).hexdigest())
        blocks.append(block)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("RAG_SOURCE_ARTIFACT_MANIFEST", str(manifest_path))
    monkeypatch.setattr(orchestrator, "step_clean_query", lambda _, q, **kw: {"resolved_query": q})
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", lambda *_: [])
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", lambda **kw: blocks)
    monkeypatch.setattr(orchestrator, "get_memory", Mock(return_value=Mock(stats=lambda: {})))
    engine = make_engine()
    engine.get_verifier_llm = Mock(return_value=None)
    llm = engine.get_llm.return_value

    def run(answer="Trả lời [1].", verify=False, question="Đối chiếu các nguồn?"):
        llm.invoke.return_value = SimpleNamespace(content=answer)
        return orchestrator.run_pipeline(engine, question, verify=verify, generate_followups=False)
    return blocks, llm, run


@pytest.mark.parametrize("verify", [False, True])
def test_mismatch_keeps_original_and_amendment_at_indices_one_and_two(pipeline, verify):
    blocks, llm, run = pipeline
    blocks[1].update(context_block="REJECTED_PASSAGE", clause_text="REJECTED_PASSAGE")
    # Keep this test about receipt ordering. Both cited assertions now match their passages.
    answer = f'{blocks[0]["clause_text"]} [1]\n\n{blocks[2]["clause_text"]} [2]'
    response = run(answer, verify=verify)
    system, human = llm.invoke.call_args.args[0]
    assert response.answer == answer
    assert [s.law_document_number for s in response.sources] == ["D-FIXTURE-1", "D-FIXTURE-3"]
    assert [s.source_verification["status"] for s in response.sources] == ["VERIFIED"] * 2
    assert "REJECTED_PASSAGE" not in human.content
    assert "ORIGINAL" in human.content and "AMENDMENT" in human.content
    for index, source in enumerate(response.sources, 1):
        assert f"[{index}] {source.context_block}" in human.content
    items = response.debug["legal_context"]["stats"]["b6_admission"]["items"]
    assert [i["citation_index"] for i in items] == [1, None, 2]
    assert items[1]["reason"] == "SOURCE_ARTIFACT_MISMATCH"
    assert ("verification_disabled" in response.verification.issues) == (not verify)
    assert "36/2024/QH15" not in system.content and "168/2024/NĐ-CP" not in system.content


@pytest.mark.parametrize("index", ["0", "4", "99"])
@pytest.mark.parametrize("verify", [False, True])
def test_invalid_index_withholds_whole_answer(pipeline, index, verify):
    _, _, run = pipeline
    response = run(f"UNSUPPORTED_CLAIM [1][{index}]", verify=verify)
    assert "UNSUPPORTED_CLAIM" not in response.answer and "trích dẫn" in response.answer
    assert len(response.sources) == 3
    assert response.debug["legal_context"]["stats"]["b6_admission"]["invalid_citation_indices"] == [index]


def test_new_documents_unknown_version_remains_unverified(pipeline, monkeypatch):
    _, llm, run = pipeline
    monkeypatch.delenv("RAG_SOURCE_ARTIFACT_MANIFEST")
    response = run("Căn cứ [1][2][3].")
    assert response.answer == "Căn cứ [1][2][3]."
    assert len(response.sources) == 3
    for source in response.sources:
        assert source.source_verification["status"] == "UNVERIFIED"
        assert source.source_provenance is None
        assert source.context_block in llm.invoke.call_args.args[0][-1].content


def test_mismatch_cannot_consume_budget_of_valid_unit(pipeline, monkeypatch):
    blocks, llm, run = pipeline
    blocks[1].update(context_block="X" * 7000, clause_text="MISMATCH")
    required = f"[1] {blocks[0]['context_block']}\n\n---\n\n[2] {blocks[2]['context_block']}"
    monkeypatch.setattr(generator, "SOFT_CONTEXT_LIMIT", len(required))
    response = run()
    assert len(response.sources) == 2
    assert llm.invoke.call_args.args[0][-1].content.endswith(required)


def test_empty_context_returns_no_sources(pipeline):
    blocks, llm, run = pipeline
    blocks.clear()
    response = run()
    llm.invoke.assert_not_called()
    assert response.sources == [] and response.answer


def test_whitespace_question_returns_no_sources(pipeline):
    _, llm, run = pipeline
    response = run(question="   ")
    llm.invoke.assert_not_called()
    assert response.sources == []


def test_invoke_error_does_not_confirm_delivery(pipeline):
    _, llm, run = pipeline
    llm.invoke.side_effect = TimeoutError("timeout")
    response = run()
    assert response.sources == []
    receipt = response.debug["legal_context"]["stats"]["b6_admission"]
    assert receipt["invoked"] and all(not i["sent"] for i in receipt["items"])
