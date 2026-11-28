"""G4P - read-only peer adapters and the operator-owned reservation store.

These tests cover the three peer adapters that were MISSING in the G4P checkpoint
(`neo4j_reader`, `pinecone_reader`, `supabase_reader`) plus the reservation store.

The adapters are tested against fakes that model the PROVIDER's answers, including
the failure modes that matter:

- a reader whose effective grants include a write privilege is REFUSED;
- a reader whose principal is also a writer is REFUSED;
- a deployment that cannot enforce read-only (Neo4j Community) is REFUSED;
- the index/host that resolves to the serving destination is REFUSED;
- a public bucket, or a bucket the reader can see beyond its prefix, is REFUSED.

The reservation store is tested for immutability, sequence monotonicity and for
refusing to let the writer and the reader share one credential.
"""
from __future__ import annotations

from dataclasses import replace
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

import pytest
from pymongo.errors import DuplicateKeyError

SERVICES = Path(__file__).resolve().parents[2]


def _load(name):
    path = SERVICES / "release-runner" / f"{name}.py"
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    # A dataclass needs its own module to be importable, so register it first.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def trust(monkeypatch):
    monkeypatch.syspath_prepend(str(SERVICES))
    monkeypatch.syspath_prepend(str(SERVICES / "rag-service"))
    import importlib
    return importlib.import_module("release_verifier_access")


@pytest.fixture
def reader_file(tmp_path):
    def build(payload):
        path = tmp_path / "reader-config"
        path.write_text(json.dumps(payload), encoding="utf8")
        return path
    return build


# ---------------------------------------------------------------- Neo4j ----

class _Neo4jSession:
    def __init__(self, driver):
        self._driver = driver

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **params):
        return self._driver.run(query, **params)

    def single(self, strict=True):
        return self._driver.single()


class _Neo4jDriver:
    def __init__(self, state):
        self.state = state
        self.closed = False

    def session(self, **kwargs):
        assert kwargs.get("default_access_mode") == "READ", kwargs
        self.state["sessions"].append(kwargs)
        return _Neo4jSession(self)

    def run(self, query, **params):
        state = self.state
        if query.startswith("SHOW USERS"):
            return NS(data=lambda: state["users"])
        if query.startswith("SHOW ROLES"):
            return NS(data=lambda: state["roles"])
        if query.startswith("CALL db.info()"):
            database = state["database_ids_key"]
            if state["db_error"] and database == state["db_error"]:
                raise RuntimeError("database unavailable")
            return NS(single=lambda strict=True: {"id": state["database_ids"][database]})
        raise AssertionError(f"unexpected query: {query}")

    def close(self):
        self.closed = True


@pytest.fixture
def neo4j(tmp_path, reader_file, trust):
    module = _load("neo4j_reader")
    target = module.Neo4jTarget(
        host="graph.invalid", port=7687, database="stage", authority="neo4j-fixture",
        username="verifier_reader", credential_id="neo4j-cred",
        writer_principals=frozenset({"stage_writer"}), serving_database="active",
        enforcement="ENFORCED")
    state = {
        "users": [{"user": "verifier_reader", "roles": [],
                   "privileges": [{"grantedPrivilege": "MATCH"}, {"grantedPrivilege": "READ"}]}],
        "roles": [],
        "database_ids": {"stage": "db-stage", "active": "db-active"},
        "database_ids_key": "stage",
        "sessions": [],
        "db_error": None,
    }
    secret = reader_file({"neo4j_reader": {"username": "verifier_reader", "password": "synthetic"}})
    opened = []

    def driver_factory(_target, password):
        assert password == "synthetic"
        driver = _Neo4jDriver(state)
        opened.append(driver)
        return driver

    return NS(module=module, target=target, state=state, secret=secret,
              driver_factory=driver_factory, opened=opened)


def test_neo4j_reader_attests_with_read_only_grants(neo4j, trust):
    module, target, state, secret = neo4j.module, neo4j.target, neo4j.state, neo4j.secret
    pin = NS(scope=NS(graph=target.resource, serving_graph=target.serving_resource))
    with module.open_graph(secret, pin, target, True, neo4j.driver_factory) as handle:
        identity, grants, writers, reference = handle.attest()
        assert identity.provider == "neo4j" and identity.principal == "verifier_reader"
        assert grants == frozenset({
            (target.resource, "read", ""),
            (target.resource, "database_id", ""),
            (target.serving_resource, "database_id", ""),
        })
        assert writers == frozenset({("neo4j", "neo4j-fixture", "stage_writer")})
        assert reference
        assert handle.database_id() == "db-stage"
    assert neo4j.opened[0].closed


