"""Synthetic evidence and mocks. Markers are test data, never legal quotations.

The session mock routes named queries and enforces their RETURN aliases. It is
not a Cypher interpreter: these tests cover Python data flow, not Neo4j syntax.
Unknown queries fail loudly so unrelated calls cannot accidentally reuse rows.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock


def cleaned_query(*, expansion="none", query="SYNTHETIC_QUERY"):
    return {
        "cleaned_query": query, "resolved_query": query,
        "intent": "general_info", "key_legal_terms": [],
        "retrieval_policy": {"expansion": expansion, "filters": {}},
    }


def make_row(number=1, *, document="D-TEST", article="1"):
    article_id = f"{document}-A-{article}"
    clause_id = f"{article_id}-K{number}"
    return {
        "document_id": document, "document_number": document,
        "document_type": "SYNTHETIC_DOCUMENT", "document_title": "TEST_DOCUMENT",
        "document_issuing_authority": "TEST_ISSUER",
        "document_date_enacted": "2020-01-01",
        "document_date_effective": "2020-01-01",
        "chapter_id": f"{document}-CH-I", "chapter_number": "I",
        "chapter_title": "TEST_CHAPTER", "article_id": article_id,
        "article_number": article, "article_title": "TEST_ARTICLE",
        "article_text": "SYNTHETIC_ARTICLE_BODY",
        "clause_id": clause_id, "clause_number": str(number),
        "clause_text": f"SYNTHETIC_CLAUSE_{number}",
        "clause_points": [{"number": "a", "text": f"SYNTHETIC_POINT_{number}"}],
        "article_points": [], "forward_amendments": [], "backward_amendments": [],
    }


def make_match(row, *, score=0.9):
    kind = "clause" if row.get("clause_id") else "article"
    node_id = row.get("clause_id") or row["article_id"]
    return SimpleNamespace(
        id=f"{kind}:{row['document_id']}:{node_id}", score=score,
        metadata={
            "type": kind,
            **{key: row.get(key) or "" for key in (
                "document_id", "chapter_id", "article_id", "clause_id",
                "article_number", "clause_number", "clause_text",
            )},
            "points_text": "\n".join(p["text"] for p in row.get("clause_points", [])),
        },
    )


def make_block(number=1, *, score=0.0, kind="anchor", document="D-TEST"):
    row = make_row(number, document=document)
    match = make_match(row, score=score)
    return {
        "vector_id": match.id, "type": "clause", "score": score,
        "pinecone_score": score, "citation": f"{document}:A1:K{number}",
        "context_block": f"{row['clause_text']}\n{row['clause_points'][0]['text']}",
        "clause_text": row["clause_text"], "clause_points": row["clause_points"],
        "article_points": [], "article_number": "1", "article_title": "",
        "clause_number": str(number), "chapter_number": "I",
        "chapter_title": "TEST_CHAPTER", "law_document_id": document,
        "law_document_number": document, "law_document_type": "SYNTHETIC_DOCUMENT",
        "pinecone_meta": match.metadata, "expansion_kind": kind,
        "expanded_from": [], "related_amendments": [], "is_active": True,
    }


def make_engine(*, rows=(), matches=(), lexical=(), enrich_error=False):
    from app.rag.context import NEO4J_CONTEXT_BATCH_QUERY
    from app.rag.steps import expansion
    from app.rag.steps.lexical import NEO4J_LEXICAL_SEARCH

    rows = deepcopy(list(rows))
    matches = list(matches)
    session = Mock(spec=["run"])

    def cursor(values):
        class Cursor(list):
            def single(self):
                return self[0] if self else None

        return Cursor(deepcopy(values))

    def project(row, query):
        # Never return article_text/points when the query did not request them.
        aliases = re.findall(r"\bAS\s+(\w+)", query, re.IGNORECASE)
        return {key: deepcopy(row.get(key)) for key in aliases}

    def run(query, **params):
        if query == NEO4J_LEXICAL_SEARCH:
            return cursor(list(lexical))
        if query == expansion.CYPHER_DOCUMENT_META:
            return cursor([{
                "document_id": params["document_id"], "status": "active",
                "effective_from": None, "effective_to": None,
            }])
        if query == NEO4J_CONTEXT_BATCH_QUERY:
            if enrich_error:
                raise RuntimeError("SYNTHETIC_NEO4J_FAILURE")
            result = []
            for hit in params["matches"]:
                found = next((r for r in rows if
                    r["document_id"] == hit["document_id"] and
                    r["article_id"] == hit["article_id"] and
                    (r.get("clause_id") or None) == (hit.get("clause_id") or None)
                ), None)
                if found:
                    result.append({**found, "vector_id": hit["vector_id"]})
            return cursor(result)
        if query == expansion.CYPHER_SIBLINGS_CLAUSES:
            return cursor([project(r, query) for r in rows
                           if r["article_id"] == params["article_id"] and r.get("clause_id")])
        if query == expansion.CYPHER_UP_CLAUSE_TO_ARTICLE:
            return cursor([project(r, query) for r in rows
                           if r.get("clause_id") == params["clause_id"]])
        if query == expansion.CYPHER_UP_ARTICLE_TO_CHAPTER:
            found = next((r for r in rows if r["article_id"] == params["article_id"]), None)
            return cursor([project(found, query)] if found else [])
        if query == expansion.CYPHER_DOWN_CHAPTER_TO_ARTICLES:
            return cursor([project(r, query) for r in rows
                           if r["chapter_id"] == params["chapter_id"] and not r.get("clause_id")])
        raise AssertionError("Unexpected Neo4j query in offline fixture")

    session.run.side_effect = run
    manager = Mock()
    manager.__enter__ = Mock(return_value=session)
    manager.__exit__ = Mock(return_value=False)
    index = Mock(spec=["query"])
    index.query.side_effect = lambda **kwargs: SimpleNamespace(matches=matches[:kwargs["top_k"]])
    embedder = Mock(spec=["encode"])
    embedder.encode.return_value = [SimpleNamespace(tolist=lambda: [0.1, 0.2])]
    engine = Mock(spec=[
        "get_pinecone_index", "get_embedder", "neo_session", "get_llm", "get_cleaner_llm",
    ])
    engine.get_pinecone_index.return_value = index
    engine.get_embedder.return_value = embedder
    engine.neo_session.return_value = manager
    return engine


def scripted_cleaner(query, *, dependent):
    llm = Mock(spec=["invoke"])

    def invoke(messages):
        if "RESOLVE câu hỏi follow-up" in messages[0].content:
            payload = {"resolved_query": query, "history_dependent": dependent}
        else:
            payload = {
                "cleaned_query": f"NORMALIZED_{query}", "intent": "general_info",
                "key_legal_terms": [], "missing_facts": [],
            }
        return SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))

    llm.invoke.side_effect = invoke
    return llm


def strings_in(value):
    """Inspect trace data without imposing a new shape on LegalContext.stats."""
    if isinstance(value, dict):
        return set(value) | set().union(*(strings_in(v) for v in value.values()))
    if isinstance(value, (list, tuple, set)):
        return set().union(*(strings_in(v) for v in value))
    return {value} if isinstance(value, str) else set()
