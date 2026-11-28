"""TASK07G4M: Production catalog adapter, trust-domain isolation, and release vs approval identity tests."""
from contextlib import nullcontext
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from pymongo.errors import DuplicateKeyError

from app.rag.catalog_adapter import (
    CatalogError,
    MongoPublicationCatalog,
    approval_fingerprint,
    build_publication_reader_from_env,
)
from app.rag.publication_reader import PublicationReader, RequestCatalog
from app.rag.revision_preview_identity import PreviewError, digest
from app.rag.steps.cleaner import step_clean_query

_LOCAL_CAT_SPEC = spec_from_file_location(
    "local_catalog_g4m",
    Path(__file__).resolve().parents[2] / "release-runner" / "local_catalog.py",
)
_local_cat_mod = module_from_spec(_LOCAL_CAT_SPEC)
_LOCAL_CAT_SPEC.loader.exec_module(_local_cat_mod)


class _MemCollection:
    def __init__(self):
        self.data = {}

    def with_options(self, **_kw):
        return self

    def insert_one(self, row):
        if row["_id"] in self.data:
            raise DuplicateKeyError("exists")
        self.data[row["_id"]] = deepcopy(row)

    def find_one(self, predicate):
        return deepcopy(self.data.get(predicate["_id"]))

    def update_one(self, predicate, change):
        row = self.data[predicate["_id"]]
        ok = all(row.get(k) == v for k, v in predicate.items())
        if ok:
            row.update(change["$set"])
        return NS(acknowledged=True, matched_count=int(ok))


def _make_route(*, release, sequence, env="LOCAL_TEST", state="VERIFIED_CANDIDATE", capabilities=None):
    caps = capabilities or ["QUOTATION_ONLY"]
    route = {
        "environment": env,
        "state": state,
        "release": release,
        "law": "D790-2034-ND-CP",
        "revision": "09a51230-631f-4480-960b-85ad284df046",
        "owner": "admin-1",
        "sequence": sequence,
        "database": "neo4j_stage",
        "index": "stage-index",
        "number": "790/2034/NĐ-CP",
        "type": "Nghị định",
        "amendment_use": "SCOPED_COMPARISON" if "SCOPED_AMENDMENT_COMPARISON" in caps else "QUOTATION_ONLY",
        "capabilities": caps,
        "plan": "p" * 64,
        "inventory": {"graph_count": 10},
        "revision_sha256": "r" * 64,
        "document_sha256": "d" * 64,
        "verification_sha256": "v" * 64,
        "proofs_sha256": "f" * 64,
        "conclusion_allowed": False,
    }
    route["approval_id"] = approval_fingerprint(route)
    return route


def test_same_content_release_different_approval_ids_and_rollback_preserves_capability():
    same_release = "a" * 64
    route_cap_a = _make_route(release=same_release, sequence=1, capabilities=["QUOTATION_ONLY"])
    route_cap_b = _make_route(
        release=same_release,
        sequence=2,
        capabilities=["QUOTATION_ONLY", "SCOPED_AMENDMENT_COMPARISON"],
    )
    assert route_cap_a["release"] == route_cap_b["release"]
    assert route_cap_a["approval_id"] != route_cap_b["approval_id"]

    approvals = {
        (same_release, route_cap_a["approval_id"]): route_cap_a,
        (same_release, route_cap_b["approval_id"]): route_cap_b,
    }
    db = NS(publication_catalog=_MemCollection())
    cat = MongoPublicationCatalog(
        db,
        lambda rel, app_id: approvals.get((rel, app_id)),
        trust_domain="LOCAL_TEST",
    )
    cat.bootstrap()
    reader = PublicationReader(cat, None, trust_domain="LOCAL_TEST")

    # Gen 1: publish Cap A
    snap1 = cat.change(
        action="publish",
        law="D790-2034-ND-CP",
        release=same_release,
        approval_id=route_cap_a["approval_id"],
        expected_generation=0,
        operation="op-gen1-cap-a",
    )
    inflight_gen1 = reader.pin()
    assert inflight_gen1.generation == 1
    assert inflight_gen1.routes["D790-2034-ND-CP"]["capabilities"] == ["QUOTATION_ONLY"]
    assert inflight_gen1.routes["D790-2034-ND-CP"]["approval_id"] == route_cap_a["approval_id"]

    # Gen 2: publish Cap A+B on SAME content release_id -> does NOT mutate inflight_gen1!
    snap2 = cat.change(
        action="publish",
        law="D790-2034-ND-CP",
        release=same_release,
        approval_id=route_cap_b["approval_id"],
        expected_generation=1,
        operation="op-gen2-cap-b",
    )
    assert snap2 != snap1
    assert inflight_gen1.routes["D790-2034-ND-CP"]["capabilities"] == ["QUOTATION_ONLY"]
    inflight_gen2 = reader.pin()
    assert inflight_gen2.generation == 2
    assert inflight_gen2.routes["D790-2034-ND-CP"]["capabilities"] == [
        "QUOTATION_ONLY",
        "SCOPED_AMENDMENT_COMPARISON",
    ]

    # Gen 3: rollback from Cap A+B back to Cap A on SAME content release_id!
    cat.change(
        action="rollback",
        law="D790-2034-ND-CP",
        release=same_release,
        approval_id=route_cap_a["approval_id"],
        expected_generation=2,
        operation="op-gen3-rollback-cap-a",
    )
    # In-flight Gen 2 request stays isolated; new requests get Cap A restored!
    assert inflight_gen2.routes["D790-2034-ND-CP"]["capabilities"] == [
        "QUOTATION_ONLY",
        "SCOPED_AMENDMENT_COMPARISON",
    ]
    after_rb = reader.pin()
    assert after_rb.generation == 3
    assert after_rb.routes["D790-2034-ND-CP"]["capabilities"] == ["QUOTATION_ONLY"]
    assert after_rb.routes["D790-2034-ND-CP"]["approval_id"] == route_cap_a["approval_id"]

    # Stale authorization replay (re-publishing sequence 2 <= high_water 2) is rejected!
    with pytest.raises(CatalogError, match="STALE_IMPORT"):
        cat.change(
            action="publish",
            law="D790-2034-ND-CP",
            release=same_release,
            approval_id=route_cap_b["approval_id"],
            expected_generation=3,
            operation="op-stale-republish-cap-b",
        )


