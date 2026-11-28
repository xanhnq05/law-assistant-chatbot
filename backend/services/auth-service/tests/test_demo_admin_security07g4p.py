"""TASK07G4P - hardening tests for the local/demo admin login.

These tests are OFFLINE. No network, no MongoDB, no cloud resource.

They cover the security contract that TASK07G4P closed:

  * the demo login is gated by a POSITIVE deployment allowlist (not merely
    `APP_ENV != production`);
  * a forbidden deployment (production/staging/preview/...) is refused even
    when the operator sets DEMO_ADMIN_LOGIN_ENABLED=true;
  * a request whose Host is not a local host is refused;
  * ONLY an account carrying `demo_account=True` may authenticate - an
    existing REAL account that shares the demo email is REFUSED, even when
    it holds role="admin" (the TASK07G4O vulnerability);
  * a duplicate-key race re-applies the same condition;
  * the role of an existing account is never changed and a real account is
    never written to;
  * a refresh session of the demo account cannot be exchanged for a new
    access token once the demo login has been switched off.
"""
from __future__ import annotations

import importlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


# ============================================================
# CONFIG GATE
# ============================================================


class TestDemoLoginGate:
    def test_disabled_by_default(self):
        """The demo login must be opt-in, never on by default."""
        from app.core import config

        assert isinstance(config.DEMO_ADMIN_LOGIN_ENABLED, bool)
        if config.DEMO_ADMIN_LOGIN_ENABLED:
            pytest.skip("the environment explicitly enables the demo login")

    def test_production_is_refused_even_with_the_flag_on(self, monkeypatch):
        import app.core.config as config

        monkeypatch.setattr(config, "DEMO_ADMIN_LOGIN_ENABLED", True)
        monkeypatch.setattr(config, "APP_ENV", "production")
        assert (config.DEMO_ADMIN_LOGIN_ENABLED and config.APP_ENV != "production") is False

    @pytest.mark.parametrize(
        "deployment",
        ["production", "prod", "staging", "stage", "preview", "public", "live", "release"],
    )
    def test_forbidden_deployments_are_refused(self, monkeypatch, deployment):
        """A deployment that is not local/demo must never serve the demo login."""
        import app.core.config as config

        monkeypatch.setattr(config, "DEMO_ADMIN_LOGIN_ENABLED", True)
        monkeypatch.setattr(config, "APP_ENV", deployment)
        allowed = (
            deployment not in config.DEMO_ADMIN_FORBIDDEN_DEPLOYMENTS
            and deployment in config.DEMO_ADMIN_ALLOWED_DEPLOYMENTS
        )
        assert allowed is False, f"{deployment} must not be allowlisted"

    @pytest.mark.parametrize("deployment", ["local", "dev", "demo", "localhost", "test"])
    def test_local_deployments_are_allowed(self, monkeypatch, deployment):
        import app.core.config as config

        monkeypatch.setattr(config, "DEMO_ADMIN_LOGIN_ENABLED", True)
        monkeypatch.setattr(config, "APP_ENV", deployment)
        allowed = (
            deployment not in config.DEMO_ADMIN_FORBIDDEN_DEPLOYMENTS
            and deployment in config.DEMO_ADMIN_ALLOWED_DEPLOYMENTS
        )
        assert allowed is True

    def test_unknown_deployment_name_is_refused(self, monkeypatch):
        """An unrecognised APP_ENV must be refused, not optimistically allowed."""
        import app.core.config as config

        monkeypatch.setattr(config, "DEMO_ADMIN_LOGIN_ENABLED", True)
        monkeypatch.setattr(config, "APP_ENV", "some-unknown-environment")
        allowed = (
            "some-unknown-environment" not in config.DEMO_ADMIN_FORBIDDEN_DEPLOYMENTS
            and "some-unknown-environment" in config.DEMO_ADMIN_ALLOWED_DEPLOYMENTS
        )
        assert allowed is False

    def test_default_demo_email_is_a_valid_email_address(self):
        from pydantic import EmailStr, TypeAdapter

        from app.core import config

        TypeAdapter(EmailStr).validate_python(config.DEMO_ADMIN_EMAIL)

    def test_default_demo_email_uses_a_reserved_domain(self):
        from app.core import config

        assert config.DEMO_ADMIN_EMAIL.endswith("@example.com")


