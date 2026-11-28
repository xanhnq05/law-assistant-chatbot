#!/usr/bin/env python3
"""TASK07G4N - real-LLM E2E evaluation harness for the frozen Golden 13.

Design rules (from the task brief):
  * Uses the REAL service pipeline (B1-B8) over HTTP `POST /api/chat`.
  * Never injects Golden expected evidence / answers / labels into the request.
  * One official evaluation pass per case (all defined conversation turns).
  * Bounded retries ONLY for transient failures (timeout / 5xx / connection).
  * Per-case checkpoint files so an interrupted run can resume without
    re-running completed cases.
  * Relative / configurable paths; no hardcoded absolute drive letters.
  * No secrets are written to any artifact.

Usage:
  python evaluation/scripts/g4n/evaluate_golden_13.py \
      --url http://127.0.0.1:8103 \
      --out-dir codex_reports/artifacts/g4n/run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
DEFAULT_FREEZE = REPO / "evaluation" / "golden" / "v1" / "07K4_GOLDEN_13_FREEZE.json"
DEFAULT_OUT = REPO / "codex_reports" / "artifacts" / "g4n" / "run"

# Transient failures that justify a bounded retry.
TRANSIENT_MARKERS = (
    "timeout",
    "timed out",
    "connection aborted",
    "connection reset",
    "remote end closed",
    "incomplete read",
    "temporarily unavailable",
    "rate limit",
    "429",
    "502",
    "503",
    "504",
)

MAX_ATTEMPTS = 3
BACKOFF_BASE_S = 4.0


# ============================================================
# HTTP client
# ============================================================
@dataclass
class HttpResult:
    ok: bool
    status: int
    body: dict[str, Any] | None
    error: str
    latency_ms: int
    attempts: int = 1


def post_chat(
    endpoint: str,
    payload: dict[str, Any],
    *,
    timeout: float = 300.0,
    max_attempts: int = MAX_ATTEMPTS,
) -> HttpResult:
    """POST to the live service, retrying only transient failures."""
    last_error = ""
    last_status = 0
    for attempt in range(1, max_attempts + 1):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                latency = int((time.perf_counter() - started) * 1000)
                return HttpResult(True, resp.status, body, "", latency, attempt)
        except urllib.error.HTTPError as exc:
            last_status = exc.code
            detail = exc.read().decode("utf-8", "replace")[:500]
            last_error = f"HTTP {exc.code}: {detail}"
            latency = int((time.perf_counter() - started) * 1000)
            if exc.code < 500 and exc.code != 429:
                return HttpResult(False, exc.code, None, last_error, latency, attempt)
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
            latency = int((time.perf_counter() - started) * 1000)
        if attempt < max_attempts:
            low = last_error.lower()
            if not any(m in low for m in TRANSIENT_MARKERS):
                break
            time.sleep(BACKOFF_BASE_S * attempt + random.uniform(0, 1.5))
    return HttpResult(False, last_status, None, last_error, latency if "latency" in dir() else 0,
                      min(max_attempts, max(1, attempt)))


# ============================================================
# Turn plan
# ============================================================
@dataclass
class TurnPlan:
    """One evaluation turn.

    `history` is what the harness actually sends. It is built ONLY from
    Golden's declared prior turns plus the REAL previous answer of this run
    (never from Golden expected answers).
    """

    index: int
    question: str
    declared_history: list[dict[str, str]]
    kind: str  # "primary" | "multi_turn"
    history: list[dict[str, str]] = field(default_factory=list)


def build_turn_plan(case: dict[str, Any]) -> list[TurnPlan]:
    """Build the turn plan for a case.

    A case with a non-empty `history` is treated as multi-turn: the declared
    history seeds the session, and the current `query` is the follow-up turn.
    The Golden dataset defines exactly one current query per case, so a
    multi-turn case produces exactly one evaluated turn whose history is the
    declared prior conversation.
    """
    history = list(case.get("history") or [])
    declared = [{"role": str(h.get("role", "")), "content": str(h.get("content", ""))} for h in history]
    return [
        TurnPlan(
            index=1,
            question=str(case.get("query") or ""),
            declared_history=declared,
            kind="multi_turn" if declared else "primary",
            history=list(declared),
        )
    ]


# ============================================================
# Checkpointing
# ============================================================
def case_checkpoint_path(out_dir: Path, case_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", case_id)
    return out_dir / "cases" / f"{safe}.json"


def load_checkpoint(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_checkpoint(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ============================================================
# Runner
# ============================================================
def run_case(
    case: dict[str, Any],
    *,
    endpoint: str,
    out_dir: Path,
    run_id: str,
    timeout: float,
    top_k: int,
    resume: bool,
) -> dict[str, Any]:
    case_id = str(case.get("case_id"))
    ckpt_path = case_checkpoint_path(out_dir, case_id)

    if resume:
        existing = load_checkpoint(ckpt_path)
        if existing and existing.get("status") == "completed":
            existing["resumed"] = True
            return existing

    turns_plan = build_turn_plan(case)
    session_id = f"g4n-{run_id}-{case_id}"
    turns: list[dict[str, Any]] = []

    for plan in turns_plan:
        payload = {
            "question": plan.question,
            "top_k": top_k,
            "verify": True,
            "generate_followups": True,
            "session_id": session_id,
        }
        if plan.history:
            payload["history"] = plan.history

        result = post_chat(endpoint, payload, timeout=timeout)
        turn: dict[str, Any] = {
            "turn_index": plan.index,
            "kind": plan.kind,
            "question_sent": plan.question,
            "history_sent": plan.history,
            "session_id": session_id,
            "http_ok": result.ok,
            "http_status": result.status,
            "http_error": result.error,
            "latency_ms": result.latency_ms,
            "attempts": result.attempts,
        }
        if result.ok and result.body:
            turn["response"] = result.body
        turns.append(turn)

        if not result.ok:
            # A failed turn ends this case: retrying later would exceed the
            # "one official pass per case" budget for a non-transient fault.
            break

        # Feed the REAL previous answer into the next turn's history.
        if plan.index < len(turns_plan):
            answer = str((result.body or {}).get("answer") or "")
            turns_plan[plan.index].history = list(plan.history) + [
                {"role": "assistant", "content": answer}
            ]

    record = {
        "case_id": case_id,
        "run_id": run_id,
        "status": "completed" if turns and turns[-1].get("http_ok") else "failed",
        "turns": turns,
        "golden_query": case.get("query"),
        "golden_history": case.get("history") or [],
    }
    write_checkpoint(ckpt_path, record)
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.getenv("G4N_RAG_URL", "http://127.0.0.1:8103"))
    parser.add_argument("--freeze", default=str(DEFAULT_FREEZE))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT))
    parser.add_argument("--run-id", default="g4n")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--only", default="", help="comma-separated case ids to run")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    freeze_path = Path(args.freeze)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    data = json.loads(freeze_path.read_text(encoding="utf-8"))
    cases = data["cases"]
    only = {c.strip() for c in args.only.split(",") if c.strip()}
    if only:
        cases = [c for c in cases if str(c.get("case_id")) in only]

    endpoint = args.url.rstrip("/") + "/api/chat"
    run_id = args.run_id

    print(f"[g4n] run_id={run_id} endpoint={endpoint} cases={len(cases)}", flush=True)
    started = time.time()
    results: list[dict[str, Any]] = []
    for i, case in enumerate(cases, 1):
        cid = str(case.get("case_id"))
        t0 = time.perf_counter()
        rec = run_case(
            case,
            endpoint=endpoint,
            out_dir=out_dir,
            run_id=run_id,
            timeout=args.timeout,
            top_k=args.top_k,
            resume=args.resume,
        )
        dt = time.perf_counter() - t0
        results.append(rec)
        status = rec.get("status")
        lat = rec.get("turns", [{}])[0].get("latency_ms") if rec.get("turns") else None
        print(f"[g4n] {i}/{len(cases)} {cid} status={status} wall={dt:.1f}s api_latency_ms={lat}", flush=True)

    manifest = {
        "run_id": run_id,
        "endpoint": endpoint,
        "started_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "finished_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "wall_seconds": round(time.time() - started, 2),
        "freeze_file": str(freeze_path),
        "freeze_sha256": sha256_file(freeze_path),
        "dataset_id": data.get("freeze_version"),
        "label_version": data.get("label_version"),
        "case_ids": [str(c.get("case_id")) for c in cases],
        "top_k": args.top_k,
        "verify": True,
        "generate_followups": True,
        "timeout_s": args.timeout,
        "max_attempts_per_turn": MAX_ATTEMPTS,
        "results": [
            {
                "case_id": r.get("case_id"),
                "status": r.get("status"),
                "turns": len(r.get("turns") or []),
                "http_status": (r.get("turns") or [{}])[0].get("http_status"),
                "latency_ms": (r.get("turns") or [{}])[0].get("latency_ms"),
            }
            for r in results
        ],
    }
    manifest_path = out_dir / "run_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[g4n] wrote {manifest_path}", flush=True)
    ok = sum(1 for r in results if r.get("status") == "completed")
    print(f"[g4n] completed {ok}/{len(results)} cases", flush=True)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