def test_concurrent_cas_idempotent_replay_and_approval_tampering_rejected():
    same_release = "b" * 64
    route_a = _make_route(release=same_release, sequence=1, capabilities=["QUOTATION_ONLY"])
    route_b = _make_route(
        release=same_release,
        sequence=2,
        capabilities=["QUOTATION_ONLY", "SCOPED_AMENDMENT_COMPARISON"],
    )
    store = {
        (same_release, route_a["approval_id"]): route_a,
        (same_release, route_b["approval_id"]): route_b,
    }
    db = NS(publication_catalog=_MemCollection())
    cat = MongoPublicationCatalog(db, lambda r, a: store.get((r, a)), trust_domain="LOCAL_TEST")
    cat.bootstrap()

    s1 = cat.change(
        action="publish", law="D790-2034-ND-CP", release=same_release,
        approval_id=route_a["approval_id"], expected_generation=0, operation="op-1",
    )
    # Idempotent replay of exact same operation returns committed snapshot
    assert cat.change(
        action="publish", law="D790-2034-ND-CP", release=same_release,
        approval_id=route_a["approval_id"], expected_generation=0, operation="op-1",
    ) == s1
    # Replay of same operation ID with different approval_id fails closed
    with pytest.raises(CatalogError, match="IMMUTABLE_CONFLICT"):
        cat.change(
            action="publish", law="D790-2034-ND-CP", release=same_release,
            approval_id=route_b["approval_id"], expected_generation=0, operation="op-1",
        )
    # Concurrent publish against stale generation fails CAS
    with pytest.raises(CatalogError, match="STALE_GENERATION"):
        cat.change(
            action="publish", law="D790-2034-ND-CP", release=same_release,
            approval_id=route_b["approval_id"], expected_generation=0, operation="op-concurrent-loser",
        )

    # Tampered approval (mutated capabilities without matching approval_id) rejected at publish & read time
    tampered = deepcopy(route_b)
    tampered["capabilities"] = ["QUOTATION_ONLY", "SCOPED_AMENDMENT_COMPARISON", "FORGED_ACTIVE"]
    store[(same_release, route_b["approval_id"])] = tampered
    with pytest.raises(CatalogError, match="APPROVAL_IDENTITY_MISMATCH"):
        cat.change(
            action="publish", law="D790-2034-ND-CP", release=same_release,
            approval_id=route_b["approval_id"], expected_generation=1, operation="op-tampered",
        )

    # Tampered route injected directly into RequestCatalog also fails closed at reader
    req_cat = RequestCatalog(
        "snap-tamper",
        {"generation": 1, "routes": {"D790-2034-ND-CP": tampered}},
        lambda _r: nullcontext(NS(collection=None, driver=None, pc=None)),
        trust_domain="LOCAL_TEST",
    )
    cleaned = step_clean_query(None, "Trích nguyên văn khoản 1 Điều 2 Nghị định số 790/2034/NĐ-CP.")
    with pytest.raises(PreviewError, match="APPROVAL_IDENTITY_MISMATCH"):
        req_cat.retrieve(engine=None, cleaned=cleaned, query_vector=[0.0] * 384, top_k=5, query_text=cleaned["resolved_query"])


