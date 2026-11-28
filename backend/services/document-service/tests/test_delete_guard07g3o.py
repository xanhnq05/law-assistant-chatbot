"""Temporary HTTP containment for document deletion until generation-safe retry exists."""
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import admin
from app.services import document_upload_service as upload


@pytest.fixture
def api(monkeypatch):
    def forbid(name):
        return Mock(name=name, side_effect=AssertionError(f"Unexpected backend call: {name}"))

    guards = []
    for name in ("delete_document", "get_documents_collection", "get_processing_logs_collection", "CloudStorage"):
        spy = forbid(name)
        monkeypatch.setattr(upload, name, spy)
        guards.append(spy)
    app = FastAPI()
    app.include_router(admin.router)
    with TestClient(app) as client:
        yield client
    for spy in guards:
        spy.assert_not_called()


@pytest.mark.parametrize("document_id", ["D101-2030-SYN", "D102-2030-SYN", "invalid-id"])
def test_delete_and_retry_stop_before_any_lookup(api, document_id):
    for _ in range(2):
        response = api.delete(f"/admin/documents/{document_id}")
        assert response.status_code == 503
        detail = response.json()["detail"]
        assert detail["code"] == "DOCUMENT_DELETE_SUSPENDED"
        assert detail["status"] == "BLOCKED"


def test_guard_is_scoped_to_document_delete(api, monkeypatch):
    api.app.dependency_overrides[admin.require_admin] = lambda: {"id": "fixture-admin"}
    listing = Mock(return_value=[])
    monkeypatch.setattr(upload, "list_documents", listing)
    assert api.get("/admin/health").status_code == 200
    assert api.get("/admin/documents").status_code == 200
    listing.assert_called_once()
    operations = api.get("/openapi.json").json()["paths"]["/admin/documents/{doc_id}"]
    assert "503" in operations["delete"]["responses"]
    assert "200" not in operations["delete"]["responses"]
    assert "200" in operations["get"]["responses"]
