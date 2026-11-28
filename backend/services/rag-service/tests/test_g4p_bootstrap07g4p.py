"""G4P - the trusted harness that wires the four read-only domains together.

`g4p_bootstrap.py` is the operator-owned piece `runner.py` demands: it turns an
operator configuration file (no secrets) into the `bootstrap(reader_file)`
callable that `runner.run_candidate` accepts. It must never take anything from
candidate input.

These tests cover:
- the configuration contract (missing / malformed / oversized config is refused);
- the target construction for all four providers;
- the reservation source refusing a shared writer/reader credential;
- the harness refusing to run when the operator config points at an unverifiable
  provider (the Neo4j enforcement gate of F1).
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

SERVICES = Path(__file__).resolve().parents[2]
RUNNER = SERVICES / "release-runner"
for extra in (str(RUNNER), str(SERVICES), str(SERVICES / "rag-service")):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import g4p_bootstrap  # noqa: E402


def _config(**overrides):
    config = {
        "mongo": {"host": "mongo.invalid", "port": 27017, "replica_set": "rs0",
                  "auth_database": "admin", "database": "law_assistant",
                  "authority": "mongo-staging", "username": "verifier_reader",
                  "credential_id": "mongo-cred", "writer_principals": ["admin:writer"]},
        "neo4j": {"host": "graph.invalid", "port": 7687, "database": "stage",
                  "authority": "neo4j-staging", "username": "verifier_reader",
                  "credential_id": "neo4j-cred", "writer_principals": ["stage_writer"],
                  "serving_database": "active", "enforcement": "ENFORCED"},
        "pinecone": {"host": "stage-host.pinecone.io", "index_name": "law-staging",
                     "authority": "pinecone-staging", "principal": "verifier_key",
                     "credential_id": "pc-cred", "writer_principals": ["index_writer"],
                     "serving_index_name": "law-serving", "dimension": 384},
        "storage": {"project_url": "https://project.invalid", "bucket": "legal-documents",
                    "authority": "storage-staging", "principal": "verifier_service",
                    "credential_id": "sb-cred", "writer_principals": ["storage_writer"]},
        "reservation": {"writer_uri": "mongodb://writer.invalid", "reader_uri": "mongodb://reader.invalid",
                        "database_name": "law_assistant"},
    }
    for key, value in overrides.items():
        if value is None:
            config.pop(key, None)
        elif isinstance(value, dict) and isinstance(config.get(key), dict):
            config[key].update(value)
        else:
            config[key] = value
    return config


@pytest.fixture
def config_file(tmp_path):
    def write(config):
        path = tmp_path / "operator-config.json"
        path.write_text(json.dumps(config), encoding="utf8")
        return path
    return write


def test_bootstrap_builds_for_every_provider(config_file):
    path = config_file(_config())
    bootstrap = g4p_bootstrap.build_bootstrap(path)
    assert callable(bootstrap)


def test_bootstrap_refuses_a_missing_config(tmp_path):
    with pytest.raises(g4p_bootstrap.HarnessError):
        g4p_bootstrap.build_bootstrap(tmp_path / "absent.json")


def test_bootstrap_refuses_a_malformed_config(tmp_path):
    path = tmp_path / "operator-config.json"
    path.write_text("{not json", encoding="utf8")
    with pytest.raises(g4p_bootstrap.HarnessError):
        g4p_bootstrap.build_bootstrap(path)


def test_bootstrap_refuses_an_oversized_config(tmp_path):
    path = tmp_path / "operator-config.json"
    path.write_text(json.dumps({"pad": "x" * (g4p_bootstrap.MAX_CONFIG_BYTES + 10)}),
                    encoding="utf8")
    with pytest.raises(g4p_bootstrap.HarnessError):
        g4p_bootstrap.build_bootstrap(path)


@pytest.mark.parametrize("section", ["mongo", "neo4j", "pinecone", "storage", "reservation"])
def test_bootstrap_refuses_a_missing_section(config_file, section):
    path = config_file(_config(**{section: None}))
    with pytest.raises(g4p_bootstrap.HarnessError):
        g4p_bootstrap.build_bootstrap(path)


def test_bootstrap_refuses_an_empty_writer_principal_list(config_file):
    path = config_file(_config(mongo={"writer_principals": []}))
    with pytest.raises(g4p_bootstrap.HarnessError):
        g4p_bootstrap.build_bootstrap(path)


def test_bootstrap_builds_the_expected_targets(config_file):
    path = config_file(_config())
    mongo_target, graph_target, index_target, storage_target = \
        g4p_bootstrap._build_targets(json.loads(path.read_text(encoding="utf8")))
    assert mongo_target.resource.provider == "mongo"
    assert mongo_target.principal == "admin:verifier_reader"
    assert graph_target.resource.provider == "neo4j"
    assert graph_target.enforcement == "ENFORCED"
    assert graph_target.serving_resource.name == "active"
    assert index_target.resource.name == "law-staging"
    assert index_target.serving_resource.name == "law-serving"
    assert index_target.dimension == 384
    assert storage_target.resource.provider == "storage"
    assert storage_target.bucket == "legal-documents"


def test_neo4j_target_carries_the_unenforced_marker_when_the_operator_omits_it(config_file):
    path = config_file(_config(neo4j={"enforcement": ""}))
    _, graph_target, _, _ = g4p_bootstrap._build_targets(json.loads(path.read_text(encoding="utf8")))
    # The adapter refuses to attest unless enforcement == "ENFORCED" (finding F1).
    assert graph_target.enforcement != "ENFORCED"


def test_shared_reservation_credentials_are_rejected():
    with pytest.raises(Exception) as excinfo:
        g4p_bootstrap.reservation_store.assert_distinct_credentials(
            writer_uri="mongodb://same.invalid", reader_uri="mongodb://same.invalid")
    assert "SHARED_RESERVATION_CREDENTIAL_REJECTED" in str(excinfo.value)


def test_distinct_reservation_credentials_are_accepted():
    g4p_bootstrap.reservation_store.assert_distinct_credentials(
        writer_uri="mongodb://writer.invalid", reader_uri="mongodb://reader.invalid")


def test_runner_rejects_a_bootstrap_that_is_missing(monkeypatch):
    import runner
    for key in runner.SHARED_CREDENTIALS:
        monkeypatch.delenv(key, raising=False)
    result = runner.run_candidate(reservation_ref="ticket-1")
    assert result["status"] == "BLOCKED"
    assert "TRUSTED_ADAPTER_MISSING" in result["reason_codes"]


def test_runner_rejects_shared_credential_environment(monkeypatch, config_file):
    import runner
    monkeypatch.setenv("PINECONE_API_KEY", "leaked")
    result = runner.run_candidate(reservation_ref="ticket-1")
    assert result["status"] == "BLOCKED"
    assert "SHARED_CREDENTIAL_ENV_REJECTED" in result["reason_codes"]
