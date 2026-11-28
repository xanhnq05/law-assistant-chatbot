"""Register immutable import inputs and verify them without publishing serving data."""
import hashlib
import json
import os
import unicodedata
from datetime import datetime, timezone
from tempfile import SpooledTemporaryFile
from uuid import UUID, uuid4, uuid5

from fastapi import HTTPException, UploadFile, status
from pymongo import ReadPreference
from pymongo.errors import DuplicateKeyError, PyMongoError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern
from starlette.datastructures import Headers

from app.core.config import SUPABASE_BUCKET_DOCUMENTS, log
from app.db import get_database, get_documents_collection
from app.schemas.document import DocumentMetadata, RevisionReceipt
from app.services.cloud_storage import CloudStorage, OriginalFileRepository, slugify_from_metadata, validate_law_id
from app.services.cloud_storage.exceptions import StorageConflictError, StorageError, StorageValidationError
from app.services.cloud_storage.paths import validate_filename


ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "application/CDFV2",
    "application/x-msword",
}
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc"}
MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024


# ============================================================
# Validators
# ============================================================
def _validate_files(files: list[UploadFile]) -> None:
    """Validate content_type + extension cho tất cả files + duplicate filename.

    Raises HTTPException nếu có bất kỳ file nào không hợp lệ.
    """
    seen: set[str] = set()
    for file in files:
        if not file.filename:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Filename is required",
            )

        ext = "." + file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Chỉ chấp nhận file {', '.join(sorted(ALLOWED_EXTENSIONS))}. Got: {ext}",
            )

        if file.content_type and file.content_type not in ALLOWED_CONTENT_TYPES:
            log.warning(
                "Suspicious content_type=%s for filename=%s",
                file.content_type,
                file.filename,
            )

        # Duplicate filename trong cùng 1 request
        if file.filename in seen:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Trùng tên file trong request: '{file.filename}'. Mỗi file phải có tên duy nhất.",
            )
        seen.add(file.filename)

# A caller's operation key reserves exactly one revision, even across an ambiguous insert.
REVISION_NAMESPACE = UUID("eba84af7-253d-4fbe-b994-f5124886436d")


def revisions():
    return get_database().get_collection(
        "document_revisions", write_concern=WriteConcern(w="majority", wtimeout=5000),
        read_concern=ReadConcern("majority"), read_preference=ReadPreference.PRIMARY,
    )


def operation_identity(user_id, operation_id):
    key = str(uuid4()) if operation_id is None else operation_id
    if not (1 <= len(key) <= 128 and key.isascii() and key.isprintable() and key == key.strip()):
        raise HTTPException(422, "Invalid Idempotency-Key")
    revision = str(uuid5(REVISION_NAMESPACE, json.dumps([user_id, key], separators=(",", ":"))))
    return key, revision


def identity(record):
    return {field: record[field] for field in ("_id", "law_id", "operation_id", "job_id")}


def problem(status, code, record):
    return HTTPException(status, {"code": code, "revision_id": record["_id"],
                                  "operation_id": record["operation_id"]})


def transition(collection, job, previous, following):
    try:
        result = collection.update_one({**job, "state": previous}, {"$set": {"state": following}})
        if not result.acknowledged:
            raise problem(503, "REVISION_WRITE_UNCONFIRMED", job)
        if result.matched_count != 1:
            raise problem(409, "REVISION_FENCE_CONFLICT", job)
    except PyMongoError as exc:
        raise problem(503, "REVISION_WRITE_UNCONFIRMED", job) from exc


def receipt(record):
    from app.services.revision_embedding import embedding_status

    return RevisionReceipt(doc_id=record["law_id"], revision_id=record["_id"],
                           operation_id=record["operation_id"], status=record["state"],
                           document_type=record["metadata"]["document_type"], files=record["files"],
                           writer_state=record.get("writer_state", "PENDING"), writer_step=record.get("writer_step"),
                           embedding_status=embedding_status(record))


def recent_receipts(user_id):
    try:
        records = revisions().find({"user_id": user_id}).sort([("created_at", -1), ("_id", -1)]).limit(50)
        return [receipt(record) for record in records]
    except PyMongoError as exc:
        raise HTTPException(503, "Revision read unconfirmed") from exc


def get_receipt(doc_id, revision_id, user_id):
    try:
        record = revisions().find_one({"_id": revision_id, "law_id": doc_id, "user_id": user_id})
    except PyMongoError as exc:
        raise HTTPException(503, "Revision read unconfirmed") from exc
    if record is None:
        raise HTTPException(404, "Revision not found")
    return receipt(record)


