"""Document processing service — Phase 2 với Cloud Storage.

PIPELINE (NEW, cloud-only):
1. Download files từ Cloud Storage original/
2. Extract paragraphs (DOCX/DOC/PDF)
3. Parse → JSON dict (LegalStructureParser)
4. Validate against JSON schema
5. Upload law.json lên Cloud Storage structured/
6. Mark READY for parsing, then import and verify Neo4j nodes
7. Load configured target JSON, verify canonical relationships, import graph edges
8. Index vectors and record separate readiness diagnostics in processing_logs

CHANGES vs old pipeline:
- KHÔNG ghi local output/ anymore (cloud-only)
- Chỉ công bố law.json mới hoặc xác nhận lại cùng nội dung đã lưu.
- Download files từ Cloud thay vì local disk
"""
from __future__ import annotations

import json
import hashlib
import logging
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import jsonschema

from app.core.config import (
    SUPABASE_BUCKET_DOCUMENTS,
    log,
)
from app.db import get_documents_collection
from app.schemas.document import (
    DocumentMetadata,
    DocumentType,
    ProcessingStatus,
)
from app.services.cloud_storage import (
    DocumentRepository,
    OriginalFileRepository,
    RELATIONSHIP_TYPES,
    CloudStorage,
    is_amendment,
)
from app.services.docx_parser import (
    Paragraph,
    extract_paragraphs_from_files,
)
from app.services.legal_structure_parser import (
    ParseMode,
    parse_document,
)
from app.services.document_integrity import (
    validate_document_integrity,
    validate_metadata_consistency,
)
from app.services.relationship_contracts import (
    build_relationship_contracts,
    validate_canonical_relationship_json,
)

# ============================================================
# Schema paths (load từ local schema/ vẫn OK — schemas không thuộc user data)
# ============================================================
_SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schema"
DOCUMENT_SCHEMA_PATH = _SCHEMA_DIR / "schema.json"
RELATIONSHIP_SCHEMA_PATH = _SCHEMA_DIR / "relationship-schema.json"


# ============================================================
# Neo4j / Pinecone import helpers
# ============================================================
def _import_neo4j_safe(
    doc_dict: Dict[str, Any],
    law_id: str,
    doc_id: str,
) -> Dict[str, Any]:
    """Best-effort Neo4j import. Returns summary dict (never raises)."""
    from app.core.config import NEO4J_IMPORT_ENABLED

    if not NEO4J_IMPORT_ENABLED:
        return {"enabled": False, "skipped": True}

    try:
        from app.services.neo4j_import_service import Neo4jImportService
        svc = Neo4jImportService()
    except Exception as exc:
        log.warning("Neo4j service unavailable: %s", exc)
        _log_exception(doc_id, "neo4j_import", exc, prefix="Service unavailable: ")
        return {"enabled": True, "imported": False, "error": str(exc)}

    try:
        stats = svc.import_document(doc_dict)
        log.info("Neo4j import OK: %s", stats)
        _log_processing(doc_id, "neo4j_import", "success",
                        f"Imported chapters={stats['chapters']}, articles={stats['articles']}, "
                        f"clauses={stats['clauses']}, points={stats['points']}")
        return {"enabled": True, "imported": True, "stats": stats}
    except Exception as exc:
        log.exception("Neo4j import failed: %s", exc)
        _log_exception(doc_id, "neo4j_import", exc, prefix="Failed: ")
        return {"enabled": True, "imported": False, "error": str(exc)}
    finally:
        try:
            svc.close()
        except Exception as exc:
            log.warning("Neo4j driver cleanup failed after node import: %s", exc)