def test_production_trust_domain_rejects_local_test_evidence_and_accepts_sealed_production():
    rel = "c" * 64
    local_route = _make_route(release=rel, sequence=1, env="LOCAL_TEST", state="VERIFIED_CANDIDATE")
    prod_route = _make_route(release=rel, sequence=1, env="PRODUCTION", state="SEALED_VERIFIED")

    db = NS(publication_catalog=_MemCollection())
    prod_cat = MongoPublicationCatalog(
        db,
        lambda r, a: {
            (rel, local_route["approval_id"]): local_route,
            (rel, prod_route["approval_id"]): prod_route,
        }.get((r, a)),
        trust_domain="PRODUCTION",
    )
    prod_cat.bootstrap()

    # LOCAL_TEST route MUST be rejected by PRODUCTION catalog!
    with pytest.raises(CatalogError, match="PRODUCTION_TRUST_DOMAIN_REJECTED"):
        prod_cat.change(
            action="publish", law="D790-2034-ND-CP", release=rel,
            approval_id=local_route["approval_id"], expected_generation=0, operation="op-local-into-prod",
        )

    # SEALED_VERIFIED PRODUCTION route succeeds in PRODUCTION catalog
    snap = prod_cat.change(
        action="publish", law="D790-2034-ND-CP", release=rel,
        approval_id=prod_route["approval_id"], expected_generation=0, operation="op-prod-sealed",
    )
    pinned_snap, node = prod_cat.pin()
    assert pinned_snap == snap and node["routes"]["D790-2034-ND-CP"]["environment"] == "PRODUCTION"

    # Production RequestCatalog rejects a LOCAL_TEST route even if catalog were bypassed
    prod_req = RequestCatalog(
        "snap-prod",
        {"generation": 1, "routes": {"D790-2034-ND-CP": local_route}},
        lambda _r: nullcontext(NS(collection=None, driver=None, pc=None)),
        trust_domain="PRODUCTION",
    )
    cleaned = step_clean_query(None, "Trích nguyên văn khoản 1 Điều 2 Nghị định số 790/2034/NĐ-CP.")
    with pytest.raises(PreviewError, match="UNAPPROVED_CATALOG_ROUTE"):
        prod_req.retrieve(engine=None, cleaned=cleaned, query_vector=[0.0] * 384, top_k=5, query_text=cleaned["resolved_query"])


def test_local_catalog_backcompat_and_approval_id_separation():
    rel = "d" * 64
    r1 = _make_route(release=rel, sequence=1, capabilities=["QUOTATION_ONLY"])
    r2 = _make_route(release=rel, sequence=2, capabilities=["QUOTATION_ONLY", "SCOPED_AMENDMENT_COMPARISON"])
    lookup = {(rel, r1["approval_id"]): r1, (rel, r2["approval_id"]): r2}
    db = NS(name="g4i_isolated", client=NS(address=("127.0.0.1", 27017)), catalog=_MemCollection())
    lc = _local_cat_mod.LocalCatalog(db, lambda r, a: lookup.get((r, a)))
    lc.bootstrap()
    lc.change(action="publish", law="D790-2034-ND-CP", release=rel, approval_id=r1["approval_id"], expected_generation=0, operation="l1")
    lc.change(action="publish", law="D790-2034-ND-CP", release=rel, approval_id=r2["approval_id"], expected_generation=1, operation="l2")
    lc.change(action="rollback", law="D790-2034-ND-CP", release=rel, approval_id=r1["approval_id"], expected_generation=2, operation="l3")
    _, head = lc.pin()
    assert head["generation"] == 3 and head["routes"]["D790-2034-ND-CP"]["approval_id"] == r1["approval_id"]


def test_env_bootstrap_disabled_by_default_and_fail_closed_in_production(monkeypatch):
    monkeypatch.delenv("PUBLICATION_CATALOG_ENABLED", raising=False)
    assert build_publication_reader_from_env() is None

    monkeypatch.setenv("PUBLICATION_CATALOG_ENABLED", "true")
    monkeypatch.setenv("PUBLICATION_TRUST_DOMAIN", "PRODUCTION")
    monkeypatch.setenv("MONGODB_URI", "mongodb://writer-only.invalid/law_assistant")
    monkeypatch.setenv("PUBLICATION_CATALOG_MONGO_URI", "mongodb://writer-only.invalid/law_assistant")
    monkeypatch.setenv("PUBLICATION_CATALOG_DB", "law_assistant")
    with pytest.raises(CatalogError, match="PRODUCTION_SHARED_WRITER_CREDENTIAL_REJECTED"):
        build_publication_reader_from_env()

    monkeypatch.setenv("PUBLICATION_CATALOG_MONGO_URI", "mongodb://reader-only.invalid/law_assistant")
    monkeypatch.delenv("REVISION_MONGO_READER_URI", raising=False)
    with pytest.raises(CatalogError, match="PRODUCTION_REVISION_READER_CONFIG_MISSING"):
        build_publication_reader_from_env()
