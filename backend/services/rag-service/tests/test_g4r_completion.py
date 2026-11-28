"""G4R regression across graph scope, B5 selection and the actual B6/B7 contract."""
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag.admission import delivered_evidence
from app.rag.grounding_checks import plate_conduct_in_scope, plate_registration_mismatch
from app.rag.readiness import DocumentReadinessGate
from app.rag.steps import amendment_lookup, cleaner, context_builder, generator, verification
from app.rag.steps.source_lookup import allow_status


Q = "Nghị định 11/2025 sửa đổi và bãi bỏ quy định đăng kiểm xe chuyên dùng thế nào?"
PLATE = "Tôi lái xe máy chuyên dùng kéo rơ moóc, biển gắn trên xe không khớp giấy đăng ký. Có bị phạt không?"
FP = "f" * 64


def endpoint(owner, article, text, point=None):
    clause = f"{owner}-A-{article}-K1"
    return dict(document_id=owner, chapter_id=f"{owner}-CH-I", article_id=f"{owner}-A-{article}",
                clause_id=clause, point_id=f"{clause}-P{point}" if point else None,
                node_id=f"{clause}-P{point}" if point else clause, verified_text=text,
                current_hash=FP, source_json_sha256=FP)


def proved(operation, source, target):
    return dict(operation=operation, hits=3, source=source, target=target, proof_status="valid",
                source_ref=source["node_id"], target_ref=target["node_id"],
                source_text=source["verified_text"], target_text=target["verified_text"])


@pytest.fixture
def chain():
    original = endpoint("D-ORIGINAL", 3, "Nguyên văn về đăng kiểm xe chuyên dùng.")
    changed = endpoint("D-CHANGED", 4, "Nội dung điều khoản sửa đổi.")
    repeal = endpoint("D-REPEAL", 5, "Bãi bỏ nội dung sửa đổi.", point="a")
    return original, changed, repeal


@pytest.mark.parametrize("starting", [0, 1])
def test_proof_traverses_from_either_named_end_and_preserves_independent_ids(chain, starting):
    original, changed, repeal = chain
    calls = []

    def run(cypher, **kw):
        assert cypher == amendment_lookup._LINKS
        calls.append(kw)
        endpoints = kw["seeds"]
        if not endpoints:
            assert kw["owners"] == [chain[starting]["document_id"]]
            return [proved("AMENDS", changed, original)]
        assert {row["node"] for row in endpoints} == {original["node_id"], changed["node_id"]}
        return [proved("REPEALS", repeal, changed)]

    trace = {}
    rows = amendment_lookup.amendment_evidence(SimpleNamespace(neo_session=lambda: nullcontext(SimpleNamespace(run=run))),
                                               Q, [chain[starting]["document_id"]], [], trace, lambda _: True)
    assert len(calls) == 2
    assert {(r["node_id"], r["amendment_role"]) for r in rows} == {
        (original["node_id"], "original"), (changed["node_id"], "amendment"),
        (repeal["node_id"], "repeal"), (changed["node_id"], "original")}
    assert [p["type"] for p in trace["amendment_lookup"]["pairs"]] == ["AMENDS", "REPEALS"]
    assert all(r["verified_text"] for r in rows)


@pytest.mark.parametrize("defect", ["NO_PROOF", "STALE_TARGET", "NOT_READY"])
def test_physical_or_unready_links_do_not_authorize_a_cross_scope_target(chain, defect):
    original, changed, _ = chain
    row = proved("AMENDS", changed, original)
    if defect == "NO_PROOF":
        row.pop("proof_status")
    if defect == "STALE_TARGET":
        original["current_hash"] = "0" * 64
    session = SimpleNamespace(run=Mock(return_value=[row]))
    trace = {}
    rows = amendment_lookup.amendment_evidence(
        SimpleNamespace(neo_session=lambda: nullcontext(session)), Q, [changed["document_id"]], [], trace,
        lambda row: defect != "NOT_READY" or row["document_id"] == changed["document_id"])
    assert not trace["amendment_lookup"]["pairs"]
    assert all(r["document_id"] == changed["document_id"] and not r.get("verified_edge") for r in rows)
    assert session.run.call_count == 1


def block(row, passages=(), *, text=None, unrelated=False):
    owner, article_id, clause_id = (row[k] for k in ("document_id", "article_id", "clause_id"))
    article_number = article_id.rsplit("-", 1)[-1]
    value = text or row["verified_text"]
    title = "Xử phạt người điều khiển xe máy chuyên dùng"
    leaf = {"id": clause_id, "number": "1", "text": value}
    return dict(vector_id=clause_id, type="clause", text_source="neo4j", score=0.9 if unrelated else 0.3,
                law_document_id=owner, law_document_number=owner, law_document_type="Nghị định",
                citation=f"{owner} - Điều {article_number}, Khoản 1", context_block=value,
                article_number=article_number, article_title=title, clause_number="1", clause_text=value,
                article_text=value, article_clauses=[leaf], clause_points=[], article_points=[],
                verification_state="active", is_active=True, source_json_sha256=FP,
                pinecone_meta=dict(document_id=owner, chapter_id=row["chapter_id"], article_id=article_id,
                                   clause_id=clause_id, type="clause"), amendment_passages=list(passages))


