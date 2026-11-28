"""Historical 07B upload/reparse orchestration for the frozen pre-revision tests.

These tests document the retired mutation and recovery semantics. Current admin
ingestion is exercised independently in test_revision_foundation07g3q.py.
This module is not part of the application's runtime.
"""
from __future__ import annotations

import logging
import json
import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, UploadFile, status

from app.core.config import (
    SUPABASE_BUCKET_DOCUMENTS,
    log,
)
from app.db import get_documents_collection, get_processing_logs_collection
from app.services.cloud_storage.exceptions import (
    StorageConflictError, StorageNotFoundError, StorageValidationError,
)
from app.schemas.document import (
    DocumentMetadata,
    DocumentRecord,
    DocumentType,
    ProcessingStatus,
    UploadedFileInfo,
)
from app.services.cloud_storage import (
    CloudStorage,
    DocumentRepository,
    OriginalFileRepository,
    is_amendment,
    slugify_from_metadata,
    original_path,
)

from app.services.revision_service import MAX_FILE_SIZE_BYTES, _validate_files

# ============================================================
# Mongo path helpers
# ============================================================
def _cloud_path(bucket: str, relative_path: str) -> str:
    """Build mongo-stored path string dạng 'cloud:{bucket}:{relative_path}'."""
    return f"cloud:{bucket}:{relative_path}"


def _parse_cloud_path(stored: str) -> Optional[Tuple[str, str]]:
    """Parse 'cloud:{bucket}:{path}' → (bucket, path). Return None nếu không match."""
    if not stored or not stored.startswith("cloud:"):
        return None
    parts = stored.split(":", 2)
    if len(parts) != 3:
        return None
    return parts[1], parts[2]


# ============================================================
# Pipeline runner — invoked as background task
# ============================================================
def _run_pipeline_background(
    *,
    doc_id: str,
    law_id: str,
    metadata: "DocumentMetadata",
    cs: "CloudStorage",
    file_repo: "OriginalFileRepository",
) -> None:
    """Run parse pipeline in background. Catches all exceptions."""
    from app.services.document_processing_service import (
        process_document_from_cloud,
    )

    try:
        parse_result = process_document_from_cloud(
            doc_id=doc_id,
            law_id=law_id,
            metadata=metadata,
            cs=cs,
            file_repo=file_repo,
        )
        log.info(
            "[bg] Parse pipeline for %s: success=%s status=%s stats=%s",
            law_id,
            parse_result.get("success"),
            parse_result.get("status"),
            parse_result.get("stats"),
        )
    except Exception as exc:
        log.exception("[bg] Parse pipeline failed for %s: %s", law_id, exc)
        # Ghi traceback đầy đủ vào processing_logs để admin thấy trên UI
        try:
            from app.services.document_processing_service import _log_exception

            _log_exception(doc_id, "pipeline", exc, prefix="Pipeline crashed: ")
        except Exception:
            log.exception("Failed to record pipeline traceback for %s", doc_id)
        # Mark FAILED so user thấy trong UI
        try:
            coll = get_documents_collection()
            coll.update_one(
                {"doc_id": doc_id},
                {"$set": {
                    "status": ProcessingStatus.FAILED.value,
                    "updated_at": datetime.now(timezone.utc),
                }},
            )
        except Exception:
            log.exception("Failed to mark %s as FAILED after pipeline error", doc_id)