def _import_pinecone_safe(
    doc_dict: Dict[str, Any],
    law_id: str,
    doc_id: str,
) -> Dict[str, Any]:
    """Best-effort Pinecone import. Returns summary dict (never raises)."""
    from app.core.config import PINECONE_IMPORT_ENABLED, PINECONE_NAMESPACE

    if not PINECONE_IMPORT_ENABLED:
        return {"enabled": False, "skipped": True}

    try:
        from app.services.pinecone_import_service import PineconeImportService
        svc = PineconeImportService()
    except Exception as exc:
        log.warning("Pinecone service unavailable: %s", exc)
        _log_exception(doc_id, "pinecone_import", exc, prefix="Service unavailable: ")
        return {"enabled": True, "imported": False, "error": str(exc)}

    try:
        report = svc.import_document_detailed(
            doc_dict,
            namespace=PINECONE_NAMESPACE,
            batch_size=50,
        )
        n_vectors = report["successful_vectors"]
        complete = report["indexing_complete"]
        log.info("Pinecone import: %d vectors", n_vectors)
        _log_processing(doc_id, "pinecone_import", "success" if complete else "warning",
                        json.dumps(report, ensure_ascii=False))
        return {"enabled": True, "imported": complete, "vectors": n_vectors, "report": report,
                **({"error": "PINECONE_INDEXING_INCOMPLETE"} if not complete else {})}
    except Exception as exc:
        log.exception("Pinecone import failed: %s", exc)
        _log_exception(doc_id, "pinecone_import", exc, prefix="Failed: ")
        return {"enabled": True, "imported": False, "error": str(exc)}


def _import_neo4j_relationships_safe(
    rel_file: Dict[str, Any],
    law_id: str,
    doc_id: str,
    *,
    source_document: dict | None = None,
    target_document: dict | None = None,
    source_title_evidence: str | None = None,
) -> Dict[str, Any]:
    """Best-effort Neo4j relationships import. Returns summary dict."""
    from app.core.config import NEO4J_IMPORT_ENABLED

    if not NEO4J_IMPORT_ENABLED:
        return {"enabled": False, "skipped": True}

    try:
        from app.services.neo4j_import_service import Neo4jImportService
        svc = Neo4jImportService()
    except Exception as exc:
        log.warning("Neo4j service unavailable: %s", exc)
        _log_exception(doc_id, "neo4j_rels_import", exc, prefix="Service unavailable: ")
        return {"enabled": True, "imported": False, "error": str(exc)}

    try:
        report = svc.import_relationships_detailed(rel_file, source_document=source_document,
                                                   target_document=target_document,
                                                   source_title_evidence=source_title_evidence)
        complete = not any(report[k] for k in ("pending", "invalid", "failed"))
        _log_processing(doc_id, "neo4j_rels_import", "success" if complete else "warning",
                        json.dumps(report, ensure_ascii=False))
        return {"enabled": True, "imported": complete, "edges": len(report["imported"]), "report": report}
    except Exception as exc:
        log.exception("Neo4j relationships import failed: %s", exc)
        _log_exception(doc_id, "neo4j_rels_import", exc, prefix="Failed: ")
        return {"enabled": True, "imported": False, "error": str(exc)}

    finally:
        try:
            svc.close()
        except Exception as exc:
            log.warning("Neo4j driver cleanup failed after relationship import: %s", exc)


def _load_relationship_targets(repo, metadata, configured_ids, supplied):
    """Read current artifacts only for explicit IDs; never probe names/versions."""
    from app.services.cloud_storage.paths import validate_law_id, structured_law_path
    from app.services.cloud_storage.exceptions import StorageNotFoundError
    allowed = configured_ids if configured_ids is not None else ([metadata.amends_document_id] if metadata.amends_document_id else [])
    targets, diagnostics = {}, []
    for target_id in dict.fromkeys(allowed):
        entry = {"document_id": target_id, "status": "unresolved"}
        try:
            validate_law_id(target_id)
            provided = target_id in (supplied or {})
            document = supplied[target_id] if provided else repo.load_law(target_id)
            if not isinstance(document, dict) or (document.get("document") or {}).get("id") != target_id:
                raise ValueError("TARGET_DOCUMENT_ID_MISMATCH")
            # Missing schema must fail closed for target verification.
            if not _load_schema(DOCUMENT_SCHEMA_PATH):
                raise ValueError("TARGET_SCHEMA_UNAVAILABLE")
            validate_document_json(document)
            content = json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            entry.update(status="loaded", origin="caller" if provided else "repository_current",
                artifact=None if provided else structured_law_path(target_id),
                sha256=hashlib.sha256(content).hexdigest(),
                source_version=document["document"].get("source_version"),
                retrieved_at=datetime.now(timezone.utc).isoformat())
            targets[target_id] = document
        except StorageNotFoundError:
            entry["code"] = "TARGET_JSON_NOT_FOUND"
        except Exception as exc:
            entry.update(code="TARGET_JSON_INVALID_OR_UNAVAILABLE", error=str(exc))
        diagnostics.append(entry)
    return targets, diagnostics


