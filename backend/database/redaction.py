"""Log redaction helpers (TASK07G4Q).

Why this module exists
----------------------
The MongoDB connection string in `backend/.env` embeds the account password
(`mongodb+srv://<user>:<password>@cluster.mongodb.net/...`). Several
connect helpers logged that URI verbatim, so the password ended up in:

  * container logs (`docker compose logs`),
  * captured log files inside deliverable ZIP archives,
  * anything else that archives stdout.

This module provides a single redaction helper plus a `logging.Filter` that
scrubs credentials from every log record. The filter is installed on the ROOT
logger by `app/core/config.py`, so it also covers exception logging
(`log.exception(...)`), third-party loggers and any future call site that
forgets to redact.

Design rules
------------
1. NEVER change behaviour — only the rendered message changes.
2. Redaction is pattern-based, not value-based: the module never needs to
   know which secrets exist.
3. The helper is idempotent: redacting already-redacted text is a no-op.
4. No secret value is ever logged by this module (not even at DEBUG level).

The services in this repository are self-contained (each ships its own copy of
`app/`, per the "clone pattern" documented in each `app/core/config.py`), so
this file is duplicated verbatim into every service. Keep the copies in sync.
"""
from __future__ import annotations

import logging
import re
from typing import Any

__all__ = [
    "REDACTED",
    "redact",
    "redact_uri",
    "RedactingFilter",
    "install_redaction_filter",
    "install_record_factory",
]

