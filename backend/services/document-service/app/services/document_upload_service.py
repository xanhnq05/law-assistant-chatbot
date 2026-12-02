"""Document administration and revision-scoped intake."""
from datetime import datetime, timezone
from typing import Any, Dict, List, TypeVar

from fastapi import HTTPException, status

from app.core.config import SUPABASE_BUCKET_DOCUMENTS, log
from app.db import get_documents_collection, get_processing_logs_collection
from app.schemas.document import DocumentDetailRecord, DocumentRecord, DocumentType
from app.services.cloud_storage import CloudStorage, DocumentRepository
from app.services.revision_service import handle_upload, stage_legacy_reparse as trigger_reparse


# ============================================================
# List / Detail
# ============================================================
def list_documents(user_id: str | None = None, limit: int = 50) -> List[DocumentRecord]:
    """List documents. Filter theo user_id nếu có."""
    coll = get_documents_collection()
    query: Dict[str, Any] = {}
    if user_id:
        query["user_id"] = {"$in": [user_id, "admin"]}

    cursor = coll.find(query).sort("created_at", -1).limit(limit)

    out: List[DocumentRecord] = []
    for doc in cursor:
        doc.pop("_id", None)
        try:
            out.append(DocumentRecord.model_validate(doc))
        except Exception as exc:
            log.warning("Skip invalid document record: %s", exc)
    return out


_Record = TypeVar("_Record", bound=DocumentRecord)


def _get_document(doc_id: str, model: type[_Record]) -> _Record:
    coll = get_documents_collection()
    raw = coll.find_one({"doc_id": doc_id})
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document '{doc_id}' không tồn tại.",
        )
    raw.pop("_id", None)
    try:
        return model.model_validate(raw)
    except Exception as exc:
        log.error("Invalid document record for %s: %s", doc_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Document record bị lỗi schema: {exc}",
        )


def get_document(doc_id: str) -> DocumentRecord:
    """Lấy 1 document theo doc_id. Raise 404 nếu không có."""
    return _get_document(doc_id, DocumentRecord)


def get_document_for_detail(doc_id: str) -> DocumentDetailRecord:
    return _get_document(doc_id, DocumentDetailRecord)


def get_processing_logs(doc_id: str) -> List[Dict[str, Any]]:
    """Lấy processing logs cho doc_id (best-effort)."""
    coll = get_processing_logs_collection()
    cursor = coll.find({"doc_id": doc_id}).sort("timestamp", 1)
    out: List[Dict[str, Any]] = []
    for row in cursor:
        row.pop("_id", None)
        out.append(
            {
                "stage": row.get("stage", ""),
                "status": row.get("status", ""),
                "message": row.get("message", ""),
                "timestamp": row.get("timestamp"),
                # Chi tiết lỗi (nếu có) — admin mở rộng để xem stack trace
                "error_type": row.get("error_type"),
                "traceback": row.get("traceback"),
            }
        )
    return out


# ============================================================
# Metadata update
# ============================================================
def update_metadata(doc_id: str, patch: Dict[str, Any]) -> DocumentRecord:
    """Patch metadata.

    NOTE: KHÔNG snapshot law.json tự động (caller phải trigger reparse nếu muốn
    regenerate law.json). Metadata chỉ là "title/number/year" — không ảnh hưởng
    nội dung structured JSON.
    """
    if not patch:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Body rỗng — không có trường nào để cập nhật.",
        )

    coll = get_documents_collection()
    current = coll.find_one({"doc_id": doc_id})
    if not current:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document '{doc_id}' không tồn tại.",
        )

    # Merge metadata
    current_meta = current.get("metadata", {})
    merged = {**current_meta, **patch}

    # AMENDMENT validation
    if (
        current.get("document_type") == DocumentType.AMENDMENT.value
        and not merged.get("amends_document_id")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="AMENDMENT document cần có `amends_document_id`.",
        )

    now = datetime.now(timezone.utc)
    coll.update_one(
        {"doc_id": doc_id},
        {"$set": {"metadata": merged, "updated_at": now}},
    )

    log.info("Updated metadata for %s (fields=%s)", doc_id, list(patch.keys()))
    return get_document(doc_id)


