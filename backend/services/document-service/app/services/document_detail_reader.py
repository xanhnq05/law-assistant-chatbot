"""Read canonical content and stored legal relationships for Admin detail."""
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from app.core.config import SUPABASE_BUCKET_DOCUMENTS, log
from app.schemas.document import (
    DocumentDetailMetadata,
    DocumentDetailRecord,
    LegalHistoryEvent,
    ProcessingStatus,
    StructuredLawContent,
)
from app.services.cloud_storage import (
    CloudStorage,
    structured_law_path,
    structured_relationships_path,
    validate_law_id,
)
from app.services.cloud_storage.exceptions import StorageError, StorageNotFoundError, StorageValidationError
from app.services.document_integrity import validate_document_integrity
from app.services.original_download import LEGACY_ADMIN_OWNER
from app.services.relationship_contracts import normalize_number, resolve_endpoint, validate_storage_relationships


_COMPLETED = {ProcessingStatus.READY, ProcessingStatus.DEMO_READY, ProcessingStatus.ACTIVE, ProcessingStatus.EXPIRED}
_METADATA_FIELDS = ("legal_type", "signer", "field", "effective_date_notes")
_INCOMING_EVENTS = {
    "AMENDS": "AMENDED", "ADDS": "SUPPLEMENTED", "REPLACES": "REPLACED", "REPEALS": "REPEALED",
}
_OPERATIONS = {"AMENDS": "sửa đổi", "ADDS": "bổ sung", "REPLACES": "thay thế", "REPEALS": "bãi bỏ"}


@lru_cache(maxsize=1)
def _content_validator() -> Draft202012Validator:
    schema_path = Path(__file__).resolve().parents[2] / "schema" / "schema.json"
    return Draft202012Validator(json.loads(schema_path.read_text(encoding="utf-8")))


def _download_artifact(
    storage: CloudStorage, pointer: str | None, expected_key: str, kind: str,
) -> Any:
    if pointer is None:
        log.debug("admin_detail_artifact kind=%s code=NO_POINTER", kind)
        return None
    if pointer != f"cloud:{SUPABASE_BUCKET_DOCUMENTS}:{expected_key}":
        log.warning("admin_detail_artifact kind=%s code=POINTER_MISMATCH", kind)
        return None
    try:
        data = storage.download_json(expected_key)
    except StorageNotFoundError:
        log.info("admin_detail_artifact kind=%s code=MISSING_OBJECT", kind)
    except (StorageValidationError, UnicodeDecodeError, RecursionError):
        log.warning("admin_detail_artifact kind=%s code=MALFORMED_JSON", kind)
    except StorageError:
        log.warning("admin_detail_artifact kind=%s code=PROVIDER_FAILURE", kind)
    else:
        if data is None:
            log.warning("admin_detail_artifact kind=%s code=MALFORMED_STRUCTURE", kind)
        return data
    return None


def _read_content(storage: CloudStorage, record: DocumentDetailRecord, law_id: str) -> StructuredLawContent | None:
    content = _download_artifact(storage, record.structured_law_path, structured_law_path(law_id), "content")
    if content is None:
        return None
    if not isinstance(content, dict):
        log.warning("admin_detail_artifact kind=content code=MALFORMED_STRUCTURE")
        return None
    if content.get("schema_version") != "1.1.0":
        log.warning("admin_detail_artifact kind=content code=UNSUPPORTED_SCHEMA")
        return None
    try:
        valid = _content_validator().is_valid(content)
    except (OSError, ValueError):
        log.error("admin_detail_artifact kind=content code=SCHEMA_UNAVAILABLE")
        return None
    if not valid:
        log.warning("admin_detail_artifact kind=content code=MALFORMED_STRUCTURE")
        return None
    document = content["document"]
    if document["id"] != law_id or normalize_number(document["number"]) != normalize_number(
        record.metadata.document_number
    ):
        log.warning("admin_detail_artifact kind=content code=IDENTITY_MISMATCH")
        return None
    try:
        validate_document_integrity(content)
        if record.metadata.source_json_sha256 is not None:
            canonical = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            if hashlib.sha256(canonical.encode()).hexdigest() != record.metadata.source_json_sha256:
                log.warning("admin_detail_artifact kind=content code=REVISION_MISMATCH")
                return None
    except ValueError:
        log.warning("admin_detail_artifact kind=content code=INVALID_HIERARCHY")
        return None
    return content