def _synchronize_relationships(*, doc_dict, law_id, doc_id, metadata, doc_repo,
                             node_status, target_documents=None, target_ids=None, source_title_evidence=None):
    """Canonical TASK02 verification followed by graph verification; no queue/schema."""
    from app.services.amendment_detection_service import detect_relationships
    targets, diagnostics = _load_relationship_targets(doc_repo, metadata, target_ids, target_documents)
    outgoing = detect_relationships(parsed_doc=doc_dict, target_doc_id=metadata.amends_document_id or "",
                                    source_doc_id=law_id, target_documents=targets)
    relationships = build_relationship_contracts(outgoing, source_document=doc_dict,
        target_documents=targets, metadata_target_id=metadata.amends_document_id,
        configured_target_ids=target_ids, source_title_evidence=source_title_evidence)
    relationships["target_diagnostics"] = diagnostics
    # TASK02's adapter capability warnings describe the old importer, preserved for audit.
    relationships["legacy_transport_issues"] = relationships["importer_issues"]
    relationships["importer_issues"] = []
    relationships["requires_review"] = bool(relationships["review_codes"] or
        any(relationships["counts"][k] for k in ("invalid", "ambiguous", "unresolved")) or
        any(d["status"] != "loaded" for d in diagnostics))
    relationships["storage"] = {"saved": False, "outgoing": 0}
    relationships["imports"] = []
    if relationships["outgoing"]:
        try:
            doc_repo.merge_relationships_for_law(law_id, outgoing=relationships["outgoing"])
            relationships["storage"] = {"saved": True, "outgoing": len(relationships["outgoing"])}
        except Exception as exc:
            relationships["storage"]["error"] = str(exc)
            relationships["error"] = str(exc)
            relationships["requires_review"] = True
            _log_exception(doc_id, "amendment_storage", exc, prefix="Relationship storage failed: ")
    for payload in relationships["canonical"]:
        if relationships["storage"].get("error") or not node_status.get("imported"):
            status = {"enabled": node_status.get("enabled", False), "imported": False,
                "report": {"imported": [], "invalid": [], "failed": [], "skipped": [],
                    "pending": [{"code": "RELATIONSHIP_STORAGE_FAILED" if relationships["storage"].get("error")
                                 else "SOURCE_NODES_NOT_IMPORTED", "payload": payload}]}}
        else:
            status = _import_neo4j_relationships_safe(payload, law_id, doc_id,
                source_document=doc_dict, target_document=targets[payload["target_document"]],
                source_title_evidence=source_title_evidence)
        relationships["imports"].append(status)
        if not status.get("imported"):
            relationships["requires_review"] = True
    # Existing processing_logs holds canonical replay data and unresolved candidates.
    # No new Mongo field/public status or persisted queue is introduced.
    _log_processing(doc_id, "amendment_detect", "warning" if relationships["requires_review"] else "success",
                    json.dumps(relationships, ensure_ascii=False))
    return relationships


def retry_document_relationships(*, doc_id, law_id, metadata, doc_repo,
                                 relationship_target_documents=None, relationship_target_ids=None):
    """Explicit service retry from current saved JSON; no parse/node/vector import.

    Reload and revalidate catalogs rather than trusting a historical pending payload.
    Graph importer verifies source and target anew. No background queue or public API.
    """
    from app.services.cloud_storage.paths import validate_law_id
    validate_law_id(law_id)
    document = doc_repo.load_law(law_id)
    if (document.get("document") or {}).get("id") != law_id:
        raise ValueError("SOURCE_DOCUMENT_ID_MISMATCH")
    if not _load_schema(DOCUMENT_SCHEMA_PATH):
        raise ValueError("SOURCE_SCHEMA_UNAVAILABLE")
    validate_document_json(document)
    return _synchronize_relationships(doc_dict=document, law_id=law_id, doc_id=doc_id,
        metadata=metadata, doc_repo=doc_repo, node_status={"imported": True},
        target_documents=relationship_target_documents, target_ids=relationship_target_ids)


def _import_state(status):
    if status.get("enabled") is False or status.get("skipped"):
        return "disabled"
    return "completed" if status.get("imported") else "failed"


