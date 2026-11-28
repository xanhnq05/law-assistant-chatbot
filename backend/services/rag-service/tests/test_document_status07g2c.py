"""Status and amendment contracts across synthetic B4, B5 and delivery."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from app.rag import orchestrator
from app.rag.steps import expansion, retrieval
from tests.b2_b5_test._support import cleaned_query, make_engine, make_match, make_row


ORIGINAL = "D-SYNTHETIC-ORIGINAL"
AMENDMENT = "D-SYNTHETIC-AMENDMENT"
ORIGINAL_TEXT = "SYNTHETIC_ORIGINAL_PROVISION"
AMENDMENT_TEXT = "SYNTHETIC_AMENDING_PROVISION"


def run_status_handoff(case, *, verify=False):
    original = make_row(document=ORIGINAL)
    original.update(clause_text=ORIGINAL_TEXT, clause_points=[])
    amendment = make_row(document=AMENDMENT)
    amendment.update(clause_text=AMENDMENT_TEXT, clause_points=[])
    relation = {"type": "AMENDS", "source_document_id": AMENDMENT, "source_id": amendment["clause_id"],
                "target_document_id": ORIGINAL, "target_id": original["clause_id"], "target_label": "Clause"}
    statuses = {ORIGINAL: {"document_id": ORIGINAL, "status": "active"}}
    rows = [original]
    question = "Quy định này có áp dụng với trường hợp của tôi không?"
    if case in ("repealed_with_amendment", "partial_documentary"):
        rows.append(amendment)
        original["backward_amendments"] = [relation]
        amendment["forward_amendments"] = [relation]
        statuses[AMENDMENT] = {"document_id": AMENDMENT, "status": "active"}
        statuses[ORIGINAL]["status"] = "repealed" if case == "repealed_with_amendment" else "partial_expired"
    if case == "partial_documentary":
        question = "Trích nguyên văn bản gốc để đối chiếu."
    if case == "missing_status":
        statuses[ORIGINAL] = None
    if case == "invalid_dates":
        statuses[ORIGINAL].update(effective_from="2030-01-01", effective_to="2020-01-01")
    matches = [make_match(row) for row in rows]
    if case == "empty_id":
        matches[0].metadata["document_id"] = ""

    engine = make_engine(rows=rows, matches=matches)
    session = engine.neo_session.return_value.__enter__.return_value
    original_run = session.run.side_effect
    queries = []
    decisions = []
    actual_allow = retrieval.allow_status

    def run(query, **params):
        if query == expansion.CYPHER_DOCUMENT_META:
            document = params["document_id"]
            row = statuses.get(document)
            queries.append({"kind": "document_status", "document_id": document, "row": row})
            return Mock(single=Mock(return_value=row))
        if query == expansion.CYPHER_DOC_HAS_ACTIVE_AMENDMENT:
            queries.append({"kind": "amendment_exists", "document_id": params["document_id"]})
            return Mock(single=Mock(return_value={"amended_article_id": original["article_id"]}))
        return original_run(query, **params)

    def observe(block, strict, reading, as_of):
        allowed = actual_allow(block, strict, reading, as_of)
        decisions.append({"document": block["law_document_id"], "state": block["verification_state"],
                          "is_active": block["is_active"], "reason": block["status_reason"],
                          "amendments": block["related_amendments"], "applicability": block.get("applicability"),
                          "allowed": allowed})
        return allowed

    session.run.side_effect = run
    cleaned = cleaned_query(query=question)
    cleaned["retrieval_policy"]["filters"]["require_active"] = True
    engine.get_verifier_llm = Mock(return_value=None)
    llm = engine.get_llm.return_value
    llm.invoke.return_value = SimpleNamespace(content="SYNTHETIC_ANSWER [1]")
    snapshots = []
    build_legal_context = orchestrator.build_legal_context

    def build_and_record(**kwargs):
        context = build_legal_context(**kwargs)
        snapshots.append(context)
        return context

    with patch.object(orchestrator, "get_memory", return_value=Mock(stats=lambda: {})), \
         patch.object(orchestrator, "step_clean_query", return_value=cleaned), \
         patch.object(orchestrator, "step_embed_cleaned_query", return_value=[0.1]), \
         patch.object(orchestrator, "build_legal_context", side_effect=build_and_record), \
         patch.object(retrieval, "allow_status", side_effect=observe), \
         patch.object(retrieval, "_today_iso", return_value="2026-09-27"):
        response = orchestrator.run_pipeline(engine, question, verify=verify, generate_followups=False)
    context, = snapshots
    messages = llm.invoke.call_args.args[0] if llm.invoke.called else []
    return {
        "vector_metadata": [match.metadata for match in matches],
        "queries": queries,
        "B4_decisions": decisions,
        "B4_trace": cleaned["retrieval_trace"],
        "B5_evidence": [
            {"evidence_id": e.evidence_id, "owner": e.stable_id.document_id, "is_active": e.is_active,
             "state": e.metadata.get("verification_state"), "applicability": e.metadata.get("applicability"),
             "amendment_context": e.metadata.get("amendment_context")}
            for e in context.evidence
        ],
        "B5_citations": [c.model_dump(mode="json") for c in context.citations],
        "receipt": context.stats["b6_admission"],
        "messages": [{"role": message.type, "content": message.content} for message in messages],
        "answer": response.answer,
        "sources": [source.model_dump(mode="json") for source in response.sources],
        "verification": response.verification.model_dump(mode="json"),
    }


@pytest.mark.parametrize("case, drop, status_reason", [
    ("empty_id", "METADATA_IDENTITY_MISSING", None),
    ("missing_status", "STATUS_UNKNOWN", "MISSING_DOCUMENT"),
    ("invalid_dates", "STATUS_UNKNOWN", "STATUS_LOOKUP_OR_DATE_ERROR"),
])
def test_unverified_identity_or_status_cannot_supply_active_evidence(case, drop, status_reason):
    trace = run_status_handoff(case)
    assert trace["receipt"]["no_context_reasons"] == [drop]
    assert not trace["B5_evidence"] and not trace["B5_citations"]
    assert not trace["receipt"]["invoked"] and not trace["messages"] and not trace["sources"]
    assert "hết hiệu lực" not in trace["answer"]
    if status_reason is None:
        assert trace["queries"] == [] and trace["B4_decisions"] == []
    else:
        decision, = trace["B4_decisions"]
        assert decision["reason"] == status_reason
        assert decision["state"] == "unknown" and not decision["is_active"] and not decision["allowed"]


@pytest.mark.parametrize("verify", [False, True])
def test_active_amendment_does_not_admit_inactive_original(verify):
    trace = run_status_handoff("repealed_with_amendment", verify=verify)
    assert [query["kind"] for query in trace["queries"]] == ["document_status", "document_status"]
    decisions = {item["document"]: item for item in trace["B4_decisions"]}
    assert decisions[ORIGINAL]["amendments"] == decisions[AMENDMENT]["amendments"]
    assert decisions[ORIGINAL]["amendments"][0]["type"] == "AMENDS"
    assert decisions[ORIGINAL]["state"] == "inactive" and not decisions[ORIGINAL]["allowed"]
    assert decisions[AMENDMENT]["state"] == "active" and decisions[AMENDMENT]["allowed"]
    assert {d["reason"] for d in trace["B4_trace"]["status_filter"]["dropped"]} == {"STATUS_INACTIVE"}
    evidence, = trace["B5_evidence"]
    assert evidence["owner"] == AMENDMENT
    edge, = evidence["amendment_context"]
    assert edge["target_evidence_id"] is None and not edge["target_text_available"]
    citation, = trace["B5_citations"]
    item, = trace["receipt"]["items"]
    source, = trace["sources"]
    assert item["sent"] and item["citation_index"] == 1
    assert item["evidence_id"] == citation["evidence_id"] == evidence["evidence_id"]
    assert source["law_document_number"] == AMENDMENT and item["text"] == source["context_block"]
    assert AMENDMENT_TEXT in source["context_block"] and ORIGINAL_TEXT not in source["context_block"]
    assert f"[1] {item['text']}" in trace["messages"][-1]["content"]
    assert ORIGINAL_TEXT not in trace["messages"][-1]["content"]
    assert ("verification_disabled" in trace["verification"]["issues"]) == (not verify)


def test_partial_document_is_source_only_at_provision_level():
    trace = run_status_handoff("partial_documentary")
    evidence = {e["owner"]: e for e in trace["B5_evidence"]}
    original, amendment = evidence[ORIGINAL], evidence[AMENDMENT]
    assert original["state"] == "partial" and not original["is_active"]
    assert original["applicability"]["provision_state"] == "unverified"
    assert original["applicability"]["use"] == "source_only"
    assert original["applicability"]["conclusion_allowed"] is False
    assert amendment["state"] == "active" and amendment["applicability"] is None
    assert "chỉ dùng để đối chiếu" in trace["messages"][-1]["content"].lower()
