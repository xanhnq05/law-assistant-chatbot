"""Configuration & logging for the auth-service.

Loads env vars from a local .env (next to this service folder) and
from the legacy root .env (backend/.env) for backwards compatibility.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv


# ============================================================
# LOAD ENVIRONMENT VARIABLES
# ============================================================
# Order of preference (later wins):
#   1. service-local .env  -> services/auth-service/.env
#   2. repo-root .env      -> backend/.env
#   3. process env vars    -> already in os.environ
_SERVICE_DIR = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _SERVICE_DIR.parent.parent

load_dotenv(_SERVICE_DIR / ".env")
load_dotenv(_BACKEND_DIR / ".env")


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("auth-service")

# TASK07G4Q — Credential hygiene.
# The MongoDB URI embeds the account credentials. A root-level filter scrubs
# them from every log record (including exception tracebacks).
from app.core.redaction import install_redaction_filter  # noqa: E402

install_redaction_filter()


# ============================================================
# MONGO
# ============================================================
MONGODB_URI = os.getenv("MONGODB_URI")
MONGODB_USERNAME = os.getenv("MONGODB_USERNAME")
MONGODB_PASSWORD = os.getenv("MONGODB_PASSWORD")
DATABASE_NAME = os.getenv("DATABASE_NAME", "law_assistant")


# ============================================================
# GOOGLE OAUTH
# ============================================================
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")
GOOGLE_CLIENT_REDIRECT_URI = os.getenv(
    "GOOGLE_REDIRECT_URI",
    "http://localhost:8001/auth/google/callback",
)


# ============================================================
# JWT
# ============================================================
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "60"))

# Refresh token: lưu HASH trong collection `sessions`, gửi cho browser qua
# cookie HttpOnly (JavaScript không đọc được -> khó bị đánh cắp qua XSS).
JWT_REFRESH_EXPIRE_DAYS = int(os.getenv("JWT_REFRESH_EXPIRE_DAYS", "30"))
REFRESH_COOKIE_NAME = os.getenv("REFRESH_COOKIE_NAME", "tlpl_refresh")
# Chỉ gửi cookie tới /auth/* (refresh, logout), không gửi kèm /chats/*.
REFRESH_COOKIE_PATH = "/auth"
# Production (HTTPS): đặt REFRESH_COOKIE_SECURE=true.
# Nếu frontend và API khác *site*: REFRESH_COOKIE_SAMESITE=none (bắt buộc kèm Secure).
REFRESH_COOKIE_SECURE = os.getenv("REFRESH_COOKIE_SECURE", "false").strip().lower() in (
    "1", "true", "yes",
)
REFRESH_COOKIE_SAMESITE = os.getenv("REFRESH_COOKIE_SAMESITE", "lax").strip().lower()


# ============================================================
# DEMO ADMIN LOGIN (TASK07G4O - local/demo only)
# ============================================================
# The demo account exists so the admin console can be exercised locally
# without a Google account. It is a FIXED, well-known credential pair and
# is therefore only ever enabled when ALL of these hold:
#
#   1. DEMO_ADMIN_LOGIN_ENABLED is explicitly true, AND
#   2. APP_ENV is in the local/demo deployment allowlist, AND
#   3. the deployment is named in DEMO_ADMIN_ALLOWED_DEPLOYMENTS.
#
# SECURITY CONTRACT (hardened in TASK07G4P):
#   * Disabled by default. Turning it on is an explicit, local decision.
#   * The deployment allowlist is a POSITIVE list. Anything not named in it
#     is refused, even if DEMO_ADMIN_LOGIN_ENABLED=true. This closes the
#     "APP_ENV != production is too loose" hole: an unset/typo APP_ENV, a
#     "staging" or "prod" environment, or a preview deployment are all
#     refused by default.
#   * A deployment is refused when the host looks public. A deployment that
#     is reachable from the internet must never serve the fixed credential.
#   * The demo account is seeded into the SAME `users` collection as a normal
#     user, with role="admin", so the existing `auth_guard` in document-service
#     accepts its JWT without any change to the guard contract.
#   * ONLY an account that carries `demo_account=True` may authenticate
#     through the demo login. An existing real account that happens to share
#     the demo email is REFUSED - even when it holds role="admin". The demo
#     login never reuses, upgrades or re-labels a real account.
#   * No JWT secret, signing key or cloud credential is hardcoded.
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()

# Deployment names that are allowed to run the demo login. A POSITIVE list:
# an environment that is not named here is refused. "production", "prod",
# "staging", "preview" and "public" are deliberately absent.
DEMO_ADMIN_ALLOWED_DEPLOYMENTS = frozenset(
    e.strip().lower()
    for e in os.getenv(
        "DEMO_ADMIN_ALLOWED_DEPLOYMENTS",
        "local,localhost,dev,development,demo,test",
    ).split(",")
    if e.strip()
)

# Deployments that are NEVER allowed to serve the demo login, whatever the
# allowlist says. This is a denylist on top of the allowlist so that a
# misconfigured allowlist cannot re-open a public deployment.
DEMO_ADMIN_FORBIDDEN_DEPLOYMENTS = frozenset(
    e.strip().lower()
    for e in os.getenv(
        "DEMO_ADMIN_FORBIDDEN_DEPLOYMENTS",
        "production,prod,staging,stage,preview,public,live,release",
    ).split(",")
    if e.strip()
)

# Hostnames / origins the demo deployment may be served from. A request that
# arrives with a Host that is not on this list is refused. Empty means
# "no host restriction configured", which is treated as NOT safe for a
# public deployment.
DEMO_ADMIN_ALLOWED_HOSTS = frozenset(
    e.strip().lower()
    for e in os.getenv(
        "DEMO_ADMIN_ALLOWED_HOSTS",
        "localhost,127.0.0.1,0.0.0.0,host.docker.internal",
    ).split(",")
    if e.strip()
)

DEMO_ADMIN_LOGIN_ENABLED = (
    os.getenv("DEMO_ADMIN_LOGIN_ENABLED", "false").strip().lower()
    in ("1", "true", "yes", "on")
)
DEMO_ADMIN_USERNAME = os.getenv("DEMO_ADMIN_USERNAME", "admin").strip()
DEMO_ADMIN_PASSWORD = os.getenv("DEMO_ADMIN_PASSWORD", "admin").strip()
# NOTE: the default domain must be one that `pydantic.EmailStr` accepts.
# `*.local` / `*.test` / `*.invalid` are special-use domains and are
# rejected by email-validator, which made `/auth/me` fail with HTTP 500
# for the seeded demo account. `example.com` is reserved by RFC 2606 for
# documentation and can never be a real mailbox.
DEMO_ADMIN_EMAIL = os.getenv(
    "DEMO_ADMIN_EMAIL", f"{DEMO_ADMIN_USERNAME}@example.com"
).strip().lower()

# The demo account lives in the normal `users` collection so that the
# document-service admin guard resolves it exactly like a real account.
DEMO_ADMIN_COLLECTION = os.getenv(
    "DEMO_ADMIN_COLLECTION", "users"
).strip()

# The flag that marks an account as a REAL demo account. Only an account
# carrying this exact flag may authenticate through the demo login.
DEMO_ACCOUNT_FLAG = os.getenv("DEMO_ACCOUNT_FLAG", "demo_account").strip()


def _demo_deployment_allowed() -> bool:
    """True when the current deployment may run the demo login at all.

    Positive allowlist + negative denylist. Both must agree.
    """
    if APP_ENV in DEMO_ADMIN_FORBIDDEN_DEPLOYMENTS:
        return False
    return APP_ENV in DEMO_ADMIN_ALLOWED_DEPLOYMENTS


# A demo account is only usable when the demo login is explicitly enabled
# AND the deployment is explicitly allowlisted as local/demo.
DEMO_ADMIN_ACTIVE = (
    DEMO_ADMIN_LOGIN_ENABLED and _demo_deployment_allowed()
)


# ============================================================
# SERVICE
# ============================================================
SERVICE_NAME = "auth-service"
SERVICE_PORT = int(os.getenv("AUTH_SERVICE_PORT", "8001"))
# Where to redirect the browser after OAuth success (frontend).
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5500")
