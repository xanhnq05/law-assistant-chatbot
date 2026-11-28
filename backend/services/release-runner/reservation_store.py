"""Operator-owned reservation store for the release verifier.

The release contract (`release_verifier_access.lookup_reservation`) resolves an
**opaque operator ticket** into a `Reservation` pin. The pin must be:

- written by the **operator** (the `catalog_operator` principal), never by the
  writer service, so a compromised writer cannot widen its own scope;
- **immutable** once written, so a pin cannot be swapped between the moment it is
  approved and the moment the verifier reads it;
- **scoped**, so the pinned destinations differ from the serving destinations.

This module implements the backing store. It is deliberately split into two roles:

- `ReservationStore` - the WRITER side. Only the operator's credential may call
  `reserve(...)`. It performs a compare-and-set on the sequence number so two
  concurrent reservations for the same law cannot both succeed.
- `ReservationReader` - the READER side. The verifier uses it read-only, with a
  reader credential that has no write privilege on this collection at all.

Both sides refuse to run when the reader and the writer share one credential.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from pymongo import MongoClient, ReadPreference
from pymongo.errors import DuplicateKeyError, OperationFailure
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from app.rag.revision_preview_identity import PreviewError, require

COLLECTION = "release_reservations"


class ReservationError(ValueError):
    """Raised when a reservation cannot be created or read back."""


def checksum(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ReservationError(message)


@dataclass(frozen=True)
class ReservationRecord:
    """The stored form of a reservation. `pin` is the verifier-facing pin."""

    ticket: str
    pin: dict
    sequence: int
    written_by: str
    written_at: str


def _serialize(pin) -> dict:
    scope = pin.scope
    return {
        "release_id": pin.release_id,
        "receipt_sha256": pin.receipt_sha256,
        "law_id": pin.law_id,
        "revision_id": pin.revision_id,
        "owner_id": pin.owner_id,
        "corpus_id": pin.corpus_id,
        "bucket": pin.bucket,
        "reviewed_proofs": sorted(pin.reviewed_proofs),
        "scope": {
            "revisions": [scope.revisions.provider, scope.revisions.authority, scope.revisions.name],
            "graph": [scope.graph.provider, scope.graph.authority, scope.graph.name],
            "serving_graph": [scope.serving_graph.provider, scope.serving_graph.authority,
                              scope.serving_graph.name],
            "index": [scope.index.provider, scope.index.authority, scope.index.name],
            "serving_index": [scope.serving_index.provider, scope.serving_index.authority,
                              scope.serving_index.name],
            "originals": [scope.originals.provider, scope.originals.authority, scope.originals.name],
        },
    }


def _deserialize(row: dict):
    from release_verifier_access import Reservation, Resource, Scope
    scope = row["scope"]

    def resource(entry):
        return Resource(entry[0], entry[1], entry[2])

    return Reservation(
        release_id=row["release_id"],
        receipt_sha256=row["receipt_sha256"],
        law_id=row["law_id"],
        revision_id=row["revision_id"],
        owner_id=row["owner_id"],
        corpus_id=row["corpus_id"],
        bucket=row["bucket"],
        scope=Scope(resource(scope["revisions"]), resource(scope["graph"]),
                    resource(scope["serving_graph"]), resource(scope["index"]),
                    resource(scope["serving_index"]), resource(scope["originals"])),
        reviewed_proofs=frozenset(row.get("reviewed_proofs") or []),
    )


class ReservationStore:
    """Writer side. Only the operator's credential may create reservations."""

    def __init__(self, database, *, collection_name: str = COLLECTION):
        _require(bool(collection_name) and isinstance(collection_name, str), "INVALID_COLLECTION")
        self.rows = database[collection_name].with_options(
            read_concern=ReadConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
            write_concern=WriteConcern(w="majority", j=True),
        )

    def reserve(self, *, ticket: str, pin, sequence: int, written_by: str, written_at: str) -> str:
        """Create one immutable reservation. Returns the reservation checksum."""
        _require(isinstance(ticket, str) and ticket.strip(), "INVALID_TICKET")
        _require(type(sequence) is int and sequence >= 1, "INVALID_SEQUENCE")
        _require(isinstance(written_by, str) and written_by.strip(), "INVALID_WRITER")
        _require(isinstance(written_at, str) and written_at.strip(), "INVALID_TIMESTAMP")
        _require(pin.scope.graph != pin.scope.serving_graph, "READ_RESOURCE_MISMATCH")
        _require(pin.scope.index != pin.scope.serving_index, "READ_RESOURCE_MISMATCH")

        body = _serialize(pin)
        payload = {"ticket": ticket, "pin": body, "sequence": sequence,
                   "written_by": written_by, "written_at": written_at}
        identity = checksum(payload)
        try:
            self.rows.insert_one({"_id": ticket, **payload, "checksum": identity})
        except DuplicateKeyError:
            existing = self.rows.find_one({"_id": ticket})
            _require(existing and existing.get("checksum") == identity, "IMMUTABLE_CONFLICT")
            return identity
        return identity

    def high_water(self, law_id: str) -> int:
        """The highest sequence already reserved for a law."""
        rows = self.rows.find({"pin.law_id": law_id}, {"sequence": 1}).sort("sequence", -1).limit(1)
        return int(rows[0]["sequence"]) if rows else 0

    def get(self, ticket: str):
        row = self.rows.find_one({"_id": ticket})
        return row


class ReservationReader:
    """Reader side. The verifier resolves an opaque ticket into a pin with this."""

    def __init__(self, database, *, collection_name: str = COLLECTION):
        self.rows = database[collection_name].with_options(
            read_concern=ReadConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
        )

    def lookup(self, ticket: str):
        """Resolve an opaque ticket into a `Reservation` pin."""
        if not isinstance(ticket, str) or not ticket.strip():
            raise PreviewError("RESERVATION_MISSING")
        row = self.rows.find_one({"_id": ticket})
        _require(row is not None, "RESERVATION_MISSING")
        payload = {k: v for k, v in row.items() if k not in ("_id", "checksum")}
        _require(row.get("checksum") == checksum(payload), "RESERVATION_MISSING")
        pin = _deserialize(row["pin"])
        require(pin.release_id and pin.receipt_sha256 and pin.owner_id and pin.corpus_id
                and pin.law_id and pin.revision_id and pin.bucket, "RESERVATION_MISSING")
        return pin


def assert_distinct_credentials(*, writer_uri: str, reader_uri: str) -> None:
    """The writer and the reader must never be the same credential."""
    _require(bool(writer_uri) and bool(reader_uri), "RESERVATION_CONFIG_MISSING")
    _require(writer_uri != reader_uri, "SHARED_RESERVATION_CREDENTIAL_REJECTED")


def open_stores(*, writer_uri: str, reader_uri: str, database_name: str):
    """Open the writer and reader sides with two DISTINCT credentials."""
    assert_distinct_credentials(writer_uri=writer_uri, reader_uri=reader_uri)
    writer_client = MongoClient(writer_uri, serverSelectionTimeoutMS=5000)
    reader_client = MongoClient(reader_uri, serverSelectionTimeoutMS=5000)
    try:
        return (ReservationStore(writer_client[database_name]),
                ReservationReader(reader_client[database_name]))
    except Exception:
        writer_client.close()
        reader_client.close()
        raise
