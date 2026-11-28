"""Run G4A -> G3Y -> G3X with the real Mongo adapter and read-only fakes."""
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from importlib.util import module_from_spec, spec_from_file_location
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pymongo.errors import ConnectionFailure, OperationFailure, ServerSelectionTimeoutError

from test_release_runner07g4a import runner
from test_release_verifier07g3x import candidate
from test_revision_preview07g3s import probe, produced


@pytest.fixture
def mongo_setup(runner, candidate, probe, monkeypatch, request):
    entrypoint, mount = runner
    entrypoint.load_contracts()
    path = Path(entrypoint.__file__).with_name("mongo_reader.py")
    spec = spec_from_file_location("mongo_reader", path)
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setenv(entrypoint.READER_FILE, str(mount))
    mount.write_text(json.dumps({"mongo_reader":{"username":"reader","password":"synthetic"}}), encoding="utf8")
    target = module.MongoTarget("reader.invalid", 27017, "staging-replica", "admin", "documents",
                               "mongo-fixture", "reader", "reader-credential-id", frozenset({"admin:writer"}))
    calls, events = [], []

    def execute(fault="valid"):
        case = candidate()
        client_count = hits = 0
        record, = [r for r in probe.data["records"].values() if r["_id"] == case.row["_id"]]
        resource = {"db":target.database,"collection":module.COLLECTION}
        auth = {"authenticatedUsers":[{"user":"reader","db":"admin"}],
                "authenticatedUserPrivileges":[{"resource":resource,"actions":["find"]}]}
        if fault == "writer_privileges":
            auth["authenticatedUserPrivileges"][0]["actions"].append("insert")
        if fault == "wildcard_grant":
            resource["collection"] = ""
        if fault == "extra_read":
            auth["authenticatedUserPrivileges"].append({"resource":{"db":"other","collection":module.COLLECTION},
                                                        "actions":["find"]})
        if fault == "wrong_grant_collection":
            resource["collection"] = "documents"
        if fault == "wrong_principal":
            auth["authenticatedUsers"][0]["user"] = "writer"
        if fault == "privileges_missing":
            del auth["authenticatedUserPrivileges"]

        def find(query, **opts):
            nonlocal hits
            hits += 1
            calls.append("find_one")
            assert opts["max_time_ms"] == 5000 and opts["collation"].document == {"locale":"simple"}
            assert all(set(comparison) == {"$eq"} for comparison in query.values())
            assert query["_id"] == {"$eq":record["_id"]} and query["law_id"] == {"$eq":record["law_id"]}
            assert query["user_id"] == {"$eq":record["user_id"]} and query["writer_step"] == {"$eq":"complete"}
            if fault == "read_disconnect":
                raise ConnectionFailure("never expose backend payload")
            if fault == "changed" and hits == 8:
                return dict(record, job_id="changed-in-flight")
            if fault == "wrong_returned_revision":
                return dict(record, _id="wrong")
            if fault == "unstaged":
                return None
            return deepcopy(record) if all(record.get(k) == v["$eq"] for k,v in query.items()) else None

        def command(cmd, *, read_preference):
            assert read_preference is module.PRIMARY
            if cmd == {"hello":1}:
                calls.append("hello")
                if fault == "invalid_topology":
                    return {"topologyVersion": "unverified"}
                return dict(isWritablePrimary=fault != "secondary", setName=target.replica_set,
                            topologyVersion={"processId":"changed" if fault=="process_restart" and hits else "member"})
            assert cmd == {"connectionStatus":1,"showPrivileges":True}
            calls.append("connectionStatus")
            if fault == "unsupported":
                raise OperationFailure("unsupported", code=59)
            if fault == "timeout":
                raise ServerSelectionTimeoutError("sensitive endpoint")
            if fault == "invalid_auth_response":
                return None
            return {"authInfo":deepcopy(auth)}

        def collection(name, **opts):
            assert name == module.COLLECTION
            assert opts == {"read_preference":module.PRIMARY,"read_concern":module.MAJORITY}
            full_name = "other.collection" if fault=="wrong_collection_handle" else f"documents.{name}"
            return SimpleNamespace(full_name=full_name,find_one=find)

        def database(name):
            assert name == target.database
            return SimpleNamespace(get_collection=collection)

        def client(**opts):
            nonlocal client_count
            client_count += 1
            calls.append("open")
            assert opts["host"] == target.host and opts["authSource"] == target.auth_database
            assert opts["tls"] and opts["directConnection"] and opts["readPreference"] == "primary"
            assert opts["replicaSet"] == target.replica_set and opts["timeoutMS"] == 5000
            assert not opts["retryReads"] and not opts["retryWrites"]
            return SimpleNamespace(admin=SimpleNamespace(command=command),
                                   get_database=database,close=lambda: calls.append("close"))

        monkeypatch.setattr(module, "MongoClient", client)
        def configure(verifier, proof, tickets, manifest, receipt, ref):
            if fault == "candidate_credentials":
                manifest.update(credentials="candidate supplied", bootstrap="external")
            if fault == "no_credentials":
                monkeypatch.delenv(entrypoint.READER_FILE)
            if fault == "wrong_law":
                tickets[ref] = replace(tickets[ref], law_id="different")
            if fault == "wrong_revision":
                tickets[ref] = replace(tickets[ref], revision_id="4c813fcb-8a9e-4469-8768-c2bb9060abe7")

            three = replace(proof.binding,readers=tuple(r for r in proof.binding.readers if r.provider!="mongo"))
            grants = replace(proof,binding=three,grants=frozenset(g for g in proof.grants if g[0].provider!="mongo"),
                             writers=frozenset(w for w in proof.writers if w[0]!="mongo"))
            peers = module.AccessFactory(lambda _:nullcontext(module.ReadHandles(
                None, case.reads.driver, case.reads.pc, case.reads.read_original)), lambda _:three, lambda _:grants)
            if fault == "writer_principal":
                configured = replace(target, writer_principals=frozenset({target.principal}))
            elif fault == "wrong_database":
                configured = replace(target,database="other")
            else:
                configured = target
            bootstrap = module.mongo_bootstrap(target=configured,reservation_source=verifier.reservation_source,
                                               peer_access=peers,allow_network=fault!="network_disabled")

            def run(manifest_json, receipt_json, *, reservation_ref):
                return entrypoint.run_candidate(manifest_json,receipt_json,reservation_ref=reservation_ref,
                                                bootstrap=bootstrap)
            return SimpleNamespace(verify_candidate=run),manifest,receipt,ref

        result = case.run(trust_case=configure)
        assert calls.count("close") == client_count
        events.append(dict(result=result,mongo_calls=calls.copy(),network_calls=0))
        return result
    yield SimpleNamespace(run=execute, calls=calls)
    request.node.user_properties.append(("mongo_adapter", events))


