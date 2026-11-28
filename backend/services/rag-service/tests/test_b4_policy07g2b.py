"""Offline checks of B2 policy at the actual vector, lexical, and B5 boundaries."""
from unittest.mock import patch

import pytest

from app.rag.steps import context_builder, lexical, retrieval
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.policy import build_retrieval_policy
from tests.b2_b5_test._support import make_match, make_row
from tests.b2_b5_test.test_scope07e import engine_for


QUESTIONS = {
    "rule_lookup": "Quy tắc nhường đường là gì?",
    "general_info": "Giải thích việc nhường đường.",
    "procedure_lookup": "Thủ tục đăng ký thực hiện thế nào?",
    "scoped_law": "Quy tắc nhường đường theo Luật 900/2030 là gì?",
    "scoped_decree": "Quy tắc nhường đường theo Nghị định 901/2030 là gì?",
    "scoped_both": "So sánh quy tắc trong Luật 900/2030 và Nghị định 901/2030.",
    "unknown_scope": "Quy tắc nhường đường theo Luật 999/2030 là gì?",
}
TYPE_BY_OWNER = {"D-LAW": "Luật", "D-DECREE": "Nghị định"}


def run_handoff(case):
    """Return real policy, B4 call arguments and evidence, using synthetic stores."""
    question = QUESTIONS[case]
    b2 = step_clean_query(None, question)
    law = make_row(document="D-LAW")
    decree = make_row(document="D-DECREE")
    law.update(document_type="Luật", document_number="900/2030")
    decree.update(document_type="Nghị định", document_number="901/2030")
    rows = [law, decree]
    references = b2["query_understanding"]["document_references"]
    resolved = [
        {"reference_index": index, "document_id": row["document_id"]}
        for index, reference in enumerate(references)
        for row in rows
        if (reference["document_type"], reference["number"], reference["year"])
        == (row["document_type"].casefold(), *row["document_number"].split("/"))
    ]

    # The law can only be found by lexical search in this fixture.
    engine = engine_for(rows, matches=[make_match(decree)], documents=resolved)
    session = engine.neo_session.return_value.__enter__.return_value
    original_run = session.run.side_effect
    lexical_filters = []

    def run(query, **params):
        if query != lexical.NEO4J_LEXICAL_SEARCH:
            return original_run(query, **params)
        doc_types, owners = params["doc_types"], params["document_ids"]
        lexical_filters.append({"doc_types": doc_types, "document_ids": owners})
        return [
            {**row, "hits": 5}
            for row in rows
            if (doc_types is None or row["document_type"] in doc_types)
            and (owners is None or row["document_id"] in owners)
        ]

    session.run.side_effect = run
    with patch.object(retrieval, "expand_all", wraps=retrieval.expand_all) as expansion:
        blocks = retrieval.step_retrieve_hybrid(engine, b2, [0.1, 0.2], top_k=5)
    index = engine.get_pinecone_index()
    b5 = context_builder.build_legal_context(question=question, cleaned=b2, retrieved_blocks=blocks)
    return {
        "query": question,
        "B2_intent": b2["intent"],
        "B2_policy": b2["retrieval_policy"],
        "document_references": references,
        "scope": b2["retrieval_trace"]["scope"],
        "pinecone_called": index.query.called,
        "pinecone_filter": index.query.call_args.kwargs["filter"] if index.query.called else None,
        "lexical_filters": lexical_filters,
        "expansion": expansion.call_args.args[2]["expansion"] if expansion.called else None,
        "B4_sources": [
            {"owner": block["law_document_id"], "type": block["law_document_type"],
             "channels": block.get("retrieval_channels", []), "kind": block["expansion_kind"]}
            for block in blocks
        ],
        "B5_request": b5.request.model_dump(mode="json"),
        "B5_owners": sorted({item.stable_id.document_id for item in b5.evidence}),
    }


@pytest.mark.parametrize("intent, expansion", [
    ("rule_lookup", "siblings"), ("general_info", "neighbors"), ("procedure_lookup", "parent"),
])
def test_unscoped_lexical_search_can_recover_law_and_decree(intent, expansion):
    result = run_handoff(intent)
    assert result["B2_intent"] == intent
    assert result["B2_policy"]["filters"] == {"require_active": True, "document_type": None}
    assert result["lexical_filters"] == [{"doc_types": None, "document_ids": None}]
    assert result["pinecone_called"] and result["pinecone_filter"] is None
    assert result["expansion"] == expansion
    law_sources = [s for s in result["B4_sources"] if s["owner"] == "D-LAW"]
    assert any("lexical" in source["channels"] and "vector" not in source["channels"] for source in law_sources)
    assert result["B5_owners"] == sorted(TYPE_BY_OWNER)
    assert result["B5_request"]["retrieval_policy"] == result["B2_policy"]


@pytest.mark.parametrize("case, owners", [
    ("scoped_law", ["D-LAW"]), ("scoped_decree", ["D-DECREE"]),
    ("scoped_both", ["D-DECREE", "D-LAW"]),
])
def test_literal_document_scope_filters_both_channels(case, owners):
    result = run_handoff(case)
    assert result["scope"]["document_ids"] == owners
    assert result["pinecone_filter"] == {"document_id": {"$in": owners}}
    assert result["lexical_filters"] == [{"doc_types": None, "document_ids": owners}]
    assert {source["owner"] for source in result["B4_sources"]} == set(owners)
    assert result["B5_owners"] == owners


def test_unknown_literal_scope_does_not_fall_back_to_other_documents():
    result = run_handoff("unknown_scope")
    assert result["scope"]["document_ids"] == []
    assert result["scope"]["unresolved_references"]
    assert not result["pinecone_called"] and not result["lexical_filters"]
    assert result["B5_owners"] == []


def test_explicit_policy_override_and_other_intent_defaults():
    policy = build_retrieval_policy("rule_lookup", overrides={"filters": {"document_type": "Thông tư"}})
    assert policy["filters"] == {"require_active": True, "document_type": "Thông tư"}
    penalty = build_retrieval_policy("penalty_lookup")
    assert penalty["expansion"] == "siblings"
    assert penalty["filters"] == {"require_active": True, "document_type": "Nghị định"}
    listed = build_retrieval_policy("list_clauses")
    assert (listed["expansion"], listed["intensity"]) == ("none", "list")
    assert listed["filters"] == {"require_active": False, "document_type": None}
