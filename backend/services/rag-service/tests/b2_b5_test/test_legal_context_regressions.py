"""B5 must expose complete text, consistent evidence and stable citation links."""
from __future__ import annotations

from ._support import cleaned_query, make_block, make_match, make_row


def test_raw_article_tail_survives_b4_b5_even_when_display_is_capped(engine_factory, check):
    from app.rag.steps.context_builder import build_legal_context
    from app.rag.steps.retrieval import step_retrieve_hybrid

    row = make_row()
    row.update(clause_id=None, clause_number=None, clause_text=None, clause_points=[],
               article_text="SYNTHETIC_PREFIX " * 300 + "SYNTHETIC_ARTICLE_TAIL")
    engine = engine_factory(rows=[row], matches=[make_match(row)])
    cleaned = cleaned_query()
    blocks = step_retrieve_hybrid(engine, cleaned, [0.1, 0.2])
    context = build_legal_context(question="Q", cleaned=cleaned, retrieved_blocks=blocks)
    check("SYNTHETIC_ARTICLE_TAIL" in context.evidence[0].content, True)


def test_clause_evidence_content_includes_all_point_text(check):
    from app.rag.steps.context_builder import build_legal_context

    context = build_legal_context(question="Q", cleaned=cleaned_query(), retrieved_blocks=[make_block(1)])
    check({"clause": "SYNTHETIC_CLAUSE_1" in context.evidence[0].content,
           "point": "SYNTHETIC_POINT_1" in context.evidence[0].content},
          {"clause": True, "point": True})


def test_formatted_context_uses_only_evidence_retained_by_b5(check):
    from app.rag.steps.context_builder import build_legal_context

    blocks = [make_block(i, score=1 - i / 100) for i in range(1, 13)]
    context = build_legal_context(question="Q", cleaned=cleaned_query(), retrieved_blocks=blocks, max_evidence=10)
    markers = [f"SYNTHETIC_CLAUSE_{i}\n" for i in range(1, 13)]
    actual = [i for i, marker in enumerate(markers, 1) if marker in context.formatted_context]
    check(actual, list(range(1, 11)))


def test_b5_preserves_cross_encoder_priority(check):
    from app.rag.steps.context_builder import build_legal_context
    from app.rag.steps.retrieval import _CrossEncoderReranker
    from unittest.mock import Mock

    high_vector = make_block(1, score=0.9)
    high_rerank = make_block(2, score=0.5)
    model = Mock(spec=["predict"])
    model.predict.return_value = [-5.0, 5.0]
    ranked = _CrossEncoderReranker(model).rerank("Q", [high_vector, high_rerank], top_n=2)
    context = build_legal_context(question="Q", cleaned=cleaned_query(), retrieved_blocks=ranked)
    check([ev.vector_id for ev in context.evidence], [b["vector_id"] for b in ranked])


def test_dedup_uses_finest_node_identity_when_chapter_metadata_is_missing(check):
    from app.rag.steps.context_builder import build_legal_context

    original = make_block(1, score=0.9)
    duplicate = make_block(1, score=0.8)
    duplicate["pinecone_meta"]["chapter_id"] = ""
    context = build_legal_context(question="Q", cleaned=cleaned_query(), retrieved_blocks=[original, duplicate])
    check([ev.stable_id.clause_id for ev in context.evidence], [original["pinecone_meta"]["clause_id"]])


def test_citations_and_response_sources_keep_evidence_order(check):
    from app.rag.steps.context_builder import build_legal_context, build_sources_from_legal_context

    blocks = [make_block(1, score=0.9), make_block(2, score=0.8)]
    context = build_legal_context(question="Q", cleaned=cleaned_query(), retrieved_blocks=blocks)
    sources = build_sources_from_legal_context(context)
    check({"citation_evidence_ids": [c.evidence_id for c in context.citations],
           "source_bodies": [s["context_block"] for s in sources]},
          {"citation_evidence_ids": [e.evidence_id for e in context.evidence],
           "source_bodies": [e.context_block for e in context.evidence]})