def _external_ref(endpoint: dict) -> str:
    # The storage writer records full provision IDs. Short legacy candidates
    # cannot establish a counterpart without reading and verifying another law.
    law_id = endpoint["document_id"]
    validate_law_id(law_id)
    ref = endpoint.get("ref") or next(
        (endpoint[key] for key in ("point_id", "clause_id", "article_id") if endpoint.get(key)), None,
    )
    if not isinstance(ref, str) or not ref.startswith((f"{law_id}-", f"{law_id}:")):
        raise ValueError("UNRESOLVED_COUNTERPART")
    return ref


def _history_events(content: StructuredLawContent, payload: Any, law_id: str) -> list[LegalHistoryEvent]:
    validate_storage_relationships(payload, law_id)
    if payload.get("law_id") != law_id:
        raise ValueError("MISSING_RELATIONSHIP_OWNER")
    events: dict[str, LegalHistoryEvent] = {}
    for direction in ("incoming", "outgoing"):
        incoming = direction == "incoming"
        for row in payload[direction]:
            # In both stored lists, source is the owner. Incoming rows are
            # mirrored on write, so restore amendment -> affected provision.
            local, other = row["source"], row["target"]
            entry, issues = resolve_endpoint(local, content, "local")
            if issues or entry is None or other["document_id"] == law_id:
                raise ValueError("UNRESOLVED_RELATIONSHIP")
            local_ref, other_ref = entry["node"]["id"], _external_ref(other)
            source_ref, target_ref = (other_ref, local_ref) if incoming else (local_ref, other_ref)
            source_id, target_id = (other["document_id"], law_id) if incoming else (law_id, other["document_id"])
            operation = row["type"]
            identity = json.dumps([source_id, target_id, source_ref, target_ref, operation], ensure_ascii=False)
            event_id = hashlib.sha256(identity.encode()).hexdigest()
            verb = _OPERATIONS[operation]
            title = f"Quy định được {verb}" if incoming else f"{verb.capitalize()} quy định"
            stored_description = row.get("description")
            description = (
                stored_description if isinstance(stored_description, str) and stored_description.strip()
                else f"Quan hệ {verb} được ghi nhận giữa {source_ref} và {target_ref}."
            )
            events.setdefault(event_id, LegalHistoryEvent(
                id=event_id,
                event_type=_INCOMING_EVENTS[operation] if incoming else operation,
                title=title,
                description=description,
                related_doc_id=other["document_id"],
                source_ref=source_ref,
                target_ref=target_ref,
            ))
    return list(events.values())


def read_document_artifacts(
    record: DocumentDetailRecord, admin_id: str,
) -> tuple[DocumentDetailMetadata, StructuredLawContent | None, list[LegalHistoryEvent] | None]:
    """Return only additive data. Legacy metadata/logs/downloads remain available."""
    metadata = record.metadata
    if record.user_id not in (admin_id, LEGACY_ADMIN_OWNER):
        return metadata.model_copy(update=dict.fromkeys(_METADATA_FIELDS)), None, None
    if record.status not in _COMPLETED:
        return metadata, None, None
    law_id = record.law_id if record.law_id is not None else record.doc_id
    try:
        validate_law_id(law_id)
        storage = CloudStorage(SUPABASE_BUCKET_DOCUMENTS)
    except StorageValidationError:
        log.warning("admin_detail_artifact kind=content code=INVALID_OWNER_OR_CONFIGURATION")
        return metadata, None, None
    content = _read_content(storage, record, law_id)
    if content is None:
        return metadata, None, None

    document = content["document"]
    metadata = metadata.model_copy(update={
        "legal_type": metadata.legal_type or document["type"],
        "effective_date_notes": metadata.effective_date_notes or document.get("effective_date_notes") or None,
    })
    payload = _download_artifact(
        storage, record.structured_relationships_path, structured_relationships_path(law_id), "history",
    )
    if payload is None:
        return metadata, content, None
    try:
        history = _history_events(content, payload, law_id)
    except (StorageValidationError, ValueError, TypeError):
        log.warning("admin_detail_artifact kind=history code=INVALID_RELATIONSHIPS")
        return metadata, content, None
    return metadata, content, history