# ============================================================
# Main entry
# ============================================================
async def handle_upload(
    *,
    files: List[UploadFile],
    metadata: DocumentMetadata,
    user_id: str,
    background_tasks: Optional[Any] = None,
) -> Tuple[str, List[UploadedFileInfo]]:
    """Upload files → Cloud → save Mongo record (status=PROCESSING).

    Nếu `background_tasks` (FastAPI BackgroundTasks) được cung cấp, parse
    pipeline sẽ chạy ngầm. Nếu không, vẫn chạy sync (giữ backward compat).

    Returns:
        (doc_id, list of uploaded file info) — trả về NGAY sau khi Mongo record
        đã được tạo với status=PROCESSING. User có thể vào xem processing log
        trong khi pipeline chạy nền.
    """
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cần upload ít nhất 1 file.",
        )

    # 1) Validate (batch)
    _validate_files(files)

    # 2) Generate IDs
    law_id = slugify_from_metadata(metadata)
    doc_id = law_id  # doc_id == law_id (consistent với Cloud layout)

    # 3) AMENDMENT sanity check
    if is_amendment(metadata) and not metadata.amends_document_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="AMENDMENT document cần chỉ định `amends_document_id`.",
        )

    # 4) Initialize Cloud storage
    cs = CloudStorage(SUPABASE_BUCKET_DOCUMENTS)
    file_repo = OriginalFileRepository(cs)

    # NEW: Check duplicate filename với files đã có trên Cloud
    # Tránh overwrite ngầm. Nếu user thực sự muốn replace, dùng endpoint riêng.
    try:
        existing_files = set(file_repo.list_originals(law_id))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="Không kiểm tra được file trùng trên storage; chưa upload file nào.") from exc

    batch_keys = set()
    for f in files:
        name = f.filename or "unnamed"
        key = file_repo._safe_filename(name)
        # Existing lossy keys are protected, never renamed or overwritten.
        import re as _re
        legacy = _re.sub(r"[^A-Za-z0-9._-]+", "_", name.rsplit(".", 1)[0]).strip("_") + ("." + name.rsplit(".", 1)[1] if "." in name else "")
        if key in batch_keys or key in existing_files or legacy in existing_files or name in existing_files:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"File '{f.filename}' đã tồn tại trong Document này (law_id={law_id}). "
                    f"Xoá file cũ hoặc đổi tên file mới."
                ),
            )

        batch_keys.add(key)

    # 5) Bound memory to one file; all pre-Mongo failures share scoped cleanup.
    # There is no batch-size cap, so retaining every file in memory is unsafe.
    uploaded: List[UploadedFileInfo] = []
    created_paths: List[str] = []
    attempted_path = None
    stage = "read"
    try:
        for f in files:
            stage = "read"
            content = await f.read(MAX_FILE_SIZE_BYTES + 1)
            size = len(content)
            stage = "validate"
            if size > MAX_FILE_SIZE_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"File {f.filename} vượt quá {MAX_FILE_SIZE_BYTES // (1024*1024)} MB.",
                )
            if size == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"File {f.filename} rỗng.",
                )

            stage = "upload"
            attempted_path = original_path(law_id, file_repo._safe_filename(f.filename or "unnamed"))
            upload_result = file_repo.upload_original(
                law_id=law_id,
                filename=f.filename or "unnamed",
                content=content,
                content_type=f.content_type or "application/octet-stream",
            )
            # Track creation before optional URL/model construction can fail.
            created_paths.append(upload_result["supabase_path"])
            attempted_path = None
            del content
            stage = "metadata"
            public_url = None
            try:
                public_url = file_repo.get_public_url(law_id, upload_result["safe_filename"])
            except Exception:
                pass

            uploaded.append(
                UploadedFileInfo(
                    filename=f.filename or upload_result["safe_filename"],
                    supabase_path=upload_result["supabase_path"],
                    size_bytes=upload_result["size_bytes"],
                    content_type=upload_result["content_type"],
                    public_url=public_url,
                )
            )
            log.info("Uploaded %s → %s/%s (%d bytes)", f.filename,
                     SUPABASE_BUCKET_DOCUMENTS, upload_result["supabase_path"], size)
    except (Exception, asyncio.CancelledError) as exc:
        cleanup = self_delete_originals_safely(cs, law_id, created_paths)
        # A failed write may have committed without an acknowledgement. Never
        # delete that key: it is not a confirmed creation owned by this request.
        unconfirmed = [attempted_path] if attempted_path and not isinstance(
            exc, (StorageConflictError, StorageValidationError)
        ) else []
        diagnostics = {"code": "BATCH_UPLOAD_FAILED", "law_id": law_id,
            "stage": stage, "filename": f.filename, "error_type": type(exc).__name__,
            "created_paths": created_paths, "cleanup": cleanup,
            "unconfirmed_upload_paths": unconfirmed,
            "recovery": "RECONCILE_REQUIRED" if cleanup["unconfirmed"] or unconfirmed
                        else "RETRY_AFTER_CAUSE_RESOLVED"}
        _record_batch_failure(doc_id, diagnostics)
        if isinstance(exc, asyncio.CancelledError):
            raise  # no HTTP response to a cancelled request; preserve cancellation
        if isinstance(exc, HTTPException):
            http_status, message = exc.status_code, str(exc.detail)
        elif isinstance(exc, StorageConflictError):
            http_status, message = status.HTTP_409_CONFLICT, str(exc)
        elif stage == "read" or isinstance(exc, StorageValidationError):
            http_status, message = status.HTTP_400_BAD_REQUEST, f"Không đọc/validate được file {f.filename}: {exc}"
        else:
            http_status, message = status.HTTP_502_BAD_GATEWAY, f"Upload batch thất bại: {exc}"
        raise HTTPException(status_code=http_status,
            detail=message + "; " + json.dumps(diagnostics, ensure_ascii=False)) from exc

    # 6) Lưu Mongo record (status=PROCESSING)
    now = datetime.now(timezone.utc)
    write_attempted = False
    try:
        record: Dict[str, Any] = {
            "doc_id": doc_id,
            "law_id": law_id,
            "user_id": user_id,
            "document_type": metadata.document_type.value,
            "status": ProcessingStatus.PROCESSING.value,
            "metadata": metadata.model_dump(mode="json"),
            "files": [f.model_dump(mode="json") for f in uploaded],
            # Cloud paths thay cho local intermediate_json_path
            "structured_law_path": _cloud_path(
                SUPABASE_BUCKET_DOCUMENTS, f"{law_id}/structured/law.json"
            ),
            "structured_relationships_path": _cloud_path(
                SUPABASE_BUCKET_DOCUMENTS, f"{law_id}/structured/relationships.json"
            ),
            "created_at": now,
            "updated_at": now,
        }
        coll = get_documents_collection()
        record_for_set = {k: v for k, v in record.items() if k != "created_at"}
        write_attempted = True
        write_result = coll.update_one(
            {"doc_id": doc_id},
            {"$set": record_for_set, "$setOnInsert": {"created_at": now}},
            upsert=True,
        )
        if getattr(write_result, "acknowledged", True) is False:
            raise RuntimeError("Mongo write was not acknowledged")
    except Exception as exc:
        # Even a timeout can follow a committed update. Preserve every object;
        # no blind rollback, retry, replacement, or scheduling on uncertain state.
        diagnostics = {"code": "MONGO_WRITE_UNCONFIRMED", "law_id": law_id,
            "write_attempted": write_attempted,
            "commit_outcome": "unknown" if write_attempted else "not_attempted",
            "retained_paths": created_paths, "error_type": type(exc).__name__,
            "recovery": "RECONCILE_REQUIRED"}
        _record_batch_failure(doc_id, diagnostics)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
            detail=json.dumps(diagnostics, ensure_ascii=False)) from exc
    log.info(
        "Document record upserted (status=PROCESSING): doc_id=%s law_id=%s type=%s files=%d",
        doc_id,
        law_id,
        metadata.document_type.value,
        len(uploaded),
    )

    # 7) Schedule parse pipeline
    if background_tasks is not None:
        # Async mode — chạy nền, response trả về ngay
        background_tasks.add_task(
            _run_pipeline_background,
            doc_id=doc_id,
            law_id=law_id,
            metadata=metadata,
            cs=cs,
            file_repo=file_repo,
        )
        log.info("Pipeline scheduled in background for %s", law_id)
    else:
        # Sync mode (backward compat)
        try:
            from app.services.document_processing_service import (
                process_document_from_cloud,
            )

            parse_result = process_document_from_cloud(
                doc_id=doc_id,
                law_id=law_id,
                metadata=metadata,
                cs=cs,
                file_repo=file_repo,
            )
            log.info(
                "Parse pipeline for %s: success=%s status=%s stats=%s version=%s",
                law_id,
                parse_result.get("success"),
                parse_result.get("status"),
                parse_result.get("stats"),
                parse_result.get("version_label"),
            )
        except Exception as exc:
            log.exception("Parse pipeline raised unhandled exception for %s: %s", law_id, exc)

    return doc_id, uploaded


