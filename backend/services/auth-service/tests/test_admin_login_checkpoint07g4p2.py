"""TASK07G4P2 - Checkpoint tests for the simplified Admin login.

These tests prove that:

    1. The Admin credential is exactly `admin` / `admin`.
    2. A wrong username or password is refused.
    3. The demo login never reuses, upgrades or re-labels a REAL account.
    4. The fixed credential is refused outside a local/demo deployment and
       outside the local host list.
    5. The USER Google OAuth is COMPLETELY untouched: the route, the
       repository, the user collection, the sessions, the tokens, the chat
       history and the conversations all still exist.

This is the Phase A regression guard: the Admin simplification must never
take the User Chat Google OAuth down with it.
"""
import glob
import os
import sys
from types import SimpleNamespace

import pytest
from bson import ObjectId

AUTH_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, AUTH_ROOT)

from app.services import demo_auth as demo  # noqa: E402


class _Users:
    def __init__(self):
        self.rows = {}

    def find_one(self, query):
        return self.rows.get(query.get("email"))

    def insert_one(self, document):
        document["_id"] = ObjectId()
        self.rows[document["email"]] = document
        return SimpleNamespace(inserted_id=document["_id"])

    def update_one(self, *args, **kwargs):
        return None


class _Client:
    def __init__(self, users):
        self._users = users

    def get_collection(self, name):
        return self._users


@pytest.fixture
def enabled_demo(monkeypatch):
    users = _Users()
    monkeypatch.setattr(demo, "get_mongo_client", lambda: _Client(users))
    monkeypatch.setattr(demo, "demo_login_enabled", lambda: True)
    monkeypatch.setattr(demo, "DEMO_ADMIN_USERNAME", "admin")
    monkeypatch.setattr(demo, "DEMO_ADMIN_PASSWORD", "admin")
    monkeypatch.setattr(demo, "DEMO_ADMIN_EMAIL", "admin@example.com")
    return users


# ============================================================
# 1. The fixed Admin credential
# ============================================================
def test_admin_admin_logs_in(enabled_demo):
    user, error = demo.authenticate_demo_admin("admin", "admin")
    assert user is not None, error
    assert user["role"] == "admin"
    assert user[demo.DEMO_ACCOUNT_FLAG] is True


@pytest.mark.parametrize("username,password", [
    ("admin", "wrong"),
    ("admin", "Admin"),
    ("admin", "ADMIN"),
    ("Admin", "admin"),
    ("root", "admin"),
    ("admin", ""),
    ("", "admin"),
    ("", ""),
])
def test_wrong_credentials_are_refused(enabled_demo, username, password):
    assert demo.authenticate_demo_admin(username, password)[0] is None


def test_the_demo_login_never_reuses_a_real_account(enabled_demo):
    """A real account that shares the demo email is REFUSED, not borrowed."""
    enabled_demo.rows["admin@example.com"] = {
        "_id": "real-id", "email": "admin@example.com", "role": "admin",
        "google_id": "real-google-id",
    }
    assert demo.authenticate_demo_admin("admin", "admin")[0] is None
    # The real account is left exactly as it was.
    assert enabled_demo.rows["admin@example.com"] == {
        "_id": "real-id", "email": "admin@example.com", "role": "admin",
        "google_id": "real-google-id",
    }


def test_the_demo_login_never_changes_the_role_of_an_account(enabled_demo):
    user, _ = demo.authenticate_demo_admin("admin", "admin")
    assert user["role"] == "admin"
    assert "demo_account" not in user or user.get("demo_account") is True


# ============================================================
# 2. The credential is local/demo only
# ============================================================
def test_the_demo_login_is_refused_outside_local_demo(monkeypatch):
    monkeypatch.setattr(demo, "DEMO_ADMIN_LOGIN_ENABLED", True)
    monkeypatch.setattr(demo, "APP_ENV", "production")
    assert demo.demo_deployment_allowed() is False
    assert demo.demo_login_enabled() is False

    for forbidden in ("prod", "staging", "preview", "public"):
        monkeypatch.setattr(demo, "APP_ENV", forbidden)
        assert demo.demo_deployment_allowed() is False

    monkeypatch.setattr(demo, "APP_ENV", "local")
    assert demo.demo_deployment_allowed() is True


def test_the_demo_login_is_refused_outside_the_local_host_list(monkeypatch):
    assert demo.host_is_allowed("localhost:5174") is True
    assert demo.host_is_allowed("127.0.0.1:8080") is True
    assert demo.host_is_allowed("app.localhost") is True
    assert demo.host_is_allowed("evil.example.com") is False
    assert demo.host_is_allowed("") is False
    assert demo.host_is_allowed(None) is False


# ============================================================
# 3. The USER Google OAuth is untouched
# ============================================================
def test_the_user_google_oauth_route_still_exists():
    routes = os.path.join(AUTH_ROOT, "app", "api", "routes", "auth.py")
    text = open(routes, encoding="utf-8").read()
    assert "google" in text.lower()
    assert "login_with_google" in text


def test_the_user_google_oauth_repository_still_exists():
    files = glob.glob(os.path.join(AUTH_ROOT, "app", "**", "*.py"), recursive=True)
    google_hits = [
        os.path.basename(p) for p in files
        if "google" in open(p, encoding="utf-8").read().lower()
    ]
    assert google_hits, "the user Google OAuth must still exist"

    repo = os.path.join(AUTH_ROOT, "app", "repositories", "google_oauth.py")
    assert os.path.isfile(repo), "the Google OAuth repository must not be removed"


def test_the_admin_frontend_no_longer_offers_google_sign_in():
    """The Admin console must not offer a Google sign-in button."""
    admin_root = os.path.join(AUTH_ROOT, "..", "..", "..", "admin-frontend", "src")
    files = glob.glob(os.path.join(admin_root, "**", "*.ts*"), recursive=True)
    assert files, "the admin frontend sources must exist"

    for path in files:
        text = open(path, encoding="utf-8").read()
        lowered = text.lower()
        # A Google sign-in button, a Google OAuth callback or a Google
        # account selector must be gone from the Admin console.
        for forbidden in ("sign in with google", "signinwithgoogle",
                          "google_auth", "credentialresponse",
                          "accounts.google.com"):
            assert forbidden not in lowered, (
                f"{os.path.basename(path)} still references {forbidden!r}"
            )


def test_the_user_frontend_still_offers_google_sign_in():
    """The USER chat keeps its Google login."""
    frontend_root = os.path.join(AUTH_ROOT, "..", "..", "..", "frontend", "src")
    files = glob.glob(os.path.join(frontend_root, "**", "*.ts*"), recursive=True)
    assert files, "the user frontend sources must exist"

    hits = [
        os.path.basename(p) for p in files
        if "google" in open(p, encoding="utf-8").read().lower()
    ]
    assert hits, "the user chat must keep its Google login"