def send(context, question, answer):
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content=answer)
    rendered = generator.step_generate_answer(llm, question, "", legal_context=context)
    return rendered, llm.invoke.call_args.args[0][-1].content


def test_b5_reserves_relevant_roles_and_b6_sends_separate_citations(chain):
    original, changed, _ = chain
    pair = dict(type="AMENDS", source_id=changed["node_id"], source_document_id=changed["document_id"],
                target_id=original["node_id"], target_document_id=original["document_id"])
    large = endpoint("D-ORIGINAL", 8, "nội dung bên lề")
    blocks = [block(large, text="nội dung bên lề " * 550, unrelated=True),
              block(changed, [{**changed, "amendment_role": "amendment", "verified_edge": pair}]),
              block(original, [{**original, "amendment_role": "original", "verified_edge": pair}])]
    context = context_builder.build_legal_context(question=Q, cleaned={}, retrieved_blocks=blocks, max_evidence=2)
    _, prompt = send(context, Q, "Đối chiếu quy định [1][2].")
    receipt = context.stats["b6_admission"]
    assert [ev.stable_id.document_id for ev in delivered_evidence(context)] == [changed["document_id"], original["document_id"]]
    assert all(item["state"] == "full" and item["sent"] for item in receipt["items"])
    assert "nguồn [1] và [2]: AMENDS" in prompt
    assert receipt["required_coverage"]["missing_source_roles"] == []
    assert len(context.stats["selection"]["granular_omissions"]) > 0


def test_budget_loss_is_recorded_and_cannot_become_a_verified_relationship(chain):
    original, changed, _ = chain
    candidates = [block(changed, [{**changed, "amendment_role": "amendment"}]),
                  block(original, [{**original, "amendment_role": "original"}], text="Quá dài " * 1100)]
    context = context_builder.build_legal_context(question=Q, cleaned={}, retrieved_blocks=candidates, max_evidence=2)
    _, prompt = send(context, Q, "Đối chiếu quy định [1].")
    coverage = context.stats["b6_admission"]["required_coverage"]
    assert coverage["state"] == "INCOMPLETE"
    assert coverage["missing_source_roles"][0]["document_id"] == original["document_id"]
    assert "Chưa đủ căn cứ cho toàn bộ chuỗi" in prompt


def test_strict_gate_denies_absence_and_b5_gate_exception(monkeypatch, chain):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    assert DocumentReadinessGate(allow_unknown_documents=False).admits("unknown")[0] is False
    assert DocumentReadinessGate(allow_unknown_documents=True).admits("legacy")[0] is True
    unavailable = Mock(side_effect=RuntimeError())
    monkeypatch.setattr("app.rag.readiness.get_readiness_gate", unavailable)
    context = context_builder.build_legal_context(question=Q, cleaned={}, retrieved_blocks=[block(chain[0])])
    assert not context.evidence
    assert context.stats["text_integrity_dropped"][0]["reason"] == "READINESS_GATE_UNAVAILABLE"


def test_date_blocks_future_application_but_allows_marked_comparison():
    future = dict(text_source="neo4j", verification_state="active", law_date_enacted="2027-09-01",
                  law_date_effective="2027-10-01")
    assert not allow_status(future, False, False, "2027-01-09")
    assert allow_status(future, True, True, "2027-01-09")
    assert future["applicability"]["conclusion_allowed"] is False
    assert future["applicability"]["temporal_position"] == "LATER_SOURCE"
    historical = dict(text_source="neo4j", verification_state="partial", law_date_effective="2026-02-01")
    assert allow_status(historical, True, False, "2027-01-09")
    assert historical["applicability"]["conclusion_allowed"] is False


def test_dated_read_selects_the_textual_subject_even_with_amendment_metadata(chain):
    ancient = endpoint("D-TEST", 71, "Cơ quan X quản lý cơ sở dữ liệu về đăng kiểm xe trong phạm vi dân sự.")
    sibling = endpoint("D-TEST", 71, "Cơ quan Y quản lý hồ sơ đăng ký xe phục vụ mục đích nghiệp vụ.")
    candidate = block(ancient, text="Trách nhiệm xây dựng và quản lý các cơ sở dữ liệu:")
    candidate.update(
        verification_state="partial", temporal_position="WITHIN_DOCUMENT_DATES", source_json_sha256=None,
        applicability={"conclusion_allowed": False, "temporal_position": "WITHIN_DOCUMENT_DATES"},
        article_text="Quy định về các cơ sở dữ liệu.",
        article_title="Xây dựng và quản lý các cơ sở dữ liệu",
        related_amendments=[dict(type="AMENDED_BY", target_id="FUTURE-PROVISION")],
        clause_points=[dict(id=ancient["node_id"] + "-Pa", number="a", text=ancient["verified_text"]),
                       dict(id=sibling["node_id"] + "-Pb", number="b", text=sibling["verified_text"])],
    )
    candidate["article_points"] = [dict(point, clause_id=ancient["node_id"]) for point in candidate["clause_points"]]
    question = "Ngày 01/02/2020 thì ai quản lý cơ sở dữ liệu về đăng kiểm xe cơ giới?"
    context = context_builder.build_legal_context(question=question, cleaned={"as_of_date": "2020-02-01"},
                                                  retrieved_blocks=[candidate], max_evidence=1)
    _, prompt = send(context, question, "Theo nguyên văn [1].")
    source, = delivered_evidence(context)
    assert source.stable_id.point_id == ancient["node_id"] + "-Pa"
    assert ancient["verified_text"] in prompt
    assert "FUTURE-PROVISION" not in prompt


