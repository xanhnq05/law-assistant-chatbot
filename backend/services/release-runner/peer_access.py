"""Composition of the three peer read-only adapters behind one AccessFactory.

The Mongo adapter (`mongo_reader.py`) supplies the Mongo domain; this module
supplies the graph, vector and original-object domains and combines them into a
single `AccessFactory` whose `observe`/`review` cover every peer domain in the
scope.

The composition is deliberately strict:
- the peers' effective grants together must equal the required grant set minus the
  Mongo grant exactly - no extra grant and no missing grant;
- every reader principal must be distinct from every writer principal;
- the peer handles must expose exactly the surface the release contract consumes
  (`driver`, `pc`, `read_original`) and must not carry a Mongo collection.

This is the code that makes the G4P plan executable once the three read-only
identities exist (Atlas / Pinecone / Supabase console steps U1, U2, U3).
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

from app.rag.revision_preview_identity import PreviewError, digest, require
from release_verifier_access import AccessFactory, Binding, GrantEvidence, ReadHandles

MONGO_PROVIDER = "mongo"


@dataclass(frozen=True)
class PeerHandles(ReadHandles):
    """The three peer handles plus the pin they were opened for.

    `collection` stays None: the Mongo domain belongs to `mongo_reader.py`, and
    `mongo_bootstrap` refuses a peer handle that also carries a Mongo collection.
    `read_original` is the composed callable over the storage handle.
    """

    pin: object
    graph: object
    index: object
    storage: object


def _peer_grants(pin):
    """The required grant set with the Mongo domain removed."""
    return frozenset(grant for grant in pin.scope.required_grants(pin)
                      if grant[0].provider != MONGO_PROVIDER)


def peer_access_factory(*, graph_target, index_target, storage_target,
                        graph_opener, index_opener, storage_opener,
                        allow_network=False):
    """Operator-only composition of the graph, index and storage peer adapters.

    Each `*_opener` is a context manager factory
    `(secret_file, pin, target, allow_network) -> handle`; each handle must expose
    `attest()` returning `(identity, grants, writers, reference)`.
    """

    def bootstrap(secret_file):
        @contextmanager
        def open_pinned(pin):
            with ExitStack() as stack:
                graph = stack.enter_context(graph_opener(secret_file, pin, graph_target, allow_network))
                index = stack.enter_context(index_opener(secret_file, pin, index_target, allow_network))
                storage = stack.enter_context(storage_opener(secret_file, pin, storage_target, allow_network))
                yield PeerHandles(None, graph, index, storage.read_original, pin, graph, index, storage)
        def _attest(handles):
            require(isinstance(handles, PeerHandles), "READ_ONLY_ACCESS_UNVERIFIED")
            require(handles.collection is None, "READ_ONLY_ACCESS_UNVERIFIED")
            pin = handles.pin
            identities, grants, writers, references = [], set(), set(), []
            for handle, target in ((handles.graph, graph_target),
                                   (handles.index, index_target),
                                   (handles.storage, storage_target)):
                identity, domain_grants, domain_writers, reference = handle.attest()
                require(identity.provider == target.resource.provider
                        and identity.authority == target.resource.authority,
                        "READ_ONLY_ACCESS_UNVERIFIED")
                # Every grant of this domain must belong to this domain's provider
                # and authority. The exact resource set is checked against the
                # contract below, where the whole grant set is compared at once.
                require(all(resource.provider == target.resource.provider
                            and resource.authority == target.resource.authority
                            for resource, _, _ in domain_grants),
                        "READ_ONLY_ACCESS_UNVERIFIED")
                require(bool(domain_grants), "READ_ONLY_ACCESS_UNVERIFIED")
                identities.append(identity)
                grants |= domain_grants
                writers |= domain_writers
                references.append(reference)
            binding = Binding(pin.scope, tuple(identities))
            return binding, frozenset(grants), frozenset(writers), references

        def observe(handles):
            binding, _, _, _ = _attest(handles)
            return binding

        def review(handles):
            binding, grants, writers, references = _attest(handles)
            required = _peer_grants(handles.pin)
            require(grants == required, "READ_ONLY_ACCESS_UNVERIFIED")
            # Every domain in the scope must be represented among the resolved
            # writer principals, and no reader may also be a writer.
            domains = {(resource.provider, resource.authority)
                       for resource, _, _ in required}
            require(domains <= {(provider, authority) for provider, authority, _ in writers},
                    "READ_ONLY_ACCESS_UNVERIFIED")
            require(all((r.provider, r.authority, r.principal) not in writers
                        for r in binding.readers), "READ_ONLY_ACCESS_UNVERIFIED")
            return GrantEvidence(binding, grants, writers, "PROVIDER_INTROSPECTION",
                                 digest(sorted(references)))

        return AccessFactory(None, observe, review, open_pinned_handles=open_pinned)

    return bootstrap
