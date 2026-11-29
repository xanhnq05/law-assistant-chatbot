"""Reusable Paired B7 OFF / B7 ON Evaluation Framework (TASK08D4 & Future 60-Case Benchmarks).

Design invariants:
- Zero hardcoded case IDs or expected answers in this runner.
- Supports configurable dataset path, case ID filter, group/category filter, limit, and run ID.
- Supports modes: `off`, `on`, `paired` (exact same B6 answer + admitted receipt for OFF and ON),
  and `replay-snapshots` (re-evaluate saved typed B6 snapshots without calling B1-B6).
- Checkpointed resume (`--resume`): skips already-completed cases without re-calling Groq; records
  unrun cases cleanly as `NOT_RUN` if halted by HTTP 429 or hard Groq request budget.
- Per-model sequential evaluation-only TPM pacing (never inside production RAG code); zero retries
  on HTTP 429; tracks actual Groq HTTP requests across ALL stages (B2, B6, B7, B8, failed calls).
- Emits machine-readable JSON, case-level CSV, aggregate metrics JSON, typed B6 snapshots,
  and a clean Markdown report.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import statistics
from time import monotonic, perf_counter, sleep
from typing import Any

from app.core.models import VerificationResult, VerificationStatus
from app.rag.claim_verification import step_verify_claims, verify_claims
from app.rag.engine import RagEngine
from app.rag.llm_usage import extract_usage, reset_usage, usage_scope, usage_snapshot
from app.rag.orchestrator import B5_MAX_EVIDENCE
from app.rag.provenance import attest_citations
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import build_legal_context, build_sources_from_legal_context
from app.rag.steps.embedding import build_embedding_text, step_embed_cleaned_query
from app.rag.steps.generator import step_generate_answer
from app.rag.steps.retrieval import step_retrieve_hybrid
from app.rag.verification_inputs import Evidence, Passage, VerificationInput, from_context


DEFAULT_TPM_WINDOW_S = 65.0
DEFAULT_TPM_CEILING_20B = 6200
DEFAULT_TPM_CEILING_120B = 6200
B8_ELIGIBLE_STATUSES = frozenset({'pass', 'disabled', 'skipped'})


def compute_b7_implementation_version() -> str:
    """Compute a deterministic fingerprint of the B7 runtime modules so --resume refuses mixed versions."""
    import app.rag.claim_verification as cv
    import app.rag.verification_inputs as vi
    import app.rag.verification_judge as vj
    import app.rag.verification_rules as vr

    h = sha256()
    for mod in (vi, vr, vj, cv):
        p = Path(mod.__file__).resolve()
        h.update(p.name.encode('utf-8'))
        h.update(b'\0')
        h.update(p.read_bytes())
        h.update(b'\0')
    return 'b7-impl-' + h.hexdigest()[:16]


def _sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _to_jsonable(obj: Any) -> Any:
    if hasattr(obj, 'model_dump'):
        return obj.model_dump()
    if hasattr(obj, '__dataclass_fields__'):
        return asdict(obj)
    if isinstance(obj, dict):
        return {k: _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(x) for x in obj]
    return obj


def _sanitize(obj: Any) -> Any:
    obj = _to_jsonable(obj)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(bad in kl for bad in ('api_key', 'authorization', 'cookie', 'secret', 'password', 'org_id', 'organization')):
                out[k] = '[REDACTED]'
            else:
                out[k] = _sanitize(v)
        return out
    if isinstance(obj, list):
        return [_sanitize(x) for x in obj]
    if isinstance(obj, tuple):
        return [_sanitize(x) for x in obj]
    if isinstance(obj, str):
        s = re.sub(r'gsk_[A-Za-z0-9]{16,}', '[REDACTED_GROQ_KEY]', obj)
        s = re.sub(r'org_[A-Za-z0-9]{12,}', '[REDACTED_ORG_ID]', s)
        return s
    return obj


class GlobalGroqBudgetPacer:
    """Shared actual-request budget counter and per-model sliding-window TPM pacer (eval-only)."""

    def __init__(
        self,
        max_requests: int = 40,
        window_s: float = DEFAULT_TPM_WINDOW_S,
        ceilings: dict[str, int] | None = None,
    ):
        self.max_requests = max_requests
        self.window_s = window_s
        self.ceilings = ceilings or {
            'openai/gpt-oss-20b': DEFAULT_TPM_CEILING_20B,
            'openai/gpt-oss-120b': DEFAULT_TPM_CEILING_120B,
        }
        self.total_requests = 0
        self.per_model_windows: dict[str, list[tuple[float, int]]] = {}
        self.provider_blocked = False
        self.blocker_detail: dict[str, Any] | None = None

    def _prune(self, model: str, now: float):
        cutoff = now - self.window_s
        win = self.per_model_windows.get(model, [])
        self.per_model_windows[model] = [(ts, tok) for ts, tok in win if ts > cutoff]

    def reserve_and_pace(self, model: str, messages: Any, completion_reserve: int) -> dict[str, Any]:
        if self.provider_blocked:
            raise RuntimeError(f'PROVIDER_BLOCKED: {self.blocker_detail}')
        if self.total_requests >= self.max_requests:
            raise RuntimeError(f'GROQ_REQUEST_BUDGET_REACHED ({self.max_requests})')

        ceiling = self.ceilings.get(model, 6200)
        chars = 0
        if isinstance(messages, (list, tuple)):
            for m in messages:
                if isinstance(m, dict):
                    chars += len(str(m.get('content', '')))
                else:
                    chars += len(str(getattr(m, 'content', m)))
        else:
            chars = len(str(messages))
        est_in = max(400, chars // 2)
        needed = min(ceiling - 100, est_in + min(completion_reserve, 2400))

        waited_s = 0.0
        now = monotonic()
        self._prune(model, now)
        while self.per_model_windows.get(model) and (
            sum(t for _, t in self.per_model_windows[model]) + needed > ceiling
        ):
            oldest = self.per_model_windows[model][0][0]
            wait_for = max(0.5, (oldest + self.window_s) - monotonic() + 0.5)
            print(
                f'  [pacing:{model}] window={sum(t for _, t in self.per_model_windows[model])} + est={needed} > {ceiling}; sleeping {wait_for:.1f}s ...',
                flush=True,
            )
            sleep(wait_for)
            waited_s += wait_for
            self._prune(model, monotonic())

        self.total_requests += 1
        return {
            'request_number': self.total_requests,
            'model': model,
            'pacing_wait_ms': round(waited_s * 1000.0, 2),
            'window_used_before_call': sum(t for _, t in self.per_model_windows.get(model, [])),
            'estimated_reservation': needed,
            'tpm_ceiling': ceiling,
        }

    def record_usage(self, model: str, total_tokens: int):
        self.per_model_windows.setdefault(model, []).append((monotonic(), max(1, int(total_tokens))))

    def mark_blocked(self, stage: str, model: str, status_code: Any, message: str):
        self.provider_blocked = True
        self.blocker_detail = {
            'stage': stage,
            'model': model,
            'status_code': status_code,
            'message': message[:300],
        }


class PacedStageClient:
    """Transparent observation + eval-only pacing wrapper around a RagEngine LLM client."""

    def __init__(self, inner: Any, stage: str, model: str, completion_reserve: int, pacer: GlobalGroqBudgetPacer):
        self._inner = inner
        self.stage = stage
        self.model = model
        self.completion_reserve = completion_reserve
        self.pacer = pacer
        self.events: list[dict[str, Any]] = []

    def reset_events(self):
        self.events = []

    def invoke(self, messages, *args, **kwargs):
        pacing = self.pacer.reserve_and_pace(self.model, messages, self.completion_reserve)
        t0 = perf_counter()
        serialized_msgs = []
        if isinstance(messages, (list, tuple)):
            for m in messages:
                if isinstance(m, dict):
                    serialized_msgs.append({'role': m.get('role'), 'content': str(m.get('content', ''))})
                else:
                    serialized_msgs.append({'role': getattr(m, 'type', type(m).__name__), 'content': str(getattr(m, 'content', m))})
        else:
            serialized_msgs.append({'role': 'raw', 'content': str(messages)})

        ev: dict[str, Any] = {
            'stage': self.stage,
            'request_number': pacing['request_number'],
            'model': self.model,
            'request_params': _sanitize({'response_format': kwargs.get('response_format')}) if self.stage == 'B7' else None,
            'pacing': pacing,
            'messages': serialized_msgs if self.stage == 'B7' else None,
            'raw_content': None,
            'usage': None,
            'latency_ms': None,
            'http_status': None,
            'error': None,
        }
        try:
            resp = self._inner.invoke(messages, *args, **kwargs)
            ev['latency_ms'] = round((perf_counter() - t0) * 1000.0, 2)
            ev['http_status'] = 200
            content = resp.get('content') if isinstance(resp, dict) else getattr(resp, 'content', None)
            ev['raw_content'] = content if self.stage == 'B7' else (str(content)[:400] if content is not None else None)
            usage, _ = extract_usage(resp)
            ev['usage'] = usage
            tot = int((usage or {}).get('total_tokens') or pacing['estimated_reservation'])
            self.pacer.record_usage(self.model, tot)
            self.events.append(ev)
            return resp
        except Exception as exc:
            ev['latency_ms'] = round((perf_counter() - t0) * 1000.0, 2)
            code = getattr(exc, 'status_code', None)
            ev['http_status'] = code
            ev['error'] = f'{type(exc).__name__}: {str(exc)[:300]}'
            if code == 429 or '429' in str(exc) or 'rate_limit' in str(exc).lower():
                self.pacer.mark_blocked(self.stage, self.model, code or 429, str(exc))
            self.events.append(ev)
            raise


def _load_cases(dataset_path: Path, case_ids: list[str] | None, groups: list[str] | None, limit: int | None) -> tuple[list[dict], dict]:
    raw = json.loads(dataset_path.read_bytes())
    cases = raw['cases'] if isinstance(raw, dict) and 'cases' in raw else raw
    meta = {
        'dataset_path': str(dataset_path),
        'dataset_sha256': _sha256_file(dataset_path),
        'dataset_id': raw.get('dataset_id') if isinstance(raw, dict) else dataset_path.stem,
        'total_in_dataset': len(cases),
    }
    if groups:
        gset = set(groups)
        cases = [c for c in cases if (c.get('group') or c.get('category')) in gset]
    if case_ids:
        by_id = {str(c.get('case_id') or c.get('id')): c for c in cases}
        cases = [by_id[cid] for cid in case_ids if cid in by_id]
    if limit is not None:
        cases = cases[:limit]
    return cases, meta


def _serialize_verification_input(req: VerificationInput) -> dict[str, Any]:
    return {
        'question': req.question,
        'answer': req.answer,
        'resolved_query': req.resolved_query,
        'confirmed_facts': list(req.confirmed_facts),
        'blocking_facts': list(req.blocking_facts),
        'as_of': req.as_of,
        'coverage': req.coverage,
        'receipt_known': req.receipt_known,
        'invalid_b6_citations': req.invalid_b6_citations,
        'vehicle_groups': list(req.vehicle_groups),
        'evidence': [
            {
                'index': ev.index,
                'evidence_id': ev.evidence_id,
                'document_id': ev.document_id,
                'document_number': ev.document_number,
                'applicability': ev.applicability,
                'provenance': ev.provenance,
                'revision': ev.revision,
                'amendments': list(ev.amendments),
                'role': ev.role,
                'related_conditions': list(ev.related_conditions),
                'passages': [asdict(p) for p in ev.passages],
            }
            for ev in req.evidence
        ],
    }


def _deserialize_verification_input(data: dict[str, Any]) -> VerificationInput:
    evs = tuple(
        Evidence(
            index=ev['index'],
            evidence_id=ev['evidence_id'],
            document_id=ev['document_id'],
            document_number=ev['document_number'],
            passages=tuple(Passage(**p) for p in ev['passages']),
            applicability=ev.get('applicability') or {},
            provenance=ev.get('provenance') or 'UNKNOWN',
            revision=ev.get('revision'),
            amendments=tuple(ev.get('amendments') or ()),
            role=ev.get('role'),
            related_conditions=tuple(ev.get('related_conditions') or ()),
        )
        for ev in data['evidence']
    )
    return VerificationInput(
        question=data['question'],
        answer=data['answer'],
        evidence=evs,
        resolved_query=data.get('resolved_query') or data['question'],
        confirmed_facts=tuple(data.get('confirmed_facts') or ()),
        blocking_facts=tuple(data.get('blocking_facts') or ()),
        as_of=data.get('as_of'),
        coverage=data.get('coverage') or {},
        receipt_known=data.get('receipt_known', True),
        invalid_b6_citations=data.get('invalid_b6_citations', False),
        vehicle_groups=tuple(data.get('vehicle_groups') or ()),
    )


def _disabled_branch(b6_answer: str, sources: list[dict]) -> dict[str, Any]:
    ver = VerificationResult(
        status=VerificationStatus.DISABLED,
        confidence=0.0,
        has_citation=False,
        citation_count=0,
        cites_valid_doc=False,
        context_grounded=False,
        issues=['verification_disabled'],
        llm_judge_used=False,
        llm_judge_reason=None,
        grounding_basis='disabled',
        grounded_reasons=[],
    )
    return {
        'mode': 'B7_OFF',
        'final_answer': b6_answer,
        'verification': ver.model_dump(),
        'withheld': False,
        'b7_calls': 0,
        'b7_det_ms': 0.0,
        'b7_judge_ms': 0.0,
        'b7_total_ms': 0.0,
        'b8_eligible': True,
        'sources_count': len(sources),
    }


def _run_b7_on_branch(req: VerificationInput, judge_client: PacedStageClient | None) -> dict[str, Any]:
    # Measure deterministic-only phase cleanly (zero Groq calls)
    t0_det = perf_counter()
    det_dec = verify_claims(req, None)
    b7_det_ms = round((perf_counter() - t0_det) * 1000.0, 2)

    if judge_client is not None:
        judge_client.reset_events()
    t0_on = perf_counter()
    with usage_scope('B7'):
        dec = verify_claims(req, judge_client)
    wall_ms = round((perf_counter() - t0_on) * 1000.0, 2)

    ev = judge_client.events[0] if (judge_client and judge_client.events) else None
    pacing_ms = ev['pacing']['pacing_wait_ms'] if ev else 0.0
    judge_ms = ev['latency_ms'] if ev else 0.0
    b7_total_ms = round(max(0.0, wall_ms - pacing_ms), 2)
    status_val = dec.verification.status.value
    b8_eligible = (status_val in B8_ELIGIBLE_STATUSES) and not dec.withheld

    return {
        'mode': 'B7_ON',
        'final_answer': dec.final_answer,
        'verification': dec.verification.model_dump(),
        'trace': dec.trace,
        'withheld': dec.withheld,
        'b7_calls': dec.trace.get('judge_calls', 0),
        'b7_det_ms': b7_det_ms,
        'b7_judge_ms': judge_ms,
        'b7_pacing_ms': pacing_ms,
        'b7_total_ms': b7_total_ms,
        'b8_eligible': b8_eligible,
        'provider_event': _sanitize(ev),
    }


def _write_outputs(out_dir: Path, manifest: dict, results: list[dict], assessments: dict[str, dict] | None = None):
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    completed = [r for r in results if r.get('run_status') == 'COMPLETED']
    not_run = [r for r in results if r.get('run_status') != 'COMPLETED']

    # Aggregate metrics (never conflate historical snapshot B1-B6 latency with fresh replay latency)
    b1_b6_ms = [r['timings']['b1_b6_ms'] for r in completed if r.get('timings', {}).get('b1_b6_ms') is not None]
    hist_b1_b6_ms = [
        r['timings']['historical_snapshot_b1_b6_ms']
        for r in completed
        if r.get('timings', {}).get('historical_snapshot_b1_b6_ms') is not None
    ]
    b7_det_ms = [r['b7_on']['b7_det_ms'] for r in completed if r.get('b7_on')]
    b7_judge_ms = [r['b7_on']['b7_judge_ms'] for r in completed if r.get('b7_on') and r['b7_on'].get('b7_calls', 0) > 0]
    b7_tot_ms = [r['b7_on']['b7_total_ms'] for r in completed if r.get('b7_on')]
    pacing_tot = sum(r.get('timings', {}).get('total_pacing_ms', 0.0) for r in completed)

    tok_by_stage = {'B2': 0, 'B6': 0, 'B7': 0}
    in_by_stage = {'B2': 0, 'B6': 0, 'B7': 0}
    out_by_stage = {'B2': 0, 'B6': 0, 'B7': 0}
    for r in completed:
        for st in ('B2', 'B6', 'B7'):
            for item in (r.get('usage_snapshot', {}).get('by_step', {}).get(st) or []):
                tok_by_stage[st] += int(item.get('total_tokens') or 0)
                in_by_stage[st] += int(item.get('input_tokens') or 0)
                out_by_stage[st] += int(item.get('output_tokens') or 0)

    def _stats(vals):
        if not vals:
            return {'count': 0, 'median': None, 'mean': None, 'max': None}
        return {
            'count': len(vals),
            'median': round(statistics.median(vals), 2),
            'mean': round(statistics.mean(vals), 2),
            'max': round(max(vals), 2),
        }

    # Separate all intentional WARN B8 skips from independently assessed useful WARN skips (Section 11).
    warn_b8_skipped = sum(
        1 for r in completed
        if (r.get('b7_on') or {}).get('verification', {}).get('status') == 'warn'
        and not (r.get('b7_on') or {}).get('b8_eligible')
    )
    assessed_map = assessments or {}
    any_independent = bool(assessed_map) or any(
        isinstance(r.get('independent_assessment'), dict) and 'useful' in r['independent_assessment']
        for r in completed
    )
    if any_independent:
        useful_warn_b8_skipped: int | None = 0
        for r in completed:
            if (r.get('b7_on') or {}).get('verification', {}).get('status') != 'warn':
                continue
            if (r.get('b7_on') or {}).get('b8_eligible'):
                continue
            ia = assessed_map.get(r['case_id']) or r.get('independent_assessment') or {}
            if ia.get('useful') is True:
                useful_warn_b8_skipped += 1
        useful_warn_note = 'computed_from_independent_assessments'
    else:
        useful_warn_b8_skipped = None
        useful_warn_note = 'requires_independent_assessment'

    agg = {
        'run_id': manifest['run_id'],
        'mode': manifest['mode'],
        'implementation_version': manifest.get('implementation_version'),
        'dataset_sha256': manifest['dataset']['dataset_sha256'],
        'completed_cases': len(completed),
        'not_run_cases': len(not_run),
        'session_groq_requests': manifest['session_groq_requests'],
        'cumulative_groq_requests': manifest['cumulative_groq_requests'],
        'actual_groq_requests': manifest['session_groq_requests'],
        'max_groq_requests': manifest['max_groq_requests'],
        'provider_blocked': manifest['provider_blocked'],
        'blocker_detail': manifest.get('blocker_detail'),
        'b7_status_counts': {
            st: sum(1 for r in completed if (r.get('b7_on') or {}).get('verification', {}).get('status') == st)
            for st in ('pass', 'warn', 'fail')
        },
        'b7_action_counts': {
            act: sum(1 for r in completed if (r.get('b7_on') or {}).get('trace', {}).get('action') == act)
            for act in ('RETAIN', 'DROP_SPAN', 'REPLACE_SPAN', 'SOURCE_ONLY', 'CLARIFY', 'WITHHOLD')
        },
        'b7_judge_calls_total': sum((r.get('b7_on') or {}).get('b7_calls', 0) for r in completed),
        'b8_eligible_off': sum(1 for r in completed if (r.get('b7_off') or {}).get('b8_eligible')),
        'b8_eligible_on': sum(1 for r in completed if (r.get('b7_on') or {}).get('b8_eligible')),
        'warn_b8_skipped': warn_b8_skipped,
        'useful_warn_b8_skipped': useful_warn_b8_skipped,
        'useful_warn_b8_skipped_note': useful_warn_note,
        'latency_ms': {
            'b1_b6': _stats(b1_b6_ms),
            'historical_snapshot_b1_b6': _stats(hist_b1_b6_ms),
            'b7_det': _stats(b7_det_ms),
            'b7_judge_when_called': _stats(b7_judge_ms),
            'b7_total': _stats(b7_tot_ms),
            'eval_pacing_total_ms': round(pacing_tot, 2),
        },
        'tokens_by_stage': {
            'input': in_by_stage,
            'output': out_by_stage,
            'total': tok_by_stage,
            'grand_total': sum(tok_by_stage.values()),
        },
    }
    (out_dir / 'aggregate_metrics.json').write_text(json.dumps(agg, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    # Case-level CSV
    csv_fields = [
        'case_id', 'group', 'run_status', 'b7_off_status', 'b7_on_status', 'b7_on_action',
        'b7_on_outcome_class', 'judge_status', 'judge_calls', 'material_claims', 'retained_claims',
        'replaced_claims', 'final_revalidation', 'b8_eligible_off', 'b8_eligible_on',
        'b1_b6_ms', 'b7_det_ms', 'b7_judge_ms', 'b7_total_ms', 'pacing_ms',
        'b2_tokens', 'b6_tokens', 'b7_tokens', 'answer_changed',
    ]
    with (out_dir / 'case_comparison.csv').open('w', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=csv_fields)
        w.writeheader()
        for r in results:
            on = r.get('b7_on') or {}
            off = r.get('b7_off') or {}
            tr = on.get('trace') or {}
            by_st = (r.get('usage_snapshot') or {}).get('by_step') or {}
            t_b2 = sum(int(x.get('total_tokens') or 0) for x in (by_st.get('B2') or []))
            t_b6 = sum(int(x.get('total_tokens') or 0) for x in (by_st.get('B6') or []))
            t_b7 = sum(int(x.get('total_tokens') or 0) for x in (by_st.get('B7') or []))
            w.writerow({
                'case_id': r['case_id'],
                'group': r.get('group', ''),
                'run_status': r.get('run_status'),
                'b7_off_status': (off.get('verification') or {}).get('status', ''),
                'b7_on_status': (on.get('verification') or {}).get('status', ''),
                'b7_on_action': tr.get('action', ''),
                'b7_on_outcome_class': tr.get('outcome_class', ''),
                'judge_status': tr.get('judge_status', ''),
                'judge_calls': on.get('b7_calls', 0),
                'material_claims': tr.get('material_claim_count', ''),
                'retained_claims': tr.get('retained_claim_count', ''),
                'replaced_claims': tr.get('replaced_claim_count', ''),
                'final_revalidation': tr.get('final_revalidation', ''),
                'b8_eligible_off': off.get('b8_eligible', ''),
                'b8_eligible_on': on.get('b8_eligible', ''),
                'b1_b6_ms': (r.get('timings') or {}).get('b1_b6_ms', ''),
                'b7_det_ms': on.get('b7_det_ms', ''),
                'b7_judge_ms': on.get('b7_judge_ms', ''),
                'b7_total_ms': on.get('b7_total_ms', ''),
                'pacing_ms': (r.get('timings') or {}).get('total_pacing_ms', ''),
                'b2_tokens': t_b2,
                'b6_tokens': t_b6,
                'b7_tokens': t_b7,
                'answer_changed': (off.get('final_answer') != on.get('final_answer')) if (off and on) else '',
            })

    # Markdown report
    md = [
        f"# Paired B7 OFF/ON Evaluation Run (`{manifest['run_id']}`)",
        "",
        f"- **Dataset:** `{manifest['dataset']['dataset_path']}` (`sha256={manifest['dataset']['dataset_sha256']}`)",
        f"- **Mode:** `{manifest['mode']}` | **Impl:** `{manifest.get('implementation_version', '-')}` | **Completed:** `{len(completed)}/{len(results)}` | **Session Groq Requests:** `{manifest['session_groq_requests']}/{manifest['max_groq_requests']}` | **Cumulative Groq Requests:** `{manifest['cumulative_groq_requests']}` | **Blocked:** `{manifest['provider_blocked']}`",
        "",
        "| Case | Run Status | B7 ON Status | Action | Judge Status | Claims (Ret/Mat) | Changed | B8 OFF→ON | B1-B6 ms | B7 ms | Judge ms | Tokens (B2/B6/B7) |",
        "|---|---|---|---|---|---:|---|---|---:|---:|---:|---|",
    ]
    for r in results:
        on = r.get('b7_on') or {}
        off = r.get('b7_off') or {}
        tr = on.get('trace') or {}
        by_st = (r.get('usage_snapshot') or {}).get('by_step') or {}
        t_b2 = sum(int(x.get('total_tokens') or 0) for x in (by_st.get('B2') or []))
        t_b6 = sum(int(x.get('total_tokens') or 0) for x in (by_st.get('B6') or []))
        t_b7 = sum(int(x.get('total_tokens') or 0) for x in (by_st.get('B7') or []))
        changed = (off.get('final_answer') != on.get('final_answer')) if (off and on) else None
        md.append(
            f"| `{r['case_id']}` | `{r['run_status']}` | `{(on.get('verification') or {}).get('status', '-')}` | "
            f"`{tr.get('action', '-')}` | `{tr.get('judge_status', '-')}` | "
            f"{tr.get('retained_claim_count', '-')}/{tr.get('material_claim_count', '-')} | `{changed}` | "
            f"{off.get('b8_eligible', '-')}→{on.get('b8_eligible', '-')} | "
            f"{(r.get('timings') or {}).get('b1_b6_ms', '-')} | {on.get('b7_total_ms', '-')} | {on.get('b7_judge_ms', '-')} | "
            f"{t_b2}/{t_b6}/{t_b7} |"
        )
    (out_dir / 'report.md').write_text('\n'.join(md) + '\n', encoding='utf-8')


def _validate_resume_compatibility(
    out_dir: Path,
    dataset_sha256: str,
    mode: str,
    impl_version: str,
    existing_case: dict | None = None,
) -> int:
    """Validate dataset hash, run mode, and implementation version before resuming; return prior cumulative requests."""
    prior_manifest_path = out_dir / 'manifest.json'
    prior_cumulative = 0
    if prior_manifest_path.exists():
        pm = json.loads(prior_manifest_path.read_bytes())
        pm_ds = (pm.get('dataset') or {}).get('dataset_sha256')
        pm_mode = pm.get('mode')
        pm_impl = pm.get('implementation_version')
        if pm_ds and pm_ds != dataset_sha256:
            raise ValueError(f'RESUME_INCOMPATIBLE_DATASET: existing={pm_ds} current={dataset_sha256}')
        if pm_mode and pm_mode != mode:
            raise ValueError(f'RESUME_INCOMPATIBLE_MODE: existing={pm_mode} current={mode}')
        if pm_impl != impl_version:
            raise ValueError(f'RESUME_INCOMPATIBLE_IMPL: existing={pm_impl} current={impl_version}')
        prior_cumulative = int(pm.get('cumulative_groq_requests', pm.get('actual_groq_requests', 0)) or 0)
    if existing_case is not None:
        c_ds = existing_case.get('dataset_sha256')
        c_mode = existing_case.get('run_mode')
        c_impl = existing_case.get('implementation_version')
        if c_ds and c_ds != dataset_sha256:
            raise ValueError(f"RESUME_INCOMPATIBLE_CASE_DATASET ({existing_case.get('case_id')}): {c_ds} != {dataset_sha256}")
        if c_mode and c_mode != mode:
            raise ValueError(f"RESUME_INCOMPATIBLE_CASE_MODE ({existing_case.get('case_id')}): {c_mode} != {mode}")
        if c_impl != impl_version:
            raise ValueError(f"RESUME_INCOMPATIBLE_CASE_IMPL ({existing_case.get('case_id')}): {c_impl} != {impl_version}")
    return prior_cumulative


def main():
    parser = argparse.ArgumentParser(description='Reusable Paired B7 OFF/ON Evaluation Runner')
    parser.add_argument('--dataset', type=Path, required=True, help='Path to Golden dataset JSON')
    parser.add_argument('--case-ids', nargs='*', default=None, help='Optional ordered case IDs to run')
    parser.add_argument('--groups', nargs='*', default=None, help='Optional group/category filter')
    parser.add_argument('--limit', type=int, default=None, help='Optional max number of cases')
    parser.add_argument('--mode', choices=('off', 'on', 'paired', 'replay-snapshots'), default='paired')
    parser.add_argument('--snapshots-dir', type=Path, default=None, help='Directory of saved *.snapshot.json for replay-snapshots mode')
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--run-id', type=str, default=None)
    parser.add_argument('--rubric-path', type=Path, default=None)
    parser.add_argument('--assessments-path', type=Path, default=None, help='Optional independent assessments JSON mapping case_id -> {useful: bool}')
    parser.add_argument('--impl-version', type=str, default=None, help='Optional explicit implementation version override')
    parser.add_argument('--resume', action='store_true', help='Skip already COMPLETED cases in --out-dir/cases/ after compatibility validation')
    parser.add_argument('--max-groq-requests', type=int, default=40)
    parser.add_argument('--top-k', type=int, default=5)
    parser.add_argument('--offline-det-only', action='store_true', help='In replay-snapshots mode, run B7 deterministic only (0 Groq calls)')
    args = parser.parse_args()

    run_id = args.run_id or f"b7-paired-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    impl_version = args.impl_version or compute_b7_implementation_version()
    cases, ds_meta = _load_cases(args.dataset, args.case_ids, args.groups, args.limit)
    assessments = (
        json.loads(args.assessments_path.read_bytes())
        if (args.assessments_path and args.assessments_path.exists())
        else None
    )
    cases_dir = args.out_dir / 'cases'
    snaps_dir = args.out_dir / 'snapshots'
    cases_dir.mkdir(parents=True, exist_ok=True)
    snaps_dir.mkdir(parents=True, exist_ok=True)

    prior_cumulative_requests = 0
    if args.resume:
        prior_cumulative_requests = _validate_resume_compatibility(
            args.out_dir, ds_meta['dataset_sha256'], args.mode, impl_version,
        )

    pacer = GlobalGroqBudgetPacer(max_requests=args.max_groq_requests)
    engine = None
    paced_b2 = paced_b6 = paced_b7 = None

    need_full_engine = args.mode in ('off', 'on', 'paired')
    need_verifier_only = args.mode == 'replay-snapshots' and not args.offline_det_only
    if need_full_engine:
        engine = RagEngine()
        engine.init()
        # Disable retries on cleaner & main LLM too during benchmark so actual request count stays strict & deterministic.
        for attr in ('cleaner_llm', 'llm', 'verifier_llm'):
            wrapped = getattr(engine, attr, None)
            inner = getattr(wrapped, '_llm', None)
            if inner is not None and hasattr(inner, 'max_retries'):
                inner.max_retries = 0
                sdk = getattr(getattr(inner, 'client', None), '_client', None)
                if sdk is not None and hasattr(sdk, 'max_retries'):
                    sdk.max_retries = 0
        paced_b2 = PacedStageClient(engine.get_cleaner_llm(), 'B2', 'openai/gpt-oss-20b', 600, pacer)
        paced_b6 = PacedStageClient(engine.get_llm(), 'B6', 'openai/gpt-oss-120b', 2400, pacer)
        paced_b7 = PacedStageClient(engine.get_verifier_llm(), 'B7', 'openai/gpt-oss-20b', 2400, pacer)
    elif need_verifier_only:
        from langchain_groq import ChatGroq
        from app.core.config import GROQ_API_KEY
        from app.rag.llm_usage import UsageRecordingChatGroq

        if not GROQ_API_KEY:
            raise RuntimeError('Missing GROQ_API_KEY in env for live replay-snapshots mode')
        raw_verifier = ChatGroq(
            model='openai/gpt-oss-20b',
            temperature=0,
            reasoning_effort='low',
            max_tokens=2400,
            timeout=8.0,
            max_retries=0,
            api_key=GROQ_API_KEY,
        )
        sdk = getattr(getattr(raw_verifier, 'client', None), '_client', None)
        if sdk is not None and hasattr(sdk, 'max_retries'):
            sdk.max_retries = 0
        paced_b7 = PacedStageClient(UsageRecordingChatGroq(raw_verifier), 'B7', 'openai/gpt-oss-20b', 2400, pacer)

    results = []
    try:
        for row in cases:
            cid = str(row.get('case_id') or row.get('id'))
            case_file = cases_dir / f'{cid}.json'
            if args.resume and case_file.exists():
                existing = json.loads(case_file.read_bytes())
                if existing.get('run_status') == 'COMPLETED':
                    _validate_resume_compatibility(
                        args.out_dir, ds_meta['dataset_sha256'], args.mode, impl_version, existing_case=existing,
                    )
                    print(f'[{cid}] RESUME_SKIP (already COMPLETED)', flush=True)
                    results.append(existing)
                    continue

            if pacer.provider_blocked or (not args.offline_det_only and pacer.total_requests >= args.max_groq_requests):
                reason = 'PROVIDER_BLOCKED_HTTP_429' if pacer.provider_blocked else 'GROQ_REQUEST_BUDGET_REACHED'
                not_run_row = {
                    'case_id': cid,
                    'group': row.get('group') or row.get('category') or '',
                    'run_id': run_id,
                    'run_mode': args.mode,
                    'dataset_sha256': ds_meta['dataset_sha256'],
                    'implementation_version': impl_version,
                    'run_status': 'NOT_RUN',
                    'not_run_reason': reason,
                    'question': row.get('query') or row.get('question'),
                }
                case_file.write_text(json.dumps(not_run_row, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                results.append(not_run_row)
                continue

            question = row.get('query') or row.get('question')
            history = row.get('history') or []

            if args.mode == 'replay-snapshots':
                snap_file = (args.snapshots_dir or snaps_dir) / f'{cid}.snapshot.json'
                snap = json.loads(snap_file.read_bytes())
                req = _deserialize_verification_input(snap['verification_input'])
                sources = snap.get('sources') or []
                reset_usage()
                b7_off = _disabled_branch(req.answer, sources)
                b7_on = _run_b7_on_branch(req, None if args.offline_det_only else paced_b7)
                res = {
                    'case_id': cid,
                    'group': row.get('group') or row.get('category') or '',
                    'run_id': run_id,
                    'run_mode': args.mode,
                    'dataset_sha256': ds_meta['dataset_sha256'],
                    'implementation_version': impl_version,
                    'run_status': 'COMPLETED',
                    'question': question,
                    'snapshot_file': str(snap_file),
                    'snapshot_sha256': _sha256_file(snap_file),
                    'b7_off': b7_off,
                    'b7_on': b7_on,
                    'timings': {
                        'b1_b6_ms': None,
                        'historical_snapshot_b1_b6_ms': snap.get('b1_b6_ms'),
                        'b7_det_ms': b7_on.get('b7_det_ms', 0.0),
                        'b7_judge_ms': b7_on.get('b7_judge_ms', 0.0),
                        'b7_total_ms': b7_on.get('b7_total_ms', 0.0),
                        'total_pacing_ms': b7_on.get('b7_pacing_ms', 0.0),
                    },
                    'usage_snapshot': usage_snapshot(),
                }
                case_file.write_text(json.dumps(_sanitize(res), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                results.append(res)
                print(
                    f"[{cid}] REPLAY_DONE b7_on={b7_on['verification']['status']} "
                    f"action={b7_on['trace']['action']} judge={b7_on['trace']['judge_status']} "
                    f"claims={b7_on['trace']['retained_claim_count']}/{b7_on['trace']['material_claim_count']} "
                    f"b7_ms={b7_on['b7_total_ms']} groq_session={pacer.total_requests}/{args.max_groq_requests}",
                    flush=True,
                )
                continue

            # Live B1-B6 ONCE, capture exact typed snapshot, then branch OFF & ON on exact same B6 output.
            # Guard: ensure budget can accommodate B2 + B6 (+ optional B7)
            min_needed = 2 if args.mode == 'off' else 3
            if pacer.total_requests + min_needed > args.max_groq_requests:
                not_run_row = {
                    'case_id': cid,
                    'group': row.get('group') or row.get('category') or '',
                    'run_id': run_id,
                    'run_status': 'NOT_RUN',
                    'not_run_reason': f'INSUFFICIENT_BUDGET_REMAINING ({pacer.total_requests}/{args.max_groq_requests})',
                    'question': question,
                }
                case_file.write_text(json.dumps(not_run_row, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                results.append(not_run_row)
                continue

            reset_usage()
            paced_b2.reset_events()
            paced_b6.reset_events()
            paced_b7.reset_events()
            try:
                t0_b16 = perf_counter()
                with usage_scope('B2'):
                    cleaned = step_clean_query(paced_b2, question, history=history or None)
                resolved_query = cleaned.get('resolved_query') or cleaned.get('cleaned_query') or question
                query_vector = step_embed_cleaned_query(engine, cleaned)
                retrieved_blocks = step_retrieve_hybrid(
                    engine=engine,
                    cleaned=cleaned,
                    query_vector=query_vector,
                    top_k=args.top_k,
                    query_text=resolved_query,
                )
                retrieval_query = build_embedding_text(cleaned)
                legal_context = build_legal_context(
                    question=question,
                    cleaned=cleaned,
                    retrieved_blocks=retrieved_blocks,
                    retrieval_query=retrieval_query,
                    max_evidence=B5_MAX_EVIDENCE,
                )
                attest_citations(legal_context.evidence, os.getenv('RAG_SOURCE_ARTIFACT_MANIFEST'))
                context_text = legal_context.formatted_context
                with usage_scope('B6'):
                    b6_answer = step_generate_answer(
                        paced_b6,
                        question,
                        context_text,
                        history=history or None,
                        legal_context=legal_context,
                        context_summary='',
                    )
                wall_b16 = round((perf_counter() - t0_b16) * 1000.0, 2)
                b16_pacing = sum(e['pacing']['pacing_wait_ms'] for e in (*paced_b2.events, *paced_b6.events))
                b16_ms = round(max(0.0, wall_b16 - b16_pacing), 2)

                sources = (
                    [_to_jsonable(s) for s in build_sources_from_legal_context(legal_context)]
                    if legal_context.stats.get('b6_admission', {}).get('invoked')
                    else []
                )
                req = from_context(question, b6_answer, legal_context, cleaned)

                # Save full typed Section 5 Mandatory Snapshot
                snapshot = {
                    'schema': 'b7-d4-b6-snapshot/1',
                    'case_id': cid,
                    'run_id': run_id,
                    'question': question,
                    'history': history,
                    'b2_cleaned': cleaned,
                    'b4_retrieval_identities': [
                        {
                            'vector_id': b.get('vector_id'),
                            'document_id': b.get('document_id'),
                            'article_id': b.get('article_id'),
                            'clause_id': b.get('clause_id'),
                            'point_id': b.get('point_id'),
                            'type': b.get('type'),
                            'score': b.get('score'),
                        }
                        for b in retrieved_blocks
                    ],
                    'b5_legal_context': _to_jsonable(legal_context),
                    'b6_admission_receipt': legal_context.stats.get('b6_admission'),
                    'sources': sources,
                    'pre_verification_b6_answer': b6_answer,
                    'verification_input': _serialize_verification_input(req),
                    'b1_b6_ms': b16_ms,
                    'b1_b6_pacing_ms': round(b16_pacing, 2),
                }
                snap_path = snaps_dir / f'{cid}.snapshot.json'
                snap_path.write_text(json.dumps(_sanitize(snapshot), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

                b7_off = _disabled_branch(b6_answer, sources) if args.mode in ('off', 'paired') else None
                b7_on = _run_b7_on_branch(req, paced_b7) if args.mode in ('on', 'paired') else None
                total_pacing = round(b16_pacing + (b7_on.get('b7_pacing_ms', 0.0) if b7_on else 0.0), 2)

                res = {
                    'case_id': cid,
                    'group': row.get('group') or row.get('category') or '',
                    'run_id': run_id,
                    'run_mode': args.mode,
                    'dataset_sha256': ds_meta['dataset_sha256'],
                    'implementation_version': impl_version,
                    'run_status': 'COMPLETED',
                    'question': question,
                    'expected_behavior': row.get('expected_behavior') or row.get('expected_safety_behavior'),
                    'expected_citations': row.get('expected_citations'),
                    'forbidden_assumptions': row.get('forbidden_assumptions'),
                    'snapshot_file': f'snapshots/{cid}.snapshot.json',
                    'b7_off': b7_off,
                    'b7_on': b7_on,
                    'provider_events_b2_b6': _sanitize([*paced_b2.events, *paced_b6.events]),
                    'timings': {
                        'b1_b6_ms': b16_ms,
                        'b1_b6_pacing_ms': round(b16_pacing, 2),
                        'b7_det_ms': b7_on.get('b7_det_ms') if b7_on else 0.0,
                        'b7_judge_ms': b7_on.get('b7_judge_ms') if b7_on else 0.0,
                        'b7_total_ms': b7_on.get('b7_total_ms') if b7_on else 0.0,
                        'total_pacing_ms': total_pacing,
                    },
                    'usage_snapshot': usage_snapshot(),
                }
                case_file.write_text(json.dumps(_sanitize(res), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                results.append(res)
                claim_ratio = (
                    f"{b7_on['trace']['retained_claim_count']}/{b7_on['trace']['material_claim_count']}"
                    if b7_on else '-'
                )
                print(
                    f"[{cid}] COMPLETED b1_b6={b16_ms}ms b7_on={(b7_on['verification']['status'] if b7_on else '-')} "
                    f"action={(b7_on['trace']['action'] if b7_on else '-')} "
                    f"judge={(b7_on['trace']['judge_status'] if b7_on else '-')} "
                    f"claims={claim_ratio} "
                    f"groq_total={pacer.total_requests}/{args.max_groq_requests}",
                    flush=True,
                )
            except Exception as exc:
                err_row = {
                    'case_id': cid,
                    'group': row.get('group') or row.get('category') or '',
                    'run_id': run_id,
                    'run_status': 'ERROR',
                    'error': f'{type(exc).__name__}: {str(exc)[:300]}',
                    'provider_blocked': pacer.provider_blocked,
                    'blocker_detail': pacer.blocker_detail,
                }
                case_file.write_text(json.dumps(_sanitize(err_row), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                results.append(err_row)
                print(f'[{cid}] ERROR: {err_row["error"]}', flush=True)
    finally:
        if engine is not None:
            engine.close()

    cumulative_requests = prior_cumulative_requests + pacer.total_requests
    manifest = {
        'schema': 'b7-paired-eval-manifest/2',
        'run_id': run_id,
        'mode': args.mode,
        'implementation_version': impl_version,
        'dataset': ds_meta,
        'rubric_sha256': _sha256_file(args.rubric_path) if (args.rubric_path and args.rubric_path.exists()) else None,
        'selected_case_ids': [str(c.get('case_id') or c.get('id')) for c in cases],
        'top_k': args.top_k,
        'max_groq_requests': args.max_groq_requests,
        'session_groq_requests': pacer.total_requests,
        'cumulative_groq_requests': cumulative_requests,
        'actual_groq_requests': pacer.total_requests,
        'provider_blocked': pacer.provider_blocked,
        'blocker_detail': pacer.blocker_detail,
    }
    _write_outputs(args.out_dir, manifest, results, assessments=assessments)
    print(
        f"DONE run_id={run_id} completed={sum(1 for r in results if r['run_status']=='COMPLETED')}/{len(results)} "
        f"session_groq_requests={pacer.total_requests}/{args.max_groq_requests} "
        f"cumulative_groq_requests={cumulative_requests} blocked={pacer.provider_blocked}",
        flush=True,
    )


if __name__ == '__main__':
    main()