@pytest.mark.parametrize("fault", [
    "write_privilege", "role_write_privilege", "writer_principal", "no_privileges",
    "not_enforced", "unknown_user", "role_assigned", "unknown_database",
])
def test_neo4j_reader_refuses_unverifiable_identity(neo4j, fault):
    module, target, state, secret = neo4j.module, neo4j.target, neo4j.state, neo4j.secret
    if fault == "write_privilege":
        state["users"][0]["privileges"].append({"grantedPrivilege": "CREATE"})
    elif fault == "role_write_privilege":
        state["users"][0]["roles"] = ["reader-role"]
        state["roles"] = [{"role": "reader-role", "privileges": [{"grantedPrivilege": "MERGE"}]}]
    elif fault == "writer_principal":
        target = replace(target, writer_principals=frozenset({"verifier_reader"}))
    elif fault == "no_privileges":
        state["users"][0]["privileges"] = []
    elif fault == "not_enforced":
        target = replace(target, enforcement="BEST_EFFORT")
    elif fault == "unknown_user":
        state["users"] = [{"user": "someone-else", "roles": [],
                           "privileges": [{"grantedPrivilege": "MATCH"}]}]
    elif fault == "role_assigned":
        state["users"][0]["roles"] = ["reader-role"]
        state["roles"] = [{"role": "reader-role", "privileges": [{"grantedPrivilege": "MATCH"}]}]
    elif fault == "unknown_database":
        state["db_error"] = "stage"
    pin = NS(scope=NS(graph=target.resource, serving_graph=target.serving_resource))
    with pytest.raises(Exception) as excinfo:
        with module.open_graph(secret, pin, target, True, neo4j.driver_factory):
            pass
    assert "NEO4J_" in str(excinfo.value)


def test_neo4j_reader_requires_network_and_matching_scope(neo4j):
    module, target, secret = neo4j.module, neo4j.target, neo4j.secret
    pin = NS(scope=NS(graph=target.resource, serving_graph=target.serving_resource))
    with pytest.raises(Exception) as excinfo:
        with module.open_graph(secret, pin, target, False, neo4j.driver_factory):
            pass
    assert "NEO4J_NETWORK_DISABLED" in str(excinfo.value)
    wrong = NS(scope=NS(graph=NS(provider="neo4j", authority="other", name="stage"),
                        serving_graph=target.serving_resource))
    with pytest.raises(Exception) as excinfo:
        with module.open_graph(secret, wrong, target, True, neo4j.driver_factory):
            pass
    assert "READ_RESOURCE_MISMATCH" in str(excinfo.value)


def test_neo4j_reader_requires_matching_credential_entry(neo4j, reader_file):
    module, target, secret = neo4j.module, neo4j.target, neo4j.secret
    wrong = reader_file({"neo4j_reader": {"username": "someone-else", "password": "synthetic"}})
    pin = NS(scope=NS(graph=target.resource, serving_graph=target.serving_resource))
    with pytest.raises(Exception) as excinfo:
        with module.open_graph(wrong, pin, target, True, neo4j.driver_factory):
            pass
    assert "NEO4J_READER_CREDENTIALS_UNAVAILABLE" in str(excinfo.value)


# -------------------------------------------------------------- Pinecone ----

class _PineconeIndex:
    def __init__(self, state):
        self.state = state

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def list(self, **kwargs):
        return self.state["list_batches"]

    def fetch(self, **kwargs):
        return self.state["fetch_result"]

    def query(self, **kwargs):
        return self.state["query_result"]


class _PineconeClient:
    def __init__(self, state):
        self.state = state

    def describe_index(self, name):
        if self.state["describe_error"]:
            raise self.state["describe_error"]
        return self.state["indexes"][name]

    def describe_index_stats(self, name):
        return self.state["stats"]

    def Index(self, host=None):  # noqa: N802 - mirrors the SDK surface
        return _PineconeIndex(self.state)

    def close(self):
        self.state["closed"] = True