# ============================================================
# Delete (CASCADE: Cloud folder + Mongo)
# ============================================================
def delete_document(doc_id: str) -> Dict[str, Any]:
    """Xoá document + cascade toàn bộ Cloud folder {law_id}/.

    CHÍNH SÁCH BẢO VỆ THAM CHIẾU:
        Trước khi xoá 1 document, kiểm tra xem có AMENDMENT nào còn
        trỏ tới nó qua `metadata.amends_document_id` hay không. Nếu có
        → TỪ CHỐI xoá (409 Conflict) và trả về danh sách các amendment con
        để user xử lý trước (xoá amendment con, hoặc chuyển chúng sang
        trỏ document gốc khác). Lý do: nếu xoá original mà amendments còn
        trỏ tới sẽ tạo dangling reference → Neo4j relationship mồ côi,
        admin UI select box hiển thị doc_id không tồn tại, gây nhầm lẫn.

    Returns:
        {
          'doc_id': str,
          'law_id': str,
          'deleted_files': [str],      # original/* paths
          'deleted_structured': bool,
          'deleted_versions_count': int,
          'message': str,
        }
    """
    coll = get_documents_collection()
    raw = coll.find_one({"doc_id": doc_id})
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document '{doc_id}' không tồn tại.",
        )

    # 0) CHẶN XOÁ nếu còn amendment con trỏ tới document này
    #    Query: tìm doc có metadata.amends_document_id == doc_id
    #    (không phân biệt case vì doc_id được slugify uppercase)
    child_amendments = list(
        coll.find(
            {"metadata.amends_document_id": doc_id},
            {"_id": 0, "doc_id": 1, "metadata.title": 1, "status": 1},
        ).sort("doc_id", 1)
    )
    if child_amendments:
        child_ids = [c["doc_id"] for c in child_amendments]
        # 409 Conflict: trạng thái hiện tại mâu thuẫn với thao tác xoá
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": (
                    f"Không thể xoá '{doc_id}' vì còn {len(child_ids)} "
                    f"văn bản sửa đổi đang tham chiếu tới nó. "
                    f"Vui lòng xoá hoặc chuyển các văn bản sửa đổi "
                    f"trước khi xoá văn bản gốc."
                ),
                "doc_id": doc_id,
                "child_amendments": [
                    {
                        "doc_id": c["doc_id"],
                        "title": (c.get("metadata") or {}).get("title", ""),
                        "status": c.get("status", "UNKNOWN"),
                    }
                    for c in child_amendments
                ],
                "child_count": len(child_ids),
            },
        )

    law_id = raw.get("law_id") or doc_id
    cs = CloudStorage(SUPABASE_BUCKET_DOCUMENTS)

    # 1) Delete Cloud folder {law_id}/ (cascade original + structured + versions)
    try:
        doc_repo = DocumentRepository(cs)
        delete_result = doc_repo.delete_law_folder(law_id)
        deleted_count = delete_result.get("deleted", 0)
        log.info("Deleted %d files under %s/", deleted_count, law_id)
    except Exception as exc:
        log.exception("Cascade delete failed for %s/: %s", law_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Storage cleanup unconfirmed for {law_id}; Mongo record retained.",
        ) from exc

    # 2) Delete Mongo record
    coll.delete_one({"doc_id": doc_id})
    log.info("Deleted Mongo record: %s", doc_id)

    # 3) Optionally delete processing_logs
    try:
        logs_coll = get_processing_logs_collection()
        logs_coll.delete_many({"doc_id": doc_id})
    except Exception:
        log.warning("Failed to delete processing logs for %s", doc_id, exc_info=True)

    # 4) Cascade: Neo4j
    neo4j_result = {}
    try:
        from app.services.neo4j_import_service import Neo4jImportService
        from app.core.config import NEO4J_IMPORT_ENABLED
        if NEO4J_IMPORT_ENABLED:
            svc = Neo4jImportService()
            neo4j_result = svc.delete_document(law_id)
            log.info("Neo4j cascade delete OK: %s", neo4j_result)
    except Exception as exc:
        log.warning("Neo4j cascade delete failed for %s: %s", law_id, exc)

    # 5) Cascade: Pinecone
    pinecone_result = {}
    try:
        from app.services.pinecone_import_service import PineconeImportService
        from app.core.config import PINECONE_IMPORT_ENABLED, PINECONE_NAMESPACE
        if PINECONE_IMPORT_ENABLED:
            svc = PineconeImportService()
            n_del = svc.delete_document(law_id, namespace=PINECONE_NAMESPACE)
            pinecone_result = {"deleted": n_del > 0}
            log.info("Pinecone cascade delete OK: %s", pinecone_result)
    except Exception as exc:
        log.warning("Pinecone cascade delete failed for %s: %s", law_id, exc)

    return {
        "doc_id": doc_id,
        "law_id": law_id,
        "deleted_files_count": deleted_count,
        "neo4j": neo4j_result,
        "pinecone": pinecone_result,
        "message": f"Document {doc_id} deleted (cascade: {deleted_count} files)",
    }
