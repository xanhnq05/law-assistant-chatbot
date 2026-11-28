"""G4P - the peer-access composition and its integration with the Mongo adapter.

`peer_access.py` combines the three peer adapters (graph, index, storage) into the
single `AccessFactory` that `mongo_reader.mongo_bootstrap` expects. This module
tests that composition:

- the composed grants must equal the required peer grant set exactly;
- a peer that grants more than the contract allows is REFUSED;
- a peer whose reader is also a writer is REFUSED;
- the composed handles must expose `driver` / `pc` / `read_original` and must not
  carry a Mongo collection;
- the Mongo adapter must accept the composed peer access and must still refuse a
  peer that claims the Mongo domain.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

import pytest

SERVICES = Path(__file__).resolve().parents[2]


def _load(name):
    path = SERVICES / "release-runner" / f"{name}.py"
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def trust(monkeypatch):
    monkeypatch.syspath_prepend(str(SERVICES))
    monkeypatch.syspath_prepend(str(SERVICES / "rag-service"))
    import importlib
    return importlib.import_module("release_verifier_access")


class _FakePeer:
    """A peer handle that reports exactly the grants the operator says it has."""

    def __init__(self, provider, authority, principal, grants, writers=()):
        self.identity = NS(provider=provider, authority=authority, principal=principal,
                           credential_id=f"{provider}-cred", session_id=f"{provider}-session")
        self.grants = frozenset(grants)
        self.writers = frozenset(writers)
        self.reference = f"{provider}-reference"

    def attest(self):
        return self.identity, self.grants, self.writers, self.reference

    def read_original(self, bucket, key):
        return b"original-bytes"


@pytest.fixture
def composition(trust):
    module = _load("peer_access")
    bucket = "legal-documents"

    def resource(provider, name):
        return trust.Resource(provider, provider + "-fixture", name)

    scope = trust.Scope(resource("mongo", "law_assistant/document_revisions"),
                        resource("neo4j", "stage"), resource("neo4j", "active"),
                        resource("pinecone", "stage"), resource("pinecone", "serving"),
                        resource("storage", bucket))
    pin = trust.Reservation(release_id="rel-1", receipt_sha256="a" * 64, law_id="D151",
                            revision_id="abc", owner_id="owner", corpus_id="isolated-g4i",
                            bucket=bucket, scope=scope)

    graph_target = NS(resource=scope.graph, principal="graph-reader",
                      authority="neo4j-fixture")
    index_target = NS(resource=scope.index, principal="index-reader",
                      authority="pinecone-fixture")
    storage_target = NS(resource=scope.originals, principal="storage-reader",
                        authority="storage-fixture")

    def required_peer_grants(pin):
        return frozenset(g for g in pin.scope.required_grants(pin) if g[0].provider != "mongo")

    def build(graph_grants=None, index_grants=None, storage_grants=None,
              graph_writer=False, index_writer=False, storage_writer=False):
        required = required_peer_grants(pin)

        def only(provider):
            return frozenset(g for g in required if g[0].provider == provider)

        graph_set = only("neo4j") if graph_grants is None else graph_grants
        index_set = only("pinecone") if index_grants is None else index_grants
        storage_set = only("storage") if storage_grants is None else storage_grants
        # The contract requires every domain in the scope to appear among the
        # resolved writer principals. The reader principal must NOT be one of them.
        graph_writers = {("neo4j", "neo4j-fixture", "graph-reader")} if graph_writer else {
            ("neo4j", "neo4j-fixture", "stage_writer")}
        index_writers = {("pinecone", "pinecone-fixture", "index-reader")} if index_writer else {
            ("pinecone", "pinecone-fixture", "index_writer")}
        storage_writers = {("storage", "storage-fixture", "storage-reader")} if storage_writer else {
            ("storage", "storage-fixture", "storage_writer")}
        peers = {
            "graph": _FakePeer("neo4j", "neo4j-fixture", "graph-reader", graph_set, graph_writers),
            "index": _FakePeer("pinecone", "pinecone-fixture", "index-reader", index_set, index_writers),
            "storage": _FakePeer("storage", "storage-fixture", "storage-reader", storage_set, storage_writers),
        }

        @contextmanager
        def opener(name):
            yield peers[name]

        bootstrap = module.peer_access_factory(
            graph_target=graph_target, index_target=index_target, storage_target=storage_target,
            graph_opener=lambda *a: opener("graph"),
            index_opener=lambda *a: opener("index"),
            storage_opener=lambda *a: opener("storage"),
            allow_network=True)
        return bootstrap, peers

    return NS(module=module, pin=pin, scope=scope, build=build,
              required_peer_grants=required_peer_grants)


def test_peer_access_composes_exactly_the_required_grants(composition):
    module, pin, build = composition.module, composition.pin, composition.build
    bootstrap, _ = build()
    factory = bootstrap(object())
    with factory.open_for(pin) as handles:
        binding = factory.observe(handles)
        evidence = factory.review(handles)
    assert {r.provider for r in binding.readers} == {"neo4j", "pinecone", "storage"}
    assert binding.scope == pin.scope
    assert evidence.grants == composition.required_peer_grants(pin)
    assert evidence.method == "PROVIDER_INTROSPECTION"
    assert evidence.reference


def test_peer_access_exposes_the_contract_surface(composition):
    module, pin, build = composition.module, composition.pin, composition.build
    bootstrap, peers = build()
    factory = bootstrap(object())
    with factory.open_for(pin) as handles:
        assert handles.collection is None
        assert handles.driver is peers["graph"]
        assert handles.pc is peers["index"]
        assert callable(handles.read_original)


@pytest.mark.parametrize("fault", [
    "extra_graph_grant", "missing_storage_grant", "graph_reader_is_writer",
    "index_reader_is_writer", "storage_reader_is_writer",
])
def test_peer_access_refuses_broken_composition(composition, fault):
    module, pin, build = composition.module, composition.pin, composition.build
    required = composition.required_peer_grants(pin)
    kwargs = {}
    if fault == "extra_graph_grant":
        kwargs["graph_grants"] = {g for g in required if g[0].provider == "neo4j"} | {
            (pin.scope.graph, "write", "")}
    elif fault == "missing_storage_grant":
        kwargs["storage_grants"] = {g for g in required if g[0].provider == "storage"} - {
            (pin.scope.originals, "read",
             f"{pin.bucket}/{pin.law_id}/revisions/{pin.revision_id}/original/")}
    elif fault == "graph_reader_is_writer":
        kwargs["graph_writer"] = True
    elif fault == "index_reader_is_writer":
        kwargs["index_writer"] = True
    elif fault == "storage_reader_is_writer":
        kwargs["storage_writer"] = True
    bootstrap, _ = build(**kwargs)
    factory = bootstrap(object())
    with pytest.raises(Exception) as excinfo:
        with factory.open_for(pin) as handles:
            factory.review(handles)
    assert "READ_ONLY_ACCESS_UNVERIFIED" in str(excinfo.value)


def test_mongo_bootstrap_accepts_the_composed_peer_access(composition, trust, tmp_path):
    """The Mongo adapter must accept the composed peers and add the Mongo domain."""
    mongo_module = _load("mongo_reader")
    module, pin, build = composition.module, composition.pin, composition.build
    bootstrap, peers = build()
    peer_factory = bootstrap(object())

    target = mongo_module.MongoTarget(
        host="mongo.invalid", port=27017, replica_set="staging-replica",
        auth_database="admin", database="law_assistant", authority="mongo-fixture",
        username="verifier_reader", credential_id="mongo-cred",
        writer_principals=frozenset({"admin:writer"}))
    secret = tmp_path / "reader-config"
    secret.write_text(json.dumps({"mongo_reader": {"username": "verifier_reader",
                                                    "password": "synthetic"}}), encoding="utf8")

    class _MongoHandle:
        def attest(self):
            return (NS(provider="mongo", authority="mongo-fixture", principal="admin:verifier_reader",
                        credential_id="mongo-cred", session_id="mongo-session"),
                    (pin.scope.revisions, "find", ""),
                    frozenset({("mongo", "mongo-fixture", "admin:writer")}),
                    "mongo-reference")

    @contextmanager
    def fake_open_mongo(secret_file, _pin, _target, allow_network):
        assert allow_network is True
        yield _MongoHandle()

    original = mongo_module._open_mongo
    mongo_module._open_mongo = fake_open_mongo
    try:
        verify = mongo_module.mongo_bootstrap(target=target, reservation_source=lambda ref: pin,
                                              peer_access=peer_factory, allow_network=True)
        verifier = verify(secret)
        with verifier.access.open_for(pin) as handles:
            binding, reference = verifier.access.attest(handles, pin)
            evidence = verifier.access.review(handles)
    finally:
        mongo_module._open_mongo = original

    assert {r.provider for r in binding.readers} == {"mongo", "neo4j", "pinecone", "storage"}
    assert evidence.grants == pin.scope.required_grants(pin)
    assert evidence.method == "PROVIDER_INTROSPECTION"
    assert reference


def test_mongo_bootstrap_refuses_a_peer_that_claims_the_mongo_domain(composition, trust, tmp_path):
    mongo_module = _load("mongo_reader")
    module, pin, build = composition.module, composition.pin, composition.build
    # A peer that also claims the Mongo domain would double-count the Mongo
    # grant and let a peer adapter masquerade as the revisions reader.
    required = composition.required_peer_grants(pin)
    bootstrap, _ = build(graph_grants={g for g in required if g[0].provider == "neo4j"}
                          | {(pin.scope.revisions, "find", "")})
    peer_factory = bootstrap(object())

    class _MongoHandle:
        def attest(self):
            return (NS(provider="mongo", authority="mongo-fixture", principal="admin:verifier_reader",
                        credential_id="mongo-cred", session_id="mongo-session"),
                    (pin.scope.revisions, "find", ""),
                    frozenset({("mongo", "mongo-fixture", "admin:writer")}),
                    "mongo-reference")

    @contextmanager
    def fake_open_mongo(secret_file, _pin, _target, allow_network):
        yield _MongoHandle()

    original = mongo_module._open_mongo
    mongo_module._open_mongo = fake_open_mongo
    try:
        verify = mongo_module.mongo_bootstrap(target=mongo_module.MongoTarget(
            host="mongo.invalid", port=27017, replica_set="staging-replica",
            auth_database="admin", database="law_assistant", authority="mongo-fixture",
            username="verifier_reader", credential_id="mongo-cred",
            writer_principals=frozenset({"admin:writer"})),
            reservation_source=lambda ref: pin, peer_access=peer_factory, allow_network=True)
        verifier = verify(tmp_path / "reader-config")
        with pytest.raises(Exception) as excinfo:
            with verifier.access.open_for(pin) as handles:
                verifier.access.attest(handles, pin)
        assert "READ_ONLY_ACCESS_UNVERIFIED" in str(excinfo.value)
    finally:
        mongo_module._open_mongo = original