def self_delete_originals_safely(
    cs: CloudStorage, law_id: str, created_paths: List[str]
) -> Dict[str, Any]:
    """Delete only acknowledged creations; report uncertainty, never batch atomicity.

    Exact download checks avoid exists()/basename listing ambiguities. Absence
    describes that check only. Mongo has not been written and is never deleted.
    """
    report: Dict[str, Any] = {"confirmed_absent": [], "unconfirmed": [], "status": "not_required"}
    for path in created_paths:
        try:
            # One SDK remove attempt only. CloudStorage.delete() retries errors;
            # after an ambiguous delete that could remove a newly created owner.
            cs._bucket_handle().remove([path])
            try:
                cs.download_bytes(path)
            except StorageNotFoundError:
                report["confirmed_absent"].append(path)
            else:
                report["unconfirmed"].append({"path": path, "reason": "object_still_present"})
        except Exception as exc:
            report["unconfirmed"].append({"path": path, "reason": type(exc).__name__})
            log.warning("Cleanup unconfirmed for %s/%s", law_id, path, exc_info=True)
    if created_paths:
        report["status"] = "incomplete" if report["unconfirmed"] else "verified_absent_at_check"
    if report["unconfirmed"]:
        report["code"] = "BATCH_ROLLBACK_INCOMPLETE"
    return report


