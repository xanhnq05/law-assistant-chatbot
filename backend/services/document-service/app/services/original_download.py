"""Read originals attached to the current document record."""
from hashlib import sha256
from pathlib import PurePosixPath
import re
import unicodedata
from urllib.parse import quote

from fastapi import HTTPException, Response
from pymongo.errors import PyMongoError

from app.core.config import SUPABASE_BUCKET_DOCUMENTS
from app.db import get_documents_collection
from app.services.cloud_storage import CloudStorage, OriginalFileRepository
from app.services.cloud_storage.exceptions import StorageBackendError, StorageNotFoundError, StorageValidationError
from app.services.cloud_storage.paths import validate_filename
from app.services.revision_service import MAX_FILE_SIZE_BYTES

# Documents created before authenticated admin ownership used a reserved owner.
LEGACY_ADMIN_OWNER = "admin"
SAFE_KEY_COMPONENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
MIME_BY_EXTENSION = {
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
}


def original_id(doc_id, law_id, key):
    """Identify a legacy/current original in its owner's original directory."""
    if not isinstance(key, str):
        return None
    parts = key.split("/")
    if (len(parts) != 3 or parts[:2] != [law_id or doc_id, "original"]
            or not all(SAFE_KEY_COMPONENT.fullmatch(part) and not part.endswith(".") for part in parts)):
        return None
    return sha256(f"{doc_id}\0{key}".encode()).hexdigest()


def download_original(doc_id, file_id, admin_id):
    try:
        document = get_documents_collection().find_one(
            {"doc_id": doc_id, "user_id": {"$in": [admin_id, LEGACY_ADMIN_OWNER]}},
            {"_id": 0, "doc_id": 1, "law_id": 1, "user_id": 1, "files": 1},
        )
    except PyMongoError:
        raise HTTPException(503, "Không thể đọc thông tin văn bản.") from None
    if (not document or document.get("doc_id") != doc_id
            or document.get("user_id") not in (admin_id, LEGACY_ADMIN_OWNER)):
        raise HTTPException(404, "Không tìm thấy văn bản.")

    files = document.get("files")
    candidates = [
        f for f in files if isinstance(f, dict)
        and original_id(doc_id, document.get("law_id"), f.get("supabase_path")) == file_id
    ] if isinstance(files, list) else []
    if len(candidates) != 1:
        raise HTTPException(404, "Không tìm thấy file gốc.")
    original = candidates[0]
    return original_response(original, lambda: OriginalFileRepository(
        CloudStorage(SUPABASE_BUCKET_DOCUMENTS)).download_exact(original["supabase_path"]))


def original_response(original, read, *, expected_hash=None):
    filename = original.get("filename")
    try:
        validate_filename(filename)
    except StorageValidationError:
        raise HTTPException(409, "Tên file gốc không hợp lệ.") from None
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in MIME_BY_EXTENSION or len(filename) > 255 or any(
            unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in filename):
        raise HTTPException(409, "Tên file gốc không hợp lệ.")
    size = original.get("size_bytes")
    if type(size) is not int or not 0 < size <= MAX_FILE_SIZE_BYTES:
        raise HTTPException(409, "Kích thước file gốc không hợp lệ.")

    try:
        data = read()
    except StorageNotFoundError:
        raise HTTPException(404, "Không tìm thấy file gốc trong kho.") from None
    except (StorageBackendError, TimeoutError):
        raise HTTPException(502, "Kho lưu trữ chưa phản hồi. Vui lòng thử lại.") from None
    if len(data) != size or (expected_hash is not None and sha256(data).hexdigest() != expected_hash):
        raise HTTPException(502, "Kích thước file trong kho không khớp.")
    return Response(
        data,
        media_type=MIME_BY_EXTENSION[suffix],
        headers={
            "Content-Disposition": f"attachment; filename=\"original{suffix}\"; filename*=UTF-8''{quote(filename, safe='')}",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def download_published_original(reader, doc_id, file_id, admin_id):
    """Only the operator-configured catalog may select a revision. Absent laws use legacy."""
    try:
        _, snapshot = reader.catalog.pin()
        route = snapshot["routes"].get(doc_id)
        if route is None:
            return download_original(doc_id, file_id, admin_id)
        original = route["original"]
        key = f"{doc_id}/revisions/{route['revision']}/original/0"
        if (route["environment"] != "LOCAL_TEST" or route["state"] != "VERIFIED_CANDIDATE"
                or route["law"] != doc_id or route["owner"] != admin_id
                or original["supabase_path"] != key or sha256(f"{doc_id}\0{key}".encode()).hexdigest() != file_id):
            raise HTTPException(404, "Không tìm thấy file gốc.")
        return original_response(original, lambda: reader.read_original(route,key), expected_hash=original["sha256"])
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Không xác minh được file của phiên bản đã công bố.") from None
