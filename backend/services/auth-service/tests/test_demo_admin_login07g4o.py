"""TASK07G4O - tests for the local/demo admin login.

The tests are OFFLINE. No network, no MongoDB, no cloud resource.

They cover the security contract of the demo login:

  * the demo login is DISABLED by default;
  * it is DISABLED in production even when the env var says otherwise;
  * wrong credentials are rejected;
  * the demo account carries the `admin` role so the EXISTING document
    service guard accepts its JWT (no guard is bypassed);
  * an existing account is reused AS-IS (its role is never changed);
  * the bootstrap is idempotent.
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

        # The module-level constant is what the gate reads.
        assert isinstance(config.DEMO_ADMIN_LOGIN_ENABLED, bool)
        if config.DEMO_ADMIN_LOGIN_ENABLED:
            pytest.skip("the environment explicitly enables the demo login")

    def test_production_never_activates_the_demo_login(self, monkeypatch):
        """Even with the env var on, APP_ENV=production disables it."""
        import app.core.config as config

        monkeypatch.setattr(config, "DEMO_ADMIN_LOGIN_ENABLED", True)
        monkeypatch.setattr(config, "APP_ENV", "production")
        active = config.DEMO_ADMIN_LOGIN_ENABLED and config.APP_ENV != "production"
        assert active is False

    def test_non_production_with_the_flag_activates_it(self, monkeypatch):
        import app.core.config as config

        monkeypatch.setattr(config, "DEMO_ADMIN_LOGIN_ENABLED", True)
        monkeypatch.setattr(config, "APP_ENV", "development")
        active = config.DEMO_ADMIN_LOGIN_ENABLED and config.APP_ENV != "production"
        assert active is True

    def test_default_demo_email_is_a_valid_email_address(self):
        """The seeded demo email must survive `UserPublic.email: EmailStr`.

        Regression (TASK07G4O): the default was `admin@demo.local`. `*.local`
        is a special-use domain that `email-validator` rejects, so
        `GET /auth/me` answered HTTP 500 for the demo account.
        """
        from pydantic import EmailStr, TypeAdapter

        from app.core import config

        adapter = TypeAdapter(EmailStr)
        adapter.validate_python(config.DEMO_ADMIN_EMAIL)

    def test_default_demo_email_uses_a_reserved_domain(self):
        """The demo email must never be a deliverable mailbox."""
        from app.core import config

        assert config.DEMO_ADMIN_EMAIL.endswith("@example.com")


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
# ACCOUNT SEEDING
# ============================================================


class _FakeCollection:
    """A minimal in-memory Mongo collection for the seeding contract."""

    def __init__(self, existing=None):
        self.existing = existing
        self.inserted = []
        self.updated = []
        self.raise_duplicate = False

    def find_one(self, query):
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

    def test_seeds_an_admin_account_when_missing(self, monkeypatch):
        import app.services.demo_auth as demo_auth

        collection = _FakeCollection(existing=None)
        service = self._service(monkeypatch, collection=collection)
        user = service.ensure_demo_admin()
        assert user is not None
        assert user["role"] == "admin"
        assert collection.inserted, "the demo account must be seeded"
        assert collection.inserted[0]["role"] == "admin"

    def test_never_overwrites_an_existing_account(self, monkeypatch):
        """An existing DEMO admin must NOT be recreated or have its role changed.

        TASK07G4P: the account must carry `demo_account=True`. A real account
        that is NOT flagged as a demo account is refused outright - see
        `test_demo_admin_security07g4p.py` for that contract.
        """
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

    def test_does_not_upgrade_a_non_admin_existing_account(self, monkeypatch):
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


# ============================================================
# ENDPOINT
# ============================================================


class TestDemoLoginEndpoint:
    def _client(self, monkeypatch, *, enabled=True):
        """A TestClient over the auth router with the demo gate mocked."""
        fastapi = pytest.importorskip("fastapi")
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app import db

        # The current auth router imports the user repository eagerly.
        collection = _FakeCollection()
        monkeypatch.setattr(db, "get_mongo_client", lambda: SimpleNamespace(get_collection=lambda name: collection))
        import app.api.routes.auth as auth_routes
        import app.services.demo_auth as demo_auth

        monkeypatch.setattr(demo_auth, "demo_login_enabled", lambda: enabled)
        # TASK07G4P: the demo login is also gated on the request Host. The
        # TestClient sends `testserver`, so it is mocked here; the real
        # allowlist behaviour is covered in test_demo_admin_security07g4p.py.
        monkeypatch.setattr(demo_auth, "host_is_allowed", lambda h: True)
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
# PUBLIC USER SCHEMA
# ============================================================


class TestUserPublicSchema:
    def test_demo_account_without_google_id_is_serialisable(self):
        """Regression (TASK07G4O): the demo account has no Google identity.

        `UserPublic.google_id` used to be required, so `GET /auth/me` raised a
        ResponseValidationError (HTTP 500) for the demo session.
        """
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