@pytest.fixture
def pinecone(reader_file):
    module = _load("pinecone_reader")
    target = module.PineconeTarget(
        host="stage-host.pinecone.io", index_name="law-rag-staging-v1",
        authority="pinecone-fixture", principal="verifier_reader",
        credential_id="pinecone-cred", writer_principals=frozenset({"writer"}),
        serving_index_name="law-rag-v1")
    state = {
        "indexes": {
            "law-rag-staging-v1": NS(host="stage-host.pinecone.io", dimension=384, metric="cosine"),
            "law-rag-v1": NS(host="serving-host.pinecone.io", dimension=384, metric="cosine"),
        },
        "stats": NS(namespaces={"revision-abc": NS(vector_count=3)}),
        "describe_error": None,
        "list_batches": [["a", "b", "c"]],
        "fetch_result": NS(vectors={}),
        "query_result": NS(matches=[]),
        "closed": False,
    }
    secret = reader_file({"pinecone_reader": {"api_key": "synthetic-key"}})
    opened = []

    def client_factory(_target, api_key):
        assert api_key == "synthetic-key"
        client = _PineconeClient(state)
        opened.append(client)
        return client

    return NS(module=module, target=target, state=state, secret=secret,
              client_factory=client_factory, opened=opened)


def test_pinecone_reader_attests_with_namespace_scope(pinecone, trust):
    module, target, state, secret = pinecone.module, pinecone.target, pinecone.state, pinecone.secret
    pin = NS(revision_id="abc", scope=NS(index=target.resource, serving_index=target.serving_resource))
    with module.open_index(secret, pin, target, True, pinecone.client_factory) as handle:
        identity, grants, writers, reference = handle.attest()
        assert identity.provider == "pinecone" and identity.principal == "verifier_reader"
        assert grants == frozenset({
            (target.resource, "describe", ""),
            (target.resource, "list", "revision-abc"),
            (target.resource, "fetch", "revision-abc"),
            (target.resource, "query", "revision-abc"),
            (target.serving_resource, "describe", ""),
        })
        assert writers == frozenset({("pinecone", "pinecone-fixture", "writer")})
        assert handle.list_ids() == ["a", "b", "c"]
    assert state["closed"]


@pytest.mark.parametrize("fault", [
    "same_host", "wrong_dimension", "wrong_metric", "missing_namespace",
    "writer_principal", "unknown_index", "denied",
])
def test_pinecone_reader_refuses_unverifiable_identity(pinecone, fault):
    module, target, state, secret = pinecone.module, pinecone.target, pinecone.state, pinecone.secret
    if fault == "same_host":
        state["indexes"]["law-rag-staging-v1"].host = "serving-host.pinecone.io"
    elif fault == "wrong_dimension":
        state["indexes"]["law-rag-staging-v1"].dimension = 768
    elif fault == "wrong_metric":
        state["indexes"]["law-rag-staging-v1"].metric = "dotproduct"
    elif fault == "missing_namespace":
        state["stats"].namespaces = {"other": NS(vector_count=1)}
    elif fault == "writer_principal":
        target = replace(target, writer_principals=frozenset({"verifier_reader"}))
    elif fault == "unknown_index":
        state["indexes"].pop("law-rag-staging-v1")
    elif fault == "denied":
        state["describe_error"] = RuntimeError("Forbidden")
    pin = NS(revision_id="abc", scope=NS(index=target.resource, serving_index=target.serving_resource))
    with pytest.raises(Exception) as excinfo:
        with module.open_index(secret, pin, target, True, pinecone.client_factory):
            pass
    assert "PINECONE_" in str(excinfo.value)


# --------------------------------------------------------------- Supabase ----

class _SupabaseStorage:
    def __init__(self, state):
        self.state = state

    def get_bucket(self, name):
        if self.state["bucket_error"]:
            raise self.state["bucket_error"]
        return NS(public=self.state["public"], name=name)

    def from_(self, bucket):
        assert bucket == self.state["bucket"]
        return self

    def list(self, path, options=None):
        if path in self.state["forbidden_paths"]:
            raise RuntimeError("Unauthorized")
        return self.state["listing"].get(path, [])

    def download(self, key):
        if key not in self.state["objects"]:
            raise RuntimeError("NoSuchKey")
        return self.state["objects"][key]


class _SupabaseClient:
    def __init__(self, state):
        self.state = state
        self.storage = _SupabaseStorage(state)

    def close(self):
        self.state["closed"] = True


