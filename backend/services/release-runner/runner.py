"""Entrypoint for the independent verifier. Trusted code supplies the adapter factory."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys

READER_FILE = "VERIFIER_READER_CREDENTIALS_FILE"
SHARED_CREDENTIALS = frozenset({
    "MONGODB_URI", "MONGODB_USERNAME", "MONGODB_PASSWORD",
    "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "PINECONE_API_KEY",
    "SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_URL",
    "GROQ_API_KEY", "OPENAI_API_KEY", "LANGSMITH_API_KEY"
})


def blocked(*reasons):
    result = {"status": "BLOCKED", "candidate_state": None, "release_id": None,
              "evidence": {}, "reason_codes": list(reasons), "stopped_at": "runner_preflight"}
    body = json.dumps(result, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {**result, "checksum_sha256": hashlib.sha256(body).hexdigest()}


def reader_file():
    configured = os.environ.get(READER_FILE)
    if not configured or not Path(configured).is_absolute():
        return None
    try:
        path = Path(configured).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    if path.is_file() and not path.name.casefold().startswith(".env"):
        return path
    return None


def embedding_configured():
    snapshot = Path(os.environ.get("REVISION_PREVIEW_EMBEDDING_SNAPSHOT", ""))
    digest = os.environ.get("REVISION_PREVIEW_EMBEDDING_ARTIFACT_SHA256", "")
    return (snapshot.is_absolute() and snapshot.is_dir()
            and bool(re.fullmatch(r"[0-9a-f]{40}", snapshot.name) and re.fullmatch(r"[0-9a-f]{64}", digest)))


def load_contracts():
    # Python isolated mode ignores PYTHONPATH. Resolve only this image's source layout.
    services = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(services), str(services / "rag-service")]
    os.environ.update(PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
    from release_verifier import ReleaseVerifier
    return ReleaseVerifier


def run_candidate(manifest_json=None, receipt_json=None, *, reservation_ref=None, bootstrap=None):
    """bootstrap(reader_file) is supplied by a trusted Python harness, never by candidate input."""
    if any(os.environ.get(key) for key in SHARED_CREDENTIALS):
        return blocked("SHARED_CREDENTIAL_ENV_REJECTED")
    credentials = reader_file()
    reasons = []
    if credentials is None:
        reasons.append("READER_CREDENTIALS_MISSING")
    if not isinstance(reservation_ref, str) or not reservation_ref.strip():
        reasons.append("RESERVATION_MISSING")
    if bootstrap is None:
        reasons.append("TRUSTED_ADAPTER_MISSING")
    if not embedding_configured():
        reasons.append("MODEL_IDENTITY_UNVERIFIED")
    if reasons:
        return blocked(*reasons)

    verifier_type = load_contracts()
    try:
        verifier = bootstrap(credentials)
    except Exception:
        return blocked("TRUSTED_ADAPTER_UNAVAILABLE")
    if not isinstance(verifier, verifier_type):
        return blocked("TRUSTED_ADAPTER_MISSING")
    return verifier.verify_candidate(manifest_json, receipt_json, reservation_ref=reservation_ref)


def main():
    result = run_candidate()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
