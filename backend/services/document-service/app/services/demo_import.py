"""TASK07G4P1 - Simplified document import pipeline for the localhost demo.

WHY THIS MODULE EXISTS
----------------------
The immutable revision pipeline introduced in G3Q (`revision_service.py` +
`revision_staging.py` + `revision_writers.py`) is a PRODUCTION-oriented
staging pipeline. It deliberately refuses to write into the serving
destinations:

    * `revision_writers.open_writers()` raises `ValueError("Configure
      dedicated staging destinations")` unless `REVISION_STAGING_NEO4J_DATABASE`
      and `REVISION_STAGING_PINECONE_INDEX` point at resources that are
      DIFFERENT from the serving ones.
    * `revision_service.writers_enabled()` gates the whole worker on
      `REVISION_STAGING_ENABLED=true`.

On a localhost demo there is only ONE Aura database and ONE Pinecone index
(`law-rag-v1`). The project explicitly does NOT pay for Enterprise, a second
Pinecone index, or a second Aura database. The result is that an admin upload
stops at `STAGED`: the original is pinned and hash-verified, but nothing is
ever parsed, indexed or retrievable.

This module restores the demo path by REUSING the existing production
writers and repositories, and adds an application-level read-back gate.

WHAT IS REUSED (no new import system)
--------------------------------------
    * `OriginalFileRepository.upload_original`  -> immutable original upload
    * `DocumentRepository.save_law`             -> create-only structured JSON
    * `document_processing_service.parse_document` + `validate_document_json`
    * `Neo4jImportService.import_document`      -> graph MERGE + verify
    * `PineconeImportService.import_document_detailed` -> vectors + accounting
    * `document_processing_service._synchronize_relationships` -> amendment edges

WHAT IS NEW
-----------
Only the orchestration and the read-back verification:

    * The original is stored IMMUTABLY (create-only, never overwritten).
    * The parsed structured JSON is stored create-only; an exact retry is
      acknowledged, a different payload is refused.
    * Every write is followed by an APPLICATION-LEVEL READ-BACK that
      re-reads the object and compares bytes, node counts and the embedding
      dimension. A revision is only marked `DEMO_READY` when every read-back
      agrees.
    * A partial failure leaves the document NOT ready. It is never published
      and never becomes retrievable.

WHAT THIS IS NOT
----------------
This is NOT an independent production verification. It reuses the SAME
application credentials that perform the writes, so it proves CONSISTENCY
(read-back equals write), NOT INDEPENDENCE. The document is therefore marked
`DEMO_READY`, never `PUBLISHED` / `VERIFIED_CANDIDATE`, and it never receives
a production seal. The independent release-runner verifier from G3-G4P stays
exactly where it is and remains the only thing that can produce a production
seal.

STAGING / SERVING ISOLATION
----------------------------
The serving corpus is addressed by `document_id` (the slugified law id).
A demo import writes only under the NEW document's own id:

    * Neo4j: nodes are `Document`/`Chapter`/`Article`/`Clause`/`Point` whose
      `id` and `document_id` derive from the new law id. No existing document
      id is touched, so legacy nodes are never rewritten.
    * Pinecone: the serving namespace is used, but every vector id and every
      vector metadata `document_id` belongs to the new document. A legacy
      query that filters by another `document_id` cannot see the new vectors.
    * Supabase: the structured JSON is create-only. `save_law` refuses a
      different payload for the same law id.

Because the demo path writes DIRECTLY to the serving destinations, a failure
between the graph write and the vector write leaves a half-written document.
The read-back gate prevents it from being marked ready, so the admin UI shows
FAILED and RAG cannot resolve a document that has no `Document` node with a
matching number. A strict "invisible until complete" guarantee is only
available through the staging pipeline; that trade-off is documented in the
task report.

DELETE REMAINS LOCKED
---------------------
This module never deletes. It only ever creates or upserts.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.config import (
    DEMO_IMPORT_ENABLED,
    NEO4J_DATABASE,
    NEO4J_IMPORT_ENABLED,
    NEO4J_PASSWORD,
    NEO4J_URI,
    NEO4J_USERNAME,
    PINECONE_API_KEY,
    PINECONE_IMPORT_ENABLED,
    PINECONE_INDEX_NAME,
    PINECONE_NAMESPACE,
    SUPABASE_BUCKET_DOCUMENTS,
)
from app.db import get_documents_collection, get_processing_logs_collection
from app.schemas.document import DocumentMetadata, ProcessingStatus, UploadedFileInfo
from app.services.cloud_storage import (
    CloudStorage,
    DocumentRepository,
    OriginalFileRepository,
    slugify_from_metadata,
)
from app.services.cloud_storage.exceptions import (
    StorageBackendError,
    StorageConflictError,
    StorageError,
    StorageNotFoundError,
    StorageValidationError,
)
from app.services.cloud_storage.paths import validate_filename, validate_law_id

log = logging.getLogger("document-service.demo_import")

# The demo-ready marker. This is deliberately NOT `READY` and NOT `PUBLISHED`:
# it states "the application read back exactly what it wrote", and nothing more.
DEMO_READY = ProcessingStatus.DEMO_READY.value

# Revision-scoped audit prefix. Every demo import also keeps an immutable copy
# of its inputs and its parsed JSON under this prefix, so the serving copy
# (`{law_id}/structured/law.json`) is never the only evidence.
REVISION_DIR = "revisions"

MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024


class DemoImportError(RuntimeError):
    """A demo import failed. The document stays NOT ready."""


class DemoImportRefused(DemoImportError):
    """The demo import was refused before any write (configuration/safety)."""


# ============================================================
# Configuration / gates
# ============================================================
def demo_import_enabled() -> bool:
    """True when the demo import path is explicitly enabled by the operator."""
    return bool(DEMO_IMPORT_ENABLED)


def require_enabled() -> None:
    if not demo_import_enabled():
        raise DemoImportRefused(
            "DEMO_IMPORT_DISABLED: set DEMO_IMPORT_ENABLED=true for the local demo profile."
        )


def revision_key(law_id: str, revision_id: str, *parts: str) -> str:
    """Build a revision-scoped, immutable object key.

    `validate_filename` is a VALIDATOR (it raises, it does not sanitise), so
    every component is validated before it is used as a key part.
    """
    for part in parts:
        validate_filename(part)
    return "/".join([law_id, REVISION_DIR, revision_id, *parts])


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


# ============================================================
# Canonical serving copy adoption
# ============================================================
# WHY THIS EXISTS
# --------------
# `DocumentRepository.save_law` compares the NEW structured payload with the
# STORED serving payload BYTE for byte and refuses a different payload with
# `StorageConflictError("CURRENT_REPLACEMENT_BLOCKED")`.
#
# That byte comparison is correct for the hosting platform but it is too strict
# for a document whose PARSER is environment-dependent. A legacy `.doc` file is
# read by Word COM on the Windows host and by headless LibreOffice inside the
# Linux container. Measured on `doc_to_test/151.2024.ND.CP.doc`:
#
#   host (Word COM)      1291 paragraphs -> 331830 bytes -> sha256 5c1abd...
#   container (LibreOffice) 1006 paragraphs -> 329844 bytes -> sha256 afd0d5...
#
# The two parses produce the SAME 363 node ids and the SAME per-node text
# (363/363 identical after whitespace normalisation). The only surviving
# difference is `document.part_note`, where Word keeps the `\x07` table-cell
# marker and LibreOffice does not.
#
# So the byte mismatch is a PARSER PRESENTATION difference, not a legal-content
# difference. Refusing the import in that case leaves the demo permanently
# broken on Docker, which is the exact opposite of the task objective.
#
# THE RULE (conservative, content-preserving)
# -------------------------------------------
# When a serving copy ALREADY exists for the law id:
#
#   * The STORED serving copy stays the canonical artifact. It is never
#     overwritten, so a legacy document can never be corrupted.
#   * The new parse is compared against the stored copy with a
#     whitespace-presentation normalisation. If they are EQUIVALENT, the
#     stored copy is ADOPTED: the graph and the vectors are imported from the
#     STORED bytes, so the corpus stays internally consistent and the
#     Pinecone `source_json_sha256` keeps matching the stored `law.json`.
#   * If they are NOT equivalent, the import still fails with
#     `CURRENT_REPLACEMENT_BLOCKED`. A genuinely different document never
#     overwrites a legacy one.
#
# The comparison is a normalisation of PRESENTATION only: Unicode NFC, the
# Word table-cell marker, non-breaking spaces and whitespace runs. It never
# changes a digit, a legal term, a date or a punctuation character, and it
# never removes a character that carries meaning.
#
# The Word table-cell marker `\x07` is a SEPARATOR, not a deletion. Word emits
# it between table cells, so "Đảng\x07; - Văn" and "Đảng; - Văn" are the same
# text, but "Đảng\x07- Văn" (no space before the marker) collapses to
# "Đảng- Văn" when the marker becomes a space, which would differ from
# "Đảng - Văn". The marker is therefore normalised by REMOVING it and then
# collapsing whitespace, and the comparison accepts EITHER form:
#
#     "Đảng\x07; - Văn"  ->  "Đảng; - Văn"     (marker removed)
#     "Đảng - Văn"       ->  "Đảng - Văn"      (already spaced)
#
# A text matches when it equals the other text under AT LEAST ONE of the two
# normalisations. Any other difference is a genuine content difference.
_WS_RUN = re.compile(r"\s+")
_WORD_CELL_MARK = "\x07"


def _normalise_presentation(text: str) -> str:
    """Normalise a string for PRESENTATION-ONLY comparison.

    Collapses whitespace runs, folds the Word table-cell marker to a space
    and removes the zero-width / no-break characters. No legal content is
    altered: every other character is preserved verbatim.
    """
    if not isinstance(text, str):
        return text
    cleaned = unicodedata.normalize("NFC", text)
    cleaned = cleaned.replace(_WORD_CELL_MARK, " ")
    cleaned = cleaned.replace("\u00a0", " ").replace("\u200b", "")
    cleaned = cleaned.replace("\ufeff", "")
    return _WS_RUN.sub(" ", cleaned).strip()


def _normalise_presentation_drop_marker(text: str) -> str:
    """Second presentation form: the Word table-cell marker is removed.

    Used when the marker was NOT surrounded by whitespace, so replacing it
    with a space would insert a space that the other side does not have.
    """
    if not isinstance(text, str):
        return text
    cleaned = unicodedata.normalize("NFC", text)
    cleaned = cleaned.replace(_WORD_CELL_MARK, "")
    cleaned = cleaned.replace("\u00a0", " ").replace("\u200b", "")
    cleaned = cleaned.replace("\ufeff", "")
    return _WS_RUN.sub(" ", cleaned).strip()


def _presentation_forms(text: str) -> List[str]:
    """The presentation-equivalent forms of one string."""
    forms = [_normalise_presentation(text)]
    dropped = _normalise_presentation_drop_marker(text)
    if dropped not in forms:
        forms.append(dropped)
    return forms


def canonicalise(value: Any) -> Any:
    """Recursively apply the presentation normalisation to a JSON-like value."""
    if isinstance(value, str):
        return _normalise_presentation(value)
    if isinstance(value, list):
        return [canonicalise(item) for item in value]
    if isinstance(value, dict):
        return {key: canonicalise(item) for key, item in value.items()}
    return value


def _strings_match(left: str, right: str) -> bool:
    """True when two strings match under at least one presentation form."""
    if left == right:
        return True
    left_forms = _presentation_forms(left)
    right_forms = _presentation_forms(right)
    return any(a == b for a in left_forms for b in right_forms)


def presentation_equivalent(left: Any, right: Any) -> bool:
    """True when two structured payloads differ only in presentation.

    A missing key, a different value, a different node id or a different
    document number is NEVER presentation: this returns False.
    """
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        if set(left) != set(right):
            return False
        return all(presentation_equivalent(left[k], right[k]) for k in left)
    if isinstance(left, list):
        if len(left) != len(right):
            return False
        return all(presentation_equivalent(a, b) for a, b in zip(left, right))
    if isinstance(left, str):
        return _strings_match(left, right)
    return left == right


def presentation_diff_paths(left: Any, right: Any, path: str = "",
                            out: Optional[List[str]] = None) -> List[str]:
    """List the JSON paths where two payloads are NOT presentation-equivalent.

    Used only to explain a refusal to the operator. It never mutates anything.
    """
    if out is None:
        out = []
    if type(left) is not type(right):
        out.append(f"{path or '<root>'}: type {type(left).__name__} != {type(right).__name__}")
        return out
    if isinstance(left, dict):
        for key in sorted(set(left) | set(right)):
            if key not in left:
                out.append(f"{path}.{key}: only in new payload")
            elif key not in right:
                out.append(f"{path}.{key}: only in stored payload")
            else:
                presentation_diff_paths(left[key], right[key], f"{path}.{key}", out)
        return out
    if isinstance(left, list):
        if len(left) != len(right):
            out.append(f"{path}: length {len(left)} != {len(right)}")
            return out
        for index, (a, b) in enumerate(zip(left, right)):
            presentation_diff_paths(a, b, f"{path}[{index}]", out)
        return out
    if isinstance(left, str) and isinstance(right, str):
        if not _strings_match(left, right):
            out.append(f"{path or '<root>'}: value differs")
        return out
    if canonicalise(left) != canonicalise(right):
        out.append(f"{path or '<root>'}: value differs")
    return out


# ============================================================
# TLS trust for Neo4j Aura
# ============================================================
def neo4j_driver():
    """Create a Neo4j driver with a COMPLETE trust chain for Aura.

    Aura serves a genuine leaf certificate (CN=neo4j.io, SSL.com issuer) but
    omits the SSL.com intermediate. The Windows host trust store therefore
    cannot complete the chain and the driver reports the failure as
    `ServiceUnavailable: Unable to retrieve routing information`.

    `SSL_CERT_FILE=<certifi bundle>` restores the chain WITHOUT disabling
    certificate verification. No CERT_NONE, no TRUST_ALL_CERTIFICATES.
    """
    try:
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    except Exception:  # pragma: no cover - certifi is a transitive dependency
        log.warning("certifi is unavailable; the Neo4j TLS chain may not complete")
    from neo4j import GraphDatabase
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USERNAME, NEO4J_PASSWORD))


# ============================================================
# Mongo helpers
# ============================================================
def _log(doc_id: str, stage: str, status: str, message: str,
         error_type: Optional[str] = None, traceback: Optional[str] = None) -> None:
    try:
        get_processing_logs_collection().insert_one({
            "doc_id": doc_id,
            "stage": stage,
            "status": status,
            "message": message,
            "timestamp": datetime.now(timezone.utc),
            "error_type": error_type,
            "traceback": traceback,
        })
    except Exception:
        log.warning("Could not record processing log for %s/%s", doc_id, stage, exc_info=True)


def _set_status(doc_id: str, status: str, extra: Optional[Dict[str, Any]] = None) -> None:
    """Record the processing state of a document.

    TASK07G4P2:
      * The record is UPSERTED. The readiness gate must see the document as
        `PROCESSING` from the moment the import starts, otherwise there is a
        window in which the corpus already holds content while MongoDB still
        has no record at all.
      * A STALE WORKER cannot overwrite a newer state. The write is
        conditional on the revision id: a worker that was started earlier
        (an older revision) will not demote a document that a newer
        revision already brought to `DEMO_READY`.
    """
    payload: Dict[str, Any] = {"status": status, "updated_at": datetime.now(timezone.utc)}
    if extra:
        payload.update(extra)

    revision_id = payload.get("import_revision_id")
    query: Dict[str, Any] = {"doc_id": doc_id}
    if revision_id:
        # Only a worker that still owns the revision may write. A document
        # owned by a DIFFERENT (newer) revision is left untouched.
        query["$or"] = [
            {"import_revision_id": revision_id},
            {"import_revision_id": {"$exists": False}},
        ]

    collection = get_documents_collection()
    # TASK07G4P2: seed `created_at` on insert. Without it the upserted record
    # has no creation timestamp, `DocumentRecord` validation fails on the
    # required `created_at` field and the document silently disappears from
    # the admin list. `$setOnInsert` keeps the original creation time for a
    # record that already exists.
    result = collection.update_one(
        query,
        {"$set": payload, "$setOnInsert": {"created_at": datetime.now(timezone.utc)}},
        upsert=True,
    )
    # An upsert with a conditional filter can raise DuplicateKeyError when
    # the conditional filter did not match an existing document. In that
    # case a newer revision owns the record: leave it alone.
    if getattr(result, "upserted_id", None) is None and result.matched_count == 0:
        log.info(
            "[demo-import] Refused to write status %r for %s: a newer "
            "revision owns the document.",
            status, doc_id,
        )


# ============================================================
# Read-back verification
# ============================================================
def verify_storage_readback(storage: CloudStorage, key: str, expected: bytes) -> Dict[str, Any]:
    """Re-read an object and prove it is byte-identical to what was written."""
    actual = storage.download_bytes(key)
    if actual != expected:
        raise DemoImportError(f"STORAGE_READBACK_MISMATCH: {key}")
    return {"key": key, "size_bytes": len(actual), "sha256": sha256_hex(actual)}


def expected_graph_counts(doc: Dict[str, Any]) -> Dict[str, int]:
    """Count the nodes the parser produced, using the same walk as the writer."""
    counts = {"documents": 1, "chapters": 0, "articles": 0, "clauses": 0, "points": 0}
    chapters = doc.get("chapters") or []

    def articles_of(chapter):
        for article in chapter.get("articles") or []:
            yield article
        for section in chapter.get("sections") or []:
            for article in section.get("articles") or []:
                yield article

    for chapter in chapters:
        counts["chapters"] += 1
        for article in articles_of(chapter):
            counts["articles"] += 1
            for clause in article.get("clauses") or []:
                counts["clauses"] += 1
                counts["points"] += len(clause.get("points") or [])
    return counts


def verify_graph_readback(driver, database: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    """Re-read the imported graph and prove the node inventory is complete.

    Counts the nodes that the serving retrieval queries actually use
    (Document/Chapter/Article/Clause/Point) and compares them with the counts
    the parser produced. A missing or ambiguous node fails the import.
    """
    doc_id = doc["document"]["id"]
    with driver.session(database=database) as session:
        row = session.run(
            """
            MATCH (d:Document {id: $doc_id})
            OPTIONAL MATCH (d)-[:HAS_CHAPTER]->(c:Chapter {document_id: $doc_id})
            OPTIONAL MATCH (c)-[:HAS_ARTICLE]->(a:Article {document_id: $doc_id})
            OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(k:Clause {document_id: $doc_id})
            OPTIONAL MATCH (k)-[:HAS_POINT]->(p:Point {document_id: $doc_id})
            RETURN count(DISTINCT d) AS documents,
                   count(DISTINCT c) AS chapters,
                   count(DISTINCT a) AS articles,
                   count(DISTINCT k) AS clauses,
                   count(DISTINCT p) AS points
            """,
            doc_id=doc_id,
        ).single()
    actual = dict(row) if row else {}
    if int(actual.get("documents") or 0) != 1:
        raise DemoImportError("GRAPH_READBACK_MISSING_DOCUMENT")

    expected = expected_graph_counts(doc)
    for label, count in expected.items():
        got = int(actual.get(label) or 0)
        if got != count:
            raise DemoImportError(
                f"GRAPH_READBACK_COUNT_MISMATCH: {label} expected={count} got={got}"
            )
    return {"document_id": doc_id, "expected": expected,
            "readback": {k: int(v or 0) for k, v in actual.items()}}


def verify_vector_readback(index, namespace: str, expected_ids: List[str],
                           expected_dim: int) -> Dict[str, Any]:
    """Re-read the written vectors and prove the inventory and the dimension.

    A vector that is missing, duplicated or has the wrong dimension fails the
    import. The check uses the SAME application credentials that wrote them.
    """
    seen = set()
    for group in _batches(expected_ids, 64):
        read = index.fetch(ids=group, namespace=namespace)
        for vector_id in group:
            actual = read.vectors.get(vector_id)
            if actual is None:
                raise DemoImportError(f"VECTOR_READBACK_MISSING: {vector_id}")
            values = list(actual.values or [])
            if len(values) != expected_dim:
                raise DemoImportError(
                    f"VECTOR_DIMENSION_MISMATCH: {vector_id} "
                    f"expected={expected_dim} got={len(values)}"
                )
            if vector_id in seen:
                raise DemoImportError(f"VECTOR_DUPLICATE: {vector_id}")
            seen.add(vector_id)
    if len(seen) != len(expected_ids):
        raise DemoImportError(
            f"VECTOR_INVENTORY_MISMATCH: expected={len(expected_ids)} got={len(seen)}"
        )
    return {"namespace": namespace, "vector_count": len(seen), "dimension": expected_dim}


def _batches(items: List[Any], size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


# ============================================================
# The demo import pipeline
# ============================================================
def run_demo_import(
    *,
    law_id: str,
    revision_id: str,
    metadata: DocumentMetadata,
    originals: List[Dict[str, Any]],
    user_id: str,
) -> Dict[str, Any]:
    """Run the full demo import and return a receipt.

    `originals` is a list of {"filename", "content_type", "content"} dicts.
    The function is safe to retry with the SAME revision: every write is
    idempotent (MERGE on a stable id / create-or-verify on an immutable key)
    and the read-back proves the end state.
    """
    require_enabled()

    report: Dict[str, Any] = {
        "law_id": law_id,
        "revision_id": revision_id,
        "status": ProcessingStatus.PROCESSING.value,
        "demo_ready": False,
        "steps": {},
    }

    storage = CloudStorage(SUPABASE_BUCKET_DOCUMENTS)
    file_repo = OriginalFileRepository(storage)
    doc_repo = DocumentRepository(storage)

    # --- TASK07G4P2: register the in-flight state BEFORE any write -------
    # The RAG readiness gate reads this record. A document that is written
    # into the serving corpus but is still marked PROCESSING is refused by
    # the gate, so a crash between the graph write and the vector write can
    # never leak a partial document into a RAG answer.
    _set_status(law_id, ProcessingStatus.PROCESSING.value, {
        "import_profile": "demo",
        "import_revision_id": revision_id,
        "user_id": user_id,
        "processing_started_at": datetime.now(timezone.utc),
    })

    # ---------------- 1) Store the immutable originals ----------------
    stored_files: List[UploadedFileInfo] = []
    try:
        for item in originals:
            payload = item["content"]
            filename = item["filename"]
            try:
                uploaded = file_repo.upload_original(
                    law_id=law_id,
                    filename=filename,
                    content=payload,
                    content_type=item.get("content_type") or "application/octet-stream",
                )
                key = uploaded["supabase_path"]
            except StorageConflictError:
                # An exact retry of an already-pinned original. The read-back
                # below decides whether the existing object is the one we
                # wanted; a different payload is refused.
                key = f"{law_id}/original/{file_repo._safe_filename(filename)}"
            receipt = verify_storage_readback(storage, key, payload)
            stored_files.append(UploadedFileInfo(
                filename=filename,
                supabase_path=key,
                size_bytes=receipt["size_bytes"],
                content_type=item.get("content_type") or "application/octet-stream",
                public_url=None,
            ))
        report["steps"]["originals"] = {"count": len(stored_files),
                                        "keys": [f.supabase_path for f in stored_files]}
    except (StorageError, StorageValidationError) as exc:
        _log(law_id, "originals", "error", str(exc), type(exc).__name__)
        report["status"] = ProcessingStatus.FAILED.value
        _set_status(law_id, ProcessingStatus.FAILED.value, {
            "failure_reason": f"ORIGINAL_WRITE_UNCONFIRMED: {exc}",
            "import_revision_id": revision_id,
        })
        raise DemoImportError(f"ORIGINAL_WRITE_UNCONFIRMED: {exc}") from exc

    # ---------------- 2) Parse into structured JSON ----------------
    try:
        from app.services import document_processing_service as processing

        # TASK07G4P2: an AMENDMENT document is parsed with the OPERATIVE
        # profile. Without it, an unquoted, independently operative
        # instruction ("Sửa đổi", "Bổ sung", "Thay thế", "Bãi bỏ",
        # "Bỏ cụm từ") stays inline as clause text and never becomes a
        # legal unit, so the amendment resolver cannot address it and the
        # point structure of the instrument is lost from the graph.
        operative_points = metadata.document_type.value == "AMENDMENT"
        doc_dict = processing.parse_document(
            paragraphs=processing.extract_paragraphs_from_files(
                [(item["content"], item["filename"]) for item in originals]
            ),
            doc_id=law_id,
            mode=("AMENDMENT" if metadata.document_type.value == "AMENDMENT" else "ORIGINAL"),
            source_filenames=[item["filename"] for item in originals],
            operative_points=operative_points,
        )
        supplied = {
            "number": metadata.document_number,
            "title": metadata.title,
            "type": processing._detect_document_type(metadata, parsed_type=doc_dict["document"].get("type")),
            "status": metadata.status,
            "date_enacted": metadata.date_enacted,
            "date_effective": metadata.date_effective,
            "issuing_authority": metadata.issuing_authority,
        }
        from app.services.document_integrity import validate_metadata_consistency
        validate_metadata_consistency(doc_dict["document"], supplied)
        doc_dict["document"].update(supplied)
        if metadata.source:
            doc_dict["document"]["source_version"] = metadata.source
        processing.validate_document_json(doc_dict)
    except Exception as exc:
        _log(law_id, "parse", "error", str(exc), type(exc).__name__)
        report["status"] = ProcessingStatus.FAILED.value
        _set_status(law_id, ProcessingStatus.FAILED.value, {
            "failure_reason": f"PARSE_FAILED: {exc}",
            "import_revision_id": revision_id,
        })
        raise DemoImportError(f"PARSE_FAILED: {exc}") from exc

    report["steps"]["parse"] = {
        "chapters": len(doc_dict.get("chapters") or []),
        "document_id": doc_dict["document"]["id"],
    }

    # ---------------- 3) Store the structured JSON ----------------
    structured_payload = json.dumps(doc_dict, ensure_ascii=False, indent=2).encode("utf-8")
    serving_key = f"{law_id}/structured/law.json"
    adoption: Dict[str, Any] = {"adopted_canonical_serving_copy": False}
    try:
        # 3a) The immutable, revision-scoped audit copy. It always records the
        # payload THIS run produced, even when the serving copy is adopted.
        audit_key = revision_key(law_id, revision_id, "structured", "law.json")
        try:
            storage.upload_bytes(audit_key, structured_payload,
                                 content_type="application/json; charset=utf-8", upsert=False)
        except StorageConflictError:
            pass
        audit_receipt = verify_storage_readback(storage, audit_key, structured_payload)

        # 3b) The serving copy. `save_law` is create-only: it refuses a
        # different payload for the same law id, so legacy content is never
        # overwritten and an exact retry is acknowledged.
        #
        # `CURRENT_REPLACEMENT_BLOCKED` can also mean the PARSER produced a
        # presentation-different payload (Word COM vs LibreOffice). In that
        # case the STORED copy is adopted instead of failing: it is the
        # canonical artifact, it is never overwritten, and the graph/vector
        # import below then runs on the stored bytes so the corpus stays
        # internally consistent.
        try:
            doc_repo.save_law(law_id, doc_dict, snapshot=True)
            adoption["adopted_canonical_serving_copy"] = False
        except StorageConflictError as exc:
            stored_payload = storage.download_bytes(serving_key)
            stored_doc = json.loads(stored_payload.decode("utf-8"))
            if not presentation_equivalent(stored_doc, doc_dict):
                paths = presentation_diff_paths(stored_doc, doc_dict)[:10]
                raise DemoImportError(
                    "STRUCTURED_WRITE_UNCONFIRMED: CURRENT_REPLACEMENT_BLOCKED: "
                    "the stored serving copy is not presentation-equivalent to the "
                    f"new parse; differing paths={paths}"
                ) from exc
            # Equivalent: adopt the STORED canonical copy. The stored bytes
            # stay authoritative for the graph and the vectors.
            from app.services.document_integrity import validate_document_integrity
            validate_document_integrity(stored_doc)
            doc_dict = stored_doc
            structured_payload = stored_payload
            adoption = {
                "adopted_canonical_serving_copy": True,
                "reason": "parser_presentation_difference_only",
                "stored_sha256": sha256_hex(stored_payload),
            }
            _log(law_id, "structured", "adopted",
                 "adopted the stored canonical serving copy "
                 "(presentation-equivalent parse)", None)
        serving_receipt = verify_storage_readback(storage, serving_key, structured_payload)
    except (StorageError, StorageConflictError, DemoImportError) as exc:
        _log(law_id, "structured", "error", str(exc), type(exc).__name__)
        report["status"] = ProcessingStatus.FAILED.value
        _set_status(law_id, ProcessingStatus.FAILED.value, {
            "failure_reason": f"STRUCTURED_WRITE_UNCONFIRMED: {exc}",
            "import_revision_id": revision_id,
        })
        if isinstance(exc, DemoImportError):
            raise
        raise DemoImportError(f"STRUCTURED_WRITE_UNCONFIRMED: {exc}") from exc
    report["steps"]["structured"] = {"audit": audit_receipt, "serving": serving_receipt,
                                     "adoption": adoption}

    # ---------------- 4) Import the graph ----------------
    graph_report: Dict[str, Any] = {}
    try:
        if not NEO4J_IMPORT_ENABLED:
            raise DemoImportError("GRAPH_IMPORT_DISABLED")
        from app.services.neo4j_import_service import Neo4jImportService

        service = Neo4jImportService()
        try:
            stats = service.import_document(doc_dict)
        finally:
            try:
                service.close()
            except Exception:
                pass
        graph_report = {"imported": True, "stats": stats}
    except Exception as exc:
        _log(law_id, "neo4j_import", "error", str(exc), type(exc).__name__)
        report["status"] = ProcessingStatus.FAILED.value
        _set_status(law_id, ProcessingStatus.FAILED.value, {
            "failure_reason": f"GRAPH_WRITE_UNCONFIRMED: {exc}",
            "import_revision_id": revision_id,
        })
        raise DemoImportError(f"GRAPH_WRITE_UNCONFIRMED: {exc}") from exc
    report["steps"]["graph"] = graph_report

    # ---------------- 5) Import the vectors ----------------
    vector_report: Dict[str, Any] = {}
    expected_vector_ids: List[str] = []
    try:
        if not PINECONE_IMPORT_ENABLED:
            raise DemoImportError("VECTOR_IMPORT_DISABLED")
        from app.services.pinecone_import_service import (
            EMBEDDING_DIM,
            PineconeImportService,
            _safe_id,
            build_units,
        )

        service = PineconeImportService()
        units = build_units([doc_dict])
        expected_vector_ids = [
            f"{u['type']}:{_safe_id(u['document_id'])}:{_safe_id(u['id'])}" for u in units
        ]
        if len(set(expected_vector_ids)) != len(expected_vector_ids):
            raise DemoImportError("DUPLICATE_VECTOR_IDS")
        detail = service.import_document_detailed(doc_dict, namespace=PINECONE_NAMESPACE,
                                                  batch_size=50)
        if not detail.get("indexing_complete"):
            raise DemoImportError(f"VECTOR_WRITE_INCOMPLETE: errors={detail.get('errors')}")
        vector_report = {"imported": True,
                         "vectors": detail.get("successful_vectors"),
                         "model": detail.get("model"), "dimension": detail.get("dimension"),
                         "namespace": PINECONE_NAMESPACE}
    except Exception as exc:
        _log(law_id, "pinecone_import", "error", str(exc), type(exc).__name__)
        report["status"] = ProcessingStatus.FAILED.value
        _set_status(law_id, ProcessingStatus.FAILED.value, {
            "failure_reason": f"VECTOR_WRITE_UNCONFIRMED: {exc}",
            "import_revision_id": revision_id,
        })
        raise DemoImportError(f"VECTOR_WRITE_UNCONFIRMED: {exc}") from exc
    report["steps"]["vectors"] = vector_report

    # ---------------- 6) Amendment relationships ----------------
    if metadata.document_type.value == "AMENDMENT":
        report["steps"]["relationships"] = _import_relationships(
            doc_dict=doc_dict, law_id=law_id, revision_id=revision_id,
            metadata=metadata, doc_repo=doc_repo
        )

    # ---------------- 7) Application-level read-back verification ----------------
    verification: Dict[str, Any] = {}
    try:
        from pinecone import Pinecone
        from app.services.pinecone_import_service import EMBEDDING_DIM

        driver = neo4j_driver()
        try:
            verification["graph"] = verify_graph_readback(driver, NEO4J_DATABASE, doc_dict)
        finally:
            driver.close()

        pc = Pinecone(api_key=PINECONE_API_KEY)
        try:
            index = pc.Index(PINECONE_INDEX_NAME)
            verification["vectors"] = verify_vector_readback(
                index, PINECONE_NAMESPACE, expected_vector_ids, EMBEDDING_DIM
            )
        finally:
            close = getattr(pc, "close", None)
            if close:
                close()
    except Exception as exc:
        _log(law_id, "verify", "error", str(exc), type(exc).__name__)
        report["status"] = ProcessingStatus.FAILED.value
        _set_status(law_id, ProcessingStatus.FAILED.value, {
            "failure_reason": f"READBACK_VERIFICATION_FAILED: {exc}",
            "import_revision_id": revision_id,
        })
        raise DemoImportError(f"READBACK_VERIFICATION_FAILED: {exc}") from exc
    report["steps"]["verification"] = verification

    # ---------------- 8) Mark the document demo-ready ----------------
    report["status"] = DEMO_READY
    report["demo_ready"] = True
    report["files"] = [f.model_dump(mode="json") for f in stored_files]
    report["verification"] = verification
    return report


def _import_relationships(*, doc_dict: Dict[str, Any], law_id: str, revision_id: str,
                           metadata: DocumentMetadata,
                           doc_repo: DocumentRepository) -> Dict[str, Any]:
    """Resolve and import the amendment edges of an AMENDMENT document.

    The resolver is the SCOPED one (`scoped-v2`), because the legacy
    single-target contract builder cannot represent a clause level
    `REPLACE_UNIT`, a point level `REPLACE_PHRASE`, a `REMOVE_PHRASE` or a
    `REPEAL_UNIT`, and it cannot tell "the target document is not in the
    corpus" apart from "the instruction is invalid".

    An unresolved target is reported as `pending`. It does NOT fail the whole
    import, because a document without a proven amendment edge is still
    correctly retrievable for its own text; it simply cannot be used for a
    legal-conclusion capability (C).

    The legacy path is kept ONLY as a fallback when the scoped resolver
    itself fails, so a resolver defect can never silently drop the three
    whole-clause edges the legacy contract builder is able to verify.
    """
    from app.services import demo_amendment_links as links

    # ---- Primary path: the scoped resolver ------------------------------
    try:
        receipt = links.resolve_scoped_amendment_proofs(
            doc_dict=doc_dict, law_id=law_id, revision_id=revision_id,
            metadata=metadata, doc_repo=doc_repo,
        )
    except Exception as exc:  # pragma: no cover - defensive
        _log(law_id, "amendment_detect", "warning", str(exc), type(exc).__name__)
        receipt = {"resolved": False, "error": f"SCOPED_RESOLUTION_FAILED: {exc}"}

    if receipt.get("resolved"):
        write = links.write_verified_amendment_edges(
            verified_edges=receipt.get("verified_edges") or [], law_id=law_id
        )
        # `write["imported"]` is the BOOLEAN flag of the writer: True when
        # every verified edge was written and NONE was refused.
        edges_written = bool(write.get("imported"))
        state = "completed"
        if write.get("error"):
            state = "review_required"
        elif write.get("refused"):
            state = "review_required"
        elif receipt.get("pending_target_count"):
            # A verified edge set plus pending references: the document is
            # usable for its own text and its verified amendments only.
            state = "pending"
        return {
            # The verified edges ARE the import result. The pending targets
            # are reported through `state`, they do not mean the verified
            # edges failed.
            "imported": edges_written,
            "state": state,
            "profile": receipt.get("profile"),
            "counts": {
                "verified": receipt.get("verified_count"),
                "pending_targets": receipt.get("pending_target_count"),
                "pending_operations": receipt.get("pending_operation_count"),
                "graph_edges": write.get("edges"),
                "refused_edges": len(write.get("refused") or []),
            },
            "targets": receipt.get("targets"),
            "pending_targets": receipt.get("pending_targets"),
            "refused_edges": write.get("refused"),
            "error": write.get("error"),
        }

    # ---- Fallback path: the legacy single-target contract builder -------
    from app.services import document_processing_service as processing

    _log(law_id, "amendment_detect", "warning",
         "scoped amendment resolution unavailable, using the legacy contract builder",
         receipt.get("error"))
    try:
        result = processing._synchronize_relationships(
            doc_dict=doc_dict, law_id=law_id, doc_id=law_id, metadata=metadata,
            doc_repo=doc_repo, node_status={"enabled": True, "imported": True},
            source_title_evidence=doc_dict["document"].get("title"),
        )
    except Exception as exc:
        _log(law_id, "amendment_detect", "warning", str(exc), type(exc).__name__)
        return {"imported": False, "error": str(exc), "state": "failed"}
    state = "completed"
    imports = (result or {}).get("imports") or []
    if (result or {}).get("error") or (result or {}).get("requires_review"):
        state = "review_required"
    elif any((i.get("report") or {}).get("pending") for i in imports):
        state = "pending"
    elif imports and not all(i.get("imported") for i in imports):
        state = "pending"
    return {"imported": state == "completed", "state": state,
            "profile": "legacy-single-target",
            "counts": (result or {}).get("counts")}


# ============================================================
# Mongo metadata
# ============================================================
def upsert_document_record(*, law_id: str, revision_id: str, metadata: DocumentMetadata,
                           user_id: str, files: List[UploadedFileInfo],
                           status: str, verification: Optional[Dict[str, Any]] = None,
                           extra: Optional[Dict[str, Any]] = None) -> None:
    """Write the Mongo metadata + status for the imported document.

    TASK07G4P2: the write is REVISION-GUARDED. A worker that was started
    earlier (an older revision) must never overwrite the state of a document
    that a newer revision already brought to `DEMO_READY`. The guard is the
    same one `_set_status` uses: the record may only be written by the
    revision that owns it, or when no other revision owns it yet.
    """
    now = datetime.now(timezone.utc)
    record: Dict[str, Any] = {
        "doc_id": law_id,
        "law_id": law_id,
        "user_id": user_id,
        "document_type": metadata.document_type.value,
        "status": status,
        "metadata": metadata.model_dump(mode="json"),
        "files": [f.model_dump(mode="json") for f in files],
        "structured_law_path": f"cloud:{SUPABASE_BUCKET_DOCUMENTS}:{law_id}/structured/law.json",
        "import_profile": "demo",
        "import_revision_id": revision_id,
        "updated_at": now,
    }
    if verification is not None:
        record["demo_verification"] = verification
    if extra:
        record.update(extra)
    query: Dict[str, Any] = {"doc_id": law_id}
    if revision_id:
        query["$or"] = [
            {"import_revision_id": revision_id},
            {"import_revision_id": {"$exists": False}},
        ]
    get_documents_collection().update_one(
        query,
        {"$set": record, "$setOnInsert": {"created_at": now}},
        upsert=True,
    )
    # TASK07G4P2: repair records that were upserted by an earlier revision
    # before `created_at` was seeded. `DocumentRecord` requires it, so such a
    # record is silently dropped from the admin list. The repair only fills a
    # MISSING field; it never overwrites an existing creation time.
    get_documents_collection().update_one(
        {"doc_id": law_id, "created_at": {"$exists": False}},
        {"$set": {"created_at": now}},
    )