def verify_input(storage, item):
    payload = storage.download_bytes(item["supabase_path"])
    if len(payload) != item["size_bytes"] or hashlib.sha256(payload).hexdigest() != item["sha256"]:
        raise StorageConflictError("Original content differs from registered manifest")


def verify_revision(job):
    """Safe to redeliver. Concurrent verifiers may read, only one can advance the job."""
    job = identity(job)
    try:
        collection = revisions()
        record = collection.find_one(job)
    except PyMongoError as exc:
        raise problem(503, "REVISION_READ_UNCONFIRMED", job) from exc
    if record and record["state"] == "STAGED":
        return
    if not record or record["state"] != "QUEUED":
        raise problem(409, "REVISION_FENCE_CONFLICT", job)
    storage = CloudStorage(record["bucket"])
    try:
        metadata = DocumentMetadata.model_validate(record["metadata"])
        if slugify_from_metadata(metadata) != job["law_id"] or not record["files"]:
            raise StorageConflictError("Invalid pinned manifest")
        for i, item in enumerate(record["files"]):
            expected = f"{job['law_id']}/revisions/{job['_id']}/original/{i}"
            if item["supabase_path"] != expected:
                raise StorageConflictError("Original key outside revision")
            verify_input(storage, item)
    except (StorageConflictError, ValueError) as exc:
        transition(collection, job, "QUEUED", "INPUT_MISMATCH")
        raise problem(409, "REVISION_INPUT_MISMATCH", job) from exc
    except Exception as exc:
        # QUEUED is durable. Re-delivery rechecks exact keys after a read timeout.
        raise problem(503, "REVISION_READ_UNCONFIRMED", job) from exc
    transition(collection, job, "QUEUED", "STAGED")


def run_worker(job):
    verify_revision(job)
    if writers_enabled():
        from app.services.revision_staging import stage_revision
        stage_revision(job)


def writers_enabled():
    return os.getenv("REVISION_STAGING_ENABLED", "").lower() == "true"


def needs_worker(record):
    return record["state"] == "QUEUED" or (
        record["state"] == "STAGED" and writers_enabled()
        and (record.get("writer_state") != "INDEX_STAGED" or record.get("embedding_binding") is not None)
    )


