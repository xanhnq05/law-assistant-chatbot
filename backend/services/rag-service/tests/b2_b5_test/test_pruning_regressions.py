"""Required evidence and dropped-node traces must survive pruning budgets."""
from __future__ import annotations

from unittest.mock import Mock

from ._support import cleaned_query, make_block, make_match, make_row, strings_in


def test_referenced_clause_and_its_points_survive_expansion_budget(check):
    from app.rag.steps.retrieval import prune_blocks

    anchor = make_block(1, score=0.9)
    anchor["context_block"] = anchor["clause_text"] = "SYNTHETIC_TOPIC xem khoản 12 Điều 1"
    anchor["clause_points"] = []
    distractors = [make_block(i, kind="horizontal") for i in range(2, 11)]
    for block in distractors:
        block["context_block"] = block["clause_text"] = "SYNTHETIC_TOPIC xem khoản Điều"
        block["clause_points"] = []
    required = make_block(12, kind="horizontal")
    required["context_block"] = "SYNTHETIC_REQUIRED_EXCEPTION SYNTHETIC_REQUIRED_POINT"
    required["clause_text"] = "SYNTHETIC_REQUIRED_EXCEPTION"
    required["clause_points"] = [{"number": "a", "text": "SYNTHETIC_REQUIRED_POINT"}]
    kept, _ = prune_blocks([anchor, *distractors, required], "SYNTHETIC_TOPIC")
    text = "\n".join(b["context_block"] for b in kept)
    check({"referenced_clause": required["vector_id"] in {b["vector_id"] for b in kept},
           "required_point": "SYNTHETIC_REQUIRED_POINT" in text},
          {"referenced_clause": True, "required_point": True})


def test_article_number_does_not_make_another_document_a_sibling(check):
    from app.rag.steps.retrieval import prune_blocks

    anchor = make_block(1, score=0.9)
    unrelated = make_block(2, kind="horizontal", document="OTHER")
    for block, text in [(anchor, "alpha"), (unrelated, "beta")]:
        block.update(context_block=text, clause_text=text, clause_points=[])
    kept, _ = prune_blocks([anchor, unrelated], "alpha")
    check([b["law_document_id"] for b in kept], ["D-TEST"])


def test_b5_stats_trace_every_id_dropped_by_b4_pruning(engine_factory, monkeypatch, check):
    from app.rag.steps import retrieval
    from app.rag.steps.context_builder import build_legal_context

    row = make_row(1)
    engine = engine_factory(rows=[row], matches=[make_match(row)])
    expanded = [make_block(i, kind="horizontal") for i in range(2, 13)]
    monkeypatch.setattr(retrieval, "expand_all", Mock(return_value=(expanded, {})))
    original_prune = retrieval.prune_blocks
    observed = {}

    def trace_prune(blocks, query, **kwargs):
        kept, stats = original_prune(blocks, query, **kwargs)
        observed["dropped_ids"] = {b["vector_id"] for b in blocks} - {b["vector_id"] for b in kept}
        return kept, stats

    monkeypatch.setattr(retrieval, "prune_blocks", trace_prune)
    cleaned = cleaned_query(expansion="siblings")
    blocks = retrieval.step_retrieve_hybrid(engine, cleaned, [0.1, 0.2])
    context = build_legal_context(question="Q", cleaned=cleaned, retrieved_blocks=blocks)
    missing = observed["dropped_ids"] - strings_in(context.stats)
    check({"dropped_nodes": len(observed["dropped_ids"]), "untraceable_ids": sorted(missing)},
          {"dropped_nodes": 3, "untraceable_ids": []})


def test_pruning_preserves_direct_anchors_and_their_point_text(check):
    from app.rag.steps.retrieval import prune_blocks

    anchor = make_block(1, score=0.9)
    kept, _ = prune_blocks([anchor], "unrelated query")
    check({"ids": [b["vector_id"] for b in kept],
           "point": "SYNTHETIC_POINT_1" in kept[0]["context_block"]},
          {"ids": [anchor["vector_id"]], "point": True})
