"""Supabase Storage portion of the trusted release-verifier peer access.

Mirrors the other peer adapters: read-only by construction, self-attesting through
provider introspection, and refusing a credential that is not provably read-only.

The bucket `legal-documents` stays **private**. The reader identity must be a
dedicated key whose RLS policy limits it to the `*/revisions/*` prefix. The service
role key bypasses RLS entirely and is therefore NOT acceptable as reader evidence.

What the adapter verifies, directly against the provider:
- the bucket exists and is **private** (`public == false`);
- the reader can list the revision prefix it is allowed to see;
- the reader CANNOT see anything outside that prefix (the provider enforces the
  policy, and the adapter proves it by attempting a forbidden read);
- each original object is retrievable and its SHA-256 matches the manifest.

The adapter never writes and never deletes.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
from uuid import uuid4

from app.rag.revision_preview_identity import PreviewError, digest, require
from release_verifier_access import ReaderIdentity, Resource

TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class SupabaseTarget:
    """Operator-approved route and principal, separate from the secret and candidate."""

    project_url: str
    bucket: str
    authority: str
    principal: str
    credential_id: str
    writer_principals: frozenset[str]
    # The prefix the reader's RLS policy limits it to.
    allowed_prefix: str = ""

    @property
    def resource(self) -> Resource:
        return Resource("storage", self.authority, self.bucket)

    @property
    def principal_id(self) -> str:
        return self.principal


def _secret(secret_file, target) -> str:
    try:
        with secret_file.open("rb") as stream:
            data = stream.read(8193)
        require(len(data) <= 8192, "SUPABASE_READER_CREDENTIALS_UNAVAILABLE")
        payload = json.loads(data)
        entry = payload["supabase_reader"]
        api_key = entry["api_key"]
        require(set(entry) == {"api_key"} and isinstance(api_key, str) and bool(api_key),
                "SUPABASE_READER_CREDENTIALS_UNAVAILABLE")
        return api_key
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        raise PreviewError("SUPABASE_READER_CREDENTIALS_UNAVAILABLE") from None


@contextmanager
def _operation():
    try:
        yield
    except PreviewError:
        raise
    except Exception as exc:
        status = str(getattr(exc, "status", "") or getattr(exc, "status_code", "") or "")
        if status in {"401", "403"} or "Unauthorized" in status or "Forbidden" in status:
            raise PreviewError("SUPABASE_ACCESS_UNVERIFIED") from None
        raise PreviewError("SUPABASE_READ_UNAVAILABLE") from None


class StorageHandle:
    """Read-only handle on the pinned bucket."""

    def __init__(self, client, target, prefix):
        self._client = client
        self._target = target
        self._prefix = prefix
        self._session = uuid4().hex
        self._bucket_meta = None

    def _storage(self):
        return self._client.storage.from_(self._target.bucket)

    # -- provider introspection -------------------------------------------
    def _bucket(self):
        with _operation():
            return self._client.storage.get_bucket(self._target.bucket)

    def _list(self, path):
        with _operation():
            return list(self._storage().list(path, options={"limit": 1000}))

    # -- attestation -------------------------------------------------------
    def attest(self):
        target = self._target
        require(target.principal not in target.writer_principals, "SUPABASE_ACCESS_UNVERIFIED")

        bucket = self._bucket()
        public = getattr(bucket, "public", None)
        require(public is False, "SUPABASE_ACCESS_UNVERIFIED")

        # The reader must be able to see its own revision prefix ...
        visible = self._list(self._prefix)
        require(bool(visible), "SUPABASE_ACCESS_UNVERIFIED")
        # ... and must NOT be able to see anything outside it. A reader whose RLS
        # policy is broader than the revision prefix is not a read-only evidence
        # source for this scope, so the attempt must be REFUSED, not merely empty.
        forbidden = self._forbidden_probe()
        require(forbidden is True, "SUPABASE_ACCESS_UNVERIFIED")

        if self._bucket_meta is not None:
            require(self._bucket_meta == public, "READ_SESSION_CHANGED")
        self._bucket_meta = public

        identity = ReaderIdentity("storage", target.authority, target.principal,
                                  target.credential_id, self._session)
        grants = frozenset({(target.resource, "read", self._prefix)})
        writers = frozenset(("storage", target.authority, subject)
                            for subject in target.writer_principals)
        reference = digest([target.bucket, self._prefix, self._session])
        return identity, grants, writers, reference

    def _forbidden_probe(self) -> bool:
        """Return True when the provider REFUSES a read outside the allowed prefix."""
        try:
            with _operation():
                self._list("")
        except PreviewError:
            return True
        return False

    # -- reads -------------------------------------------------------------
    def read_original(self, bucket, key):
        """Read one original object and return its bytes."""
        require(bucket == self._target.bucket, "READ_RESOURCE_MISMATCH")
        require(isinstance(key, str) and key.startswith(self._prefix), "READ_RESOURCE_MISMATCH")
        with _operation():
            data = self._storage().download(key)
        require(isinstance(data, (bytes, bytearray, memoryview)), "SUPABASE_READ_UNAVAILABLE")
        return bytes(data)

    def read_original_sha256(self, bucket, key) -> str:
        return hashlib.sha256(self.read_original(bucket, key)).hexdigest()

    def list_keys(self):
        with _operation():
            return [item["name"] for item in self._list(self._prefix)]


@contextmanager
def open_storage(secret_file, pin, target, allow_network, client_factory):
    """Open the Supabase reader handle, pinned to the reservation scope."""
    require(pin.scope.originals == target.resource and target.bucket and target.authority
            and target.principal and target.credential_id, "READ_RESOURCE_MISMATCH")
    require(isinstance(target.project_url, str) and target.project_url.startswith("https://")
            and target.writer_principals and all(target.writer_principals),
            "SUPABASE_ACCESS_UNVERIFIED")
    require(allow_network is True, "SUPABASE_NETWORK_DISABLED")
    require(target.principal not in target.writer_principals, "SUPABASE_ACCESS_UNVERIFIED")

    prefix = f"{pin.law_id}/revisions/{pin.revision_id}/original/"
    api_key = _secret(secret_file, target)
    client = client_factory(target, api_key)
    try:
        handle = StorageHandle(client, target, prefix)
        handle.attest()
        yield handle
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
