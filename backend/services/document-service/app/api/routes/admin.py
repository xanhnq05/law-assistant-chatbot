"""Admin API routes cho document-service.

Phase 1:
- GET  /admin/health       : public health check
- GET  /admin/me           : JWT required, trả {id, email, role}
- POST /admin/documents/upload : multipart, JWT+admin required
- GET  /admin/documents    : list documents (admin only)

Phase 2:
- GET    /admin/documents/{doc_id}                    : detail + logs
- PATCH  /admin/documents/{doc_id}/metadata          : edit metadata
- DELETE /admin/documents/{doc_id}                   : cascade delete
- POST   /admin/documents/{doc_id}/reparse           : trigger re-parse (stub)

Phase 3+:
- GET    /admin/review          : list AMBIGUOUS mapping cần confirm
- POST   /admin/review/{change_id}/confirm
"""
from __future__ import annotations

import json
from typing import List

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Path,
    Request,
    Response,
    UploadFile,
    status,
)

from app.repositories.auth_guard import get_current_user, require_admin, require_original_download_admin
from app.schemas.document import (
    AdminMeResponse,
    DocumentDetailResponse,
    DocumentListResponse,
    DocumentMetadata,
    DocumentRecord,
    DocumentType,
    MetadataUpdateRequest,
    MetadataUpdateResponse,
    ProcessingLogEntry,
    ReconcileTargetsRequest,
    RevisionReceipt,
    UploadedFileInfo,
)
from app.services import demo_import, document_upload_service, revision_service
from app.services.cloud_storage import slugify_from_metadata
from app.services.cloud_storage.exceptions import StorageValidationError
from app.services.cloud_storage.paths import validate_law_id
from app.services.document_detail_reader import read_document_artifacts
from app.services.original_download import download_original, download_published_original, original_id

router = APIRouter(prefix="/admin", tags=["admin"])


# ============================================================
# PUBLIC
# ============================================================
@router.get("/health")
def health():
    """Public health check (không cần JWT)."""
    return {"status": "ok", "service": "document-service"}


# ============================================================
# ME
# ============================================================
@router.get("/me", response_model=AdminMeResponse)
def admin_me(user: dict = Depends(get_current_user)):
    """Trả thông tin user đã đăng nhập (cần JWT, không yêu cầu admin)."""
    return AdminMeResponse(
        id=user["id"],
        email=user["email"],
        name=user.get("name"),
        role=user.get("role", "user"),
    )


# ============================================================
# UPLOAD
# ============================================================
@router.post(
    "/documents/upload",
    response_model=RevisionReceipt,
    status_code=status.HTTP_201_CREATED,
)
async def upload_documents(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(..., description="Một hoặc nhiều file PDF/DOCX"),
    metadata_json: str = Form(
        ...,
        description="JSON string của DocumentMetadata (form-data không support nested object trực tiếp)",
    ),
    operation_id: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict = Depends(require_admin),
):
    """Register an immutable revision and queue input verification."""
    # Parse metadata từ form-data
    try:
        meta_dict = json.loads(metadata_json)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"metadata_json không phải JSON hợp lệ: {exc}",
        )

    try:
        metadata = DocumentMetadata.model_validate(meta_dict)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Metadata không hợp lệ: {exc}",
        )

    return await revision_service.handle_upload(
        files=files, metadata=metadata, user_id=user["id"],
        background_tasks=background_tasks, operation_id=operation_id,
    )


@router.get("/revisions", response_model=list[RevisionReceipt])
def recent_revisions(user: dict = Depends(require_admin)):
    return revision_service.recent_receipts(user["id"])


