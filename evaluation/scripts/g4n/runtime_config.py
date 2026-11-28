#!/usr/bin/env python3
"""TASK07G4N - read backend/.env and emit a REDACTED runtime configuration manifest.

Never prints or stores secret values. Only reports presence + length + a
non-secret fingerprint so the report can prove which configuration was used.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]

SECRET_PATTERNS = (
    re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|URI|DSN|CONNECTION)", re.I),
)

# Values that are safe to echo verbatim even though their name looks secret-ish.
SAFE_NAMES = {"MONGODB_DB_NAME", "PINECONE_INDEX_NAME", "PINECONE_NAMESPACE"}


def classify(name: str, value: str) -> dict:
    if name in SAFE_NAMES:
        return {"value": value, "redacted": False}
    if any(p.search(name) for p in SECRET_PATTERNS) and value:
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
        return {"value": f"<redacted len={len(value)} sha256[:12]={digest}>", "redacted": True}
    return {"value": value, "redacted": False}


def main() -> int:
    env_path = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "backend" / ".env"
    dest = Path(sys.argv[2]) if len(sys.argv) > 2 else (
        REPO / "codex_reports" / "artifacts" / "g4n" / "runtime_config_redacted.json"
    )
    entries: dict[str, dict] = {}
    for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip()
        value = value.strip().strip('"').strip("'")
        if not name:
            continue
        entries[name] = classify(name, value)

    # Effective runtime overrides applied by scripts/g4n/run_rag_service.sh
    runtime_overrides = {
        "PUBLICATION_CATALOG_ENABLED": "false",
        "RERANKER_ENABLED": "false",
        "VERIFIER_LLM_ENABLED": "true",
        "FOLLOWUP_ENABLED": "true",
        "MONGODB_DB_NAME": "rag_memory_g4n_eval",
        "LOG_LEVEL": "INFO",
    }
    for k, v in runtime_overrides.items():
        entries[k] = {"value": v, "redacted": False, "source": "docker-run-override"}

    out = {
        "source_env_file": str(env_path.relative_to(REPO)) if env_path.is_relative_to(REPO) else str(env_path),
        "variables": dict(sorted(entries.items())),
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {dest} ({len(entries)} variables)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