def test_read_only_grants_and_full_verification(mongo_setup):
    result = mongo_setup.run()
    assert result["status"] == "PASS" and result["candidate_state"] == "VERIFIED_CANDIDATE"
    assert result["evidence"]["quotation"]["admitted"] == 3
    assert mongo_setup.calls.count("find_one") == 8
    assert set(mongo_setup.calls) == {"open","hello","connectionStatus","find_one","close"}


@pytest.mark.parametrize("fault,code,should_read", [
    ("writer_privileges","MONGO_ACCESS_UNVERIFIED",False),
    ("writer_principal","MONGO_ACCESS_UNVERIFIED",False),
    ("wrong_principal","MONGO_ACCESS_UNVERIFIED",False),
    ("privileges_missing","MONGO_ACCESS_UNVERIFIED",False),
    ("invalid_auth_response","MONGO_ACCESS_UNVERIFIED",False),
    ("unsupported","MONGO_ACCESS_UNVERIFIED",False),
    ("wildcard_grant","MONGO_ACCESS_UNVERIFIED",False),
    ("extra_read","MONGO_ACCESS_UNVERIFIED",False),
    ("wrong_grant_collection","MONGO_ACCESS_UNVERIFIED",False),
    ("wrong_database","READ_RESOURCE_MISMATCH",False),
    ("wrong_collection_handle","READ_RESOURCE_MISMATCH",False),
    ("secondary","MONGO_PRIMARY_UNVERIFIED",False),
    ("invalid_topology","MONGO_PRIMARY_UNVERIFIED",False),
    ("unstaged","REVISION_NOT_READY_OR_NOT_OWNED",True),
    ("process_restart","READ_SESSION_CHANGED",True),
    ("timeout","MONGO_READ_TIMEOUT",False),
    ("read_disconnect","MONGO_READ_UNAVAILABLE",True),
    ("no_credentials","READER_CREDENTIALS_MISSING",False),
    ("network_disabled","MONGO_NETWORK_DISABLED",False),
])
def test_blocked_without_write_or_fallback(mongo_setup, fault, code, should_read):
    result = mongo_setup.run(fault)
    assert (result["status"], result["reason_codes"], result["candidate_state"]) == ("BLOCKED",[code],None)
    assert ("find_one" in mongo_setup.calls) is should_read
    if fault in {"writer_principal","no_credentials","network_disabled","wrong_database"}:
        assert not mongo_setup.calls


@pytest.mark.parametrize("fault,code", [
    ("wrong_law","RESERVATION_MISMATCH"), ("wrong_revision","RESERVATION_MISMATCH"),
    ("candidate_credentials","INVALID_MANIFEST"), ("changed","RECEIPT_CHANGED"),
    ("wrong_returned_revision","MONGO_RECORD_MISMATCH"),
])
def test_rejects_cross_revision_or_tampered_manifest(mongo_setup, fault, code):
    result = mongo_setup.run(fault)
    assert (result["status"], result["reason_codes"], result["candidate_state"]) == ("FAIL",[code],None)
    if fault in {"wrong_law","wrong_revision","candidate_credentials"}:
        assert not mongo_setup.calls


def test_default_runner_stays_offline(runner):
    entrypoint, _ = runner
    result = entrypoint.run_candidate()
    assert result["status"] == "BLOCKED"
    assert {"READER_CREDENTIALS_MISSING","TRUSTED_ADAPTER_MISSING"} <= set(result["reason_codes"])