def test_cleaner_keeps_the_broad_category_and_drops_invented_paraphrase():
    llm = Mock()
    llm.invoke.return_value.content = json.dumps(dict(cleaned_query="Quản lý dữ liệu ô tô thế nào?",
                                                      key_legal_terms=["ô tô"], missing_facts=["vehicle_type"],
                                                      intent="rule_lookup"))
    b2 = cleaner.step_clean_query(llm, "Quy định về quản lý dữ liệu xe cơ giới là gì?")
    assert "xe cơ giới" in b2["cleaned_query"] and "ô tô" not in b2["cleaned_query"]
    assert b2["vehicle_scope"]["groups"] == [] and "vehicle_type" not in b2["missing_facts"]


def test_wrong_conduct_even_in_the_same_article_is_not_a_match(chain):
    b = block(chain[0])
    assert plate_registration_mismatch(PLATE)
    assert not plate_conduct_in_scope(b, ["Cập nhật hồ sơ đăng kiểm hoặc kiểm định an toàn kỹ thuật."], PLATE)
    assert plate_conduct_in_scope(b, ["Gắn biển số không đúng với chứng nhận đăng ký xe."], PLATE)
    b["article_title"] = "Xử phạt người điều khiển xe mô tô"
    assert not plate_conduct_in_scope(b, ["Gắn biển số không đúng với chứng nhận đăng ký xe."], PLATE)


@pytest.mark.parametrize(("claim", "issue"), [
    ("Mức phạt là 4.000.000 đồng [1].", "UNSUPPORTED_AMOUNT"),
    ("Bị tịch thu biển đăng ký [1].", "UNSUPPORTED_LEGAL_CONSEQUENCE"),
    ("Mức phạt tại khoản 7 Điều 3 là 2.000.000 đồng [1].", "CITATION_PASSAGE_MISMATCH"),
    ("Mức phạt là 2.000.000 đồng [1].", "OMITTED_APPLICABILITY_CONDITION"),
    ("Đây là bản hợp nhất đầy đủ [1].", "UNSUPPORTED_CORPUS_OR_CONSOLIDATION_CLAIM"),
    ("Cơ quan A chịu trách nhiệm tại ngày được hỏi [1].", "TEMPORAL_OVERCLAIM"),
])
def test_b7_refuses_serious_defects_even_with_high_judge_confidence(chain, monkeypatch, claim, issue):
    entry = block(chain[0], text="Trong trường hợp quá hạn, phạt tiền 2.000.000 đồng khi vi phạm kiểm định.")
    if issue == "TEMPORAL_OVERCLAIM":
        entry["applicability"] = {"conclusion_allowed": False}
    context = context_builder.build_legal_context(question=Q, cleaned={}, retrieved_blocks=[entry])
    answer, _ = send(context, Q, claim)
    if issue == "UNSUPPORTED_CORPUS_OR_CONSOLIDATION_CLAIM":
        context.stats["b6_admission"]["required_coverage"]["state"] = "INCOMPLETE"
    monkeypatch.setattr(verification, "_llm_judge", lambda *a: {"confidence": 0.99, "is_grounded": True})
    verified = verification.step_verify_answer(object(), Q, answer, legal_context=context, use_llm_judge=True)
    assert verified.status.value.upper() == "FAIL"
    assert issue in verified.issues


def test_safe_scope_limit_and_minor_judge_issue_are_distinct(chain, monkeypatch):
    entry = block(chain[0], text="Quy định về kiểm định khi thiết bị quá hạn.")
    context = context_builder.build_legal_context(question=PLATE, cleaned={"intent": "penalty_lookup"},
                                                  retrieved_blocks=[entry])
    answer, b6_prompt = send(context, PLATE, "Chưa đủ căn cứ để xác định có bị tịch thu biển số [1].")
    assert "Chưa có điểm/khoản trực tiếp" in b6_prompt
    result = verification.step_verify_answer(None, PLATE, answer, legal_context=context, use_llm_judge=False)
    assert not {"UNSUPPORTED_LEGAL_CONSEQUENCE", "UNSUPPORTED_CONDUCT"} & set(result.issues)
    assert verification.classify_judge_issue("Dài dòng, có thể viết rõ hơn") == "minor"
    assert verification.classify_judge_issue("Dài dòng và thiếu điều kiện áp dụng") == "serious"
