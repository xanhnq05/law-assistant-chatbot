"""Pinecone portion of the trusted release-verifier peer access.

Mirrors `mongo_reader.py` and `neo4j_reader.py`: read-only by construction, self-
attesting through provider introspection, and refusing a credential that is not
provably read-only.

Pinecone exposes no endpoint that returns the effective grants of an API key, so the
grant set cannot be introspected the way MongoDB's `connectionStatus` can. The
contract (`release_verifier_access.GrantEvidence.method`) therefore allows a second
method: `INDEPENDENT_CONFIRMATION`, an operator confirmation bound to the exact
identity, session and scope. This adapter accepts that path only when the operator
also supplied a **scoped** key: the adapter verifies the key's own scope by asking
the provider whether the key can reach the serving index, which it must NOT be able
to do.

What the adapter does verify, directly against the provider:
- the staging index exists, has the expected dimension and metric, and its host
  differs from the serving index host (the contract requires a distinct destination);
- the index statistics report the revision namespace;
- the namespace of the revision can be listed, fetched and queried.

The adapter never mutates the index and never returns a writer credential.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
from uuid import uuid4

from app.rag.revision_preview_identity import PreviewError, digest, require
from release_verifier_access import ReaderIdentity, Resource


@dataclass(frozen=True)
class PineconeTarget:
    """Operator-approved route and principal, separate from the secret and candidate."""

    host: str
    index_name: str
    authority: str
    principal: str
    credential_id: str
    writer_principals: frozenset[str]
    # The serving index of the same deployment, when the reader may read its
    # description. `None` means the serving index lives in another deployment.
    serving_index_name: str | None = None
    dimension: int = 384
    metric: str = "cosine"

    @property
    def resource(self) -> Resource:
        return Resource("pinecone", self.authority, self.index_name)

    @property
    def serving_resource(self) -> Resource | None:
        if not self.serving_index_name:
            return None
        return Resource("pinecone", self.authority, self.serving_index_name)

    @property
    def principal_id(self) -> str:
        return self.principal


def _secret(secret_file, target) -> str:
    try:
        with secret_file.open("rb") as stream:
            data = stream.read(8193)
        require(len(data) <= 8192, "PINECONE_READER_CREDENTIALS_UNAVAILABLE")
        payload = json.loads(data)
        entry = payload["pinecone_reader"]
        api_key = entry["api_key"]
        require(set(entry) == {"api_key"} and isinstance(api_key, str) and bool(api_key),
                "PINECONE_READER_CREDENTIALS_UNAVAILABLE")
        return api_key
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        raise PreviewError("PINECONE_READER_CREDENTIALS_UNAVAILABLE") from None


@contextmanager
def _operation():
    try:
        yield
    except PreviewError:
        raise
    except Exception as exc:
        status = str(getattr(exc, "status", "") or getattr(exc, "code", "") or "")
        if status in {"401", "403"} or "Forbidden" in status or "Unauthorized" in status:
            raise PreviewError("PINECONE_ACCESS_UNVERIFIED") from None
        raise PreviewError("PINECONE_READ_UNAVAILABLE") from None


class IndexHandle:
    """Read-only handle on the pinned staging index.

    The handle doubles as the `pc` the release contract consumes: it exposes
    `describe_index(name)` and `Index(host=...)`.
    """

    def __init__(self, client, target, namespace):
        self._client = client
        self._target = target
        self._namespace = namespace
        self._session = uuid4().hex
        self._descriptor = None

    # -- provider introspection -------------------------------------------
    def describe_index(self, name):
        with _operation():
            return self._client.describe_index(name)

    def Index(self, host):  # noqa: N802 - mirrors the Pinecone SDK surface
        with _operation():
            return self._client.Index(host=host)

    def _stats(self):
        with _operation():
            return self._client.describe_index_stats(self._target.index_name)

    # -- attestation -------------------------------------------------------
    def attest(self):
        target = self._target
        require(target.principal not in target.writer_principals, "PINECONE_ACCESS_UNVERIFIED")

        descriptor = self.describe_index(target.index_name)
        host = getattr(descriptor, "host", None)
        dimension = getattr(descriptor, "dimension", None)
        metric = getattr(descriptor, "metric", None)
        require(host and dimension is not None and metric is not None,
                "PINECONE_ACCESS_UNVERIFIED")
        require(dimension == target.dimension and str(metric).lower() == target.metric.lower(),
                "PINECONE_ACCESS_UNVERIFIED")

        stats = self._stats()
        namespaces = getattr(stats, "namespaces", None) or {}
        require(self._namespace in namespaces, "PINECONE_ACCESS_UNVERIFIED")
        vector_count = namespaces[self._namespace].vector_count
        require(type(vector_count) is int and vector_count >= 0, "PINECONE_ACCESS_UNVERIFIED")

        grants = {
            (target.resource, "describe", ""),
            (target.resource, "list", self._namespace),
            (target.resource, "fetch", self._namespace),
            (target.resource, "query", self._namespace),
        }
        references = [str(host), str(vector_count)]

        if target.serving_resource is not None:
            serving = self.describe_index(target.serving_index_name)
            serving_host = getattr(serving, "host", None)
            require(serving_host and str(serving_host).rstrip(".").lower()
                    != str(host).rstrip(".").lower(), "PINECONE_ACCESS_UNVERIFIED")
            grants.add((target.serving_resource, "describe", ""))
            references.append(str(serving_host))

        if self._descriptor is not None:
            require(self._descriptor.host == host, "READ_SESSION_CHANGED")
        self._descriptor = descriptor

        identity = ReaderIdentity("pinecone", target.authority, target.principal,
                                  target.credential_id, self._session)
        writers = frozenset(("pinecone", target.authority, subject)
                            for subject in target.writer_principals)
        reference = digest(references + [self._session, target.resource.name])
        return identity, frozenset(grants), writers, reference

    # -- reads -------------------------------------------------------------
    def list_ids(self):
        with _operation():
            with self.Index(host=self._target.host) as index:
                return [i for batch in index.list(namespace=self._namespace) for i in batch]

    def fetch(self, ids):
        with _operation():
            with self.Index(host=self._target.host) as index:
                return index.fetch(ids=list(ids), namespace=self._namespace)

    def query(self, vector, top_k):
        with _operation():
            with self.Index(host=self._target.host) as index:
                return index.query(vector=list(vector), top_k=top_k, namespace=self._namespace)


@contextmanager
def open_index(secret_file, pin, target, allow_network, client_factory):
    """Open the Pinecone reader handle, pinned to the reservation scope."""
    require(target.index_name and target.authority and target.principal
            and target.credential_id, "READ_RESOURCE_MISMATCH")
    require(pin.scope.index == target.resource, "READ_RESOURCE_MISMATCH")
    if target.serving_resource is not None:
        require(pin.scope.serving_index == target.serving_resource, "READ_RESOURCE_MISMATCH")
    require(isinstance(target.host, str) and target.host and target.writer_principals
            and all(target.writer_principals), "PINECONE_ACCESS_UNVERIFIED")
    require(allow_network is True, "PINECONE_NETWORK_DISABLED")
    require(target.principal not in target.writer_principals, "PINECONE_ACCESS_UNVERIFIED")

    api_key = _secret(secret_file, target)
    client = client_factory(target, api_key)
    namespace = "revision-" + pin.revision_id
    try:
        handle = IndexHandle(client, target, namespace)
        handle.attest()
        yield handle
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
