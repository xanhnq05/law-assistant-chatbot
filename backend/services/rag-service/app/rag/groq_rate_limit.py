"""Rate limits for one configured Groq credential, shared by all RAG stages."""
from __future__ import annotations

import math
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


RATE_LIMIT_MESSAGE = "Trợ lý đang chạm giới hạn xử lý. Vui lòng thử lại sau."
_UNKNOWN_BACKOFF = 5
_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|[dhms])")
_UNITS = {"d": 86400, "h": 3600, "m": 60, "s": 1, "ms": .001}
_QUOTA = re.compile(r"\b(?:rpm|rpd|tpm|tpd|itpm|otpm)\b", re.I)
_MAX_DELAY = 365 * 86400


def _seconds(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,9}(?:\.\d{1,9})?", value.strip()):
        return None
    result = float(value)
    return result if result <= _MAX_DELAY else None


def _reset_duration(value):
    direct = _seconds(value)
    if direct is not None:
        return direct
    if not isinstance(value, str) or len(value) > 64:
        return None
    value = value.strip()
    matches = _DURATION.findall(value)
    if not matches or "".join(number + unit for number, unit in matches) != value:
        return None
    total = sum(float(number) * _UNITS[unit] for number, unit in matches)
    return total if total <= _MAX_DELAY else None


def _retry_after(value, now):
    duration = _seconds(value)
    if duration is not None or not isinstance(value, str):
        return duration
    try:
        date = parsedate_to_datetime(value)
        delay = date.timestamp() - now if date.tzinfo else -1
    except (ValueError, TypeError, OverflowError, OSError):
        return None
    return delay if 0 <= delay <= _MAX_DELAY else None


def _quota_from_body(error):
    body = getattr(error, "body", None)
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = body["error"]
    if not isinstance(body, dict):
        return None
    # Only interpret an explicit limit designation, never amounts or IDs in the error.
    labels = set()
    for key in ("code", "type", "message"):
        value = body.get(key)
        if isinstance(value, str):
            value = value.replace("_", " ")
            labels.update(label.upper() for label in _QUOTA.findall(value))
    return next(iter(labels)) if len(labels) == 1 else None


class LLMRateLimited(Exception):
    status_code = 429  # Internal provider classification used by B7 and B8.

    def __init__(self, seconds=None, retry_at=None, quota=None):
        super().__init__(RATE_LIMIT_MESSAGE)
        self.retry_after_seconds = seconds
        self.retry_at = retry_at
        self.quota = quota

    @property
    def detail(self):
        return {
            "code": "LLM_RATE_LIMITED",
            "message": RATE_LIMIT_MESSAGE,
            "retry_after_seconds": self.retry_after_seconds,
            "retry_at": self.retry_at,
            "retryable": True,
        }

    @property
    def headers(self):
        return {} if self.retry_after_seconds is None else {"Retry-After": str(self.retry_after_seconds)}


class GroqCooldown:
    def __init__(self, *, monotonic=time.monotonic, wall_clock=time.time):
        self._clock = monotonic
        self._wall = wall_clock
        self._lock = threading.Lock()
        self._limits = {}

    def _active(self, model, now):
        matches = []
        for scope in (model, None):
            state = self._limits.get(scope)
            if state and state[0] > now:
                matches.append(state)
            elif state:
                self._limits.pop(scope)
        return max(matches, key=lambda state: state[0], default=None)

    @staticmethod
    def _exception(state, now):
        _, provider_until, retry_at, quota = state
        remaining = None if provider_until is None else math.ceil(max(provider_until - now, 0))
        return LLMRateLimited(remaining, retry_at, quota)

    def check(self, model):
        with self._lock:
            now = self._clock()
            active = self._active(model, now)
            if active:
                raise self._exception(active, now)

    def observe(self, model, error):
        response = getattr(error, "response", None)
        headers = {key.lower(): val for key, val in getattr(response, "headers", {}).items()}
        if getattr(error, "status_code", None) != 429 and getattr(response, "status_code", None) != 429:
            return None
        wall = self._wall()
        quota = _quota_from_body(error)
        delay = _retry_after(headers.get("retry-after"), wall)
        candidates = []
        for kind, dimension in (("RPD", "requests"), ("TPM", "tokens")):
            reset = _reset_duration(headers.get(f"x-ratelimit-reset-{dimension}"))
            remaining = _seconds(headers.get(f"x-ratelimit-remaining-{dimension}"))
            if quota in (None, kind) and reset is not None and (quota == kind or remaining == 0):
                candidates.append((kind, reset))
        if quota is None and len(candidates) == 1:
            quota = candidates[0][0]
        if delay is None and candidates:
            delay = max(seconds for _, seconds in candidates)
        scope = None if quota in {"ITPM", "OTPM"} else model
        with self._lock:
            now = self._clock()
            if delay is None:
                state = (now + _UNKNOWN_BACKOFF, None, None, quota)
            else:
                at = datetime.fromtimestamp(wall + delay, timezone.utc).isoformat().replace("+00:00", "Z")
                state = (now + max(delay, 1), now + delay, at, quota)
            old = self._limits.get(scope)
            if old is None or state[0] >= old[0]:
                self._limits[scope] = state
            return self._exception(self._active(model, now), now)
