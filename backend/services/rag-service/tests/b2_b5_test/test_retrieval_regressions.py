"""Lexical recall and Neo4j text must survive a limited vector candidate pool."""
from __future__ import annotations

import pytest

from ._support import cleaned_query, make_match, make_row


@pytest.mark.parametrize("empty_pinecone", [True, False], ids=["empty-pinecone", "disjoint-candidates"])
def test_lexical_only_clause_enters_b4_candidates(engine_factory, empty_pinecone, check):
    from app.rag.steps.retrieval import step_retrieve_hybrid

    unrelated = make_row(1, article="1")
    target = make_row(2, article="2")
    lexical = [{**target, "hits": 10}]
    engine = engine_factory(rows=[unrelated, target], lexical=lexical,
                            matches=[] if empty_pinecone else [make_match(unrelated)])
    blocks = step_retrieve_hybrid(engine, cleaned_query(), [0.1, 0.2], top_k=2)
    check(target["clause_id"] in {
        (b.get("pinecone_meta") or {}).get("clause_id") or b.get("clause_id")
        for b in blocks
    }, True)


def test_vector_pool_can_satisfy_twenty_requested_anchors(engine_factory, check):
    from app.rag.steps.retrieval import step_retrieve_hybrid

    rows = [make_row(i, article=str(i)) for i in range(1, 21)]
    engine = engine_factory(rows=rows, matches=[make_match(r) for r in rows])
    blocks = step_retrieve_hybrid(engine, cleaned_query(), [0.1, 0.2], top_k=20)
    check(len(blocks), 20)


@pytest.mark.parametrize("enrich_error", [False, True], ids=["missing-graph-row", "graph-error"])
def test_enrichment_failure_preserves_available_metadata_text(engine_factory, enrich_error, check):
    from app.rag.steps.context_builder import build_legal_context
    from app.rag.steps.retrieval import step_retrieve_hybrid

    row = make_row()
    engine = engine_factory(matches=[make_match(row)], enrich_error=enrich_error)
    cleaned = cleaned_query()
    blocks = step_retrieve_hybrid(engine, cleaned, [0.1, 0.2])
    context = build_legal_context(question="SYNTHETIC_QUERY", cleaned=cleaned, retrieved_blocks=blocks)
    text = "\n".join(ev.context_block for ev in context.evidence)
    check({"clause_preserved": row["clause_text"] in text,
           "point_preserved": row["clause_points"][0]["text"] in text},
          {"clause_preserved": True, "point_preserved": True})


def test_successful_enrichment_keeps_clause_and_point_text(engine_factory, check):
    from app.rag.steps.retrieval import step_retrieve_hybrid

    row = make_row()
    engine = engine_factory(rows=[row], matches=[make_match(row)])
    blocks = step_retrieve_hybrid(engine, cleaned_query(), [0.1, 0.2])
    check({"clause": row["clause_text"] in blocks[0]["context_block"],
           "point": row["clause_points"][0]["text"] in blocks[0]["context_block"]},
          {"clause": True, "point": True})
