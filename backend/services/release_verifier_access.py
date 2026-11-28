"""Trusted composition for the internal offline verifier.

The operator wires these sources at process startup. Candidate JSON and its
transport must never construct or supply these objects or their callbacks.
"""
from dataclasses import dataclass
from typing import Literal

from app.rag.revision_preview_identity import PreviewError, digest, require
from app.rag.revision_preview_store import config


@dataclass(frozen=True)
class Resource:
    provider: str
    authority: str  # Canonical server, project or account identity from the provider.
    name: str  # Canonical resource within that authority.


@dataclass(frozen=True)
class Scope:
    revisions: Resource
    graph: Resource
    serving_graph: Resource
    index: Resource
    serving_index: Resource
    originals: Resource

    def required_grants(self, pin):
        prefix = f"{pin.bucket}/{pin.law_id}/revisions/{pin.revision_id}/original/"
        namespace = "revision-" + pin.revision_id
        return frozenset({
            (self.revisions, "find", ""),
            (self.graph, "read", ""),
            (self.graph, "database_id", ""),
            (self.serving_graph, "database_id", ""),
            (self.index, "describe", ""),
            (self.serving_index, "describe", ""),
            (self.index, "list", namespace),
            (self.index, "fetch", namespace),
            (self.index, "query", namespace),
            (self.originals, "read", prefix),
        })


@dataclass(frozen=True)
class Reservation:
    release_id: str
    receipt_sha256: str
    law_id: str
    revision_id: str
    owner_id: str
    corpus_id: str
    bucket: str
    scope: Scope
    reviewed_proofs: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ReaderIdentity:
    provider: str
    authority: str
    principal: str
    credential_id: str  # Provider ID or independent opaque credential identifier, never a secret.
    session_id: str  # Identifies the bound credential generation and connection.


@dataclass(frozen=True)
class Binding:
    scope: Scope
    readers: tuple[ReaderIdentity, ...]


@dataclass(frozen=True)
class GrantEvidence:
    binding: Binding
    grants: frozenset[tuple[Resource, str, str]]
    writers: frozenset[tuple[str, str, str]]  # provider, authority, canonical writer principal
    method: Literal["PROVIDER_INTROSPECTION", "INDEPENDENT_CONFIRMATION"]
    reference: str  # Auditable ID of the provider result or operator confirmation.


@dataclass(frozen=True)
class ReadHandles:
    collection: object
    driver: object
    pc: object
    read_original: object


@dataclass(frozen=True)
class AccessFactory:
    """Trusted provider integration. Every operation is read-only.

    open_handles is a context manager over dedicated reader credentials, pinned
    to the scope for its lifetime. It must not rotate or forward credentials.
    observe identifies those exact authenticated handles and their effective destinations.
    review resolves complete effective grants and writer identities from authenticated
    provider introspection or an independent, fresh operator confirmation bound to
    the exact identities, session and scope. Return None if evidence is unavailable
    (including unsupported introspection without independent confirmation).
    """
    open_handles: object
    observe: object
    review: object
    open_pinned_handles: object = None

    def open_for(self, pin):
        if self.open_pinned_handles is not None:
            return self.open_pinned_handles(pin)
        return self.open_handles(pin.scope)

    def attest(self, handles, pin, *, expected=None):
        binding = self.observe(handles)
        require(isinstance(binding, Binding), "READ_ONLY_ACCESS_UNVERIFIED")
        require(expected is None or binding == expected, "READ_SESSION_CHANGED")
        require(binding.scope == pin.scope, "READ_RESOURCE_MISMATCH")
        required = pin.scope.required_grants(pin)
        resources = {resource for resource, _, _ in required}
        domains = {(resource.provider, resource.authority) for resource in resources}
        readers = {(r.provider, r.authority): r for r in binding.readers}
        require(set(readers) == domains and len(readers) == len(binding.readers)
                and all(r.principal and r.credential_id and r.session_id for r in readers.values()),
                "READ_ONLY_ACCESS_UNVERIFIED")
        try:
            proof = self.review(handles)
        except NotImplementedError as exc:
            raise PreviewError("READ_ONLY_ACCESS_UNVERIFIED") from exc
        require(isinstance(proof, GrantEvidence) and proof.binding == binding
                and proof.reference and proof.method in {"PROVIDER_INTROSPECTION", "INDEPENDENT_CONFIRMATION"},
                "READ_ONLY_ACCESS_UNVERIFIED")
        require(domains <= {(provider, authority) for provider, authority, _ in proof.writers}
                and all(principal for _, _, principal in proof.writers)
                and all((r.provider, r.authority, r.principal) not in proof.writers for r in readers.values())
                and proof.grants == required, "READ_ONLY_ACCESS_UNVERIFIED")
        require(self.observe(handles) == binding, "READ_SESSION_CHANGED")
        # Keep identifiers and endpoints out of diagnostics.
        return binding, digest([proof.method, proof.reference,
                                sorted((r.provider, r.authority, r.principal, r.credential_id, r.session_id)
                                       for r in binding.readers),
                                sorted((r.provider, r.authority, r.name, action, target)
                                       for r, action, target in proof.grants),
                                sorted(proof.writers)])


def lookup_reservation(source, ref):
    """Resolve an opaque operator ticket, never the release ID from the candidate."""
    if not callable(source) or not isinstance(ref, str) or not ref.strip():
        raise PreviewError("RESERVATION_MISSING")
    pin = source(ref)
    require(isinstance(pin, Reservation) and pin.release_id and pin.receipt_sha256
            and pin.owner_id and pin.corpus_id and pin.law_id and pin.revision_id and pin.bucket
            and isinstance(pin.scope, Scope), "RESERVATION_MISSING")
    require(pin.scope.originals.name == pin.bucket
            and pin.scope.serving_graph.name == config.NEO4J_DATABASE
            and pin.scope.serving_index.name == config.PINECONE_INDEX_NAME
            and pin.scope.graph != pin.scope.serving_graph and pin.scope.index != pin.scope.serving_index,
            "READ_RESOURCE_MISMATCH")
    return pin