def _indexing_summary(result, amendment):
    relations = result.get("relationships") or {}
    imports = relations.get("imports") or []
    relationship_state = "not_required"
    if amendment:
        if relations.get("error") or any(i.get("error") or (i.get("report") or {}).get("failed") for i in imports):
            relationship_state = "failed"
        elif any((i.get("report") or {}).get("pending") for i in imports):
            relationship_state = "pending"
        elif relations.get("requires_review"):
            relationship_state = "review_required"
        elif not imports or not all(i.get("imported") for i in imports):
            relationship_state = "pending"
        else:
            relationship_state = "completed"
    nodes, vectors = _import_state(result["neo4j"]), _import_state(result["pinecone"])
    return {"parse": "completed", "nodes": nodes, "relationships": relationship_state, "pinecone": vectors,
            "search_ready": nodes == vectors == "completed" and relationship_state in ("completed", "not_required")}
def _load_schema(path: Path) -> Dict:
    if not path.exists():
        log.warning("Schema unavailable at %s", path)
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def validate_document_json(doc: Dict) -> None:
    """Validate parsed document JSON against schema. Raise ValueError on failure."""
    schema = _load_schema(DOCUMENT_SCHEMA_PATH)
    if not schema:
        raise ValueError("DOCUMENT_SCHEMA_UNAVAILABLE")
    try:
        jsonschema.validate(instance=doc, schema=schema)
        validate_document_integrity(doc)
        log.info("Document JSON validated OK")
    except jsonschema.ValidationError as exc:
        log.error("Document JSON validation FAILED: %s", exc.message)
        raise ValueError(
            f"Document JSON validation failed at {list(exc.path)}: {exc.message}"
        ) from exc


def validate_relationship_json(rel: Dict) -> None:
    """Validate canonical import JSON; storage has a separate validator."""
    validate_canonical_relationship_json(rel)


# ============================================================
# Type detection helper
# ============================================================
def _detect_document_type(metadata: DocumentMetadata) -> str:
    """Phân loại văn bản dựa trên metadata.

    Mapping rules:
        - NĐ-CP (Nghị định Chính phủ) → 'Nghị định'
        - QH   (Quốc hội)            → 'Luật'
        - PL   (Pháp lệnh)           → 'Pháp lệnh'
        - QĐ   (Quyết định)          → 'Quyết định'

    Fallback: parse first segment of document_number (e.g. "168/2024/NĐ-CP").
    """
    doc_num = (metadata.document_number or "").strip()
    for seg in doc_num.split("/"):
        seg_strip = seg.strip()
        if seg_strip in ("NĐ-CP", "ND-CP"):
            return "Nghị định"
        if seg_strip in ("QH",):
            return "Luật"
        if seg_strip in ("PL",):
            return "Pháp lệnh"
        if seg_strip in ("QĐ", "QD"):
            return "Quyết định"
    return "Văn bản"


# ============================================================
# Logging helper (Mongo)
# ============================================================
def _log_processing(
    doc_id: str,
    stage: str,
    status: str,
    message: str,
    *,
    error_type: Optional[str] = None,
    traceback_text: Optional[str] = None,
) -> None:
    """Append 1 entry to processing_logs collection.

    Với status="error"/"warning": truyền thêm `error_type` + `traceback_text`
    để admin thấy được nguyên nhân lỗi chi tiết (stack trace) ngay trên UI,
    không chỉ 1 dòng message ngắn.
    """
    from app.db import get_processing_logs_collection

    entry: Dict[str, Any] = {
        "doc_id": doc_id,
        "stage": stage,
        "status": status,
        "message": message,
        "timestamp": datetime.now(timezone.utc),
    }
    if error_type:
        entry["error_type"] = error_type
    if traceback_text:
        entry["traceback"] = traceback_text

    try:
        get_processing_logs_collection().insert_one(entry)
    except Exception:
        # Ghi log lỗi vào DB không được phép làm sập pipeline.
        log.exception("Failed to write processing log (%s/%s)", doc_id, stage)

    log.info("[%s] %s: %s — %s", doc_id, stage, status, message)


