"""Expansion must preserve node identity, full text and evidence provenance."""
from __future__ import annotations

from ._support import cleaned_query, make_block, make_row


def test_clause_to_article_parent_is_not_deduped_as_an_anchor(engine_factory, check):
    from app.rag.steps.expansion import expand_all

    row = make_row()
    engine = engine_factory(rows=[row])
    expanded, _ = expand_all(engine.neo_session, [make_block(1)], {"expansion": "parent"})
    check([b["type"] for b in expanded], ["article"])


def test_article_expansion_builder_preserves_raw_body_and_points(check):
    from app.rag.steps.expansion import _build_block_from_article_row

    row = make_row()
    row.update(clause_id=None, clause_number=None, clause_text=None, clause_points=[],
               article_points=[{"clause": "1", "number": "a", "text": "SYNTHETIC_ARTICLE_POINT"}])
    block = _build_block_from_article_row(row, "ANCHOR", row["document_id"], kind="up")
    check({"article_body": row["article_text"] in block["context_block"],
           "point_body": "SYNTHETIC_ARTICLE_POINT" in block["context_block"]},
          {"article_body": True, "point_body": True})


def test_chapter_to_article_expansion_keeps_body_and_points(engine_factory, check):
    from app.rag.steps.expansion import expand_anchor

    row = make_row()
    row.update(clause_id=None, clause_number=None, clause_text=None, clause_points=[],
               article_points=[{"clause": "1", "number": "a", "text": "SYNTHETIC_DOWN_POINT"}])
    engine = engine_factory(rows=[row])
    anchor = {
        "vector_id": "CHAPTER_ANCHOR", "type": "chapter",
        "pinecone_meta": {"document_id": row["document_id"], "chapter_id": row["chapter_id"]},
    }
    expanded = expand_anchor(engine.neo_session, anchor, "neighbors")
    text = "\n".join(b["context_block"] for b in expanded)
    check({"article_body": row["article_text"] in text,
           "point_body": "SYNTHETIC_DOWN_POINT" in text},
          {"article_body": True, "point_body": True})


def test_sibling_expansion_keeps_clause_and_point_bodies(engine_factory, check):
    from app.rag.steps.expansion import expand_all

    row = make_row(2)
    engine = engine_factory(rows=[make_row(1), row])
    expanded, _ = expand_all(engine.neo_session, [make_block(1)], {"expansion": "siblings"})
    check({"clauses": [b["pinecone_meta"]["clause_id"] for b in expanded],
           "point_preserved": row["clause_points"][0]["text"] in expanded[0]["context_block"]},
          {"clauses": [row["clause_id"]], "point_preserved": True})


def test_expanded_clause_stays_in_its_chapter_article_hierarchy(engine_factory, check):
    from app.rag.steps.context_builder import build_legal_context
    from app.rag.steps.expansion import expand_all

    row = make_row(2)
    engine = engine_factory(rows=[make_row(1), row])
    expanded, _ = expand_all(engine.neo_session, [make_block(1)], {"expansion": "siblings"})
    context = build_legal_context(question="Q", cleaned=cleaned_query(), retrieved_blocks=expanded)
    paths = [
        [doc.document_id, chapter.chapter_id, article.article_id, clause.clause_id]
        for doc in context.hierarchy.documents for chapter in doc.chapters
        for article in chapter.articles for clause in article.clauses
    ]
    check(paths, [[row[key] for key in ("document_id", "chapter_id", "article_id", "clause_id")]])


def test_shared_sibling_retains_both_anchor_origins(engine_factory, check):
    from app.rag.steps.expansion import expand_all

    anchors = [make_block(1), make_block(2)]
    engine = engine_factory(rows=[make_row(i) for i in (1, 2, 3)])
    expanded, _ = expand_all(engine.neo_session, anchors, {"expansion": "siblings"})
    check(sorted(expanded[0]["expanded_from"]), sorted(a["vector_id"] for a in anchors))