def _record_batch_failure(doc_id: str, diagnostics: Dict[str, Any]) -> None:
    """Always log locally; processing_logs persistence is best-effort diagnostics."""
    message = json.dumps(diagnostics, ensure_ascii=False)
    log.error("Batch upload safety: %s", message)
    try:
        from app.db import get_processing_logs_collection as logs_collection
        logs_collection().insert_one({"doc_id": doc_id, "stage": "batch_upload",
            "status": "error", "message": message, "timestamp": datetime.now(timezone.utc)})
    except Exception:
        log.warning("Batch safety diagnostics could not be persisted for %s", doc_id, exc_info=True)


# ============================================================
# Re-parse
# ============================================================
def trigger_reparse(doc_id: str) -> Tuple[ProcessingStatus, List[str]]:
    """Re-run parse pipeline for an existing document."""
    coll = get_documents_collection()
    raw = coll.find_one({"doc_id": doc_id})
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document '{doc_id}' không tồn tại.",
        )

    now = datetime.now(timezone.utc)
    coll.update_one(
        {"doc_id": doc_id},
        {"$set": {"status": ProcessingStatus.PROCESSING.value, "updated_at": now}},
    )

    from app.schemas.document import DocumentMetadata
    from app.services.document_processing_service import process_document_from_cloud

    metadata_dict = raw.get("metadata", {})
    try:
        metadata = DocumentMetadata.model_validate(metadata_dict)
    except Exception as exc:
        log.error("Invalid stored metadata for %s: %s", doc_id, exc)
        try:
            from app.services.document_processing_service import _log_exception

            _log_exception(doc_id, "reparse", exc, prefix="Invalid metadata: ")
        except Exception:
            log.exception("Failed to record metadata error for %s", doc_id)
        coll.update_one(
            {"doc_id": doc_id},
            {"$set": {"status": ProcessingStatus.FAILED.value, "updated_at": now}},
        )
        return ProcessingStatus.FAILED, [f"Invalid metadata: {exc}"]

    law_id = raw.get("law_id") or doc_id
    cs = CloudStorage(SUPABASE_BUCKET_DOCUMENTS)
    file_repo = OriginalFileRepository(cs)
    doc_repo = DocumentRepository(cs)

    try:
        result = process_document_from_cloud(
            doc_id=doc_id,
            law_id=law_id,
            metadata=metadata,
            cs=cs,
            file_repo=file_repo,
            doc_repo=doc_repo,
        )
        final_status = ProcessingStatus(result["status"])
        message = result.get("message", "")
        stats = result.get("stats", {})
        log_msg = (
            f"Re-parse complete: status={final_status.value}, "
            f"stats={stats}, message={message}, version={result.get('version_label', '')}"
        )
    except Exception as exc:
        log.exception("Re-parse failed for %s: %s", doc_id, exc)
        # Ghi traceback vào processing_logs để admin thấy lỗi chi tiết
        try:
            from app.services.document_processing_service import _log_exception

            _log_exception(doc_id, "reparse", exc, prefix="Re-parse failed: ")
        except Exception:
            log.exception("Failed to record reparse traceback for %s", doc_id)
        coll.update_one(
            {"doc_id": doc_id},
            {"$set": {"status": ProcessingStatus.FAILED.value, "updated_at": now}},
        )
        return ProcessingStatus.FAILED, [f"Re-parse failed: {exc}"]

    return final_status, [log_msg]
