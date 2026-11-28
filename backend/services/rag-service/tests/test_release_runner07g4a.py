"""Exercise the independent runner against its internal G3X/G3Y fixture."""
import importlib.util
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_revision_preview07g3s import produced, probe
from test_release_verifier07g3x import candidate


@pytest.fixture
def runner(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[2] / "release-runner" / "runner.py"
    spec = importlib.util.spec_from_file_location("release_runner_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for key in module.SHARED_CREDENTIALS | {module.READER_FILE}:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("sys.path", sys.path.copy())
    mount = tmp_path / "reader-config"
    mount.write_text("synthetic test configuration only", encoding="utf8")
    return module, mount


def test_default_runner_blocks_before_bootstrap(runner):
    module, _ = runner
    result = module.run_candidate(bootstrap=lambda _: pytest.fail("unexpected adapter bootstrap"))
    assert result["status"] == "BLOCKED"
    assert {"READER_CREDENTIALS_MISSING", "RESERVATION_MISSING"} <= set(result["reason_codes"])


@pytest.mark.parametrize("fault,reason", [
    ("valid", None),
    ("shared_writer_env", "SHARED_CREDENTIAL_ENV_REJECTED"),
    ("shared_env_file", "READER_CREDENTIALS_MISSING"),
    ("writer_principal", "READ_ONLY_ACCESS_UNVERIFIED"),
    ("missing_scope", "RESERVATION_MISSING"),
    ("missing_snapshot", "MODEL_IDENTITY_UNVERIFIED"),
])
def test_configured_runner_uses_only_trusted_reader(runner, candidate, probe, monkeypatch, fault, reason):
    module, mount = runner
    bootstraps = []

    def exercise(verifier, proof, tickets, manifest, receipt, ref):
        monkeypatch.setenv(module.READER_FILE, str(mount))
        if fault == "shared_writer_env":
            monkeypatch.setenv("PINECONE_API_KEY", "synthetic-writer-value")
        elif fault == "shared_env_file":
            shared_file = mount.with_name(".env")
            shared_file.write_text("synthetic", encoding="utf8")
            monkeypatch.setenv(module.READER_FILE, str(shared_file))
        elif fault == "writer_principal":
            actual = replace(proof.binding, readers=tuple(replace(r, principal="writer") for r in proof.binding.readers))
            access = replace(verifier.access, observe=lambda _: actual, review=lambda _: replace(proof, binding=actual))
            verifier = replace(verifier, access=access)
        elif fault == "missing_scope":
            tickets[ref] = replace(tickets[ref], scope=None)
        elif fault == "missing_snapshot":
            monkeypatch.delenv("REVISION_PREVIEW_EMBEDDING_SNAPSHOT")

        def bootstrap(path):
            assert path == mount.resolve()
            bootstraps.append(path)
            return verifier

        def execute(manifest_json, receipt_json, *, reservation_ref):
            return module.run_candidate(manifest_json, receipt_json, reservation_ref=reservation_ref, bootstrap=bootstrap)

        return SimpleNamespace(verify_candidate=execute), manifest, receipt, ref

    result = candidate().run(trust_case=exercise)
    if fault == "valid":
        assert result["status"] == "PASS" and result["candidate_state"] == "VERIFIED_CANDIDATE"
        assert result["evidence"]["quotation"]["admitted"] == 3
    else:
        assert result["status"] == "BLOCKED" and result["reason_codes"] == [reason]
        assert not probe.calls
    assert len(bootstraps) == int(fault in {"valid", "writer_principal", "missing_scope"})