# ============================================================
# DEMO IMPORT (TASK07G4P1)
# ============================================================
@router.post(
    "/documents/demo-import",
    status_code=status.HTTP_201_CREATED,
)
async def demo_import_document(
    files: List[UploadFile] = File(..., description="Một hoặc nhiều file PDF/DOCX/DOC"),
    metadata_json: str = Form(..., description="JSON string của DocumentMetadata"),
    operation_id: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict = Depends(require_admin),
):
    """Import a document into the demo corpus and verify it by read-back.

    The demo profile writes into the SERVING destinations with the existing
    application credentials and then re-reads every artefact. The document is
    marked `DEMO_READY` only when all read-backs agree. This is an
    application-level verification, NOT an independent production
    verification, and it never produces a production seal.

    The immutable revision staging pipeline remains available for production.
    """
    if not demo_import.demo_import_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "DEMO_IMPORT_DISABLED",
                "message": "Demo import chưa được bật. Đặt DEMO_IMPORT_ENABLED=true cho profile local/demo.",
            },
        )
    try:
        meta_dict = json.loads(metadata_json)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"metadata_json không phải JSON hợp lệ: {exc}",
        )
    try:
        metadata = DocumentMetadata.model_validate(meta_dict)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Metadata không hợp lệ: {exc}",
        )
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Upload requires at least one file")

    law_id = slugify_from_metadata(metadata)
    try:
        validate_law_id(law_id)
    except StorageValidationError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"Invalid law identity: {exc}") from exc

    revision_service._validate_files(files)

    originals = []
    for file in files:
        data = await file.read(revision_service.MAX_FILE_SIZE_BYTES + 1)
        if not 0 < len(data) <= revision_service.MAX_FILE_SIZE_BYTES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"Invalid original size: {file.filename}")
        originals.append({
            "filename": file.filename,
            "content_type": file.content_type or "application/octet-stream",
            "content": data,
        })

    # The revision id is derived from the caller's idempotency key, so an
    # exact retry reuses the same revision and the same immutable keys.
    key, revision_id = revision_service.operation_identity(user["id"], operation_id)

    try:
        report = demo_import.run_demo_import(
            law_id=law_id,
            revision_id=revision_id,
            metadata=metadata,
            originals=originals,
            user_id=user["id"],
        )
    except demo_import.DemoImportRefused as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"code": "DEMO_IMPORT_REFUSED", "message": str(exc)}) from exc
    except demo_import.DemoImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "DEMO_IMPORT_FAILED", "message": str(exc),
                    "revision_id": revision_id, "doc_id": law_id},
        ) from exc

    # TASK07G4P2: the amendment proof matrix is persisted with the record so
    # the Admin UI can show the verified edges AND the pending amendment
    # references of an instrument whose target decrees are not in the corpus.
    relationships = (report.get("steps") or {}).get("relationships") or {}
    extra: dict = {}
    if relationships.get("profile"):
        extra["amendment_resolution"] = {
            "profile": relationships.get("profile"),
            "state": relationships.get("state"),
            "counts": relationships.get("counts"),
            "targets": relationships.get("targets"),
            "pending_targets": relationships.get("pending_targets") or [],
        }

    demo_import.upsert_document_record(
        law_id=law_id,
        revision_id=revision_id,
        metadata=metadata,
        user_id=user["id"],
        files=[UploadedFileInfo(**f) for f in report["files"]],
        status=demo_import.DEMO_READY,
        verification=report.get("verification"),
        extra=extra or None,
    )

    return {
        "doc_id": law_id,
        "revision_id": revision_id,
        "operation_id": key,
        "status": report["status"],
        "demo_ready": report["demo_ready"],
        "steps": report["steps"],
    }


@router.get("/documents/{doc_id}/revisions/{revision_id}", response_model=RevisionReceipt)
def get_revision(doc_id: str, revision_id: str, user: dict = Depends(require_admin)):
    return revision_service.get_receipt(doc_id, revision_id, user["id"])


@router.post("/documents/{doc_id}/revisions/{revision_id}/retry", response_model=RevisionReceipt)
def retry_revision(doc_id: str, revision_id: str, background_tasks: BackgroundTasks,
                   user: dict = Depends(require_admin)):
    return revision_service.retry_worker(doc_id, revision_id, user["id"], background_tasks)


