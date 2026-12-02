"""Evidence precision, legal links and citation compatibility checks."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.core.verification_settings import VerificationSettings
from app.core.models import SourceItem
from app.rag import admission, orchestrator
from app.rag.evidence_integrity import prepare_block
from app.rag.granular import _focused_signals, _inside_band, select_granular
from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo, Scores
from app.rag.steps.context_builder import build_sources_from_legal_context


@pytest.mark.parametrize(("reading", "source", "expected"), [
    ("10 km/h", "từ 10 đến 20 km/h", True),
    ("20 km/h", "từ 10 km/h đến 20 km/h", True),
    ("20 km/h", "từ 10 km/h đến dưới 20 km/h", False),
    ("15 km/h", "từ 10 km/h đến dưới 20 km/h", True),
    ("10 km/h", "trên 10 đến 20 km/h", False),
    ("10 km/h", "không dưới 10 km/h", True),
    ("10 km/h", "dưới 10 km/h", False),
    ("9 km/h", "dưới 10 km/h", True),
    ("10 km/h", "không vượt quá 10 km/h", True),
    ("11 km/h", "không vượt quá 10 km/h", False),
    ("10 km/h", "vượt quá 10 km/h", False),
    ("11 km/h", "vượt quá 10 km/h", True),
    ("0,4 mg/l", "vượt quá 0,25 miligam đến 0,4 miligam/1 lít khí thở", True),
    ("0,25 mg/l", "vượt quá 0,25 miligam/1 lít khí thở", False),
    ("0,3 mg/l, không phải 0,5 mg/l", "vượt quá 0,4 mg/l", False),
    ("0,3 mg/l, không phải 60 mg/100 ml", "vượt quá 50 đến 80 mg/100 ml máu", False),
    ("60 mg/100 ml", "vượt quá 50 miligam đến 80 miligam/100 mililít máu", True),
    ("0,3 mg/l", "vượt quá 50 miligam đến 80 miligam/100 mililít máu", False),
    ("0,3 kg", "vượt quá 0,25 đến 0,4 mg/l", False),
    ("0,3 mg/l hoặc 0,5 mg/l", "vượt quá 0,4 mg/l", False),
    ("0,3 mg/l và 12 km/h", "vượt quá 0,25 đến 0,4 mg/l", False),
])
def test_ranking_band_requires_affirmed_measurement_and_matching_unit(reading, source, expected):
    assert _inside_band(reading, source) is expected


def _point(name, clause, label, text, *, owner="DOC", digest="fixture", score=0.0, eligible=True):
    return prepare_block({
        "granular": True, "vector_id": name, "type": "point", "clause_id": f"K{clause}",
        "point_id": name, "point_text": text, "point_number": label, "clause_number": clause,
        "clause_text": "Điều kiện áp dụng của khoản", "article_id": "A", "article_number": "4",
        "article_title": "Xử phạt người điều khiển xe ô tô", "context_block": text,
        "law_document_id": owner, "text_source": "neo4j", "score": score,
        "applicability": {"conclusion_allowed": eligible},
        "pinecone_meta": {"article_id": "A", "clause_id": f"K{clause}", "point_id": name,
                          "document_id": owner, "source_json_sha256": digest},
    })


def test_focus_uses_legal_text_and_matching_dependency_instead_of_score():
    directly_relevant = _point("direct", "2", "a", "Chạy quá tốc độ quy định từ 10 đến 20 km/h.")
    linked = _point("linked", "4", "b",
                    "Hành vi quy định tại điểm a, điểm b khoản 2 Điều này bị trừ điểm giấy phép lái xe.")
    wrong_point = _point("different-point", "4", "c", "Hành vi tại điểm c khoản 2 Điều này bị tước giấy phép.")
    different_revision = _point("previous-revision", "5", "a", linked["point_text"], digest="other")
    different_document = _point("other-document", "5", "a", linked["point_text"], owner="OTHER")
    different_article = _point("other-article", "5", "a", "Hành vi tại điểm a khoản 2 Điều 5 bị trừ điểm.")
    restricted = _point("restricted", "5", "a", linked["point_text"], eligible=False)
    high_score_wrong_topic = _point("high-score", "3", "a", "Đỗ xe trên cầu.", score=0.99)
    same_article_wrong_topic = _point("zero", "3", "b", "Bấm còi trong khu dân cư.")
    question = "Ô tô chạy quá tốc độ 12 km/h bị xử phạt thế nào?"
    cleaned = {"resolved_query": question, "vehicle_scope": {"status": "single", "groups": ["ô tô"]}}
    diag = {"required_units": [], "unverified_requested": [], "unresolved": False}
    blocks = [high_score_wrong_topic, same_article_wrong_topic, different_revision,
              different_document, different_article, wrong_point, restricted, directly_relevant, linked]
    result = select_granular(blocks, cleaned, question, diag, 10, 6000)
    assert [(b["point_id"], b["evidence_role"]) for b in result] == [
        ("direct", "direct"), ("linked", "supporting"),
    ]
    assert [b["score"] for b in result] == [0.0, 0.0]
    assert diag["linked_support_ids"] == ["linked"]
    assert {item[1] for item in diag["required_units"]} >= {"direct", "linked"}


@pytest.mark.parametrize("question", [
    "So sánh ô tô và mô tô khi chạy quá tốc độ.",
    "Chạy quá tốc độ có ngoại lệ không?",
    "Chạy quá tốc độ bị phạt bao nhiêu và cơ quan nào có thẩm quyền?",
    "Trích Điều 5 Nghị định 01/2025/NĐ-CP về tốc độ.",
])
def test_protected_queries_keep_existing_selection_path(question):
    assert _focused_signals({}, question) == ("", ())


def _evidence(name, *, scores=None, provenance=None, expanded=False):
    return EvidenceItem(
        evidence_id=name,
        context_block="Nội dung căn cứ " + name,
        scores=scores or Scores(),
        expansion_kind="neighbor" if expanded else "anchor",
        metadata={"citation": name, "granular": True, "point_number": "a",
                  "retrieval_scores": provenance, "artifact_verification": {
                      "status": "UNVERIFIED", "reason": "PINNED_ARTIFACT_UNAVAILABLE",
                  }},
    )


def test_receipt_and_legacy_serialization_keep_real_zero_distinct_from_missing():
    items = [
        _evidence("scored", provenance={"pinecone_similarity": 0.0, "lexical_normalized_hits": 1.0},
                  scores=Scores(final_score=0.15, rerank_score=-1.25)),
        _evidence("unsent"),
        _evidence("graph", expanded=True),
    ]
    context = LegalContext(
        request=RequestInfo(original_query="Hỏi", normalized_query="Hỏi", retrieval_query="Hỏi"), evidence=items,
    )
    admission.admit(context)
    receipt = context.stats["b6_admission"]
    receipt["invoked"] = True
    receipt["items"][0]["sent"] = receipt["items"][2]["sent"] = True
    actual = [SourceItem(**item) for item in build_sources_from_legal_context(context)]
    assert [x.citation_index for x in actual] == [1, 3]
    assert [x.point_number for x in actual] == ["a", "a"]
    assert actual[0].score_details.origin == "parent_projection"
    assert actual[0].score_details.pinecone_similarity == 0.0
    assert actual[0].score_details.rerank_score == -1.25
    assert actual[1].score == 0.0 and actual[1].score_details.origin == "graph_expansion"
    assert actual[1].score_details.fusion_score is None
    assert actual[1].source_verification["status"] == "UNVERIFIED"
    legacy = SourceItem(citation="Nguồn cũ", score=0.0, context_block="Nội dung cũ")
    assert legacy.score_details is None and legacy.cited_in_answer is None


@pytest.mark.parametrize("verify, expected", [(False, [True, False]), (True, [False, True])])
def test_cited_flag_reads_final_answer_without_renumbering(verify, expected, monkeypatch):
    from app.core.models import VerificationResult, VerificationStatus
    from tests.b2_b5_test._support import make_block

    question = "Hỏi về cách lập biên bản."
    monkeypatch.setattr("app.core.verification_settings.settings", VerificationSettings(True))
    monkeypatch.setattr(orchestrator, "get_memory", Mock())
    monkeypatch.setattr(orchestrator, "step_embed_cleaned_query", Mock(return_value=[0.1]))
    monkeypatch.setattr(orchestrator, "step_retrieve_hybrid", Mock(return_value=[make_block(1), make_block(2)]))
    b6 = Mock()
    b6.invoke.return_value = SimpleNamespace(content="Đoạn trả lời từ fixture [1].")
    monkeypatch.setattr(orchestrator, "step_verify_answer", Mock(return_value=SimpleNamespace(
        final_answer="Đoạn sau kiểm tra [2].",
        verification=VerificationResult(status=VerificationStatus.WARN, confidence=0.0),
        withheld=False, trace={},
    )))
    engine = SimpleNamespace(get_llm=lambda: b6, get_cleaner_llm=lambda: None, get_verifier_llm=lambda: None)
    response = orchestrator.run_pipeline(engine, question, verify=verify, generate_followups=False)
    assert [s.citation_index for s in response.sources] == [1, 2]
    assert [s.cited_in_answer for s in response.sources] == expected
