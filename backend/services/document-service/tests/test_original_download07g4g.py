"""Original download authorization and storage handoff with read-only fakes."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from urllib.parse import quote

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pymongo.errors import ConnectionFailure

from app.api.routes import admin
from app.repositories import auth_guard
from app.services import original_download
from app.services.cloud_storage.exceptions import StorageBackendError, StorageNotFoundError

SECRET = "test-secret-for-original-download-only"
SUBJECT = "000000000000000000000037"
LAW = "D37-2020-ND-CP"
KEY = f"{LAW}/original/approved.doc"
PAYLOAD = b"example original"
NAME = "Nghị định 37.doc"


def token(role="admin", *, secret=SECRET, expired=False):
    now = datetime.now(timezone.utc)
    exp = now + timedelta(seconds=-1 if expired else 60)
    return jwt.encode(dict(sub=SUBJECT, role=role, exp=exp, iat=now), secret, algorithm="HS256")


@pytest.fixture
def world(monkeypatch):
    users = Mock(spec=["find_one"])
    users.find_one.return_value = {"role": "admin"}
    documents = Mock(spec=["find_one"])
    entry = {"supabase_path": KEY, "filename": NAME, "size_bytes": len(PAYLOAD),
             "content_type": "text/html", "public_url": "https://legacy.invalid/file"}
    row = {"doc_id": LAW, "law_id": LAW, "user_id": SUBJECT, "files": [entry]}
    documents.find_one.return_value = row
    sdk = Mock(spec=["download"])
    sdk.download.return_value = PAYLOAD
    bucket = Mock(return_value=sdk)
    monkeypatch.setattr(original_download.CloudStorage, "_bucket_handle", bucket)
    monkeypatch.setattr(original_download, "get_documents_collection", lambda: documents)
    monkeypatch.setattr(auth_guard, "get_database", lambda: {"users": users})
    monkeypatch.setattr(auth_guard, "JWT_SECRET_KEY", SECRET)
    monkeypatch.setattr(auth_guard, "JWT_ALGORITHM", "HS256")
    app = FastAPI()
    app.include_router(admin.router)
    id_for = lambda k: original_download.original_id(LAW, LAW, k)
    url = f"/admin/documents/{LAW}/originals/"
    with TestClient(app) as client:
        client.headers["Authorization"] = f"Bearer {token()}"
        yield client, url, id_for, users, documents, sdk, row


def test_authenticated_unicode_original_with_legacy_public_url(world):
    client, url, id_for, users, docs, sdk, row = world
    row["user_id"] = original_download.LEGACY_ADMIN_OWNER
    response = client.get(url + id_for(KEY))
    assert response.status_code == 200 and response.content == PAYLOAD
    assert response.headers["content-type"] == "application/msword"
    assert response.headers["content-disposition"] == f"attachment; filename=\"original.doc\"; filename*=UTF-8''{quote(NAME)}"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    docs.find_one.assert_called_once()
    users.find_one.assert_called_once()
    assert docs.find_one.call_args.args[0] == {"doc_id": LAW, "user_id": {"$in": [SUBJECT, "admin"]}}
    sdk.download.assert_called_once_with(KEY)


@pytest.mark.parametrize("auth,status", [
    (None, 401), ("hardcoded.admin.token", 401), ("expired", 401),
    ("forged", 401), ("ordinary", 403), ("revoked", 403),
])
def test_untrusted_session_never_reads_document_or_storage(world, auth, status):
    client, url, id_for, users, docs, sdk, _ = world
    if auth is None:
        client.headers.pop("Authorization")
    elif auth == "revoked":
        users.find_one.return_value = {"role": "user"}
    else:
        value = {
            "expired": token(expired=True), "forged": token(secret="different-secret" * 3),
            "ordinary": token("user"), "hardcoded.admin.token": auth,
        }[auth]
        client.headers["Authorization"] = f"Bearer {value}"
    response = client.get(url + id_for(KEY))
    assert response.status_code == status
    docs.find_one.assert_not_called()
    sdk.download.assert_not_called()


@pytest.mark.parametrize("mode", ["unknown_document", "foreign_owner", "foreign_key", "staged_key", "ambiguous_file"])
def test_missing_or_out_of_scope_metadata_never_reads_storage(world, mode):
    client, url, id_for, _, docs, sdk, row = world
    if mode == "unknown_document":
        docs.find_one.return_value = None
    elif mode == "foreign_owner":
        row["user_id"] = "another-admin"
    elif mode == "foreign_key":
        row["files"][0]["supabase_path"] = "D1-2020-ND-CP/original/file.doc"
    elif mode == "staged_key":
        row["files"][0]["supabase_path"] = f"{LAW}/revisions/example/original/0"
    else:
        row["files"].append(row["files"][0])
    assert client.get(url + id_for(KEY)).status_code == 404
    sdk.download.assert_not_called()


def test_selects_one_of_multiple_originals(world):
    client, url, id_for, _, _, sdk, row = world
    other = KEY.replace("approved.doc", "second.pdf")
    row["files"].append(dict(row["files"][0], supabase_path=other, filename="Bản hai.pdf"))
    response = client.get(url + id_for(other), params={"path": KEY, "bucket": "foreign"})
    assert response.status_code == 200 and response.headers["content-type"] == "application/pdf"
    sdk.download.assert_called_once_with(other)


@pytest.mark.parametrize("suffix", ["%2e%2e%2fsecret", "bad%5ckey", "a" * 63])
def test_path_traversal_and_malformed_ids(world, suffix):
    client, url, _, _, docs, sdk, _ = world
    assert client.get(url + suffix).status_code in {404, 422}
    docs.find_one.assert_not_called()
    sdk.download.assert_not_called()


@pytest.mark.parametrize("failure,status", [
    (StorageNotFoundError(KEY), 404),
    (TimeoutError(), 502),
    (StorageBackendError("internal storage endpoint"), 502),
    (ConnectionFailure("internal mongo endpoint"), 503),
])
def test_backend_failure_is_sanitized(world, failure, status, monkeypatch):
    client, url, id_for, _, docs, sdk, _ = world
    if isinstance(failure, ConnectionFailure):
        docs.find_one.side_effect = failure
    else:
        monkeypatch.setattr(original_download.OriginalFileRepository, "download_exact",
                            Mock(side_effect=failure))
    response = client.get(url + id_for(KEY))
    assert response.status_code == status
    assert "internal" not in response.text and KEY not in response.text


@pytest.mark.parametrize("filename", ["wrong\r\nInjected: yes.doc", "../file.doc", "untrusted.html"])
def test_unsafe_filename_never_reaches_attachment_header(world, filename):
    client, url, id_for, _, _, sdk, row = world
    row["files"][0]["filename"] = filename
    assert client.get(url + id_for(KEY)).status_code == 409
    sdk.download.assert_not_called()