@router.post("/documents/{doc_id}/revisions/{revision_id}/reconcile", response_model=RevisionReceipt)
async def reconcile_revision_targets(
    doc_id: str,
    revision_id: str,
    payload: ReconcileTargetsRequest,
    background_tasks: BackgroundTasks,
    operation_id: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict = Depends(require_admin),
):
    return await revision_service.reconcile_amendment_targets(
        doc_id=doc_id,
        revision_id=revision_id,
        target_revisions=payload.target_revisions,
        user_id=user["id"],
        operation_id=operation_id,
        background_tasks=background_tasks,
    )


# ============================================================
# LIST
# ============================================================
@router.get("/documents", response_model=DocumentListResponse)
def list_my_documents(
    limit: int = 50,
    user: dict = Depends(require_admin),
):
    """List documents admin hiện tại đã upload."""
    docs = document_upload_service.list_documents(user_id=user["id"], limit=limit)
    return DocumentListResponse(documents=docs, total=len(docs))


# ============================================================
# Phase 2 — Detail / Edit / Delete / Re-parse
# ============================================================
@router.get("/documents/{doc_id}", response_model=DocumentDetailResponse)
def get_document_detail(
    doc_id: str,
    user: dict = Depends(require_admin),
):
    """Chi tiết 1 document + processing logs."""
    doc = document_upload_service.get_document_for_detail(doc_id)
    raw_logs = document_upload_service.get_processing_logs(doc_id)
    logs = [ProcessingLogEntry(**row) for row in raw_logs]
    file_ids = [original_id(doc.doc_id, doc.law_id, f.supabase_path) for f in doc.files]
    metadata, content, history = read_document_artifacts(doc, user["id"])
    return DocumentDetailResponse(
        document=doc.model_copy(update={"metadata": metadata}),
        logs=logs,
        original_download_ids=file_ids,
        content=content,
        history=history,
    )


@router.get("/documents/{doc_id}/originals/{file_id}", response_class=Response)
def get_document_original(
    request: Request,
    doc_id: str = Path(pattern=r"^[A-Za-z0-9-]{1,160}$"),
    file_id: str = Path(pattern=r"^[a-f0-9]{64}$"),
    admin_id: str = Depends(require_original_download_admin),
):
    reader = getattr(request.app.state, "publication_reader", None)
    if reader is not None:
        return download_published_original(reader, doc_id, file_id, admin_id)
    return download_original(doc_id, file_id, admin_id)


@router.patch(
    "/documents/{doc_id}/metadata",
    response_model=MetadataUpdateResponse,
)
def patch_metadata(
    doc_id: str,
    patch: MetadataUpdateRequest,
    user: dict = Depends(require_admin),
):
    """Cập nhật metadata (chỉ các field được gửi).

    Không thay đổi files. Không thay đổi status processing (trừ khi field
    `status` trong metadata được gửi).
    """
    payload = patch.model_dump(exclude_unset=True)
    updated = document_upload_service.update_metadata(doc_id, payload)
    return MetadataUpdateResponse(
        doc_id=doc_id,
        document=updated,
        message="Metadata updated successfully",
    )


@router.delete("/documents/{doc_id}", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
def delete_document_endpoint(doc_id: str):
    """Tạm dừng xóa cho đến khi retry có thể phân biệt các lần upload cùng ID."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "code": "DOCUMENT_DELETE_SUSPENDED",
            "status": "BLOCKED",
            "message": "Chức năng xóa tài liệu đang tạm dừng. Yêu cầu này chưa thực hiện thao tác xóa.",
        },
    )


@router.post(
    "/documents/{doc_id}/reparse",
    response_model=RevisionReceipt,
)
async def reparse_document_endpoint(
    doc_id: str,
    background_tasks: BackgroundTasks,
    operation_id: str | None = Header(default=None, alias="Idempotency-Key"),
    user: dict = Depends(require_admin),
):
    return await revision_service.stage_legacy_reparse(doc_id, user["id"], operation_id, background_tasks)