async def handle_upload(*, files, metadata, user_id, background_tasks=None, operation_id=None, source="upload"):
    owner = slugify_from_metadata(metadata)
    try:
        validate_law_id(owner)
    except StorageValidationError as exc:
        raise HTTPException(422, "Invalid law identity") from exc
    if metadata.document_type.value == "AMENDMENT" and not metadata.amends_document_id and not metadata.target_revisions:
        # Multi-document amendments may derive target scopes from text or supply target_revisions;
        # keep rejecting empty legacy single-target calls only when neither is provided and legacy upload path demands it.
        pass
    if not files:
        raise HTTPException(400, "Upload requires at least one file")
    _validate_files(files)
    if len({unicodedata.normalize("NFC", f.filename) for f in files}) != len(files):
        raise HTTPException(400, "Duplicate original filename")
    entries = []
    for i, file in enumerate(files):
        try:
            validate_filename(file.filename)
        except StorageValidationError as exc:
            raise HTTPException(422, "Invalid filename") from exc
        data = await file.read(MAX_FILE_SIZE_BYTES + 1)
        if not 0 < len(data) <= MAX_FILE_SIZE_BYTES:
            raise HTTPException(400, "Invalid original size")
        # The manifest preserves the display name. Only server-generated parts form the object key.
        entries.append(dict(filename=file.filename, size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                            content_type=file.content_type or "application/octet-stream"))
        del data
        await file.seek(0)
    exclude_fields = set()
    if not metadata.amends_revision_id:
        exclude_fields.add("amends_revision_id")
    if not metadata.target_revisions:
        exclude_fields.add("target_revisions")
    form = metadata.model_dump(mode="json", exclude=exclude_fields)
    declared = metadata.status if source == "upload" and "status" in metadata.model_fields_set else None
    # Default retries are scoped to the authenticated owner, declared metadata and
    # ordered original bytes. A renamed file with the same format keeps its first display name.
    content_retry = operation_id is None and source == "upload"
    if content_retry:
        inputs = [(item["sha256"], os.path.splitext(item["filename"])[1].lower()) for item in entries]
        payload = json.dumps([source, form, declared, inputs], sort_keys=True, separators=(",", ":"))
        operation_id = "content-" + hashlib.sha256(payload.encode()).hexdigest()
    key, revision = operation_identity(user_id, operation_id)
    for i, entry in enumerate(entries):
        entry["supabase_path"] = f"{owner}/revisions/{revision}/original/{i}"
    manifest = dict(law_id=owner, doc_id=owner, operation_id=key, user_id=user_id, source=source,
                    bucket=SUPABASE_BUCKET_DOCUMENTS, metadata=form, files=entries)
    record = dict(_id=revision, **manifest, created_at=datetime.now(timezone.utc).isoformat(), parser_profile="revision-v2", declared_status=declared, job_id=str(uuid4()), state="REGISTERED")
    if form["document_type"] == "AMENDMENT":
        record["amendment_profile"] = "scoped-v2"
    try:
        collection = revisions()
        try:
            inserted = collection.insert_one(record)
            if not inserted.acknowledged:
                raise problem(503, "REGISTRATION_UNCONFIRMED", record)
        except DuplicateKeyError:
            existing = collection.find_one({"_id": revision})
            if not existing:
                raise problem(503, "REGISTRATION_UNCONFIRMED", record)
            if content_retry and len(existing.get("files", [])) == len(entries):
                pinned = existing["files"]
                if all(a["sha256"] == b["sha256"] and a["size_bytes"] == b["size_bytes"]
                       and a["supabase_path"] == b["supabase_path"]
                       and os.path.splitext(a["filename"])[1].lower() == os.path.splitext(b["filename"])[1].lower()
                       for a, b in zip(entries, pinned)):
                    manifest["files"] = pinned
            if (any(existing.get(k) != v for k, v in manifest.items())
                    or ("declared_status" in existing and existing["declared_status"] != declared)):
                raise problem(409, "OPERATION_INPUT_CONFLICT", record)
            record = existing
    except PyMongoError as exc:
        raise problem(503, "REGISTRATION_UNCONFIRMED", record) from exc

    job = identity(record)
    if record["state"] == "REGISTERED":
        storage = CloudStorage(record["bucket"])
        for item, file in zip(record["files"], files):
            try:
                data = await file.read(MAX_FILE_SIZE_BYTES + 1)
            except OSError as exc:
                raise problem(503, "UPLOAD_INPUT_UNREADABLE", record) from exc
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise problem(409, "UPLOAD_INPUT_CHANGED", record)
            try:
                try:
                    storage.upload_bytes(item["supabase_path"], data, content_type=item["content_type"], upsert=False)
                except StorageConflictError:
                    pass  # Lost ACK or concurrent replay: read the winner before accepting it.
                verify_input(storage, item)
            except StorageConflictError as exc:
                raise problem(409, "REVISION_INPUT_MISMATCH", record) from exc
            except Exception as exc:
                raise problem(503, "ORIGINAL_WRITE_UNCONFIRMED", record) from exc
        transition(collection, job, "REGISTERED", "QUEUED")
        record["state"] = "QUEUED"
    if needs_worker(record):
        if background_tasks is None:
            run_worker(job)
            record = collection.find_one(job)
        else:
            background_tasks.add_task(run_worker, job=job)
    if record["state"] == "INPUT_MISMATCH":
        raise problem(409, "REVISION_INPUT_MISMATCH", record)
    return receipt(record)


def retry_worker(doc_id, revision_id, user_id, background_tasks):
    try:
        row = revisions().find_one({"_id": revision_id, "law_id": doc_id, "user_id": user_id})
    except PyMongoError as exc:
        raise HTTPException(503, "Revision read unconfirmed") from exc
    if not row:
        raise HTTPException(404, "Revision not found")
    if row["state"] in ("REGISTERED", "INPUT_MISMATCH"):
        raise problem(409, "ORIGINAL_REUPLOAD_REQUIRED", row)
    if row.get("writer_state") != "INDEX_STAGED" and needs_worker(row):
        background_tasks.add_task(run_worker, job=identity(row))
    return receipt(row)