def _log_exception(
    doc_id: str,
    stage: str,
    exc: BaseException,
    *,
    prefix: str = "",
) -> str:
    """Ghi lỗi + FULL traceback vào processing_logs. Trả về message ngắn gọn.

    Dùng thay cho `_log_processing(..., "error", f"...: {exc}")` ở mọi error path
    → admin thấy được chính xác dòng code nào hỏng, không phải đoán mò.
    """
    exc_type = type(exc).__name__
    msg = f"{prefix}{exc_type}: {exc}".strip()
    tb = "".join(
        traceback.format_exception(type(exc), exc, exc.__traceback__)
    )
    _log_processing(
        doc_id,
        stage,
        "error",
        msg,
        error_type=exc_type,
        traceback_text=tb,
    )
    return msg


# ============================================================
# Cloud-driven pipeline (NEW)
# ============================================================
def process_document_from_cloud(
    *,
    doc_id: str,
    law_id: str,
    metadata: DocumentMetadata,
    cs: Optional[CloudStorage] = None,
    file_repo: Optional[OriginalFileRepository] = None,
    doc_repo: Optional[DocumentRepository] = None,
    relationship_target_documents: Optional[Dict[str, Dict[str, Any]]] = None,
    relationship_target_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run parse pipeline from Cloud Storage.

    Args:
        doc_id: Mongo doc_id (= law_id trong hầu hết cases, giữ riêng để consistent với Mongo)
        law_id: Cloud Storage law_id (vd: D168-2024-ND-CP)
        metadata: DocumentMetadata
        cs: optional CloudStorage instance (default: mới từ SUPABASE_BUCKET_DOCUMENTS)
        file_repo: optional OriginalFileRepository
        doc_repo: optional DocumentRepository
        relationship_target_documents: optional caller catalogs, validated with hash provenance;
            missing configured catalogs are loaded through doc_repo.load_law (current artifact only)
        relationship_target_ids: configured target allowlist (default: metadata target)

    Returns:
        {
            'success': bool,
            'doc_id': str,
            'law_id': str,
            'status': ProcessingStatus.value,
            'message': str,
            'stats': {...},
            'version_label': str | '',
            'indexing': {'parse': str, 'nodes': str, 'relationships': str,
                         'pinecone': str, 'search_ready': bool},
        }
    """
    cs = cs or CloudStorage(SUPABASE_BUCKET_DOCUMENTS)
    file_repo = file_repo or OriginalFileRepository(cs)
    doc_repo = doc_repo or DocumentRepository(cs)

    result: Dict[str, Any] = {
        "success": False,
        "doc_id": doc_id,
        "law_id": law_id,
        "status": ProcessingStatus.FAILED.value,
        "message": "",
        "stats": {},
        "version_label": "",
    }

    coll = get_documents_collection()

    # ---- 1) List original files ----
    try:
        record = coll.find_one({"doc_id": doc_id})
        stored_files = record.get("files", []) if isinstance(record, dict) else []
        # Legacy test/adapters with list/download only keep their prior path.
        entries = file_repo.resolve_originals(law_id, stored_files) if stored_files and isinstance(file_repo, OriginalFileRepository) else None
        filenames = [e["original_filename"] for e in entries] if entries is not None else file_repo.list_originals(law_id)
    except Exception as exc:
        msg = _log_exception(doc_id, "list_originals", exc, prefix="Failed to list original files: ")
        log.exception(msg)
        _update_status(coll, doc_id, ProcessingStatus.FAILED)
        result["message"] = msg
        return result

    if not filenames:
        msg = f"No original files found in Cloud for {law_id}"
        log.error(msg)
        _log_processing(doc_id, "list_originals", "error", msg)
        _update_status(coll, doc_id, ProcessingStatus.FAILED)
        result["message"] = msg
        return result

    _log_processing(
        doc_id,
        "list_originals",
        "success",
        f"Found {len(filenames)} file(s): {filenames}",
    )

    # ---- 2) Download files ----
    try:
        file_data_list = [(file_repo.download_exact(e["storage_path"]), e["original_filename"]) for e in entries] if entries is not None else [(file_repo.download(law_id, fn), fn) for fn in filenames]
    except Exception as exc:
        msg = _log_exception(doc_id, "download", exc, prefix="Failed to download files from Cloud: ")
        log.exception(msg)
        _update_status(coll, doc_id, ProcessingStatus.FAILED)
        result["message"] = msg
        return result

    _log_processing(
        doc_id,
        "download",
        "success",
        f"Downloaded {len(file_data_list)} file(s)",
    )

    # ---- 3) Extract paragraphs ----
    try:
        paragraphs = extract_paragraphs_from_files(file_data_list)
    except Exception as exc:
        msg = _log_exception(doc_id, "extract", exc, prefix="Paragraph extraction failed: ")
        log.exception(msg)
        _update_status(coll, doc_id, ProcessingStatus.FAILED)
        result["message"] = msg
        return result

    _log_processing(
        doc_id,
        "extract",
        "success",
        f"Extracted {len(paragraphs)} paragraphs",
    )

    # ---- 4) Parse → JSON dict ----
    from app.services.document_metadata_extractor import metadata_source_evidence
    result["metadata_provenance"] = metadata_source_evidence(paragraphs)
    _log_processing(doc_id, "metadata_source", "success", json.dumps(result["metadata_provenance"], ensure_ascii=False))
    mode = ParseMode.AMENDMENT if is_amendment(metadata) else ParseMode.ORIGINAL
    try:
        doc_dict = parse_document(
            paragraphs=paragraphs,
            doc_id=law_id,  # parser dùng law_id để build node IDs
            mode=mode,
            source_filenames=filenames,
        )
    except Exception as exc:
        if getattr(exc, "review_diagnostics", None):
            result["review_diagnostics"] = exc.review_diagnostics
            _log_processing(doc_id, "parse_review", "warning", json.dumps(exc.review_diagnostics, ensure_ascii=False))
        msg = _log_exception(doc_id, "parse", exc, prefix="Legal structure parser failed: ")
        log.exception(msg)
        _update_status(coll, doc_id, ProcessingStatus.FAILED)
        result["message"] = msg
        return result

    stats = _compute_stats(doc_dict)
    _log_processing(
        doc_id,
        "parse",
        "success",
        f"Parsed: chapters={stats['chapters']} articles={stats['articles']} "
        f"clauses={stats['clauses']} points={stats['points']}",
    )

    # ---- 5) Inject document metadata into law.json ----
    parsed_source_title = doc_dict["document"].get("title")
    supplied_metadata = {
        "number": metadata.document_number,
        "title": metadata.title,
        "type": _detect_document_type(metadata),
        "status": metadata.status,
        "date_enacted": metadata.date_enacted,
        "date_effective": metadata.date_effective,
        "issuing_authority": metadata.issuing_authority,
    }
    # Compare explicit source values BEFORE the form can overwrite the evidence.
    try:
        validate_metadata_consistency(doc_dict["document"], supplied_metadata)
    except ValueError as exc:
        msg = _log_exception(doc_id, "metadata_validate", exc, prefix="Metadata validation failed: ")
        _update_status(coll, doc_id, ProcessingStatus.FAILED)
        result["message"] = msg
        return result
    doc_dict["document"].update(supplied_metadata)
    if metadata.source:
        doc_dict["document"]["source_version"] = metadata.source

    # ---- 6) Validate against schema ----
    try:
        validate_document_json(doc_dict)
        _log_processing(doc_id, "validate", "success", "JSON matches schema")
    except (ValueError, OSError, jsonschema.SchemaError) as exc:
        msg = _log_exception(doc_id, "validate", exc, prefix="Validation failed: ")
        _update_status(coll, doc_id, ProcessingStatus.FAILED)
        result["message"] = msg
        return result

    # ---- 7) Publish validated law.json ----
    try:
        version_label = doc_repo.save_law(law_id, doc_dict, snapshot=True)
    except Exception as exc:
        msg = _log_exception(doc_id, "save", exc, prefix="Failed to upload law.json to Cloud: ")
        log.exception(msg)
        _update_status(coll, doc_id, ProcessingStatus.FAILED)
        result["message"] = msg
        return result

    result["version_label"] = version_label
    _log_processing(
        doc_id,
        "save",
        "success",
        "Current law.json verified",
    )

    # READY retains its existing meaning: parsing and saving completed.
    _update_status(coll, doc_id, ProcessingStatus.READY)
    _log_processing(doc_id, "parse_complete", "success", "Parsed and saved law.json")

    # Nodes must commit and verify before any amendment edges are attempted.
    result["neo4j"] = _import_neo4j_safe(doc_dict, law_id, doc_id)
    if is_amendment(metadata):
        try:
            result["relationships"] = _synchronize_relationships(
                doc_dict=doc_dict, law_id=law_id, doc_id=doc_id, metadata=metadata,
                doc_repo=doc_repo, node_status=result["neo4j"], source_title_evidence=parsed_source_title,
                target_documents=relationship_target_documents, target_ids=relationship_target_ids)
        except Exception as exc:
            result.setdefault("relationships", {}).update(error=str(exc), requires_review=True)
            _log_exception(doc_id, "amendment_detect", exc, prefix="Synchronization failed: ")

    result["pinecone"] = _import_pinecone_safe(doc_dict, law_id, doc_id)
    result["indexing"] = _indexing_summary(result, is_amendment(metadata))
    _log_processing(doc_id, "indexing_summary", "success" if result["indexing"]["search_ready"] else "warning",
                    json.dumps(result["indexing"], ensure_ascii=False))

    result.update(
        {
            "success": result["indexing"]["search_ready"] or (
                result["indexing"]["nodes"] == result["indexing"]["pinecone"] == "disabled"
                and result["indexing"]["relationships"] == "not_required"),
            "status": ProcessingStatus.READY.value,
            "message": "Parse pipeline complete; indexing " + ("completed" if result["indexing"]["search_ready"] else "incomplete"),
            "stats": stats,
        }
    )
    return result


# ============================================================
# LEGACY pipeline — kept for backward compat with trigger_reparse()
# Will be REMOVED after Phase B cleanup.
# ============================================================
def process_document(
    *,
    doc_id: str,
    files: List[Dict[str, Any]],  # List of UploadedFileInfo.model_dump()
    metadata: DocumentMetadata,
) -> Dict[str, Any]:
    """Legacy entrypoint — routes through the new cloud pipeline.

    Behavior:
        1. Build law_id từ metadata (slugify)
        2. Re-upload files lên Cloud (nếu chưa có) — idempotent
        3. Delegate to process_document_from_cloud()
    """
    from app.services.cloud_storage.doc_id import slugify_from_metadata

    law_id = slugify_from_metadata(metadata)
    cs = CloudStorage(SUPABASE_BUCKET_DOCUMENTS)
    file_repo = OriginalFileRepository(cs)

    # Re-upload files (idempotent — same path → overwrite)
    for f in files:
        path = f.get("supabase_path")
        if path and "/" in path:
            # Old path format: "{law_id}/..." hoặc "{doc_id}/..."
            # Just re-upload từ bytes nếu cần
            pass  # Files đã có sẵn trên Cloud (từ lần upload trước)

    # Delegate
    return process_document_from_cloud(
        doc_id=doc_id,
        law_id=law_id,
        metadata=metadata,
        cs=cs,
        file_repo=file_repo,
    )


# ============================================================
# Helpers
# ============================================================
def _compute_stats(doc: Dict) -> Dict[str, int]:
    """Count nodes (chapters/articles/clauses/points) — bao gồm cả nodes trong sections."""
    chapters = doc.get("chapters", [])
    articles_total = 0
    clauses_total = 0
    points_total = 0

    for ch in chapters:
        # Articles directly in chapter
        for a in ch.get("articles", []):
            articles_total += 1
            for cl in a.get("clauses", []):
                clauses_total += 1
                points_total += len(cl.get("points", []))
        # Articles in sections
        for sec in ch.get("sections", []):
            for a in sec.get("articles", []):
                articles_total += 1
                for cl in a.get("clauses", []):
                    clauses_total += 1
                    points_total += len(cl.get("points", []))

    return {
        "chapters": len(chapters),
        "articles": articles_total,
        "clauses": clauses_total,
        "points": points_total,
    }


def _update_status(
    coll,
    doc_id: str,
    status: ProcessingStatus,
    intermediate_path: Optional[Path] = None,
) -> None:
    """Update document record status in Mongo."""
    update: Dict[str, Any] = {
        "status": status.value,
        "updated_at": datetime.now(timezone.utc),
    }
    # NOTE: intermediate_json_path no longer used in cloud-only mode.
    # Kept as optional arg for backward compat but ignored if None.
    coll.update_one({"doc_id": doc_id}, {"$set": update})