@pytest.fixture
def supabase(reader_file):
    module = _load("supabase_reader")
    target = module.SupabaseTarget(
        project_url="https://project.invalid", bucket="legal-documents",
        authority="storage-fixture", principal="verifier_reader",
        credential_id="supabase-cred", writer_principals=frozenset({"service_role"}))
    prefix = "D151-2024-ND-CP/revisions/abc/original/"
    state = {
        "bucket": "legal-documents",
        "public": False,
        "bucket_error": None,
        "forbidden_paths": {""},
        "listing": {prefix: [{"name": "0"}]},
        "objects": {prefix + "0": b"payload"},
        "closed": False,
    }
    secret = reader_file({"supabase_reader": {"api_key": "synthetic-key"}})
    opened = []

    def client_factory(_target, api_key):
        assert api_key == "synthetic-key"
        client = _SupabaseClient(state)
        opened.append(client)
        return client

    return NS(module=module, target=target, state=state, secret=secret,
              client_factory=client_factory, opened=opened, prefix=prefix)


def test_supabase_reader_attests_with_private_prefix_scope(supabase, trust):
    module, target, state, secret = supabase.module, supabase.target, supabase.state, supabase.secret
    pin = NS(law_id="D151-2024-ND-CP", revision_id="abc", scope=NS(originals=target.resource))
    with module.open_storage(secret, pin, target, True, supabase.client_factory) as handle:
        identity, grants, writers, reference = handle.attest()
        assert identity.provider == "storage" and identity.principal == "verifier_reader"
        assert grants == frozenset({(target.resource, "read", supabase.prefix)})
        assert writers == frozenset({("storage", "storage-fixture", "service_role")})
        assert handle.read_original("legal-documents", supabase.prefix + "0") == b"payload"
    assert state["closed"]


@pytest.mark.parametrize("fault", [
    "public_bucket", "reader_sees_everything", "writer_principal", "missing_prefix",
])
def test_supabase_reader_refuses_unverifiable_identity(supabase, fault):
    module, target, state, secret = supabase.module, supabase.target, supabase.state, supabase.secret
    if fault == "public_bucket":
        state["public"] = True
    elif fault == "reader_sees_everything":
        state["forbidden_paths"] = set()
    elif fault == "writer_principal":
        target = replace(target, writer_principals=frozenset({"verifier_reader"}))
    elif fault == "missing_prefix":
        state["listing"] = {}
    pin = NS(law_id="D151-2024-ND-CP", revision_id="abc", scope=NS(originals=target.resource))
    with pytest.raises(Exception) as excinfo:
        with module.open_storage(secret, pin, target, True, supabase.client_factory):
            pass
    assert "SUPABASE_" in str(excinfo.value)


def test_supabase_reader_refuses_read_outside_prefix(supabase):
    module, target, secret, prefix = supabase.module, supabase.target, supabase.secret, supabase.prefix
    pin = NS(law_id="D151-2024-ND-CP", revision_id="abc", scope=NS(originals=target.resource))
    with module.open_storage(secret, pin, target, True, supabase.client_factory) as handle:
        with pytest.raises(Exception) as excinfo:
            handle.read_original("legal-documents", "D151-2024-ND-CP/structured/law.json")
    assert "READ_RESOURCE_MISMATCH" in str(excinfo.value)


# --------------------------------------------------------- Reservation ----

class _FakeCursor:
    def __init__(self, rows):
        self._rows = list(rows)

    def sort(self, field, direction=1):
        self._rows.sort(key=lambda r: r.get(field), reverse=direction < 0)
        return self

    def limit(self, count):
        self._rows = self._rows[:count]
        return self

    def __iter__(self):
        return iter(self._rows)

    def __len__(self):
        return len(self._rows)

    def __getitem__(self, index):
        return self._rows[index]


class _FakeCollection:
    def __init__(self):
        self.rows = {}

    def with_options(self, **kwargs):
        return self

    def insert_one(self, row):
        if row["_id"] in self.rows:
            raise DuplicateKeyError("duplicate")
        self.rows[row["_id"]] = dict(row)
        return NS(acknowledged=True)

    def find_one(self, query):
        return self.rows.get(query["_id"]) if "_id" in query else None

    def find(self, query, projection=None):
        rows = list(self.rows.values())
        law = query.get("pin.law_id")
        if law:
            rows = [r for r in rows if r["pin"]["law_id"] == law]
        return _FakeCursor(rows)


class _FakeDatabase:
    def __init__(self, collection):
        self._collection = collection

    def __getitem__(self, name):
        return self._collection

    def __getattr__(self, name):
        return self._collection


