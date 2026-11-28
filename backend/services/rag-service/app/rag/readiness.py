"""TASK07G4P2 - Document readiness gate for the serving corpus.

WHY THIS MODULE EXISTS
----------------------
G4P1 made the demo import write DIRECTLY into the serving destinations
(Neo4j Aura + Pinecone `law-rag-v1`) with the application credentials, and
verified the result by an application-level read-back. That is correct for
the WRITE side, but it left ONE gap on the READ side:

    A crash (or a provider error) between the graph write and the vector
    write leaves a HALF-WRITTEN document in the serving corpus. The
    document-service correctly refuses to mark it `DEMO_READY`, but the
    RAG retrieval path had no reason to know that: it queried the graph
    and the vector index directly, so a partial document could still be
    admitted as evidence.

THE GATE
--------
The MongoDB `documents` collection is the AUTHORITATIVE readiness record
(the document-service already writes `status` there). A document may be
used by the RAG pipeline ONLY when its MongoDB status is one of:

    READY        - the legacy production-ready marker
    DEMO_READY   - the G4P1 demo marker (read-back verified)

Every other status is refused:

    PROCESSING   - a worker is still writing it (partial write risk)
    FAILED       - the import failed half-way
    STAGED       - the immutable staging pipeline has not published it
    (anything else / missing record) - no valid metadata

The gate is applied to EVERY path that can reach the corpus:

    * vector retrieval      (Pinecone matches)
    * lexical retrieval     (Neo4j phrase search)
    * graph enrichment      (the per-node Neo4j lookup)
    * direct article lookup (the `source_lookup` / reference path)
    * relationship expansion (amendment edges)
    * B5 admission          (the context builder)

HOW IT STAYS FRESH
-------------------
The status is read DYNAMICALLY on every request, from the SAME MongoDB
cluster the document-service writes to. There is no cache to invalidate
and no restart is required after an import: the very next RAG request
sees the new status. A short-lived in-process cache (default 5s) only
avoids repeating the lookup for the many blocks of a single request.

FAIL-CLOSED vs FAIL-OPEN
-------------------------
If MongoDB is CONFIGURED but unreachable, the gate CANNOT prove that a
document is ready. In that case the gate fails CLOSED for the documents it
knows about, but it does NOT fabricate a decision for a corpus it cannot
inspect at all: the `collection_available` flag is False and the caller
decides. The default policy is fail-closed (the document is refused),
because the whole point of the gate is to never serve a partially-written
document.

If MongoDB is NOT CONFIGURED AT ALL there is no metadata backend in this
deployment, so there is no import pipeline that could have left a
half-written document behind. That is a different situation from "the
metadata store is down", and refusing the whole corpus there would break
a deployment that simply does not use the metadata collection (the offline
unit suites, a read-only mirror). The gate therefore distinguishes the two:
    * backend CONFIGURED but unreachable -> fail closed
    * backend NOT CONFIGURED              -> allow (nothing can be in
                                              flight), and the reason
                                              states that explicitly.
The behaviour is observable in the retrieval trace either way.

LEGACY PRESERVATION
-------------------
A document that has NO MongoDB record at all (a legacy corpus imported
before the metadata collection existed) is handled by
`allow_unknown_documents`. The default is True so that the legacy corpus
keeps working exactly as before; the demo import path always writes a
record, so a document produced by G4P1/G4P2 is always gated.

NO HARDCODE
------------
No document number, no document id and no article number is hardcoded
here. The gate only compares the STATUS VALUE against the ready set.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Iterable, Optional

from app.core.redaction import redact

log = logging.getLogger("rag-service.readiness")

# ============================================================
# Policy constants
# ============================================================
# The statuses that make a document usable as evidence.
READY_STATUSES = frozenset({"READY", "DEMO_READY"})

# The statuses that are explicitly NOT usable. They are listed so the
# trace can explain WHY a candidate was dropped (the drop reason is
# derived from the actual status, never invented).
BLOCKED_STATUSES = frozenset({
    "PROCESSING",
    "FAILED",
    "STAGED",
    "PARTIAL",
    "PENDING",
    "REJECTED",
    "AMBIGUOUS",
    "CANCELLED",
    "ABORTED",
})

# How long a readiness answer is reused inside one process (seconds).
# The status is still read from MongoDB - this only collapses the many
# per-block lookups of a single request into one query.
DEFAULT_CACHE_TTL_SECONDS = 5.0

# The MongoDB collection that holds the document metadata.
DOCUMENTS_COLLECTION = "documents"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# ============================================================
# The gate
# ============================================================
class DocumentReadinessGate:
    """Reads the authoritative document status from MongoDB.

    The gate is stateless apart from a short-lived cache. It is safe to
    share one instance across the request handlers of a service.
    """

    def __init__(
        self,
        *,
        uri: str | None = None,
        database: str | None = None,
        collection: str = DOCUMENTS_COLLECTION,
        cache_ttl_seconds: float | None = None,
        allow_unknown_documents: bool | None = None,
    ) -> None:
        self._uri = uri
        self._database = database
        self._collection = collection
        self._cache_ttl = (
            cache_ttl_seconds
            if cache_ttl_seconds is not None
            else _env_float("RAG_READINESS_CACHE_TTL_SECONDS", DEFAULT_CACHE_TTL_SECONDS)
        )
        self._allow_unknown = (
            allow_unknown_documents
            if allow_unknown_documents is not None
            else _env_bool("RAG_READINESS_ALLOW_UNKNOWN_DOCUMENTS", True)
        )
        self._client = None
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Optional[str]]] = {}
        self._collection_available = False
        self._backend_configured = False
        self._last_error: Optional[str] = None

    # ------------------------------------------------------------
    # Mongo connection (lazy, best-effort)
    # ------------------------------------------------------------
    def _resolve_database_name(self) -> str:
        if self._database:
            return self._database
        # The document-service writes to DATABASE_NAME; the RAG memory
        # layer uses MONGODB_DB_NAME for conversations. The documents
        # collection lives in DATABASE_NAME.
        return (
            os.getenv("DATABASE_NAME")
            or os.getenv("DOCUMENTS_DATABASE_NAME")
            or "law_assistant"
        )

    def _connect(self):
        if self._client is not None:
            # An explicitly injected client means a metadata backend IS
            # configured for this deployment (tests, or a wired client).
            self._backend_configured = True
            return self._client
        uri = self._uri or (os.getenv("MONGODB_URI", "").strip() or None)
        if not uri:
            self._backend_configured = False
            self._last_error = "MONGODB_URI is not configured"
            return None
        self._backend_configured = True
        try:
            from pymongo import MongoClient  # type: ignore

            kwargs: dict[str, Any] = {"serverSelectionTimeoutMS": 3000}
            username = os.getenv("MONGODB_USERNAME")
            password = os.getenv("MONGODB_PASSWORD")
            if username and password:
                kwargs["username"] = username
                kwargs["password"] = password
            self._client = MongoClient(uri, **kwargs)
            self._client.admin.command("ping")
            return self._client
        except Exception as exc:  # pragma: no cover - network dependent
            self._client = None
            self._last_error = redact(str(exc))
            log.warning("[Readiness] MongoDB unavailable: %s", exc)
            return None

    @property
    def collection_available(self) -> bool:
        """True when the readiness metadata could actually be read."""
        return self._collection_available

    @property
    def backend_configured(self) -> bool:
        """True when a metadata backend is configured for this deployment.

        False means there is no import pipeline in this deployment at all,
        so no document can be in a half-written state. It is NOT the same as
        "the backend is down" (which fails closed).
        """
        return self._backend_configured

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    # ------------------------------------------------------------
    # Status lookup
    # ------------------------------------------------------------
    def status_of(self, document_id: Optional[str]) -> Optional[str]:
        """Return the MongoDB status of a document, or None when unknown.

        None means "no record" (or "MongoDB unreachable"), which the
        caller resolves with the `allow_unknown_documents` policy.
        """
        if not document_id:
            return None

        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(document_id)
            if cached is not None and (now - cached[0]) < self._cache_ttl:
                return cached[1]

        status = self._read_status(document_id)

        with self._lock:
            self._cache[document_id] = (now, status)
        return status

    def _read_status(self, document_id: str) -> Optional[str]:
        client = self._connect()
        if client is None:
            self._collection_available = False
            return None
        try:
            db = client[self._resolve_database_name()]
            row = db[self._collection].find_one(
                {"doc_id": document_id},
                {"_id": 0, "status": 1},
            )
            self._collection_available = True
            self._last_error = None
            if row is None:
                return None
            raw = row.get("status")
            return str(raw).strip().upper() if raw is not None else None
        except Exception as exc:  # pragma: no cover - network dependent
            self._collection_available = False
            self._last_error = redact(str(exc))
            log.warning("[Readiness] Cannot read status for %s: %s", document_id, exc)
            return None

    # ------------------------------------------------------------
    # The decision
    # ------------------------------------------------------------
    def admits(self, document_id: Optional[str]) -> tuple[bool, str]:
        """Decide whether a document may be used as evidence.

        Returns `(allowed, reason)`. The reason is a stable machine
        token so the retrieval trace can explain the drop.
        """
        if not document_id:
            return False, "READINESS_MISSING_DOCUMENT_ID"

        status = self.status_of(document_id)

        if status is None:
            if self._collection_available:
                # The collection answered, and there is NO record for this
                # document. That is the legacy-corpus case.
                if self._allow_unknown:
                    return True, "READINESS_NO_RECORD_LEGACY_ALLOWED"
                return False, "READINESS_NO_RECORD"
            if not self._backend_configured:
                # No metadata backend in this deployment: there is no import
                # pipeline that could have left a partial write behind, so
                # there is nothing to wait for. This is NOT the same as a
                # configured-but-unreachable backend, which fails closed.
                return self._allow_unknown, "READINESS_BACKEND_NOT_CONFIGURED"
            # MongoDB is configured but could not be consulted. Fail closed:
            # we cannot prove the document is ready.
            return False, "READINESS_METADATA_UNAVAILABLE"

        if status in READY_STATUSES:
            return True, f"READINESS_STATUS_{status}"

        return False, f"READINESS_STATUS_{status}_NOT_READY"

    def admits_document_ids(self, document_ids: Iterable[Optional[str]]) -> set[str]:
        """Return the subset of the given ids that is admitted."""
        allowed: set[str] = set()
        for document_id in document_ids:
            if not document_id:
                continue
            ok, _ = self.admits(document_id)
            if ok:
                allowed.add(document_id)
        return allowed

    def status_map(self, document_ids: Iterable[Optional[str]]) -> dict[str, Optional[str]]:
        """The status of each requested document (for the trace)."""
        return {
            document_id: self.status_of(document_id)
            for document_id in document_ids
            if document_id
        }


# ============================================================
# Process-wide instance
# ============================================================
_GATE: Optional[DocumentReadinessGate] = None
_GATE_LOCK = threading.Lock()


def get_readiness_gate() -> DocumentReadinessGate:
    """The shared readiness gate (created on first use)."""
    global _GATE
    if _GATE is None:
        with _GATE_LOCK:
            if _GATE is None:
                _GATE = DocumentReadinessGate()
    return _GATE


def reset_readiness_gate() -> None:
    """Drop the shared gate (used by the tests)."""
    global _GATE
    with _GATE_LOCK:
        _GATE = None
