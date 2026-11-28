"""Offline release manifest v1. This module validates evidence and never writes to a store."""
import hashlib
import json
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


HexDigest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Count = Annotated[int, Field(strict=True, gt=0)]
Metric = Literal["cosine", "dotproduct", "euclidean"]


def fingerprint(value):
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EncoderIdentity(ContractModel):
    model_name: Name
    artifact_revision: Name
    artifact_sha256: HexDigest
    tokenizer_sha256: HexDigest
    pooling_sha256: HexDigest
    preprocessing_sha256: HexDigest
    runtime_sha256: HexDigest
    normalization: Literal["l2", "none"]
    dimension: Count
    metric: Metric

    @property
    def sha256(self):
        return fingerprint(self)


class EncoderObservation(ContractModel):
    role: Literal["writer", "reader"]
    input_recipe: Name
    identity: EncoderIdentity | None
    identity_sha256: HexDigest | None
    missing: tuple[Name, ...] = ()

    @model_validator(mode="after")
    def validate_evidence(self):
        if bool(self.missing) == bool(self.identity):
            raise ValueError("Supply a complete identity or list missing evidence")
        expected = self.identity.sha256 if self.identity else None
        if self.identity_sha256 != expected:
            raise ValueError("Identity digest must bind the encoder identity")
        return self


class GraphDestination(ContractModel):
    database_id: Name
    partition_id: Name


class VectorDestination(ContractModel):
    index_id: Name
    namespace: Name
    dimension: Count
    metric: Metric


class Inventory(ContractModel):
    graph_count: Count
    graph_sha256: HexDigest
    vector_count: Count
    vector_sha256: HexDigest


class Original(ContractModel):
    storage_key: Name
    sha256: HexDigest


class LegalProvenance(ContractModel):
    status: Literal["UNVERIFIED", "VERIFIED", "MISMATCH"]
    legal_status: Literal["UNKNOWN", "PARTIAL", "ACTIVE", "INACTIVE"]
    evidence_sha256: HexDigest | None

    @model_validator(mode="after")
    def validate_evidence(self):
        if self.status == "VERIFIED" and not self.evidence_sha256:
            raise ValueError("Verified provenance requires evidence")
        return self


class ReleaseBody(ContractModel):
    schema_version: Literal["1"]
    law_id: Name
    revision_id: UUID
    owner_id: Name
    corpus_id: Name
    graph: GraphDestination
    pinecone: VectorDestination
    inventory: Inventory
    originals: Annotated[tuple[Original, ...], Field(min_length=1)]
    document_sha256: HexDigest
    legal_provenance: LegalProvenance
    writer: EncoderObservation
    writer_plan_sha256: HexDigest

    @model_validator(mode="after")
    def validate_body(self):
        keys = {item.storage_key for item in self.originals}
        if len(keys) != len(self.originals) or self.writer.role != "writer":
            raise ValueError("Invalid release originals or observation role")
        return self


class ReleaseManifest(ReleaseBody):
    release_id: HexDigest

    @model_validator(mode="after")
    def validate_release_id(self):
        if self.release_id != fingerprint(self.model_dump(mode="json", exclude={"release_id"})):
            raise ValueError("Release ID must bind the manifest body")
        return self


def build_manifest(**fields):
    """Build content-addressed identity from normalized, validated fields."""
    normalized = ReleaseBody.model_validate(fields).model_dump(mode="json")
    return ReleaseManifest.model_validate({**normalized, "release_id": fingerprint(normalized)})


class VerificationReceipt(ContractModel):
    schema_version: Literal["1"]
    release_id: HexDigest
    manifest_sha256: HexDigest
    writer_plan_sha256: HexDigest
    state: Literal["CANDIDATE", "SEALED_VERIFIED"]
    verifier_id: Name
    seal_evidence_sha256: HexDigest | None
    readback_evidence_sha256: HexDigest | None

    @model_validator(mode="after")
    def validate_seal(self):
        if self.state == "SEALED_VERIFIED" and not (self.seal_evidence_sha256 and self.readback_evidence_sha256):
            raise ValueError("A verified seal requires seal and readback evidence")
        return self


class GateResult(StrEnum):
    EMBEDDING_COMPATIBLE = "EMBEDDING_COMPATIBLE"
    MODEL_IDENTITY_UNVERIFIED = "MODEL_IDENTITY_UNVERIFIED"
    EMBEDDING_MISMATCH = "EMBEDDING_MISMATCH"
    INTEGRITY_MISMATCH = "INTEGRITY_MISMATCH"


WRITER_RECIPE_V1 = "g3r-article-clause-v1"
READER_RECIPE_V1 = "b3-resolved-query-terms-v1"


def check_compatibility(manifest, receipt, reader, *, trusted_receipt_sha256):
    """Check a receipt digest from a trusted verifier, independently of the submitted pair."""
    if (fingerprint(receipt) != trusted_receipt_sha256 or receipt.release_id != manifest.release_id
            or receipt.manifest_sha256 != fingerprint(manifest)
            or receipt.writer_plan_sha256 != manifest.writer_plan_sha256
            or reader.identity_sha256 != (reader.identity.sha256 if reader.identity else None)
            or manifest.release_id != fingerprint(manifest.model_dump(mode="json", exclude={"release_id"}))):
        return GateResult.INTEGRITY_MISMATCH
    if manifest.writer.identity is None or reader.identity is None:
        return GateResult.MODEL_IDENTITY_UNVERIFIED
    if (reader.role != "reader" or manifest.writer.input_recipe != WRITER_RECIPE_V1
            or reader.input_recipe != READER_RECIPE_V1 or manifest.writer.identity != reader.identity
            or reader.identity.dimension != manifest.pinecone.dimension or reader.identity.metric != manifest.pinecone.metric):
        return GateResult.EMBEDDING_MISMATCH
    return GateResult.EMBEDDING_COMPATIBLE


def verify_retry(original, proposed):
    """An existing release reservation may only be replayed with the same validated body."""
    if original != proposed:
        raise ValueError("RELEASE_RETRY_CONFLICT")
    return original