@pytest.fixture
def reservation(trust):
    module = _load("reservation_store")
    collection = _FakeCollection()
    database = _FakeDatabase(collection)
    return NS(module=module, collection=collection,
              store=module.ReservationStore(database),
              reader=module.ReservationReader(database))


def _pin(trust, *, graph="stage", serving_graph="active", index="stage-index",
         serving_index="serving-index"):
    def resource(provider, name):
        return trust.Resource(provider, provider + "-fixture", name)
    return trust.Reservation(
        release_id="rel-1", receipt_sha256="a" * 64, law_id="D151", revision_id="abc",
        owner_id="owner", corpus_id="isolated-g4i", bucket="legal-documents",
        scope=trust.Scope(resource("mongo", "documents/document_revisions"),
                          resource("neo4j", graph), resource("neo4j", serving_graph),
                          resource("pinecone", index), resource("pinecone", serving_index),
                          resource("storage", "legal-documents")),
        reviewed_proofs=frozenset({"proof-1"}))


def test_reservation_round_trips_through_the_reader(reservation, trust):
    module, store, reader = reservation.module, reservation.store, reservation.reader
    pin = _pin(trust)
    identity = store.reserve(ticket="ticket-1", pin=pin, sequence=1,
                              written_by="catalog_operator", written_at="2026-11-26T00:00:00Z")
    resolved = reader.lookup("ticket-1")
    assert resolved.release_id == pin.release_id
    assert resolved.receipt_sha256 == pin.receipt_sha256
    assert resolved.reviewed_proofs == pin.reviewed_proofs
    assert resolved.scope == pin.scope
    assert identity


def test_reservation_is_immutable(reservation, trust):
    module, store = reservation.module, reservation.store
    pin = _pin(trust)
    store.reserve(ticket="ticket-1", pin=pin, sequence=1,
                  written_by="catalog_operator", written_at="2026-11-26T00:00:00Z")
    other = replace(pin, receipt_sha256="b" * 64)
    with pytest.raises(Exception) as excinfo:
        store.reserve(ticket="ticket-1", pin=other, sequence=1,
                      written_by="catalog_operator", written_at="2026-11-26T00:00:00Z")
    assert "IMMUTABLE_CONFLICT" in str(excinfo.value)


def test_reservation_refuses_serving_destination(reservation, trust):
    module, store = reservation.module, reservation.store
    pin = _pin(trust, graph="active", serving_graph="active")
    with pytest.raises(Exception) as excinfo:
        store.reserve(ticket="ticket-1", pin=pin, sequence=1,
                      written_by="catalog_operator", written_at="2026-11-26T00:00:00Z")
    assert "READ_RESOURCE_MISMATCH" in str(excinfo.value)


def test_reservation_reader_rejects_tampered_row(reservation, trust):
    module, store, reader = reservation.module, reservation.store, reservation.reader
    pin = _pin(trust)
    store.reserve(ticket="ticket-1", pin=pin, sequence=1,
                  written_by="catalog_operator", written_at="2026-11-26T00:00:00Z")
    reservation.collection.rows["ticket-1"]["pin"]["owner_id"] = "attacker"
    with pytest.raises(Exception) as excinfo:
        reader.lookup("ticket-1")
    assert "RESERVATION_MISSING" in str(excinfo.value)


def test_reservation_reader_rejects_unknown_ticket(reservation):
    with pytest.raises(Exception) as excinfo:
        reservation.reader.lookup("ticket-unknown")
    assert "RESERVATION_MISSING" in str(excinfo.value)


def test_reservation_rejects_shared_credentials():
    module = _load("reservation_store")
    with pytest.raises(Exception) as excinfo:
        module.assert_distinct_credentials(writer_uri="mongodb://same", reader_uri="mongodb://same")
    assert "SHARED_RESERVATION_CREDENTIAL_REJECTED" in str(excinfo.value)


def test_reservation_high_water_tracks_the_latest_sequence(reservation, trust):
    module, store = reservation.module, reservation.store
    pin = _pin(trust)
    store.reserve(ticket="ticket-1", pin=pin, sequence=1,
                  written_by="catalog_operator", written_at="2026-11-26T00:00:00Z")
    store.reserve(ticket="ticket-2", pin=replace(pin, revision_id="def"), sequence=2,
                  written_by="catalog_operator", written_at="2026-11-26T00:00:01Z")
    assert store.high_water("D151") == 2
    assert store.high_water("other") == 0