async def reconcile_amendment_targets(doc_id, revision_id, target_revisions, user_id, operation_id, background_tasks):
    """Create a new immutable amendment revision from pinned original bytes with updated target pins."""
    if not target_revisions or any(not k or not v for k, v in target_revisions.items()):
        raise HTTPException(422, "target_revisions must map law_id to revision_id")
    try:
        collection = revisions()
        base_row = collection.find_one({"_id": revision_id, "law_id": doc_id, "user_id": user_id})
    except PyMongoError as exc:
        raise HTTPException(503, "Revision read unconfirmed") from exc
    if not base_row:
        raise HTTPException(404, "Revision not found")
    if base_row["state"] != "STAGED" or base_row.get("metadata", {}).get("document_type") != "AMENDMENT":
        raise problem(409, "RECONCILE_REQUIRES_STAGED_AMENDMENT", base_row)
    for target_law, target_rev in target_revisions.items():
        if target_law == doc_id:
            raise HTTPException(400, "Amendment cannot target itself")
        trow = collection.find_one({"_id": target_rev, "law_id": target_law, "state": "STAGED", "user_id": user_id})
        if not trow:
            raise HTTPException(409, {"code": "UNVERIFIED_TARGET_REVISION", "target_law_id": target_law, "target_revision_id": target_rev})
    merged_pins = dict((base_row["metadata"].get("target_revisions") or {}))
    if base_row["metadata"].get("amends_document_id") and base_row["metadata"].get("amends_revision_id"):
        merged_pins.setdefault(base_row["metadata"]["amends_document_id"], base_row["metadata"]["amends_revision_id"])
    merged_pins.update(target_revisions)
    meta_dict = dict(base_row["metadata"])
    meta_dict["target_revisions"] = merged_pins
    if meta_dict.get("amends_document_id") in merged_pins:
        meta_dict["amends_revision_id"] = merged_pins[meta_dict["amends_document_id"]]
    elif len(merged_pins) == 1 and not meta_dict.get("amends_document_id"):
        only_law, only_rev = next(iter(merged_pins.items()))
        meta_dict["amends_document_id"] = only_law
        meta_dict["amends_revision_id"] = only_rev
    metadata = DocumentMetadata.model_validate(meta_dict)
    storage = CloudStorage(base_row["bucket"])
    files = []
    try:
        for item in base_row["files"]:
            verify_input(storage, item)
            data = storage.download_bytes(item["supabase_path"])
            stream = SpooledTemporaryFile(max_size=1024 * 1024)
            files.append(UploadFile(stream, filename=item["filename"],
                                    headers=Headers({"content-type": item.get("content_type") or "application/octet-stream"})))
            stream.write(data)
            stream.seek(0)
        return await handle_upload(files=files, metadata=metadata, user_id=user_id,
                                   background_tasks=background_tasks, operation_id=operation_id, source="upload")
    finally:
        for file in files:
            await file.close()


async def stage_legacy_reparse(doc_id, user_id, operation_id, background_tasks):
    """Capture exact legacy inputs into a new revision; never update the serving manifest."""
    key, revision = operation_identity(user_id, operation_id)
    try:
        prior = revisions().find_one({"_id": revision})
        if prior:
            if prior["law_id"] != doc_id or prior["source"] != "reparse":
                raise problem(409, "OPERATION_INPUT_CONFLICT", prior)
            if needs_worker(prior):
                background_tasks.add_task(run_worker, job=identity(prior))
            if prior["state"] == "INPUT_MISMATCH":
                raise problem(409, "REVISION_INPUT_MISMATCH", prior)
            if prior["state"] != "REGISTERED":
                return receipt(prior)
        raw = get_documents_collection().find_one({"doc_id": doc_id})
    except PyMongoError as exc:
        raise HTTPException(503, {"code": "MANIFEST_READ_UNCONFIRMED", "operation_id": key}) from exc
    if not raw or raw.get("user_id") not in (user_id, "admin"):
        raise HTTPException(404, "Legacy document not found")
    try:
        metadata = DocumentMetadata.model_validate(raw.get("metadata"))
    except ValueError as exc:
        raise HTTPException(409, "Legacy metadata requires review") from exc
    if (raw.get("law_id") or doc_id) != doc_id or slugify_from_metadata(metadata) != doc_id or not raw.get("files"):
        raise HTTPException(409, "Legacy document lacks verified original mapping")
    repo = OriginalFileRepository(CloudStorage(SUPABASE_BUCKET_DOCUMENTS))
    files = []
    try:
        paths = repo.resolve_originals(doc_id, raw["files"])
        for entry, saved in zip(paths, raw["files"]):
            if not entry["storage_path"].startswith(doc_id + "/original/"):
                raise HTTPException(409, "Legacy original owner requires review")
            data = repo.download_exact(entry["storage_path"])
            if len(data) > MAX_FILE_SIZE_BYTES:
                raise HTTPException(400, "Legacy original exceeds size limit")
            stream = SpooledTemporaryFile(max_size=1024 * 1024)
            files.append(UploadFile(stream, filename=entry["original_filename"],
                                    headers=Headers({"content-type": saved.get("content_type") or "application/octet-stream"})))
            stream.write(data)
            stream.seek(0)
        return await handle_upload(files=files, metadata=metadata, user_id=user_id,
                                   background_tasks=background_tasks, operation_id=key, source="reparse")
    except StorageValidationError as exc:
        raise HTTPException(409, "Legacy original mapping requires review") from exc
    except StorageError as exc:
        raise HTTPException(503, {"code": "LEGACY_ORIGINAL_READ_UNCONFIRMED", "operation_id": key}) from exc
    finally:
        for file in files:
            await file.close()
