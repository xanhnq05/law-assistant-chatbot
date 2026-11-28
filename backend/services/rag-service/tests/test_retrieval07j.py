"""Query-only retrieval regressions. All graph IDs below are synthetic."""
from unittest.mock import MagicMock

from app.rag.steps.cleaner import _rule_based_resolve_followup
from app.rag.steps.lexical import canonical_phrases
from app.rag.steps.scope import normalize_query_scope, resolve_scope
from app.rag.steps.source_lookup import documentary_rows


def graph(rows):
    engine = MagicMock()
    engine.neo_session.return_value.__enter__.return_value.run.side_effect = rows
    return engine


def test_short_document_citation_requires_unique_graph_owner():
    scope = normalize_query_scope("Nghị định 45 sửa văn bản nào?")
    assert scope["document_references"][0]["year"] is None
    result = resolve_scope(graph([[{"document_id": x, "reference_index": 0} for x in ("old", "new")]]), scope)
    assert result["document_ids"] == []
    assert result["ambiguous_references"]


def test_malformed_year_does_not_become_short_citation():
    assert not normalize_query_scope("Nghị định 45/20")["document_references"]


def test_operative_target_not_assigned_to_source():
    scope = normalize_query_scope("Điều 2 Nghị định 45/2020 sửa khoản nào của Điều 11?")
    assert [p["article_number"] for p in scope["source_provisions"]] == ["2"]
    assert scope["target_provisions"][0]["document_reference_index"] is None


def test_signal_aspect_colloquial():
    assert "đèn tín hiệu giao thông" in canonical_phrases("đèn đã chuyển sang đỏ nhưng vẫn chạy qua")


def test_equipment_light_is_not_traffic_signal():
    assert "đèn tín hiệu giao thông" not in canonical_phrases("đèn hậu đã đỏ nhưng xe hỏng")


HISTORY = [{"role": "user", "content": "Ô tô của tôi chạy quá tốc độ."},
           {"role": "assistant", "content": "Vượt bao nhiêu km/h?"}]


def test_excess_speed_followup_inherits_driver():
    result = _rule_based_resolve_followup("14 km/h hơn mức ghi trên biển.", HISTORY)
    assert result["history_dependent"]
    assert "ô tô" in result["resolved_query"].lower()
    assert "14 km/h" in result["resolved_query"]


def test_absolute_speed_does_not_become_excess():
    assert not _rule_based_resolve_followup("Tốc độ xe là 14 km/h.", HISTORY)["history_dependent"]


def test_transitional_lookup_requires_subject_match():
    engine = graph([[]])
    assert documentary_rows(engine, "Giấy phép lái tàu cấp trước đây còn dùng được không?", {}, None, {}) == []
    assert engine.neo_session.called


def test_unresolved_owner_never_runs_transitional_lookup():
    engine = graph([])
    assert documentary_rows(engine, "Giấy phép lái tàu cấp trước đây còn dùng được không?", {}, [], {}) == []
    assert not engine.neo_session.called


def test_only_verified_endpoint_can_extend_single_source():
    source = {"document_id":"source", "article_id":"article", "verified_text":"instruction", "source_json_sha256":"abc"}
    target = {"document_id":"target", "article_id":"other", "clause_id":"clause", "verified_text":"original", "source_json_sha256":"def"}
    understanding = {"source_document_ids":["source"], "target_provisions":[{"article_number":"11"}]}
    rows = documentary_rows(graph([[{"source":source, "target":target}]]), "Điều 2 sửa khoản nào của Điều 11?",
                            understanding, ["source"], {}, reference_rows=[source])
    assert rows == [source, target]


def test_ambiguous_verified_endpoints_do_not_extend_single_source():
    src={"document_id":"source","article_id":"article"}
    pairs=[{"source":src,"target":{"document_id":x}} for x in ("one","two")]
    assert documentary_rows(graph([pairs]), "Điều 2 sửa khoản nào?", {"source_document_ids":["source"]},
                            ["source"], {}, reference_rows=[src]) == []


def test_separate_subjects_reserve_one_anchor_each():
    from app.rag.steps.retrieval import vehicle_issue_anchors
    blocks = [{"article_title": "Người điều khiển " + vehicle, "clause_points": [{"text": phrase}],
               "text_source": "neo4j", "vector_id": vehicle} for vehicle, phrase in
              [("xe đạp", "đèn tín hiệu giao thông"), ("ô tô", "chạy quá tốc độ quy định")]]
    assert vehicle_issue_anchors("Tôi đi xe đạp vượt đèn đỏ, anh tôi lái ô tô chạy quá tốc độ.", blocks) == blocks
    assert not vehicle_issue_anchors("Tôi đi xe đạp vượt đèn đỏ, anh tôi cũng vượt đèn đỏ.", blocks)
    assert not vehicle_issue_anchors("Xe đạp chạy quá tốc độ, ô tô vượt đèn đỏ.", blocks)


def test_missing_scope_is_named_in_no_context_response():
    from types import SimpleNamespace
    from app.rag.admission import no_context_message
    context = SimpleNamespace(stats={"b6_admission":{"no_context_reasons":["EXPLICIT_SCOPE_UNRESOLVED_OR_AMBIGUOUS"]},
        "retrieval_trace":{"scope":{"unresolved_references":[{"literal":"Nghị định 12/2099"}]}}})
    assert "Nghị định 12/2099" in no_context_message(context,"Thiếu nguồn")
    context.stats["retrieval_trace"]["scope"] = {}
    assert "12/2099" not in no_context_message(context,"Thiếu nguồn")


def test_indexed_clause_provenance_requires_exact_graph_input():
    from hashlib import sha256
    from app.rag.steps.retrieval import indexed_leaf_matches
    ctx = dict(document_id="doc", chapter_id="chapter", article_id="a", clause_id="c", article_number="2",
               clause_number="1", article_title="Phạm vi", clause_text="Văn bản mẫu.", clause_points=[])
    text = "Điều 2. Phạm vi\nKhoản 1: Văn bản mẫu."
    indexed = dict(ctx, type="clause", raw_node_id="c", metadata_truncated=False, source_json_sha256="a"*64,
                   source_artifact="doc/structured/law.json", text=text, embedding_text_sha256=sha256(text.encode()).hexdigest())
    assert indexed_leaf_matches(indexed, ctx)
    for change in [dict(clause_text="Nội dung khác."), dict(document_id="other"), dict(clause_points=[{"id":"child"}])]:
        assert not indexed_leaf_matches(indexed, dict(ctx, **change))
    assert not indexed_leaf_matches(dict(indexed, metadata_truncated=True), ctx)
    assert not indexed_leaf_matches(dict(indexed, embedding_text_sha256="0"*64), ctx)
