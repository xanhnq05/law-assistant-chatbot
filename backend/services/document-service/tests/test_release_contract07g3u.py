from uuid import UUID

import pytest
from pydantic import ValidationError

from app.services.release_contract import (
    EncoderIdentity, EncoderObservation, GateResult, READER_RECIPE_V1, ReleaseManifest,
    VerificationReceipt, WRITER_RECIPE_V1, build_manifest, check_compatibility, fingerprint, verify_retry,
)


def manifest(**changes):
    fields = dict(schema_version="1", law_id="TEST-A", revision_id=UUID(int=1), owner_id="tenant-a", corpus_id="test",
                  graph=dict(database_id="db",partition_id="R1"),
                  pinecone=dict(index_id="index",namespace="R1",dimension=384,metric="cosine"),
                  inventory=dict(graph_count=4,graph_sha256="1"*64,vector_count=2,vector_sha256="2"*64),
                  originals=[dict(storage_key="TEST-A/revisions/1/original/0",sha256="3"*64)],
                  document_sha256="4"*64, legal_provenance=dict(status="UNVERIFIED", legal_status="UNKNOWN",evidence_sha256=None),
                  writer=observation("writer",WRITER_RECIPE_V1,identity()), writer_plan_sha256="5"*64)
    return build_manifest(**{**fields,**changes})


def identity(**changes):
    fields = dict(model_name="synthetic-encoder",artifact_revision="revision-a",artifact_sha256="6"*64,
                  tokenizer_sha256="7"*64,pooling_sha256="8"*64,preprocessing_sha256="9"*64,
                  runtime_sha256="a"*64,normalization="l2",dimension=384,metric="cosine")
    return EncoderIdentity(**{**fields,**changes})


def observation(role, recipe, encoder, missing=()):
    return EncoderObservation(role=role,input_recipe=recipe,identity=encoder,
                              identity_sha256=encoder.sha256 if encoder else None,missing=missing)


def receipt(m, **changes):
    fields = dict(schema_version="1",release_id=m.release_id,manifest_sha256=fingerprint(m),
                  writer_plan_sha256=m.writer_plan_sha256,state="CANDIDATE",verifier_id="fixture-verifier",
                  seal_evidence_sha256=None,readback_evidence_sha256=None)
    return VerificationReceipt(**{**fields,**changes})


def gate(m, *, observed=None, r=None, trusted=None, recipe=READER_RECIPE_V1):
    r = r or receipt(m)
    return check_compatibility(m, r, observed or observation("reader",recipe,identity()),
                               trusted_receipt_sha256=trusted or fingerprint(r))


def test_candidate_compatible_without_claiming_authorization():
    m = manifest()
    r = receipt(m)
    assert m == ReleaseManifest.model_validate_json(m.model_dump_json())
    assert gate(m,r=r) is GateResult.EMBEDDING_COMPATIBLE
    assert r.state == "CANDIDATE" and m.legal_provenance.legal_status == "UNKNOWN"
    assert len(m.writer.identity.sha256) == 64
    assert m.writer.identity_sha256 == m.writer.identity.sha256


@pytest.mark.parametrize("missing", ["owner_id","inventory","writer","legal_provenance","originals","document_sha256"])
def test_required_fields(missing):
    m = manifest().model_dump()
    del m[missing]
    with pytest.raises(ValidationError):
        ReleaseManifest.model_validate(m)


def test_distinct_revisions_and_replay():
    old = manifest()
    new = manifest(revision_id=UUID(int=2))
    assert old.law_id == new.law_id and old.release_id != new.release_id
    assert verify_retry(old,manifest()) is old
    with pytest.raises(ValueError,match="RELEASE_RETRY_CONFLICT"):
        verify_retry(old,new)
    with pytest.raises(ValidationError):
        old.graph.partition_id = "elsewhere"


@pytest.mark.parametrize("change", [
    {"model_name":"another-model"}, {"artifact_revision":"revision-b"}, {"artifact_sha256":"b"*64},
    {"tokenizer_sha256":"b"*64}, {"pooling_sha256":"b"*64}, {"preprocessing_sha256":"b"*64},
    {"runtime_sha256":"b"*64}, {"normalization":"none"}, {"dimension":768}, {"metric":"dotproduct"},
])
def test_reader_identity_differences(change):
    reader=observation("reader",READER_RECIPE_V1,identity(**change))
    assert gate(manifest(),observed=reader) is GateResult.EMBEDDING_MISMATCH


def test_index_and_recipe_mismatches():
    m=manifest(pinecone=dict(index_id="i",namespace="n",dimension=384,metric="dotproduct"))
    assert gate(m) is GateResult.EMBEDDING_MISMATCH
    assert gate(manifest(),recipe="unreviewed-recipe") is GateResult.EMBEDDING_MISMATCH


@pytest.mark.parametrize("legacy_role",["writer","reader"])
def test_legacy_data_requires_evidence(legacy_role):
    recipe = WRITER_RECIPE_V1 if legacy_role=="writer" else READER_RECIPE_V1
    evidence=observation(legacy_role,recipe,None,missing=("artifact_sha256", "tokenizer_sha256"))
    assert gate(manifest(writer=evidence) if legacy_role=="writer" else manifest(),
                observed=evidence if legacy_role=="reader" else None) is GateResult.MODEL_IDENTITY_UNVERIFIED


def test_rejects_tampered_receipt_even_if_fields_still_match_manifest():
    m=manifest()
    r=receipt(m)
    other=receipt(m,verifier_id="someone-else")
    assert gate(m,r=other,trusted=fingerprint(r)) is GateResult.INTEGRITY_MISMATCH
    assert gate(m,r=r,trusted="0"*64) is GateResult.INTEGRITY_MISMATCH


def test_manifest_digest_cannot_be_replaced_together_with_untrusted_receipt():
    m=manifest()
    r=receipt(m)
    changed=manifest(document_sha256="b"*64)
    assert gate(changed,r=receipt(changed),trusted=fingerprint(r)) is GateResult.INTEGRITY_MISMATCH
    invalid=m.model_dump()
    invalid["inventory"]["graph_count"]+=1
    with pytest.raises(ValidationError,match="Release ID"):
        ReleaseManifest.model_validate(invalid)


def test_sealed_receipt_requires_evidence():
    with pytest.raises(ValidationError,match="seal and readback"):
        receipt(manifest(),state="SEALED_VERIFIED")


def test_observation_digest_is_bound():
    with pytest.raises(ValidationError,match="Identity digest"):
        EncoderObservation(role="reader",input_recipe=READER_RECIPE_V1,identity=identity(),identity_sha256="0"*64)
    reader=observation("reader",READER_RECIPE_V1,identity())
    assert gate(manifest(),observed=reader.model_copy(update={"identity_sha256":"0"*64})) is GateResult.INTEGRITY_MISMATCH
