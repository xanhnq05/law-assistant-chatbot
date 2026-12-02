import hashlib
import json
from types import SimpleNamespace

import pytest

from app.core.models import SourceItem
from app.rag.admission import admit, delivered_evidence
from app.rag.provenance import attest_citations, revision_artifact
from app.rag.steps.context_builder import build_sources_from_legal_context


def digest(doc):
    encoded = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


@pytest.fixture
def sources(tmp_path):
    point = {"id": "D-A-1-K1-Pa", "document_id": "D", "clause_id": "D-A-1-K1",
             "number": "a", "text": "Điểm được trích."}
    clause = {"id": "D-A-1-K1", "document_id": "D", "article_id": "D-A-1", "number": "1",
              "text": "Lời dẫn của khoản.", "points": [point]}
    article = {"id": "D-A-1", "document_id": "D", "chapter_id": "D-CH-I", "number": "1",
               "title": "Phạm vi", "text": f"Mở đầu điều.\n1. {clause['text']}\na) {point['text']}",
               "clauses": [clause]}
    doc = {"document": {"id": "D", "number": "1/2024/NĐ-CP", "title": "Nguồn fixture"},
           "chapters": [{"id": "D-CH-I", "document_id": "D", "articles": [article]}]}
    artifact = tmp_path / "law.json"
    artifact.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    entry = {"path": artifact.name, "source_json_sha256": digest(doc), "source_artifact": "D/structured/law.json"}
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"D": entry}), encoding="utf-8")
    return doc, artifact, entry, manifest


def evidence(kind="clause", *, expansion="anchor", granular=False):
    segments = {
        "article": [{"kind": "Article", "node_id": "D-A-1",
                     "text": "Mở đầu điều.\n1. Lời dẫn của khoản.\na) Điểm được trích."}],
        "clause": [{"kind": "Clause", "node_id": "D-A-1-K1", "text": "Lời dẫn của khoản."}],
        "point": [{"kind": "ArticleOpening", "node_id": "D-A-1", "text": "Mở đầu điều."},
                  {"kind": "Clause", "node_id": "D-A-1-K1", "text": "Lời dẫn của khoản."},
                  {"kind": "Point", "node_id": "D-A-1-K1-Pa", "text": "Điểm được trích."}],
    }[kind]
    stable = SimpleNamespace(document_id="D", chapter_id="D-CH-I", article_id="D-A-1",
                             clause_id=None if kind == "article" else "D-A-1-K1",
                             point_id="D-A-1-K1-Pa" if kind == "point" else None)
    return SimpleNamespace(stable_id=stable, evidence_id=kind, expansion_kind=expansion,
                           context_block="\n".join(x["text"] for x in segments), content=segments[-1]["text"],
                           scores=SimpleNamespace(final_score=0.0, rerank_score=None), amendments=[],
                           metadata={"text_source": "neo4j", "law_document_id": "D", "granular": granular,
                                     "citation": "Điều 1", "raw_legal_segments": segments})


@pytest.mark.parametrize("kind", ["article", "clause", "point"])
def test_exact_passages_are_attested_without_fabricating_legacy_revision(sources, kind):
    _, _, entry, manifest = sources
    ev = evidence(kind, granular=kind == "point")
    attest_citations([ev], manifest)
    status = ev.metadata["artifact_verification"]
    assert status["status"] == "VERIFIED"
    assert status["source_version"] is None
    assert status["source_json_sha256"] == entry["source_json_sha256"]
    assert status["raw_node_id"] == ev.metadata["raw_legal_segments"][-1]["node_id"]


