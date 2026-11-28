"""Run the frozen G4R case set against the actual loopback RAG API."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


HTTP = build_opener(ProxyHandler({}), NoRedirect)
TRANSIENT = {429, 502, 503, 504}
SENSITIVE_KEYS = re.compile(
    r"(?i)^(?:auth(?:orization)?|(?:access|refresh|id|bearer)_?token|jwt|"
    r"set_cookie|cookies?|password|passwd|secret|[a-z0-9]+_secret|api_?key|[a-z0-9]+_api_key|"
    r"[a-z0-9_]*(?:signing_key|private_key|signed_url|connection_string|mongo_uri))$"
)
SIGNED_URL = re.compile(r"https?://[^\s<>\"']*(?:/object/sign/|[?&](?:token|sig|signature|x-amz-signature|x-goog-signature)=)[^\s<>\"']*", re.I)
ANY_USERINFO = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/@\"']+@", re.I)
SUPABASE_KEYS = re.compile(r"\bsb_secret_[A-Za-z0-9_-]+\b")


def scrub(value, redact_text):
    if isinstance(value, dict):
        return {key: "[REDACTED]" if SENSITIVE_KEYS.fullmatch(str(key).replace("-", "_"))
                else scrub(child, redact_text) for key, child in value.items() if key != "sessions"}
    if isinstance(value, list):
        return [scrub(child, redact_text) for child in value]
    if isinstance(value, str):
        value = SIGNED_URL.sub("[REDACTED_SIGNED_URL]", value)
        value = ANY_USERINFO.sub("[REDACTED_URI_USERINFO]", value)
        return SUPABASE_KEYS.sub("[REDACTED]", redact_text(value))
    return value


def post(endpoint, payload, timeout):
    started = time.perf_counter()
    request = Request(endpoint, method="POST", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json; charset=utf-8"})
    record = {"session_id": payload.get("session_id")}
    body = None
    try:
        with HTTP.open(request, timeout=timeout) as response:
            record["http_status"] = response.status
            body = json.load(response)
    except HTTPError as exc:
        record["http_status"] = exc.code
        exc.close()
    except (URLError, TimeoutError, ConnectionError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        record["error_type"] = type(reason).__name__
    record["latency_ms"] = round((time.perf_counter() - started) * 1000)
    record["transient"] = record.get("http_status") in TRANSIENT or record.get("error_type") in {
        "TimeoutError", "ConnectionResetError", "ConnectionAbortedError",
    }
    return record, body


def inspect_response(status, body):
    if status != 200 or not isinstance(body, dict):
        return {"accepted": False, "reason": "http_or_body_invalid"}
    debug, verification = body.get("debug"), body.get("verification")
    if (not isinstance(body.get("answer"), str) or not body["answer"].strip()
            or not all(isinstance(body.get(key), list) and all(isinstance(v, dict) for v in body[key])
                       for key in ("sources", "followups"))
            or not isinstance(debug, dict) or not isinstance(verification, dict)):
        return {"accepted": False, "reason": "chat_schema_invalid"}
    if debug.get("session_id") != "":
        return {"accepted": False, "reason": "stateless_session_not_confirmed"}
    issues = verification.get("issues")
    if (verification.get("status") not in {"pass", "warn", "fail"}
            or not isinstance(issues, list) or not all(isinstance(issue, str) for issue in issues)
            or "verification_disabled" in issues):
        return {"accepted": False, "reason": "b7_verification_not_observed"}
    metadata = debug.get("llm_usage")
    usage = metadata.get("by_step") if isinstance(metadata, dict) else None
    if not isinstance(usage, dict) or any(not isinstance(calls, list) or not all(isinstance(call, dict) for call in calls)
                                         for calls in usage.values()):
        return {"accepted": False, "reason": "llm_usage_invalid"}
    count = {step: len(calls) for step, calls in usage.items()}
    context = debug.get("legal_context")
    stats = context.get("stats") if isinstance(context, dict) else None
    receipt = stats.get("b6_admission") if isinstance(stats, dict) else None
    if not isinstance(receipt, dict):
        return {"accepted": False, "reason": "b6_admission_receipt_invalid", "llm_calls": count}
    b6_calls = count.get("B6", 0)
    invoked = receipt.get("invoked") is True
    if invoked and not b6_calls:
        return {"accepted": False, "reason": "b6_attempted_without_provider_receipt", "llm_calls": count}
    if b6_calls and not invoked:
        return {"accepted": False, "reason": "b6_usage_without_admission_receipt", "llm_calls": count}
    fallback = not invoked and not b6_calls and bool(receipt.get("no_context_reasons"))
    if not b6_calls and not fallback:
        return {"accepted": False, "reason": "answer_without_generation_or_fallback_evidence", "llm_calls": count}
    return {"accepted": True, "reason": "observed_no_context_fallback" if fallback else "observed_b6_generation",
            "stateless_isolation_observed": True, "llm_calls": count,
            "b7_rule_result_observed": True, "b7_judge_receipt_observed": bool(count.get("B7")),
            "b8_receipt_observed": bool(count.get("B8"))}


def resume_manifest(path, settings, load):
    if path.exists():
        previous = load(path)
        if not isinstance(previous, dict) or not isinstance(previous.get("settings"), dict):
            raise RuntimeError("Previous manifest preserved. Use a new output directory for this resumed run.")
        if previous["settings"] != settings:
            raise RuntimeError("Existing checkpoint was created under different settings")
        return previous
    return {"settings": settings, "run_id": f"g4r-{settings['phase'].lower()}-{uuid4().hex[:12]}",
            "started_at_utc": datetime.now(timezone.utc).isoformat(), "results": {}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--phase", required=True, choices=["BEFORE", "AFTER"])
    parser.add_argument("--base", default="http://127.0.0.1:8003")
    parser.add_argument("--chat-path", choices=["/api/chat", "/rag/api/chat"], default="/api/chat")
    parser.add_argument("--smoke-record", required=True, type=Path)
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    url = urlsplit(args.base)
    if url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1", "::1") or url.username or url.query or url.fragment or url.path not in ("", "/"):
        parser.error("Evaluation must stay on a local loopback HTTP endpoint")
    sys.path.insert(0, str(args.repo / "evaluation/scripts/g4n"))
    sys.path.insert(0, str(args.repo / "evaluation/golden/scripts"))
    sys.path.insert(0, str(args.repo / "backend/services/rag-service"))
    from evaluate_golden_13 import build_turn_plan, case_checkpoint_path, load_checkpoint, write_checkpoint
    from verify_v2 import FROZEN, verify
    from app.core.redaction import redact

    directory = args.repo / "evaluation/golden/v2"
    verify(directory)
    smoke = json.loads(args.smoke_record.read_bytes())
    smoke_check = inspect_response(smoke.get("http_status"), smoke.get("response"))
    if (not smoke_check.get("accepted") or not all(smoke_check["llm_calls"].get(step) for step in ("B6", "B7", "B8"))
            or smoke.get("request", {}).get("session_id") or smoke.get("request", {}).get("top_k") != args.top_k):
        raise RuntimeError("A successful stateless smoke with observed B6, B7 and B8 provider calls is required")
    config = {"transport": "gateway_rag" if args.chat_path.startswith("/rag/") else "direct_rag",
              "memory": "stateless_explicit_history", "smoke_sha256": hashlib.sha256(args.smoke_record.read_bytes()).hexdigest()}
    frozen_bytes = (directory / FROZEN).read_bytes()
    data = json.loads(frozen_bytes)
    endpoint = args.base.rstrip("/") + args.chat_path
    args.out.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out / "run_manifest.json"
    settings = {"phase": args.phase, "dataset_id": data["dataset_id"], "freeze_sha256": hashlib.sha256(frozen_bytes).hexdigest(),
                "runtime": config, "endpoint": endpoint, "top_k": args.top_k, "verify": True,
                "generate_followups": True, "timeout_seconds": args.timeout}
    manifest = resume_manifest(manifest_path, settings, load_checkpoint)
    write_checkpoint(manifest_path, manifest)
    for index, case in enumerate(data["cases"], 1):
        cid = case["case_id"]
        path = case_checkpoint_path(args.out, cid)
        result = load_checkpoint(path)
        if path.exists() and not result:
            raise RuntimeError("Existing case checkpoint cannot be read safely")
        if not result:
            plan, = build_turn_plan(case)
            attempts = []
            body = None
            for number in range(1, 4):
                payload = {"question": plan.question, "history": plan.history,
                           "top_k": args.top_k, "verify": True, "generate_followups": True}
                record, body = post(endpoint, payload, args.timeout)
                attempts.append({**record, "attempt": number})
                if body is not None or not record["transient"] or number == 3:
                    break
                time.sleep(number * 5)
            newest = attempts[-1]
            observation = inspect_response(newest.get("http_status"), body)
            turn = {"question_sent": plan.question, "history_sent": plan.history, "turn_index": plan.index,
                    "session_id": None, "http_ok": newest.get("http_status") == 200, "http_status": newest.get("http_status", 0),
                    "latency_ms": newest["latency_ms"], "attempts": len(attempts), "attempt_log": attempts,
                    "observation": observation}
            if isinstance(body, dict):
                turn["response"] = scrub(body, redact)
            result = {"case_id": cid, "run_id": manifest["run_id"],
                      "status": "completed" if observation["accepted"] else "infrastructure_blocked", "turns": [turn]}
            write_checkpoint(path, result)
        else:
            if result.get("run_id") != manifest["run_id"] or result.get("case_id") != cid:
                raise RuntimeError("Case checkpoint belongs to a different run")
        manifest["results"][cid] = result["status"]
        write_checkpoint(manifest_path, manifest)
        print(f"{args.phase} {index}/{len(data['cases'])} {cid} {result['status']}", flush=True)
    manifest["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    write_checkpoint(manifest_path, manifest)
    return int(any(s != "completed" for s in manifest["results"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
