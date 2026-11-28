"""Synthetic graph rows, actual B5 and B6 entry points. No benchmark IDs or providers."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag.steps.context_builder import build_legal_context, build_sources_from_legal_context
from app.rag.steps.generator import step_generate_answer


def article(owner="fixture", version="v1", tail="bảo quản mẫu nước", prefix=""):
    points = [
        {"id": "early", "number": "a", "text": "niêm phong hộp mẫu"},
        {"id": "long", "number": "b", "text": "hồ sơ khác " * 1600},
        {"id": "tail", "number": "đ", "text": tail},
    ]
    clause = {"id": "group", "number": "8", "text": "Chỉ áp dụng tại phòng kiểm định:"}
    rows = [clause["number"] + ". " + clause["text"], *(p["number"] + ") " + p["text"] for p in points)]
    body = prefix + "\n".join(rows)
    return {"vector_id": owner + "/" + version, "type": "article", "law_document_id": owner,
            "law_document_number": owner, "source_version": version, "source_json_sha256": version * 32,
            "text_source": "neo4j", "verification_state": "unknown", "article_title": "Quản lý mẫu",
            "article_number": "12", "article_text": body, "context_block": body,
            "article_clauses": [clause], "article_points": [dict(p, clause_id="group") for p in points],
            "pinecone_meta": {"document_id": owner, "type":"article", "article_id": "section"}}


def run(blocks, query, **options):
    context = build_legal_context(question=query, cleaned={"resolved_query": query, **options},
                                  retrieved_blocks=blocks)
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="capture")
    step_generate_answer(llm, query, context.formatted_context, legal_context=context)
    message = llm.invoke.call_args.args[0][-1].content if llm.invoke.called else ""
    sources = build_sources_from_legal_context(context)
    return context, sources, message


def test_long_article_tail_has_point_citation_and_exact_parent_conditions():
    opening = "Điều kiện chung về mẫu đặc biệt.\n"
    ctx, sources, message = run([article(prefix=opening)], "Bảo quản mẫu nước thế nào?")
    source = next(s for s in sources if s["source_provenance"]["raw_node_id"] == "tail")
    assert source["citation"].endswith("điểm đ")
    for text in (opening.strip(), "Chỉ áp dụng tại phòng kiểm định:", "bảo quản mẫu nước",
                 "Trạng thái hiệu lực chưa được xác minh"):
        assert text in source["context_block"] and text in message
    assert "hồ sơ khác" not in message
    assert ctx.evidence[0].node_type == "Point"


def test_two_issues_beat_support_and_each_has_own_citation():
    ctx, sources, message = run([article()], "Niêm phong hộp mẫu và bảo quản mẫu nước?")
    first = [s["source_provenance"]["raw_node_id"] for s in sources[:2]]
    assert set(first) == {"early", "tail"}
    assert all(f"[{i}] {s['context_block']}" in message for i, s in enumerate(sources, 1))
    assert ctx.stats["b6_admission"]["context_chars"] <= 6000


@pytest.mark.parametrize("owners,versions", [(("alpha", "beta"), ("v1", "v1")),
                                              (("alpha", "alpha"), ("v1", "v2"))])
def test_same_raw_text_retains_owner_and_version(owners, versions):
    _, sources, _ = run([article(o, v) for o, v in zip(owners, versions)], "Bảo quản mẫu nước?")
    delivered = [(s["law_document_number"], s["source_provenance"]["source_version"]) for s in sources
                 if s["source_provenance"]["raw_node_id"] == "tail"]
    assert sorted(delivered) == sorted(zip(owners, versions))


def test_oversize_required_unit_has_incomplete_receipt_and_no_citation():
    ctx, sources, message = run([article()], "Hồ sơ khác?")
    receipt = ctx.stats["b6_admission"]
    assert receipt["required_coverage"]["state"] == "INCOMPLETE"
    assert any(i["state"] == "omitted" and i["citation_index"] is None for i in receipt["items"])
    assert all(s["source_provenance"]["raw_node_id"] != "long" for s in sources)
    assert "hồ sơ khác hồ sơ khác" not in message


def test_missing_upstream_fact_survives_granular_selection():
    ctx, _, _ = run([article()], "Bảo quản mẫu nước?", missing_facts=["sample_type"])
    assert ctx.stats["selection"]["missing_facts"] == ["sample_type"]


def test_uncertain_owner_never_yields_a_point_citation():
    b = article()
    b["article_points"][-1]["clause_id"] = "other-group"
    _, sources, _ = run([b], "Bảo quản mẫu nước?")
    assert all(s["source_provenance"]["raw_node_id"] != "tail" for s in sources)


def test_dangling_exception_in_aggregate_does_not_become_a_point_condition():
    b = article()
    b["article_text"] += "\nNgoại lệ chưa xác định thuộc khoản nào."
    b["context_block"] = b["article_text"]
    ctx, sources, _ = run([b], "Bảo quản mẫu nước?")
    assert not any(ev.metadata.get("granular") for ev in ctx.evidence)
    assert ctx.stats["selection"]["projection_rejections"][0]["reason"] == "PARENT_CONTEXT_UNRESOLVED"
    assert not sources


def test_conflicting_fingerprints_cannot_supply_new_citation_units():
    b = article()
    b["pinecone_meta"]["source_json_sha256"] = "conflicting fingerprint"
    ctx, sources, _ = run([b], "Bảo quản mẫu nước?")
    assert not any(ev.metadata.get("granular") for ev in ctx.evidence)
    assert not sources


def test_explicit_oversize_parent_stays_incomplete_after_delivering_smaller_unit():
    b = article()
    b["query_reference_match"] = True
    ctx, sources, message = run([b], "Bảo quản mẫu nước?")
    assert any(s["source_provenance"]["raw_node_id"] == "tail" for s in sources)
    assert ctx.stats["b6_admission"]["required_coverage"]["state"] == "INCOMPLETE"
    assert "Phạm vi căn cứ có thể chưa đầy đủ" in message
