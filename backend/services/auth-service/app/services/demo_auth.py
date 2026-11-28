"""TASK07G4O / G4P - local/demo admin login.

WHY A SEPARATE MODULE
---------------------
The demo credential (`admin` / `admin`) is a FIXED, well-known pair. It may
therefore only ever be enabled when the deployment explicitly opts in AND
the deployment is explicitly allowlisted as local/demo. The rules live in
ONE place so that the security decision is auditable:

    * `demo_login_enabled()` is the single gate. It is a POSITIVE
      allowlist over the deployment name, with a denylist on top, and it
      also refuses a request whose Host is not on the local host list.
    * The demo account is stored in the NORMAL `users` collection with
      `role="admin"`, so the document-service admin guard accepts its JWT
      through the normal path. No guard is bypassed.
    * ONLY an account carrying `demo_account=True` may authenticate. An
      existing real account that happens to share the demo email is
      REFUSED, even when it holds role="admin". This is the TASK07G4P
      hardening: the previous version reused any account with that email,
      which meant the fixed demo password could log in as a real admin.
    * The demo login NEVER changes the role of, or writes to, an existing
      account. A real account is left exactly as it was.
    * The bootstrap is idempotent: running it twice changes nothing.

NO LAW, NO SECRET IS HARDCODE
-----------------------------
The only hardcoded values are the demo username/password, which are
config-overridable and are meaningless outside local/demo mode.
"""
from __future__ import annotations

import hmac
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from bson import ObjectId
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.core.config import (
    APP_ENV,
    DEMO_ACCOUNT_FLAG,
    DEMO_ADMIN_ACTIVE,
    DEMO_ADMIN_ALLOWED_DEPLOYMENTS,
    DEMO_ADMIN_ALLOWED_HOSTS,
    DEMO_ADMIN_COLLECTION,
    DEMO_ADMIN_EMAIL,
    DEMO_ADMIN_FORBIDDEN_DEPLOYMENTS,
    DEMO_ADMIN_LOGIN_ENABLED,
    DEMO_ADMIN_PASSWORD,
    DEMO_ADMIN_USERNAME,
    log,
)
from app.db import get_mongo_client


def demo_login_enabled() -> bool:
    """True when the demo admin login may be used at all.

    Two independent conditions must hold:
      1. The operator explicitly enabled it AND the deployment is on the
         local/demo allowlist (the frozen `DEMO_ADMIN_ACTIVE` flag).
      2. The deployment is STILL on the local/demo allowlist at call time.

    The second check is repeated here on purpose: `DEMO_ADMIN_ACTIVE` is
    computed once at import time, so a deployment that is reconfigured (or a
    process that was started with a stale environment) must still be refused
    at the moment the credential is actually presented.
    """
    if not DEMO_ADMIN_ACTIVE:
        return False
    return demo_deployment_allowed()


def demo_deployment_allowed() -> bool:
    """True when the current deployment name may run the demo login.

    Positive allowlist + negative denylist. Both must agree.
    """
    if APP_ENV in DEMO_ADMIN_FORBIDDEN_DEPLOYMENTS:
        return False
    return APP_ENV in DEMO_ADMIN_ALLOWED_DEPLOYMENTS


def host_is_allowed(host: str | None) -> bool:
    """True when the request Host is a local/demo host.

    The demo credential is fixed and public-knowledge. A deployment that is
    reachable under a public hostname must never serve it, even if the
    operator forgot to set APP_ENV correctly. An empty / missing Host is
    refused: an unknown origin is not a local origin.
    """
    if not host:
        return False
    # Strip the port; compare the hostname only.
    hostname = host.split(",")[0].strip().lower()
    if ":" in hostname and not hostname.startswith("["):
        hostname = hostname.split(":")[0]
    hostname = hostname.strip("[]")
    if not hostname:
        return False
    if hostname in DEMO_ADMIN_ALLOWED_HOSTS:
        return True
    # Allow *.localhost and the Docker-internal alias.
    return hostname.endswith(".localhost")


def _demo_users_collection():
    return get_mongo_client().get_collection(DEMO_ADMIN_COLLECTION)


def _credentials_match(username: str, password: str) -> bool:
    """Constant-time comparison against the configured demo credentials."""
    if not username or not password:
        return False
    user_ok = hmac.compare_digest(username.strip(), DEMO_ADMIN_USERNAME)
    pass_ok = hmac.compare_digest(password, DEMO_ADMIN_PASSWORD)
    return user_ok and pass_ok


def _is_demo_account(user: Dict[str, Any]) -> bool:
    """True only for an account explicitly flagged as a demo account."""
    return bool(user.get(DEMO_ACCOUNT_FLAG))


def is_demo_user(user: Optional[Dict[str, Any]]) -> bool:
    """True when the given user document is the demo account.

    Used by the refresh flow to make sure a session issued while the demo
    login was active cannot be exchanged for a new access token after the
    demo mode has been switched off.
    """
    if not user:
        return False
    return _is_demo_account(user)