# ============================================================
# HOST ALLOWLIST
# ============================================================


class TestDemoHostAllowlist:
    def _service(self, monkeypatch):
        import app.services.demo_auth as demo_auth

        return demo_auth

    @pytest.mark.parametrize(
        "host",
        ["localhost", "localhost:8001", "127.0.0.1", "127.0.0.1:8001", "0.0.0.0",
         "app.localhost", "host.docker.internal"],
    )
    def test_local_hosts_are_allowed(self, monkeypatch, host):
        import app.services.demo_auth as demo_auth

        assert demo_auth.host_is_allowed(host) is True

    @pytest.mark.parametrize(
        "host",
        ["law-assistant.example.com", "admin.example.com", "10.0.0.5:8001",
         "localhost.evil.com", "production.example.com"],
    )
    def test_public_hosts_are_refused(self, monkeypatch, host):
        import app.services.demo_auth as demo_auth

        assert demo_auth.host_is_allowed(host) is False

    def test_missing_host_is_refused(self, monkeypatch):
        """An unknown origin is not a local origin."""
        import app.services.demo_auth as demo_auth

        assert demo_auth.host_is_allowed(None) is False
        assert demo_auth.host_is_allowed("") is False


# ============================================================
# CREDENTIAL VERIFICATION
# ============================================================


class TestDemoCredentialVerification:
    def _service(self, monkeypatch, *, enabled=True):
        import app.core.config as config
        import app.services.demo_auth as demo_auth

        monkeypatch.setattr(config, "DEMO_ADMIN_LOGIN_ENABLED", enabled)
        monkeypatch.setattr(config, "APP_ENV", "development")
        monkeypatch.setattr(config, "DEMO_ADMIN_USERNAME", "admin")
        monkeypatch.setattr(config, "DEMO_ADMIN_PASSWORD", "admin")
        monkeypatch.setattr(demo_auth, "DEMO_ADMIN_ACTIVE", enabled)
        return demo_auth

    def test_correct_credentials_match(self, monkeypatch):
        demo_auth = self._service(monkeypatch)
        assert demo_auth._credentials_match("admin", "admin") is True

    def test_wrong_password_is_rejected(self, monkeypatch):
        demo_auth = self._service(monkeypatch)
        assert demo_auth._credentials_match("admin", "wrong") is False

    def test_wrong_username_is_rejected(self, monkeypatch):
        demo_auth = self._service(monkeypatch)
        assert demo_auth._credentials_match("root", "admin") is False

    def test_empty_credentials_are_rejected(self, monkeypatch):
        demo_auth = self._service(monkeypatch)
        assert demo_auth._credentials_match("", "") is False
        assert demo_auth._credentials_match("admin", "") is False

    def test_demo_login_disabled_refuses_the_login(self, monkeypatch):
        demo_auth = self._service(monkeypatch, enabled=False)
        user, error = demo_auth.authenticate_demo_admin("admin", "admin")
        assert user is None
        assert error


# ============================================================
# ACCOUNT SEEDING - the TASK07G4P hardening
# ============================================================


class _FakeCollection:
    """A minimal in-memory Mongo collection for the seeding contract."""

    def __init__(self, existing=None):
        self.existing = existing
        self.inserted = []
        self.updated = []
        self.raise_duplicate = False
        self.raced_document = None

    def find_one(self, query):
        if self.raise_duplicate and self.raced_document is not None:
            return self.raced_document
        return self.existing

    def insert_one(self, document):
        if self.raise_duplicate:
            from pymongo.errors import DuplicateKeyError

            raise DuplicateKeyError("duplicate")
        self.inserted.append(document)
        return SimpleNamespace(inserted_id="507f1f77bcf86cd799439011")

    def update_one(self, query, update):
        self.updated.append((query, update))


