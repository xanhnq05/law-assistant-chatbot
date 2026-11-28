"""TASK07G4Q — Credential redaction tests.

Verifies that the log redaction layer (a) scrubs credentials from every log
record, including exception tracebacks, and (b) does NOT change non-secret
content.

Run:
    cd backend/services/document-service
    python -m pytest tests/test_log_redaction07g4q.py -v
"""
from __future__ import annotations

import io
import logging

import pytest

from app.core.redaction import (
    REDACTED,
    RedactingFilter,
    install_redaction_filter,
    redact,
    redact_uri,
)


# ---------------------------------------------------------------------------
# Pure-function tests
# ---------------------------------------------------------------------------
def test_mongodb_uri_password_is_removed_but_host_is_kept():
    uri = "mongodb+srv://lawuser:sup3rs3cret@cluster0.abcde.mongodb.net/law_assistant"
    out = redact_uri(uri)
    assert "sup3rs3cret" not in out
    assert "cluster0.abcde.mongodb.net" in out
    assert "lawuser" in out
    assert REDACTED in out


def test_redact_handles_mongodb_uri_inside_a_message():
    msg = (
        "Connecting MongoDB at "
        "mongodb+srv://lawuser:sup3rs3cret@cluster0.abcde.mongodb.net/law_assistant ..."
    )
    out = redact(msg)
    assert "sup3rs3cret" not in out
    assert "cluster0.abcde.mongodb.net" in out


def test_redact_handles_jwt():
    jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJhZG1pbiJ9.abcdefghijklmnop"
    out = redact(f"token={jwt}")
    assert jwt not in out
    assert REDACTED in out


def test_redact_handles_bearer_header():
    out = redact("Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345")
    assert "abcdefghijklmnopqrstuvwxyz012345" not in out


def test_redact_handles_secret_query_parameters():
    out = redact("connect?api_key=abcdef123456&user=admin")
    assert "abcdef123456" not in out
    assert "user=admin" in out


def test_redact_handles_provider_key_shapes():
    for key in (
        "pcsk_" + "a" * 30,
        "AIza" + "b" * 35,
    ):
        assert key not in redact(f"value={key}")


def test_redact_leaves_ordinary_text_untouched():
    msg = "MongoDB connected successfully to database 'law_assistant'."
    assert redact(msg) == msg


def test_redact_is_idempotent():
    uri = "mongodb://u:pass@host/db"
    once = redact(f"Connecting at {uri}")
    assert redact(once) == once


def test_redact_returns_non_strings_unchanged():
    assert redact(None) is None
    assert redact(123) == 123


# ---------------------------------------------------------------------------
# Logging-layer tests
# ---------------------------------------------------------------------------
@pytest.fixture()
def captured():
    """Capture records rendered through a root handler."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    prev_handlers = list(root.handlers)
    prev_level = root.level
    root.handlers = [handler]
    root.setLevel(logging.DEBUG)
    install_redaction_filter()
    try:
        yield stream
    finally:
        root.handlers = prev_handlers
        root.setLevel(prev_level)


def test_log_record_with_uri_is_redacted(captured):
    log = logging.getLogger("document-service")
    log.info(
        "Connecting MongoDB at %s ...",
        "mongodb+srv://lawuser:sup3rs3cret@cluster0.abcde.mongodb.net/law_assistant",
    )
    out = captured.getvalue()
    assert "sup3rs3cret" not in out
    assert "cluster0.abcde.mongodb.net" in out


def test_exception_traceback_is_redacted(captured):
    log = logging.getLogger("document-service")
    try:
        raise RuntimeError(
            "cannot reach mongodb+srv://lawuser:sup3rs3cret@cluster0.abcde.mongodb.net/db"
        )
    except RuntimeError:
        log.exception("MongoDB warm-up failed")
    out = captured.getvalue()
    assert "sup3rs3cret" not in out
    assert "MongoDB warm-up failed" in out


def test_normal_log_line_is_not_mangled(captured):
    log = logging.getLogger("document-service")
    log.info("MongoDB connected successfully to database 'law_assistant'.")
    out = captured.getvalue()
    assert "MongoDB connected successfully to database 'law_assistant'." in out


def test_filter_is_installed_on_root_and_handlers():
    install_redaction_filter()
    root = logging.getLogger()
    assert any(isinstance(f, RedactingFilter) for f in root.filters)
    for handler in root.handlers:
        assert any(isinstance(f, RedactingFilter) for f in handler.filters)


def test_record_factory_scrubs_a_record_created_before_any_filter():
    """A handler added AFTER install must still be protected."""
    install_redaction_filter()
    stream = io.StringIO()
    late = logging.StreamHandler(stream)
    root = logging.getLogger()
    root.addHandler(late)
    try:
        logging.getLogger("late").info(
            "uri mongodb+srv://u:leakedpw@host/db"
        )
        assert "leakedpw" not in stream.getvalue()
    finally:
        root.removeHandler(late)
