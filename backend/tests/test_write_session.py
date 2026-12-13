"""Isolation and handoff tests use the unmodified HTTP client."""
import secrets

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.mark.parametrize(("method", "path"), [
    ("PUT", "/settings"), ("POST", "/obsidian/sync"), ("POST", "/updater/check"),
    ("POST", "/updater/download"), ("POST", "/updater/install"), ("POST", "/collect/jobs"),
    ("PATCH", "/projects/missing/curation"), ("DELETE", "/projects/missing"),
])
def test_missing_and_forged_headers_never_authorize_writes(method, path):
    with TestClient(create_app(offline=True)) as client:
        for headers in ({}, {"Origin": "http://testserver"}, {"X-ProofVault-Session": "not-valid"}):
            result = client.request(method, "/api/v1" + path, headers=headers, json={})
            assert result.status_code == 403, result.text
        assert client.post("/api/v1/session").status_code == 403


def test_browser_bootstrap_is_one_use_expires_and_is_not_in_anonymous_responses(tmp_path, monkeypatch):
    ticket = secrets.token_hex(32)
    monkeypatch.setenv("PROOFVAULT_LAUNCH_ID", "health-probe")
    (tmp_path / "index.html").write_text("<title>ProofVault</title>")
    app = create_app(offline=True, ui_ticket=ticket, web_dir=tmp_path)
    def exchange(client, key, **headers):
        return client.post("/api/v1/session", headers={"X-ProofVault-Ticket": key, **headers})
    with TestClient(app) as client:
        for path in ("/", "/api/v1/health", "/api/v1/settings", "/openapi.json"):
            response = client.get(path)
            for secret in (ticket, app.state.write_token):
                assert secret not in response.text and secret not in str(response.headers)
        assert exchange(client, "health-probe").status_code == 403
        assert exchange(client, ticket, Origin="https://external.invalid").status_code == 403
        response = exchange(client, ticket)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        value = response.json()["token"]
        assert value != ticket and len(value) == 64
        assert exchange(client, ticket).status_code == 403
        headers = {"X-ProofVault-Session": value}
        assert client.put("/api/v1/settings", json={}, headers={**headers, "Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.put("/api/v1/settings", json={}, headers=headers).status_code == 200
    with TestClient(create_app(offline=True, ui_ticket=ticket)) as other:
        assert other.put("/api/v1/settings", json={}, headers=headers).status_code == 403
        monkeypatch.setattr("app.main.monotonic", lambda: float("inf"))
        assert exchange(other, ticket).status_code == 403
