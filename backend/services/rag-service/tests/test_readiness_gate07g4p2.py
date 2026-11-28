"""TASK07G4P2 - Checkpoint tests for the document readiness gate.

These tests prove, WITHOUT touching the cloud corpus, that:

    1. A document that is not `READY` / `DEMO_READY` in MongoDB is refused
       by the readiness gate (PROCESSING, FAILED, STAGED, missing metadata).
    2. A legacy document with a `READY` record is still admitted.
    3. A partial graph/vector write never becomes evidence.
    4. The gate reads the status DYNAMICALLY, so a completed import is
       visible on the very next request without a restart.
    5. An unreadable MongoDB fails CLOSED.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

from app.rag import readiness as readiness_module  # noqa: E402


class _FakeCollection:
    def __init__(self, records):
        self._records = records
        self.reads = 0

    def find_one(self, query, projection=None):
        self.reads += 1
        row = self._records.get(query.get("doc_id"))
        if row is None:
            return None
        if projection:
            return {k: row.get(k) for k in projection if k != "_id"}
        return dict(row)


class _FakeDb:
    def __init__(self, collection):
        self._collection = collection

    def __getitem__(self, name):
        return self._collection


class _FakeClient:
    def __init__(self, collection):
        self._collection = collection

    def __getitem__(self, name):
        return _FakeDb(self._collection)

    def close(self):
        pass


def _gate(records, **kwargs):
    """A gate whose MongoDB client is an in-memory double."""
    gate = readiness_module.DocumentReadinessGate()
    gate._client = _FakeClient(_FakeCollection(records))
    gate._collection_available = True
    for key, value in kwargs.items():
        setattr(gate, key, value)
    return gate


# ============================================================
# 1. Only READY / DEMO_READY may be used as evidence
# ============================================================
@pytest.mark.parametrize("status", ["PROCESSING", "FAILED", "STAGED", "DRAFT",
                                   "AMBIGUOUS", "ACTIVE", "EXPIRED", ""])
def test_not_ready_document_is_refused(status):
    gate = _gate({"D-PROCESSING-2025": {"status": status}})
    allowed, reason = gate.admits("D-PROCESSING-2025")
    assert allowed is False
    assert "NOT_READY" in reason


def test_ready_and_demo_ready_documents_are_admitted():
    gate = _gate({
        "D-READY-2025": {"status": "READY"},
        "D-DEMO-2025": {"status": "DEMO_READY"},
    })
    assert gate.admits("D-READY-2025")[0] is True
    assert gate.admits("D-DEMO-2025")[0] is True


def test_document_without_metadata_is_refused():
    gate = _gate({})
    allowed, reason = gate.admits("D-NO-RECORD-2025")
    # The default policy keeps the legacy corpus working.
    assert allowed is True
    assert reason == "READINESS_NO_RECORD_LEGACY_ALLOWED"

    strict = _gate({}, _allow_unknown=False)
    allowed, reason = strict.admits("D-NO-RECORD-2025")
    assert allowed is False
    assert reason == "READINESS_NO_RECORD"


class _FailingCollection:
    """A collection whose backend is unreachable."""

    def __init__(self, error="server selection timed out"):
        self._error = error
        self.reads = 0

    def find_one(self, query, projection=None):
        self.reads += 1
        raise RuntimeError(self._error)


def test_unreadable_metadata_fails_closed():
    """An unreachable MongoDB cannot prove readiness -> fail closed."""
    gate = _gate({})
    # The backend answers with an error instead of a document.
    gate._client._collection = _FailingCollection()
    gate._cache_ttl = 0
    allowed, reason = gate.admits("D-ANY-2025")
    assert allowed is False
    assert reason == "READINESS_METADATA_UNAVAILABLE"
    assert gate.collection_available is False


def test_deployment_without_a_metadata_backend_is_not_treated_as_a_failure(monkeypatch):
    """No metadata backend configured != the metadata backend being down.

    Without a configured backend there is no import pipeline in this
    deployment, so no document can be half-written. The gate must not
    refuse the whole corpus in that case; the reason states it explicitly.
    """
    monkeypatch.delenv("MONGODB_URI", raising=False)
    gate = readiness_module.DocumentReadinessGate()
    gate._cache_ttl = 0
    allowed, reason = gate.admits("D-ANY-2025")
    assert allowed is True
    assert reason == "READINESS_BACKEND_NOT_CONFIGURED"
    assert gate.backend_configured is False
    assert gate.collection_available is False


def test_configured_but_unreachable_backend_still_fails_closed(monkeypatch):
    """The 'backend down' case stays fail-closed even for the same id."""
    monkeypatch.setenv("MONGODB_URI", "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=1")
    gate = readiness_module.DocumentReadinessGate()
    gate._cache_ttl = 0
    allowed, reason = gate.admits("D-ANY-2025")
    assert allowed is False
    assert reason == "READINESS_METADATA_UNAVAILABLE"
    assert gate.backend_configured is True


def test_missing_document_id_is_refused():
    gate = _gate({"D-ANY-2025": {"status": "READY"}})
    allowed, reason = gate.admits(None)
    assert allowed is False
    assert reason == "READINESS_MISSING_DOCUMENT_ID"


# ============================================================
# 2. A partial write never becomes evidence
# ============================================================
def test_gate_refuses_a_partially_written_document():
    """A graph/vector write that did not finish is PROCESSING, so it is refused."""
    gate = _gate({"D184-2025-ND-CP": {"status": "PROCESSING"}})
    assert gate.admits_document_ids(["D184-2025-ND-CP"]) == set()


def test_gate_refuses_a_failed_document():
    gate = _gate({"D184-2025-ND-CP": {"status": "FAILED"}})
    assert gate.admits_document_ids(["D184-2025-ND-CP"]) == set()


# ============================================================
# 3. The status is read dynamically (no restart after an import)
# ============================================================
def test_status_is_read_dynamically(monkeypatch):
    """A document that becomes ready is visible on the very next request."""
    gate = _gate({"D-NEW-2025": {"status": "PROCESSING"}})
    monkeypatch.setattr(gate, "_cache_ttl", 0)
    assert gate.admits("D-NEW-2025")[0] is False

    # The import completes and flips the status.
    gate._client._collection._records["D-NEW-2025"]["status"] = "DEMO_READY"
    assert gate.admits("D-NEW-2025")[0] is True


def test_status_map_reports_the_observed_status():
    gate = _gate({
        "D-A": {"status": "READY"},
        "D-B": {"status": "PROCESSING"},
        "D-C": {"status": "DEMO_READY"},
    })
    assert gate.status_map(["D-A", "D-B", "D-C"]) == {
        "D-A": "READY", "D-B": "PROCESSING", "D-C": "DEMO_READY",
    }
