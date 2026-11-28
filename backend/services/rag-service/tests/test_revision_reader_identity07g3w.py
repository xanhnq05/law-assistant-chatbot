"""Reject incompatible writer or runtime evidence before searching Pinecone."""
import pytest

from app.rag.revision_preview_identity import PreviewError, digest
from tests.test_revision_preview07g3s import probe, produced


def test_reader_observes_same_encoder_independently(probe):
    result = probe.run()
    reader = result["embedding"]["reader"]
    writer = result["embedding"]["writer"]
    assert reader["identity"] == writer["identity"]
    assert reader["identity_sha256"] == writer["identity_sha256"]
    assert reader["input_recipe"] == "b3-resolved-query-terms-v1"
    assert reader["runtime_status"] == "MATCHED"
    assert result["sources"] and "EXACT_POINT" in str(result["messages"])


@pytest.mark.parametrize("fault,code", [
    ("tokenizer", "EMBEDDING_MISMATCH"), ("pooling", "EMBEDDING_MISMATCH"),
    ("preprocessing", "EMBEDDING_MISMATCH"), ("normalization", "INVALID_VECTOR_QUERY"),
    ("device", "ENCODER_RUNTIME_UNVERIFIED"), ("dtype", "ENCODER_RUNTIME_UNVERIFIED"),
    ("changed", "ENCODER_CHANGED"), ("index_dimension", "EMBEDDING_MISMATCH"),
    ("index_metric", "EMBEDDING_MISMATCH"), ("missing_metric", "MODEL_IDENTITY_UNVERIFIED"),
])
def test_reader_refuses_mismatch_before_query(probe, fault, code):
    probe.faults.add(fault)
    with pytest.raises(PreviewError, match=code):
        probe.run()
    assert not any(op == "query" for op, _ in probe.calls)


def test_missing_reader_pin(probe, monkeypatch):
    monkeypatch.delenv("REVISION_PREVIEW_EMBEDDING_ARTIFACT_SHA256")
    with pytest.raises(PreviewError, match="MODEL_IDENTITY_UNVERIFIED"):
        probe.run()
    assert not any(op in ("encode", "query") for op, _ in probe.calls)


def test_reader_snapshot_bytes_must_match_independent_hash(probe, monkeypatch):
    monkeypatch.setenv("REVISION_PREVIEW_EMBEDDING_ARTIFACT_SHA256", "0"*64)
    with pytest.raises(PreviewError, match="MODEL_IDENTITY_UNVERIFIED"):
        probe.run()
    assert not any(op in ("encode", "query") for op, _ in probe.calls)


@pytest.mark.parametrize("fault", ["receipt", "rehash_inventory", "rehash_identity"])
def test_modified_writer_receipt_rejected(probe, fault):
    row = probe.data["records"]["long"]
    binding = row["embedding_binding"]
    if fault == "rehash_identity":
        writer = binding["writer"]
        writer["identity"]["artifact_sha256"] = "0"*64
        writer["identity_sha256"] = digest(writer["identity"])
    else:
        binding["vector_sha256"] = "0"*64
    if fault != "receipt":
        row["embedding_binding_sha256"] = digest(binding)
    with pytest.raises(PreviewError, match="EMBEDDING_RECEIPT_MISMATCH"):
        probe.run()
    assert not any(op in ("encode", "query") for op, _ in probe.calls)


def test_legacy_receipt_never_uses_preview_encoder(probe):
    with pytest.raises(PreviewError, match="MODEL_IDENTITY_UNVERIFIED"):
        probe.run("legacy")
    assert [op for op, _ in probe.calls] == ["mongo"]


def test_reader_checks_writer_vector_normalization(probe):
    revision = probe.data["records"]["long"]["_id"]
    row = next(iter(probe.data["namespaces"]["revision-" + revision].values()))
    row["values"] = [.125] * 384
    row["metadata"]["embedding_sha256"] = digest(row["values"])
    with pytest.raises(PreviewError, match="VECTOR_CONTENT"):
        probe.run()
    assert not any(op in ("encode", "query") for op, _ in probe.calls)


def test_two_revisions_require_their_own_encoder(probe):
    old = probe.run("long")
    other = probe.data["records"]["alternate"]
    assert old["law_id"] == other["law_id"] and old["revision_id"] != other["_id"]
    with pytest.raises(PreviewError, match="EMBEDDING_MISMATCH"):
        probe.run("alternate")
    assert [ns for op, ns in probe.calls if op == "query"] == [old["namespace"]]
    probe.configure("b", b"another artifact")
    new = probe.run("alternate")
    assert new["embedding"]["reader"]["identity_sha256"] != old["embedding"]["reader"]["identity_sha256"]
    assert new["revision_id"] == other["_id"]
    assert "SHORT_ONLY" in str(new["messages"]) and "OLD_ONLY" not in str(new["messages"])
