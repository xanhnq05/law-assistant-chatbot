"""B2 decisions must stay consistent through embedding, retrieval and B5."""
from __future__ import annotations

import json
from pathlib import Path


def test_b2_runs_once_per_request(pipeline_run, check):
    check(pipeline_run.cleaner.call_count, 1)


def test_b4_b6_share_the_resolved_query_supplied_to_b3(pipeline_run, check):
    run = pipeline_run
    final = run.legal_context.request.resolved_query
    check({
        "b3_resolved_input": run.embed.call_args.args[1]["resolved_query"],
        "reranker_query": run.retrieve.call_args.kwargs["query_text"],
        "b6_resolved_hint": run.generate.call_args.kwargs["legal_context"].request.resolved_query,
        "b6_verbatim_question": run.generate.call_args.args[1],
    }, {
        "b3_resolved_input": final, "reranker_query": final,
        "b6_resolved_hint": final, "b6_verbatim_question": "Còn ô tô thì sao?",
    })


def test_b5_records_the_exact_text_embedded_by_b3(pipeline_run, check):
    encoded = pipeline_run.engine.get_embedder().encode.call_args.args[0][0]
    check(pipeline_run.legal_context.request.retrieval_query, encoded)


def test_history_decision_for_b6_matches_final_b2_result(pipeline_run, check):
    # B6 still needs the user's earlier facts after B2 resolves a reference.
    check({
        "history_dependent": pipeline_run.legal_context.request.history_dependent,
        "b6_history": pipeline_run.generate.call_args.kwargs["history"],
    }, {"history_dependent": True, "b6_history": [
        {"role": "user", "content": "SYNTHETIC_PREVIOUS_QUESTION"},
        {"role": "assistant", "content": "SYNTHETIC_PREVIOUS_ANSWER"},
    ]})


def test_independent_question_is_not_rewritten_on_llm_fallback(check):
    from app.rag.steps.cleaner import step_clean_query

    cases = Path(__file__).parent / "expected_contracts"
    question = json.loads((cases / "T15.json").read_text(encoding="utf-8"))["input_payload"]["question"]
    history = json.loads((cases / "T22.json").read_text(encoding="utf-8"))["input_payload"]["history"]
    result = step_clean_query(None, question, history=history)
    check({"resolved": result["resolved_query"], "dependent": result["history_dependent"]},
          {"resolved": question, "dependent": False})


def test_cleaner_preserves_thay_the_as_an_operative_phrase(check):
    from app.rag.steps.cleaner import _rule_based_clean

    question = "Văn bản nào thay thế văn bản D-TEST?"
    check(_rule_based_clean(question), question)


def test_resolved_followup_survives_embedding_without_original_pronouns(engine_factory, check):
    from app.rag.steps.embedding import step_embed_cleaned_query

    engine = engine_factory()
    step_embed_cleaned_query(engine, {
        "original": "Còn ô tô thì sao?", "resolved_query": "SYNTHETIC_RESOLVED_QUERY",
        "cleaned_query": "SYNTHETIC_RESOLVED_QUERY", "key_legal_terms": [],
    })
    check(engine.get_embedder().encode.call_args.args[0], ["SYNTHETIC_RESOLVED_QUERY"])
