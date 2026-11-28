"""Historical comparison stays scoped to the proved amendment endpoints."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag.steps import expansion, retrieval, source_lookup
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import build_legal_context, build_sources_from_legal_context
from app.rag.steps.generator import step_generate_answer
from app.rag.steps.scope import DOCUMENT_RESOLUTION, PROVISION_LOOKUP
from tests.b2_b5_test._support import make_engine, make_match, make_row

QUERY = ("Điều 3 Nghị định số 301/2040/NĐ-CP sửa đổi khoản nào của Nghị định số 299/2038/NĐ-CP? "
         "Cho biết nội dung gốc và phần thay đổi.")
ALTERNATIVE = QUERY.replace("nội dung gốc", "quy định trước khi sửa đổi")
CURRENT = QUERY + " Quy định nào đang áp dụng hiện nay?"


@pytest.mark.parametrize("query, old_status, proof_mode, admitted", [
    (QUERY, "partial_expired", "valid", True),
    (ALTERNATIVE, "partial_expired", "valid", True),
    (QUERY, "active", "valid", True),
    (QUERY, "repealed", "valid", False),
    (QUERY, "unknown", "valid", False),
    (CURRENT, "partial_expired", "valid", False),
    (QUERY, "partial_expired", "missing", False),
    (QUERY, "partial_expired", "reverse", False),
    (QUERY, "partial_expired", "ambiguous", False),
    (QUERY, "partial_expired", "stale", False),
])
def test_historical_pair_at_actual_b6(query, old_status, proof_mode, admitted):
    source = make_row(document="new-law", article="3")
    source.update(clause_id=None, clause_number=None, clause_text=None, clause_points=[],
                  article_text="SYNTHETIC_REPLACEMENT", document_number="301/2040/NĐ-CP")
    target = make_row(2, document="old-law", article="14")
    target.update(clause_text="SYNTHETIC_HISTORICAL_RULE", document_number="299/2038/NĐ-CP")
    other = make_row(3, document="partial-neighbor", article="5")
    other.update(clause_text="SYNTHETIC_UNRELATED_PARTIAL")
    edge = dict(source_id=source["article_id"], source_document_id=source["document_id"],
                source_label="Article", type="AMENDS", target_id=target["clause_id"],
                target_document_id=target["document_id"], target_label="Clause", target_number="2")
    if proof_mode in {"valid", "stale"}:
        source["forward_amendments"] = [edge]

    def endpoint(row, body):
        return {key: row[key] for key in ("document_id", "chapter_id", "article_id", "clause_id")} | {
            "verified_text": body, "source_json_sha256": "a" * 64,
        }

    pair = {"source": endpoint(source, source["article_text"]),
            "target": endpoint(target, "STALE_TEXT" if proof_mode == "stale" else target["clause_text"])}
    engine = make_engine(rows=[source, target, other], matches=[make_match(target), make_match(other)])
    session = engine.neo_session.return_value.__enter__.return_value
    run_fixture = session.run.side_effect
    pair_calls = []

    def run(statement, **params):
        if statement == DOCUMENT_RESOLUTION:
            return [{"reference_index": i, "document_id": owner}
                    for i, owner in enumerate(("new-law", "old-law", "partial-neighbor"))]
        if statement == PROVISION_LOOKUP:
            return [endpoint(source, source["article_text"])]
        if statement == source_lookup._AMENDMENT_PAIR:
            pair_calls.append(params)
            assert "-[r:AMENDS]->(c:Clause)" in statement
            assert "r.source_ref=a.id AND r.target_ref=c.id" in statement
            if proof_mode in {"missing", "reverse"}:
                # A reversed edge does not match the source-to-target pattern above.
                return []
            return [pair, pair] if proof_mode == "ambiguous" else [pair]
        if statement == expansion.CYPHER_DOCUMENT_META:
            return Mock(single=Mock(return_value=dict(
                document_id=params["document_id"],
                status={"new-law": "active", "old-law": old_status,
                        "partial-neighbor": "partial_expired"}[params["document_id"]],
            )))
        return run_fixture(statement, **params)

    session.run.side_effect = run
    cleaned = step_clean_query(None, query)
    cleaned["retrieval_policy"]["filters"]["require_active"] = True
    cleaned["retrieval_policy"]["expansion"] = "none"
    # The third owner is available in corpus; add its graph-resolved reference to
    # disambiguate the model-free fixture from an out-of-scope vector drop.
    understanding = cleaned["query_understanding"]
    understanding["document_references"].append(dict(
        document_type="nghị định", number="298", year="2038",
        literal="Nghị định số 298/2038/NĐ-CP", role="source",
    ))
    blocks = retrieval.step_retrieve_hybrid(engine, cleaned, [0.1], query_text=query)
    assert len(pair_calls) == 1
    assert pair_calls[0]["articles"] == [source["article_id"]]
    assert pair_calls[0]["target_owners"] == ["old-law"]
    trace = cleaned["retrieval_trace"]
    assert trace["status_filter"]["source_reading"] is (query != CURRENT)
    assert any(item["reason"] == "STATUS_PARTIAL" and "partial-neighbor" in item["id"]
               for item in trace["status_filter"]["dropped"])
    context = build_legal_context(question=query, cleaned=cleaned, retrieved_blocks=blocks)
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Capture only")
    step_generate_answer(llm, query, context.formatted_context, legal_context=context)
    sent = [item for item in context.stats["b6_admission"]["items"] if item["sent"]]
    sources = build_sources_from_legal_context(context)
    human = llm.invoke.call_args.args[0][-1].content
    assert len(sources) == len(sent) == (2 if admitted else 1)
    for i, (item, result) in enumerate(zip(sent, sources), 1):
        assert item["citation_index"] == i
        assert item["text"] == result["context_block"]
        assert f"[{i}] {item['text']}" in human
    assert ("SYNTHETIC_HISTORICAL_RULE" in human) is admitted
    assert ("→ AMENDS →" in human) is admitted
    if admitted:
        old = next(b for b in blocks if b["law_document_id"] == "old-law")
        assert old["verification_state"] == ("partial" if old_status == "partial_expired" else "active")
        assert old["applicability"]["conclusion_allowed"] is False
        assert "chỉ đối chiếu nội dung, chưa thể kết luận áp dụng" in human
