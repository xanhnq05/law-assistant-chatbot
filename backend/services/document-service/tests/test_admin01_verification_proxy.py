import json
from unittest.mock import AsyncMock, Mock

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import verification_settings


def test_proxy_forwards_only_credential_and_settings_body(monkeypatch):
    backend = AsyncMock()
    upstream = backend.__aenter__.return_value.request
    upstream.return_value = httpx.Response(403, json={"detail": "forbidden"},
                                           headers={"Set-Cookie": "must-not-be-forwarded"})
    monkeypatch.setattr(verification_settings.httpx, "AsyncClient", Mock(return_value=backend))
    app = FastAPI()
    app.include_router(verification_settings.router)
    with TestClient(app) as client:
        path = "/admin/settings/verification"
        auth = {"Authorization": "Bearer admin-fixture"}
        assert client.get(path).status_code == 401
        upstream.assert_not_called()
        response = client.put(path, headers={**auth, "X-Role": "admin"}, json={"enabled": True})
        assert response.status_code == 403 and response.json() == {"detail": "forbidden"}
        assert response.headers["Cache-Control"] == "no-store" and "Set-Cookie" not in response.headers
        assert upstream.call_args.args == (
            "PUT", verification_settings.rag_service_url + "/internal/admin/settings/verification",
        )
        assert upstream.call_args.kwargs["headers"] == {**auth, "Content-Type": "application/json"}
        assert json.loads(upstream.call_args.kwargs["content"]) == {"enabled": True}
        upstream.side_effect = httpx.ConnectError("synthetic internal failure")
        unavailable = client.get(path, headers=auth)
        assert unavailable.status_code == 503
        assert "synthetic internal failure" not in unavailable.text