@pytest.mark.parametrize(("mode", "status", "reason"), [
    ("file_missing", "UNVERIFIED", "PINNED_ARTIFACT_UNAVAILABLE"),
    ("manifest_missing_entry", "UNVERIFIED", "PINNED_ARTIFACT_UNAVAILABLE"),
    ("manifest_bad_json", "UNVERIFIED", "PINNED_ARTIFACT_UNAVAILABLE"),
    ("entry_missing_path", "MISMATCH", "INVALID_SOURCE_STRUCTURE"),
    ("bad_artifact_json", "MISMATCH", None),
    ("hash_mismatch", "MISMATCH", "ARTIFACT_HASH_OR_OWNER_MISMATCH"),
    ("wrong_owner", "MISMATCH", "ARTIFACT_HASH_OR_OWNER_MISMATCH"),
    ("wrong_version", "MISMATCH", "CLAIMED_VERSION_MISMATCH"),
    ("absent_passage", "UNVERIFIED", "NO_DIRECT_LEGAL_PASSAGE"),
    ("unknown_node", "MISMATCH", "NODE_ABSENT_FROM_ARTIFACT"),
    ("altered_parent_passage", "MISMATCH", "SEGMENT_TEXT_MISMATCH"),
])
def test_attestation_failure_modes_preserve_admission_guard(sources, mode, status, reason):
    doc, artifact, entry, manifest = sources
    ev = evidence("point", granular=True)
    if mode == "file_missing":
        artifact.unlink()
    elif mode == "manifest_missing_entry":
        manifest.write_text("{}", encoding="utf-8")
    elif mode == "manifest_bad_json":
        manifest.write_text("!", encoding="utf-8")
    elif mode == "entry_missing_path":
        manifest.write_text(json.dumps({"D": {"source_json_sha256": digest(doc)}}), encoding="utf-8")
    elif mode == "bad_artifact_json":
        artifact.write_text("!", encoding="utf-8")
    elif mode == "hash_mismatch":
        doc["document"]["title"] = "Đã đổi"
        artifact.write_text(json.dumps(doc), encoding="utf-8")
    elif mode == "wrong_owner":
        doc["document"]["id"] = "OTHER"
        artifact.write_text(json.dumps(doc), encoding="utf-8")
        manifest.write_text(json.dumps({"D": {**entry, "source_json_sha256": digest(doc)}}), encoding="utf-8")
    elif mode == "wrong_version":
        ev.metadata["source_version"] = "another-version"
    elif mode == "absent_passage":
        ev.metadata["raw_legal_segments"].pop()
    elif mode == "unknown_node":
        ev.stable_id.point_id = "absent"
    elif mode == "altered_parent_passage":
        ev.metadata["raw_legal_segments"][1]["text"] += " Đã đổi."

    attest_citations([ev], manifest)
    result = ev.metadata["artifact_verification"]
    assert result["status"] == status
    if reason is not None:
        assert result["reason"] == reason
    if status == "MISMATCH":
        context = SimpleNamespace(evidence=[ev], stats={"b4_count": 1})
        assert not admit(context)
        assert context.stats["b6_admission"]["items"][0]["reason"] == "SOURCE_ARTIFACT_MISMATCH"
        assert not delivered_evidence(context)


def test_catalog_revision_mismatch_is_distinct_from_legacy_missing_revision(sources):
    doc, _, entry, _ = sources
    route = {"law": "D", "revision": "current-revision", "document_sha256": entry["source_json_sha256"],
             "structured": {"key": "D/revisions/current-revision/structured/law.json"}}
    ev = evidence()
    ev.metadata["source_version"] = "wrong-revision"
    attest_citations([ev], None, revisions={"D": revision_artifact(doc, route)})
    assert ev.metadata["artifact_verification"] == {
        "status": "MISMATCH", "reason": "CLAIMED_VERSION_MISMATCH",
    }


def test_graph_expansion_verification_is_independent_of_score(sources):
    _, _, _, manifest = sources
    ev = evidence(expansion="horizontal")
    attest_citations([ev], manifest)
    source = SourceItem(**build_sources_from_legal_context(SimpleNamespace(evidence=[ev], stats={}))[0])
    assert source.source_verification["status"] == "VERIFIED"
    assert source.score == 0.0
    assert source.score_details.model_dump() == {
        "origin": "graph_expansion", "pinecone_similarity": None, "lexical_normalized_hits": None,
        "fusion_score": None, "rerank_score": None,
    }


@pytest.mark.parametrize("granular", [False, True])
def test_zero_raw_positive_fusion_and_negative_rerank_survive_serialization(granular):
    ev = evidence(granular=granular)
    ev.metadata["retrieval_scores"] = {"pinecone_similarity": 0.0, "lexical_normalized_hits": None}
    ev.scores.final_score = 1.2
    ev.scores.rerank_score = -0.4
    source = SourceItem(**build_sources_from_legal_context(SimpleNamespace(evidence=[ev], stats={}))[0])
    assert source.score == 1.2
    assert source.score_details.origin == ("parent_projection" if granular else "retrieval_hit")
    assert source.score_details.pinecone_similarity == 0.0
    assert source.score_details.fusion_score == 1.2
    assert source.score_details.rerank_score == -0.4


def test_history_can_omit_index_role_and_scores():
    item = SourceItem(citation="Điều 1", context_block="Nội dung", score=0)
    assert item.score_details is None
    assert item.citation_index is None
    assert item.cited_in_answer is None