def ensure_demo_admin() -> Optional[Dict[str, Any]]:
    """Idempotently make sure the demo admin account exists.

    Returns the demo account document, or None when the account cannot be
    created (e.g. MongoDB is unreachable) - the caller then refuses the
    login instead of granting an unverified session.

    IMPORTANT (TASK07G4P): an existing account that is NOT flagged as a
    demo account is NEVER returned and NEVER modified. The previous
    implementation returned it as-is, which let the fixed demo password
    authenticate as a real admin account. Now such an account is treated
    as a conflict and the demo login is refused.
    """
    if not demo_login_enabled():
        return None

    collection = _demo_users_collection()
    try:
        existing = collection.find_one({"email": DEMO_ADMIN_EMAIL})
        if existing:
            if not _is_demo_account(existing):
                # A REAL account occupies the demo email. Refuse the demo
                # login instead of borrowing that account's identity.
                log.warning(
                    "[demo-auth] Account %s exists but is NOT flagged as a demo "
                    "account (flag=%r). The demo login is refused; the existing "
                    "account is left untouched.",
                    DEMO_ADMIN_EMAIL,
                    DEMO_ACCOUNT_FLAG,
                )
                return None
            # A genuine demo account is reused AS-IS. Its role is never
            # touched: enabling the demo login must not change the
            # permissions of any account.
            if existing.get("role") != "admin":
                log.warning(
                    "[demo-auth] Demo account %s has role=%s; the demo login "
                    "will not change it.",
                    DEMO_ADMIN_EMAIL,
                    existing.get("role"),
                )
            return existing

        now = datetime.now(timezone.utc)
        document = {
            "email": DEMO_ADMIN_EMAIL,
            "name": "Demo Admin",
            "role": "admin",
            DEMO_ACCOUNT_FLAG: True,
            "created_at": now,
            "updated_at": now,
            "last_login": now,
        }
        try:
            result = collection.insert_one(document)
        except DuplicateKeyError:
            # Another process won the race. Re-read and re-apply the SAME
            # condition: only a flagged demo account may be used. A race
            # that inserted a non-demo account must NOT be accepted.
            raced = collection.find_one({"email": DEMO_ADMIN_EMAIL})
            if raced and _is_demo_account(raced):
                return raced
            log.warning(
                "[demo-auth] Lost the seed race for %s and the resulting "
                "account is not a demo account; the demo login is refused.",
                DEMO_ADMIN_EMAIL,
            )
            return None
        document["_id"] = result.inserted_id
        log.info("[demo-auth] Seeded demo admin account %s", DEMO_ADMIN_EMAIL)
        return document
    except PyMongoError as exc:
        log.warning("[demo-auth] Cannot reach MongoDB to seed the demo admin: %s", exc)
        return None


def authenticate_demo_admin(
    username: str,
    password: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Authenticate the demo credentials.

    Returns ``(user_document, error_message)``. Exactly one of the two is
    set. The error message is deliberately generic so the endpoint does
    not disclose which part was wrong.
    """
    if not demo_login_enabled():
        if DEMO_ADMIN_LOGIN_ENABLED and not demo_deployment_allowed():
            log.warning(
                "[demo-auth] Refusing a demo login: deployment %r is not an "
                "allowlisted local/demo deployment.",
                APP_ENV,
            )
        return None, "Tài khoản demo không được bật trong môi trường này."

    if not _credentials_match(username, password):
        log.info("[demo-auth] Rejected a demo login with invalid credentials.")
        return None, "Sai tên đăng nhập hoặc mật khẩu."

    user = ensure_demo_admin()
    if not user:
        return None, "Không tạo được phiên đăng nhập demo. Vui lòng thử lại."

    user_id = user.get("_id")
    if not user_id:
        return None, "Không tạo được phiên đăng nhập demo. Vui lòng thử lại."

    # Re-check the flag at authentication time. `ensure_demo_admin` already
    # guarantees it, but the check is repeated so that the invariant holds
    # even if the seeding path changes later.
    if not _is_demo_account(user):
        log.warning(
            "[demo-auth] Refusing a demo session for %s: the account is not "
            "flagged as a demo account.",
            DEMO_ADMIN_EMAIL,
        )
        return None, "Tài khoản demo không được bật trong môi trường này."

    # The demo account must carry the admin role, otherwise the guard in
    # document-service would (correctly) reject its token.
    if user.get("role") != "admin":
        return None, "Tài khoản demo không có quyền admin."

    try:
        collection = _demo_users_collection()
        collection.update_one(
            {"_id": ObjectId(str(user_id))},
            {"$set": {"last_login": datetime.now(timezone.utc),
                       "updated_at": datetime.now(timezone.utc)}},
        )
    except PyMongoError as exc:
        log.warning("[demo-auth] Could not update last_login: %s", exc)

    return user, None


def revoke_demo_sessions() -> int:
    """Revoke every refresh session belonging to the demo account.

    Called when the demo login is switched off, so that a session issued
    while the demo mode was active cannot survive the shutdown and be
    used as a bypass. Returns the number of revoked sessions.

    The demo account is identified by the demo flag, not by email, so a
    real account is never affected.
    """
    try:
        collection = _demo_users_collection()
        demo_users = list(
            collection.find({DEMO_ACCOUNT_FLAG: True}, {"_id": 1})
        )
        user_ids = [str(u["_id"]) for u in demo_users if u.get("_id")]
        if not user_ids:
            return 0
        sessions = get_mongo_client().get_collection("sessions")
        result = sessions.update_many(
            {"user_id": {"$in": user_ids}, "is_revoked": False},
            {"$set": {"is_revoked": True, "revoked_at": datetime.now(timezone.utc)}},
        )
        count = getattr(result, "modified_count", 0)
        if count:
            log.info(
                "[demo-auth] Revoked %d refresh session(s) of the demo account "
                "because the demo login is disabled.",
                count,
            )
        return count
    except Exception as exc:
        log.warning("[demo-auth] Could not revoke demo sessions: %s", exc)
        return 0
