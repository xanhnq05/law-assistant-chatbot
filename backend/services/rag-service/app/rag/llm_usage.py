"""TASK07G4N - read-only LLM usage telemetry for the evaluation harness.

WHY THIS EXISTS
---------------
The real evaluation (TASK07G4N) must report input/output token usage per
pipeline step. Groq (via `langchain-groq`) already returns token usage on the
provider response (`usage_metadata` / `response_metadata.token_usage`), but the
pipeline discards it, so the metric was previously unmeasurable.

This module is OBSERVATION ONLY:
  * It never changes a prompt, a parameter, a model, or a decision.
  * It records what the provider already returned.

HOW IT WORKS
------------
`app.rag.engine` wraps each `ChatGroq` client in `UsageRecordingChatGroq`.
The proxy calls the underlying client unchanged and then records the usage
metadata that the provider returned.

`app.rag.orchestrator` marks the currently executing pipeline step through
`usage_scope()`. The proxy reads that marker to attribute each call to a step
(B2 / B6 / B7 / B8). Because the marker lives in a `ContextVar`, background
threads (the conversation summarizer) are attributed to `background` instead
of inheriting a request scope.
"""
from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

log = logging.getLogger("rag-service")

# Currently executing pipeline step (B1..B8). Default "" = unattributed.
_current_step: ContextVar[str] = ContextVar("g4n_usage_step", default="")

# TASK07G4O A5 - the accumulator is PER REQUEST, not global.
#
# The previous implementation kept ONE global dict and `reset_usage()`
# cleared it. With two concurrent requests, request B calling
# `reset_usage()` wiped request A's records half-way, so the reported
# token counts mixed the two requests (and one of them was short).
#
# The accumulator now lives in a ContextVar, exactly like the step marker.
# A request gets its own accumulator; a background thread that inherits the
# context gets a COPY of the records, so a background call is attributed
# to `background` without polluting the request's own counters.
_records: ContextVar[dict[str, list[dict[str, Any]]] | None] = ContextVar(
    "g4n_usage_records", default=None
)
_lock = threading.Lock()


@contextmanager
def usage_scope(step: str) -> Iterator[None]:
    """Mark the pipeline step that is currently executing."""
    token = _current_step.set(step)
    try:
        yield
    finally:
        _current_step.reset(token)


def reset_usage() -> None:
    """Start a FRESH accumulator for the current request.

    TASK07G4O A5: this no longer clears a global dict. It installs a new
    empty accumulator in the CURRENT context only, so a concurrent request
    keeps its own records.
    """
    _records.set({})


def _current_records() -> dict[str, list[dict[str, Any]]]:
    """The accumulator of the current context, created on first use."""
    records = _records.get()
    if records is None:
        records = {}
        _records.set(records)
    return records


def record_usage(step: str, usage: dict[str, Any] | None, model: str | None) -> None:
    """Append one provider usage record to the CURRENT request accumulator."""
    if not usage:
        return
    record = {
        "model": model,
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "total_tokens": usage.get("total_tokens"),
        "reasoning_tokens": (usage.get("output_token_details") or {}).get("reasoning"),
    }
    with _lock:
        _current_records().setdefault(step, []).append(record)


def usage_snapshot() -> dict[str, Any]:
    """Return the accumulated usage for the CURRENT request.

    TASK07G4O A5: the snapshot is taken from the current context only, so
    two concurrent requests can never see each other's token counts.
    """
    with _lock:
        records = _current_records()
        by_step = {step: list(items) for step, items in records.items()}
    calls = sum(len(items) for items in by_step.values())
    input_tokens = sum(
        int(i.get("input_tokens") or 0) for items in by_step.values() for i in items
    )
    output_tokens = sum(
        int(i.get("output_tokens") or 0) for items in by_step.values() for i in items
    )
    reasoning_tokens = sum(
        int(i.get("reasoning_tokens") or 0) for items in by_step.values() for i in items
    )
    return {
        "by_step": by_step,
        "llm_calls": calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "reasoning_tokens": reasoning_tokens,
        "total_tokens": input_tokens + output_tokens,
        "calls_per_step": {step: len(items) for step, items in sorted(by_step.items())},
    }


def extract_usage(response: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Pull provider usage metadata + model name off a provider response."""
    if response is None:
        return None, None
    if isinstance(response, dict):
        meta = response.get("response_metadata") or {}
        usage = response.get("usage_metadata")
        model = meta.get("model_name")
    else:
        meta = getattr(response, "response_metadata", None) or {}
        usage = getattr(response, "usage_metadata", None)
        model = meta.get("model_name")
    if not usage:
        token_usage = meta.get("token_usage") if isinstance(meta, dict) else None
        if isinstance(token_usage, dict):
            usage = {
                "input_tokens": token_usage.get("prompt_tokens"),
                "output_tokens": token_usage.get("completion_tokens"),
                "total_tokens": token_usage.get("total_tokens"),
                "output_token_details": {
                    "reasoning": (token_usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
                },
            }
    return usage, model


class UsageRecordingChatGroq:
    """Transparent proxy around a `ChatGroq` client that records token usage.

    Every public method of the wrapped client is forwarded unchanged. Only
    `invoke` additionally records the usage metadata the provider returned.
    """

    def __init__(self, client: Any, *, cooldown=None, model=None) -> None:
        self._client = client
        self._cooldown = cooldown
        self._model = model

    # -- forwarding helpers -------------------------------------------------
    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    @property
    def client(self) -> Any:
        return self._client

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        if self._cooldown is not None:
            self._cooldown.check(self._model)
        try:
            response = self._client.invoke(*args, **kwargs)
        except Exception as exc:
            if self._cooldown is not None:
                limited = self._cooldown.observe(self._model, exc)
                if limited is not None:
                    log.info("Groq cooldown recorded (model=%s quota=%s)", self._model, limited.quota)
                    raise limited from None
            raise
        try:
            usage, model = extract_usage(response)
            record_usage(_current_step.get() or "unattributed", usage, model)
        except Exception as exc:  # noqa: BLE001 - telemetry must never break a request
            log.debug("usage telemetry failed: %s", exc)
        return response

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        if self._cooldown is not None:
            self._cooldown.check(self._model)
        try:
            response = await self._client.ainvoke(*args, **kwargs)
        except Exception as exc:
            if self._cooldown is not None:
                limited = self._cooldown.observe(self._model, exc)
                if limited is not None:
                    log.info("Groq cooldown recorded (model=%s quota=%s)", self._model, limited.quota)
                    raise limited from None
            raise
        try:
            usage, model = extract_usage(response)
            record_usage(_current_step.get() or "unattributed", usage, model)
        except Exception as exc:  # noqa: BLE001
            log.debug("usage telemetry failed: %s", exc)
        return response