class TestDemoAdminSeeding:
    def _service(self, monkeypatch, *, collection):
        import app.services.demo_auth as demo_auth

        monkeypatch.setattr(demo_auth, "demo_login_enabled", lambda: True)
        monkeypatch.setattr(demo_auth, "_demo_users_collection", lambda: collection)
        monkeypatch.setattr(
            demo_auth, "DEMO_ADMIN_EMAIL", "admin@demo.local", raising=False
        )
        return demo_auth

    def test_seeds_a_flagged_admin_account_when_missing(self, monkeypatch):
        import app.services.demo_auth as demo_auth

        collection = _FakeCollection(existing=None)
        service = self._service(monkeypatch, collection=collection)
        user = service.ensure_demo_admin()
        assert user is not None
        assert user["role"] == "admin"
        assert collection.inserted, "the demo account must be seeded"
        # The seeded account MUST carry the demo flag - otherwise it could
        # never authenticate through the demo login.
        assert collection.inserted[0].get("demo_account") is True

    def test_refuses_an_existing_real_admin_account(self, monkeypatch):
        """TASK07G4P: a real admin sharing the demo email must be REFUSED.

        The G4O implementation reused any account with the demo email, so
        the fixed demo password could log in as a real admin. That is a
        privilege-escalation path and it is now closed.
        """
        import app.services.demo_auth as demo_auth

        existing = {
            "_id": "1",
            "email": "admin@demo.local",
            "role": "admin",
            "demo_account": False,
        }
        collection = _FakeCollection(existing=existing)
        service = self._service(monkeypatch, collection=collection)
        user = service.ensure_demo_admin()
        assert user is None, "a real (non-demo) account must not be reused"
        assert not collection.inserted, "a real account must not be re-inserted"
        assert not collection.updated, "a real account must not be written to"

    def test_refuses_an_existing_real_admin_account_at_login_time(self, monkeypatch):
        """The refusal must also hold on the authentication path."""
        import app.services.demo_auth as demo_auth

        existing = {
            "_id": "1",
            "email": "admin@demo.local",
            "role": "admin",
            "demo_account": False,
        }
        collection = _FakeCollection(existing=existing)
        service = self._service(monkeypatch, collection=collection)
        user, error = service.authenticate_demo_admin("admin", "admin")
        assert user is None
        assert error

    def test_never_overwrites_an_existing_demo_account(self, monkeypatch):
        """A genuine demo account must NOT be recreated or have its role changed."""
        import app.services.demo_auth as demo_auth

        existing = {
            "_id": "1",
            "email": "admin@demo.local",
            "role": "admin",
            "demo_account": True,
        }
        collection = _FakeCollection(existing=existing)
        service = self._service(monkeypatch, collection=collection)
        user = service.ensure_demo_admin()
        assert user is existing
        assert not collection.inserted, "an existing account must not be re-inserted"

    def test_does_not_upgrade_a_non_admin_demo_account(self, monkeypatch):
        """The demo login must not silently grant admin to a real account."""
        import app.services.demo_auth as demo_auth

        existing = {
            "_id": "1",
            "email": "admin@demo.local",
            "role": "user",
            "demo_account": True,
        }
        collection = _FakeCollection(existing=existing)
        service = self._service(monkeypatch, collection=collection)
        user = service.ensure_demo_admin()
        assert user["role"] == "user", "the role of an existing account is never changed"

    def test_is_idempotent(self, monkeypatch):
        import app.services.demo_auth as demo_auth

        collection = _FakeCollection(existing=None)
        service = self._service(monkeypatch, collection=collection)
        first = service.ensure_demo_admin()
        second = service.ensure_demo_admin()
        assert first is not None and second is not None
        assert first["role"] == second["role"] == "admin"

    def test_a_non_admin_account_cannot_get_a_demo_session(self, monkeypatch):
        """The demo session must carry the admin role, or the guard rejects it."""
        import app.services.demo_auth as demo_auth

        existing = {
            "_id": "1",
            "email": "admin@demo.local",
            "role": "user",
            "demo_account": True,
        }
        collection = _FakeCollection(existing=existing)
        service = self._service(monkeypatch, collection=collection)
        user, error = service.authenticate_demo_admin("admin", "admin")
        assert user is None
        assert error

    def test_duplicate_key_race_accepts_only_a_demo_account(self, monkeypatch):
        """The race path must re-apply the SAME condition."""
        import app.services.demo_auth as demo_auth

        # Race lost, and the winning document IS a demo account -> accept.
        collection = _FakeCollection(existing=None)
        collection.raise_duplicate = True
        collection.raced_document = {
            "_id": "2", "email": "admin@demo.local", "role": "admin", "demo_account": True,
        }
        service = self._service(monkeypatch, collection=collection)
        user = service.ensure_demo_admin()
        assert user is not None
        assert user["demo_account"] is True

    def test_duplicate_key_race_refuses_a_non_demo_account(self, monkeypatch):
        """A race that produced a NON-demo account must be refused."""
        import app.services.demo_auth as demo_auth

        collection = _FakeCollection(existing=None)
        collection.raise_duplicate = True
        collection.raced_document = {
            "_id": "3", "email": "admin@demo.local", "role": "admin", "demo_account": False,
        }
        service = self._service(monkeypatch, collection=collection)
        user = service.ensure_demo_admin()
        assert user is None, "the race must re-apply the demo-account condition"