REDACTED = "***REDACTED***"

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------
# 1. URL userinfo:  scheme://user:password@host  ->  scheme://user:***@host
#    Covers mongodb, mongodb+srv, postgres, redis, https and any other scheme.
_URI_USERINFO = re.compile(
    r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<user>[^:/@\s\"']*):(?P<pw>[^@/\s\"']*)@"
)

# 2. Query-string / form-style secret parameters:
#    ?password=...  &api_key=...  &token=...
#    NOTE: `auth` / `authorization` are handled by the Bearer rule below, so
#    they are deliberately NOT listed here - otherwise this rule would eat
#    the word "Bearer" and leave the token itself exposed.
_SECRET_PARAM = re.compile(
    r"(?i)\b(?P<key>password|passwd|pwd|secret|api[_-]?key|apikey|access[_-]?key"
    r"|secret[_-]?key|token|access[_-]?token|refresh[_-]?token|client[_-]?secret"
    r"|private[_-]?key|session[_-]?id|credential|credentials)"
    r"(?P<sep>\s*[=:]\s*)(?P<val>\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&\"')\]]+)"
)

# 3. JWT (three base64url segments).
_JWT = re.compile(
    r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\b"
)

# 4. `Authorization: Bearer <token>` / `Bearer <token>`.
#    The value must be long enough to be a real credential (>= 12 chars).
_BEARER = re.compile(
    r"(?i)\b(?P<scheme>bearer|basic|token)\s+(?P<val>[A-Za-z0-9._\-+/=]{12,})"
)

# 5. Well-known provider key shapes.
_PROVIDER_KEYS = re.compile(
    r"\b(?:"
    r"pcsk_[A-Za-z0-9]{16,}"          # Pinecone
    r"|sbp_[A-Za-z0-9]{16,}"          # Supabase
    r"|AIza[0-9A-Za-z_\-]{20,}"       # Google API key
    r"|(?:AKIA|ASIA)[0-9A-Z]{12,}"    # AWS access key id
    r"|sk-[A-Za-z0-9_\-]{16,}"        # OpenAI-style
    r"|gh[pousr]_[A-Za-z0-9]{16,}"    # GitHub tokens
    r"|xox[baprs]-[A-Za-z0-9\-]{10,}" # Slack tokens
    r")\b"
)

# 6. MongoDB-style connection options that carry a secret.
_CONN_PARAM = re.compile(
    r"(?i)(?P<key>authMechanismProperties|pwd|password)(?P<sep>=)(?P<val>[^&\s]+)"
)


def redact_uri(uri: str | None) -> str | None:
    """Return `uri` with any embedded password replaced by a placeholder.

    The host, database and all non-secret options are preserved so the log
    line still identifies WHICH cluster was contacted.
    """
    if not uri:
        return uri
    out = _URI_USERINFO.sub(
        lambda m: f"{m.group('scheme')}{m.group('user')}:{REDACTED}@", uri
    )
    out = _CONN_PARAM.sub(lambda m: f"{m.group('key')}{m.group('sep')}{REDACTED}", out)
    return out


def redact(text: Any) -> Any:
    """Scrub credentials from a string (or return non-strings unchanged)."""
    if not isinstance(text, str) or not text:
        return text

    out = _URI_USERINFO.sub(
        lambda m: f"{m.group('scheme')}{m.group('user')}:{REDACTED}@", text
    )
    out = _SECRET_PARAM.sub(
        lambda m: f"{m.group('key')}{m.group('sep')}{REDACTED}", out
    )
    out = _JWT.sub(REDACTED, out)
    out = _BEARER.sub(lambda m: f"{m.group('scheme')} {REDACTED}", out)
    out = _PROVIDER_KEYS.sub(REDACTED, out)
    out = _CONN_PARAM.sub(lambda m: f"{m.group('key')}{m.group('sep')}{REDACTED}", out)
    return out


class RedactingFilter(logging.Filter):
    """`logging.Filter` that scrubs credentials from the formatted message.

    Installed on the ROOT logger AND on every root handler (see
    `install_redaction_filter`), which covers every logger in the process
    (including third-party ones) and the exception tracebacks rendered by
    `log.exception(...)`.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - broken %-format
            return True

        redacted = redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()

        # `exc_info` renders separately and is not covered by the substitution
        # above — redact the rendered traceback text as well.
        if record.exc_text:
            record.exc_text = redact(record.exc_text)

        return True


def install_record_factory() -> None:
    """Patch `logging.LogRecord.__init__` so EVERY record is scrubbed.

    This is the belt-and-braces layer: it is independent of logger/handler
    configuration, so a record cannot leak even if the service adds a
    handler later (e.g. a file handler installed by an orchestrator) or
    re-configures logging after `app/core/config.py` was imported.

    It also patches `logging.Formatter.format` so the EXCEPTION TRACEBACK
    (which `logging` renders separately from `record.msg`, and therefore
    after the record factory has run) is scrubbed too.

    Idempotent.
    """
    if getattr(logging.LogRecord, "_tlpl_redaction_patched", False):
        return

    original_init = logging.LogRecord.__init__

    def patched_init(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        original_init(self, *args, **kwargs)
        try:
            message = self.getMessage()
        except Exception:  # pragma: no cover - broken %-format
            return
        redacted = redact(message)
        if redacted != message:
            self.msg = redacted
            self.args = ()

    logging.LogRecord.__init__ = patched_init  # type: ignore[method-assign]
    logging.LogRecord._tlpl_redaction_patched = True  # type: ignore[attr-defined]

    # --- Exception traceback -------------------------------------------
    # `logging` renders `record.exc_info` into `record.exc_text` inside
    # `Formatter.format()`, i.e. AFTER the record factory has run. The
    # traceback therefore has to be scrubbed here.
    original_format = logging.Formatter.format

    def patched_format(self, record):  # type: ignore[no-untyped-def]
        rendered = original_format(self, record)
        redacted = redact(rendered)
        if redacted != rendered:
            record.exc_text = None  # avoid the cache serving stale text
            return redacted
        return rendered

    logging.Formatter.format = patched_format  # type: ignore[method-assign]
    logging.Formatter._tlpl_redaction_patched = True  # type: ignore[attr-defined]


def install_redaction_filter(level: int | str = logging.NOTSET) -> list[RedactingFilter]:
    """Install the redaction filter on the ROOT logger and its handlers.

    Filters attached to a *logger* are only consulted for records logged
    directly through that logger. A record emitted by
    `logging.getLogger("document-service")` propagates to the root logger's
    HANDLERS without passing through the root logger's own filters. The
    filter therefore has to be installed on the handlers, which is where the
    message is actually rendered.

    The filter is installed on the root logger as well (for records that are
    handled by the root logger itself) and on every handler already
    attached. The function is idempotent.

    Returns the list of installed filters.
    """
    root = logging.getLogger()
    installed: list[RedactingFilter] = []

    # 1. Root logger (covers `logging.info(...)` and root-handled records).
    root_filter = next(
        (f for f in root.filters if isinstance(f, RedactingFilter)), None
    )
    if root_filter is None:
        root_filter = RedactingFilter()
        root.addFilter(root_filter)
    root_filter.level = level
    installed.append(root_filter)

    # 2. Every handler that will render a record. Handlers are where the
    #    formatted message is produced, so this is the load-bearing part.
    for handler in root.handlers:
        handler_filter = next(
            (f for f in handler.filters if isinstance(f, RedactingFilter)), None
        )
        if handler_filter is None:
            handler_filter = RedactingFilter()
            handler.addFilter(handler_filter)
        handler_filter.level = level
        installed.append(handler_filter)

    # 3. The record factory - covers handlers added later and any logger
    #    configuration that bypasses the filters above.
    install_record_factory()

    return installed
