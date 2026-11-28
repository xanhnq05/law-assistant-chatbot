"""Offline B4 anchor selection and B5/B6 handoff using synthetic sources."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag.steps import retrieval
from app.rag.steps.context_builder import build_legal_context, build_sources_from_legal_context
from app.rag.steps.expansion import CYPHER_DOCUMENT_META
from app.rag.steps.generator import step_generate_answer
from tests.b2_b5_test._support import cleaned_query, make_engine, make_match, make_row


QUERY = "Tôi điều khiển xe mô tô vượt đèn đỏ, không gây tai nạn. Mức phạt tiền là bao nhiêu?"
ACT = "Không chấp hành hiệu lệnh của đèn tín hiệu giao thông;"
FINE = "Phạt tiền từ 101 đến 202 đồng đối với các hành vi sau đây:"


def clause(article, vehicle, text=ACT, *, owner="SYNTHETIC"):
    row = make_row(document=owner, article=str(article))
    row.update(document_type="Nghị định", article_title=f"Xử phạt người điều khiển {vehicle}",
               clause_text=FINE, clause_points=[{"number": "a", "text": text}])
    return row


def retrieve(monkeypatch, query, candidates, *, states=None):
    first = clause(90, "xe mô tô", "Không bật còi.")
    second = clause(91, "xe mô tô", "Lắp thiết bị đèn tín hiệu giao thông.")
    engine = make_engine(rows=[first, second, *candidates],
                         matches=[make_match(first, score=0.9), make_match(second, score=0.8)],
                         lexical=[dict(row, hits=10) for row in candidates])
    if states:
        session = engine.neo_session.return_value.__enter__.return_value
        run = session.run.side_effect

        def with_status(statement, **params):
            rows = run(statement, **params)
            if statement == CYPHER_DOCUMENT_META and params["document_id"] in states:
                rows[0]["status"] = states[params["document_id"]]
            return rows

        session.run.side_effect = with_status
    monkeypatch.setattr(retrieval, "_build_reranker", retrieval._NoOpReranker)
    cleaned = cleaned_query(query=query)
    cleaned.update(intent="penalty_lookup")
    cleaned["retrieval_policy"]["filters"]["require_active"] = True
    blocks = retrieval.step_retrieve_hybrid(engine, cleaned, [0.1, 0.2], query_text=query, top_k=2)
    return cleaned, blocks


def test_lexical_clause_replaces_one_anchor_and_reaches_messages(monkeypatch, record_property):
    good = clause(3, "xe mô tô")
    cleaned, blocks = retrieve(monkeypatch, QUERY, [good, clause(4, "xe mô tô", "Đèn tín hiệu giao thông bị hỏng.")])
    trace = cleaned["retrieval_trace"]
    reservation = trace["vehicle_anchor_reservation"]
    assert reservation["selected_id"] == "lexical:" + good["clause_id"]
    assert reservation["replaced_id"] == make_match(clause(91, "xe mô tô")).id
    assert reservation["selected_pool_rank"] == 3
    assert reservation["selected_score"] < reservation["replaced_score"]
    assert len(trace["anchor_ids"]) == 2
    context = build_legal_context(question=QUERY, cleaned=cleaned, retrieved_blocks=blocks)
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Đã nhận nguồn [1]")
    step_generate_answer(llm, QUERY, context.formatted_context, legal_context=context)
    message = llm.invoke.call_args.args[0][-1].content
    receipt = context.stats["b6_admission"]
    sent = [item for item in receipt["items"] if item["sent"]]
    sources = build_sources_from_legal_context(context)
    assert "không gây tai nạn" in message and ACT in message and FINE in message
    assert receipt["context_chars"] <= receipt["soft_limit"]
    assert len(sent) == len(sources)
    for index, (item, source) in enumerate(zip(sent, sources), 1):
        assert item["citation_index"] == index
        assert f"[{index}] {item['text']}" in message
        assert source["context_block"] == item["text"]
    record_property("capture", json.dumps({"reservation": reservation, "receipt": receipt,
                                           "message": message, "sources": sources},
                                          ensure_ascii=False, default=str))


@pytest.mark.parametrize("vehicle", ["xe mô tô", "ô tô", "xe máy chuyên dùng", "xe đạp"])
def test_same_conduct_selects_only_the_named_vehicle(monkeypatch, vehicle):
    rows = [clause(i, name) for i, name in enumerate(
        ["xe mô tô", "ô tô", "xe máy chuyên dùng", "xe đạp"], 1)]
    query = QUERY.replace("xe mô tô", vehicle)
    cleaned, _ = retrieve(monkeypatch, query, rows)
    selected = cleaned["retrieval_trace"]["vehicle_anchor_reservation"]["selected_id"]
    assert selected == "lexical:" + next(r["clause_id"] for r in rows
                                         if r["article_title"] == f"Xử phạt người điều khiển {vehicle}")


@pytest.mark.parametrize(("fact", "expected"), [
    (", không gây tai nạn", 3), ("", 3), (", gây tai nạn", 4), (", có tai nạn", None),
])
def test_accident_condition_controls_reservation(monkeypatch, fact, expected):
    basic = clause(3, "xe mô tô")
    aggravated = clause(4, "xe mô tô", ACT.rstrip(";") + " gây tai nạn giao thông;")
    cleaned, _ = retrieve(monkeypatch, QUERY.replace(", không gây tai nạn", fact), [basic, aggravated])
    reservation = cleaned["retrieval_trace"].get("vehicle_anchor_reservation")
    if expected is None:
        assert reservation is None
    else:
        assert reservation["selected_id"] == "lexical:" + {3: basic, 4: aggravated}[expected]["clause_id"]


@pytest.mark.parametrize("state, reason", [("partial_expired", "STATUS_PARTIAL"), ("repealed", "STATUS_INACTIVE")])
def test_filtered_clause_cannot_be_reserved(monkeypatch, state, reason):
    bad = clause(3, "xe mô tô", owner="FILTERED")
    cleaned, blocks = retrieve(monkeypatch, QUERY, [bad], states={"FILTERED": state})
    trace = cleaned["retrieval_trace"]
    assert {"id": "lexical:" + bad["clause_id"], "reason": reason} in trace["status_filter"]["dropped"]
    assert "vehicle_anchor_reservation" not in trace
    assert all(b["law_document_id"] != "FILTERED" for b in blocks)


@pytest.mark.parametrize(("query", "texts"), [
    ("Vượt đèn đỏ bị phạt bao nhiêu tiền?", [ACT]),
    (QUERY.replace("vượt đèn đỏ", "không vượt đèn đỏ"), [ACT]),
    (QUERY.replace("vượt đèn đỏ", "dừng khi thấy đèn đỏ"), [ACT]),
    (QUERY, ["Lắp đặt đèn tín hiệu giao thông;", "Bảo trì đèn tín hiệu giao thông;"]),
    (QUERY, [ACT, ACT]),
    ("Tôi lái xe mô tô bấm còi, phạt bao nhiêu?", ["Bấm còi trong khu dân cư."]),
])
def test_weak_or_ambiguous_signal_keeps_fallback(monkeypatch, query, texts):
    cleaned, _ = retrieve(monkeypatch, query, [clause(i, "xe mô tô", t) for i, t in enumerate(texts, 3)])
    trace = cleaned["retrieval_trace"]
    assert "vehicle_anchor_reservation" not in trace
    assert trace["anchor_ids"] == [clause(i, "xe mô tô")["clause_id"] for i in (90, 91)]