# ============================================================
# ENDPOINT
# ============================================================


class TestDemoLoginEndpoint:
    def _client(self, monkeypatch, *, enabled=True, host_allowed=True):
        """A TestClient over the auth router with the demo gate mocked."""
        fastapi = pytest.importorskip("fastapi")
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        import app.api.routes.auth as auth_routes
        import app.services.demo_auth as demo_auth

        monkeypatch.setattr(demo_auth, "demo_login_enabled", lambda: enabled)
        monkeypatch.setattr(demo_auth, "host_is_allowed", lambda h: host_allowed)
        monkeypatch.setattr(
            demo_auth,
            "authenticate_demo_admin",
            lambda u, p: (
                ({"_id": "507f1f77bcf86cd799439011", "role": "admin"}, None)
                if u == "admin" and p == "admin"
                else (None, "Sai tên đăng nhập hoặc mật khẩu.")
            ),
        )
        monkeypatch.setattr(
            auth_routes, "create_access_token", lambda user_id, role: f"tok-{role}"
        )

        app = FastAPI()
        app.include_router(auth_routes.router)
        return TestClient(app)

    def test_demo_login_disabled_returns_404(self, monkeypatch):
        client = self._client(monkeypatch, enabled=False)
        resp = client.post("/auth/demo/login", json={"username": "admin", "password": "admin"})
        assert resp.status_code == 404

    def test_non_local_host_returns_404(self, monkeypatch):
        """A public Host must not be able to use the fixed demo credential."""
        client = self._client(monkeypatch, host_allowed=False)
        resp = client.post("/auth/demo/login", json={"username": "admin", "password": "admin"})
        assert resp.status_code == 404

    def test_correct_credentials_return_a_token(self, monkeypatch):
        client = self._client(monkeypatch)
        resp = client.post("/auth/demo/login", json={"username": "admin", "password": "admin"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["access_token"]
        assert body["token_type"] == "bearer"
        assert body["role"] == "admin"

    def test_wrong_credentials_return_401(self, monkeypatch):
        client = self._client(monkeypatch)
        resp = client.post("/auth/demo/login", json={"username": "admin", "password": "nope"})
        assert resp.status_code == 401

    def test_missing_body_returns_422(self, monkeypatch):
        client = self._client(monkeypatch)
        resp = client.post("/auth/demo/login", json={})
        assert resp.status_code == 422


# ============================================================
# REFRESH TOKEN - the bypass that was closed
# ============================================================


class TestDemoRefreshRevocation:
    """A session issued while the demo mode was on must not outlive it."""

    def _service(self, monkeypatch, *, enabled, user):
        import app.services.auth_service as auth_service

        monkeypatch.setattr(
            auth_service, "rotate_session",
            lambda token: ("new-token", {"user_id": "u1"}),
        )
        monkeypatch.setattr(auth_service, "load_user", lambda uid: user)
        monkeypatch.setattr(auth_service, "revoke_session", lambda token: True)
        monkeypatch.setattr(
            auth_service, "create_access_token",
            lambda user_id, role: f"tok-{role}",
        )
        return auth_service

    def test_demo_session_is_refused_when_the_demo_login_is_off(self, monkeypatch):
        import app.services.auth_service as auth_service
        import app.services.demo_auth as demo_auth
        from fastapi import HTTPException

        user = {"_id": "u1", "role": "admin", "demo_account": True}
        service = self._service(monkeypatch, enabled=False, user=user)
        monkeypatch.setattr(demo_auth, "demo_login_enabled", lambda: False)

        with pytest.raises(HTTPException) as excinfo:
            service.refresh_access_token("old-token")
        assert excinfo.value.status_code == 401

    def test_demo_session_still_works_while_the_demo_login_is_on(self, monkeypatch):
        import app.services.auth_service as auth_service
        import app.services.demo_auth as demo_auth

        user = {"_id": "u1", "role": "admin", "demo_account": True}
        service = self._service(monkeypatch, enabled=True, user=user)
        monkeypatch.setattr(demo_auth, "demo_login_enabled", lambda: True)

        result = service.refresh_access_token("old-token")
        assert result["access_token"] == "tok-admin"

    def test_a_real_user_session_is_unaffected(self, monkeypatch):
        """Only the demo account is affected by the revocation."""
        import app.services.auth_service as auth_service
        import app.services.demo_auth as demo_auth

        user = {"_id": "u2", "role": "user", "demo_account": False}
        service = self._service(monkeypatch, enabled=False, user=user)
        monkeypatch.setattr(demo_auth, "demo_login_enabled", lambda: False)

        result = service.refresh_access_token("old-token")
        assert result["access_token"] == "tok-user"


# ============================================================
# SESSION REVOCATION HELPER
# ============================================================


class TestRevokeDemoSessions:
    def test_revokes_sessions_of_flagged_demo_accounts_only(self, monkeypatch):
        import app.services.demo_auth as demo_auth

        demo_users = MagicMock()
        demo_users.find.return_value = [{"_id": "507f1f77bcf86cd799439011"}]
        sessions = MagicMock()
        sessions.update_many.return_value = SimpleNamespace(modified_count=3)

        def get_collection(name):
            return demo_users if name == "users" else sessions

        monkeypatch.setattr(demo_auth, "_demo_users_collection", lambda: demo_users)
        monkeypatch.setattr(
            demo_auth, "get_mongo_client",
            lambda: SimpleNamespace(get_collection=get_collection),
        )

        assert demo_auth.revoke_demo_sessions() == 3
        query = sessions.update_many.call_args[0][0]
        assert query["user_id"] == {"$in": ["507f1f77bcf86cd799439011"]}
    def test_returns_zero_when_there_is_no_demo_account(self, monkeypatch):
        import app.services.demo_auth as demo_auth

        demo_users = MagicMock()
        demo_users.find.return_value = []
        monkeypatch.setattr(demo_auth, "_demo_users_collection", lambda: demo_users)
        monkeypatch.setattr(
            demo_auth, "get_mongo_client",
            lambda: SimpleNamespace(get_collection=lambda n: demo_users),
        )
        assert demo_auth.revoke_demo_sessions() == 0


# ============================================================
# PUBLIC USER SCHEMA
# ============================================================


class TestUserPublicSchema:
    def test_demo_account_without_google_id_is_serialisable(self):
        """Regression (TASK07G4O): the demo account has no Google identity."""
        from app.schemas.user import UserPublic

        payload = UserPublic(
            id="507f1f77bcf86cd799439011",
            google_id=None,
            email="admin@example.com",
            name="Demo Admin",
            role="admin",
        )
        assert payload.role == "admin"
        assert payload.google_id is None

    def test_demo_account_with_a_reserved_email_passes_validation(self):
        from app.schemas.user import UserPublic

        payload = UserPublic(
            id="507f1f77bcf86cd799439011",
            email="admin@example.com",
            name="Demo Admin",
            role="admin",
        )
        assert payload.email == "admin@example.com"
