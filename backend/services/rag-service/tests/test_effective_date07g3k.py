"""Offline commencement lookup and admission contracts with synthetic documents."""
import re
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from app.rag.steps import expansion, retrieval, source_lookup
from app.rag.steps.context_builder import build_legal_context, build_sources_from_legal_context
from app.rag.steps.generator import step_generate_answer
from app.rag.steps.scope import DOCUMENT_RESOLUTION
from tests.b2_b5_test._support import cleaned_query, make_engine, make_row


AMENDMENT = {"document_id": "new-law", "chapter_id": "new-ch", "article_id": "new-art"}
ORIGINAL = {"document_id": "old-law", "chapter_id": "old-ch", "article_id": "old-art", "clause_id": "old-k"}
PAIR = {"source": AMENDMENT, "target": ORIGINAL}
START = {"document_id": "new-law", "chapter_id": "new-ch", "article_id": "art-31", "clause_id": "k-4"}
TARGET = {"article_number": "10", "clause_number": "2", "point_number": None}
SCOPE = {"source_document_ids": ["old-law", "new-law"], "target_provisions": [TARGET]}
CONTENTS = "Đối chiếu trước và sau khi sửa đổi khoản 2 Điều 10"
MIXED = CONTENTS + ", và thay đổi này có hiệu lực từ ngày nào?"
DATE = "Luật số 123/2040 có hiệu lực từ ngày nào?"
GENERAL_BODY = "Luật này có hiệu lực thi hành kể từ ngày 01 tháng 7 năm 2040."


def graph(*responses):
    engine = MagicMock()
    run = engine.neo_session.return_value.__enter__.return_value.run
    run.side_effect = responses
    return engine, run


def test_amendment_only_keeps_existing_pair_and_queries():
    engine, run = graph([PAIR])
    diagnostics = {}
    rows = source_lookup.documentary_rows(engine, CONTENTS, SCOPE, ["old-law", "new-law"], diagnostics)
    assert rows == [AMENDMENT, ORIGINAL]
    assert run.call_count == 1 and run.call_args.kwargs["targets"] == []
    assert "commencement_lookup" not in diagnostics


def test_mixed_question_uses_only_the_proved_amending_owner():
    engine, run = graph([PAIR], [START])
    diagnostics = {}
    rows = source_lookup.documentary_rows(engine, MIXED, SCOPE, ["old-law", "new-law"], diagnostics)
    assert rows == [AMENDMENT, ORIGINAL, START]
    pair_query, date_query = run.call_args_list
    assert pair_query.kwargs["targets"] == [TARGET]
    assert date_query.args == (source_lookup._DATED_CLAUSES,)
    assert date_query.kwargs["owners"] == ["new-law"]
    assert diagnostics["commencement_lookup"] == {"document_id": "new-law", "matched": 1}


@pytest.mark.parametrize("date_response", [[], [START, {**START, "clause_id": "ambiguous"}],
                                           [{**START, "document_id": "foreign"}], RuntimeError("graph read failed")])
def test_no_proved_date_keeps_amendment_pair_without_guessing(date_response):
    engine, run = graph([PAIR], date_response)
    assert source_lookup.documentary_rows(engine, MIXED, SCOPE, ["old-law", "new-law"], {}) == [AMENDMENT, ORIGINAL]
    assert run.call_count == 2


def test_unproved_target_falls_back_for_content_but_does_not_supply_a_date():
    engine, run = graph([], [PAIR])
    assert source_lookup.documentary_rows(engine, MIXED, SCOPE, ["old-law", "new-law"], {}) == [AMENDMENT, ORIGINAL]
    assert [call.kwargs["targets"] for call in run.call_args_list] == [[TARGET], []]


def test_multiple_amendment_pairs_cannot_infer_a_single_commencement_owner():
    engine, run = graph([PAIR, {**PAIR, "source": {**AMENDMENT, "document_id": "other-law"}}])
    assert source_lookup.documentary_rows(engine, MIXED, SCOPE, ["old-law", "new-law"], {}) == [AMENDMENT, ORIGINAL]
    assert run.call_count == 1


def test_general_date_can_be_at_another_article_and_clause():
    engine, run = graph([START])
    assert source_lookup.documentary_rows(engine, DATE, {}, ["new-law"], {}) == [START]
    pattern = run.call_args.kwargs["date_pattern"]
    assert re.fullmatch(pattern, GENERAL_BODY)
    assert not re.fullmatch(pattern, "Khoản này có hiệu lực từ ngày 01 tháng 7 năm 2041.")
    assert not re.fullmatch(pattern, GENERAL_BODY[:-1] + ", trừ các trường hợp sau.")


@pytest.mark.parametrize("owners, understanding", [
    (None, {}), ([], {}), (["new-law", "old-law"], {}),
    (["new-law"], {"source_provisions": [TARGET]}),
])
def test_date_lookup_needs_unique_document_scope(owners, understanding):
    engine, run = graph()
    assert source_lookup.documentary_rows(engine, DATE, understanding, owners, {}) == []
    run.assert_not_called()


@pytest.mark.parametrize("state, expected", [
    ("active", None), ("partial_expired", "STATUS_PARTIAL"), ("repealed", "STATUS_INACTIVE")
])
def test_date_reference_flows_through_status_and_admission(state, expected):
    row = make_row(4, document="new-law", article="31")
    row.update(document_type="Luật", document_number="123/2040", clause_text=GENERAL_BODY, clause_points=[])
    engine = make_engine(rows=[row], matches=[], lexical=[])
    session = engine.neo_session.return_value.__enter__.return_value
    original = session.run.side_effect

    def run(statement, **params):
        if statement == DOCUMENT_RESOLUTION:
            return [{"document_id": row["document_id"], "reference_index": 0}]
        if statement == source_lookup._DATED_CLAUSES:
            assert params["owners"] == [row["document_id"]]
            assert re.fullmatch(params["date_pattern"], row["clause_text"])
            return [{key: row[key] for key in ("document_id", "chapter_id", "article_id", "clause_id")}]
        if statement == expansion.CYPHER_DOCUMENT_META:
            return Mock(single=Mock(return_value={"document_id": row["document_id"], "status": state}))
        return original(statement, **params)

    session.run.side_effect = run
    cleaned = cleaned_query(query=DATE)
    cleaned["retrieval_policy"]["filters"]["require_active"] = True
    blocks = retrieval.step_retrieve_hybrid(engine, cleaned, [0.1], query_text=DATE, top_k=1)
    trace = cleaned["retrieval_trace"]
    context = build_legal_context(question=DATE, cleaned=cleaned, retrieved_blocks=blocks)
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Nguồn đã nhận [1]")
    step_generate_answer(llm, DATE, context.formatted_context, legal_context=context)
    sources = build_sources_from_legal_context(context)
    if expected:
        assert trace["status_filter"]["dropped"] == [{"id": "reference:" + row["clause_id"], "reason": expected}]
        assert not llm.invoke.called and not sources
    else:
        assert len(sources) == len(trace["anchor_ids"]) == 1
        sent, = [i for i in context.stats["b6_admission"]["items"] if i["sent"]]
        assert sent["citation_index"] == 1
        assert GENERAL_BODY in sent["text"] == sources[0]["context_block"]
        assert f"[1] {sent['text']}" in llm.invoke.call_args.args[0][-1].content
