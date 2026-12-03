"""The credentialed interop routes: proving a stored credential is verified.

Two gaps closed here:

* A credential could be stored but never *used*, so "stored" could be mistaken
  for "working". ``POST /interop/connections/{id}/test`` makes the real
  authenticated call, so a wrong or revoked secret is caught.
* ``POST /actionmesh/execute`` verifies the confirmation against the permission
  engine BEFORE sending anything. The client only required a non-empty string.

These run the router against a real in-process service that speaks the
``vantage_contract`` envelope and validates a bearer token, so the positive
path is a real HTTP 200 -- not a fake transport.
"""
from __future__ import annotations

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jarvis.api import interop_routes
from jarvis.api.app import require_auth
from tests.conftest import TEST_TOKEN

AUTH = {"X-JARVIS-Token": TEST_TOKEN}
GOOD_TOKEN = "svc-scoped-token"


def _envelope(service: str, capability: str, result: dict) -> bytes:
    return json.dumps({"vantage_contract": "1.0", "ok": True, "service": service,
                       "capability": capability, "result": result}).encode()


class _Service(BaseHTTPRequestHandler):
    """A minimal AI-Studio-shaped service validating a bearer token."""

    protocol_version = "HTTP/1.1"
    requests: list = []

    def log_message(self, *a):  # silence
        pass

    def _send(self, code: int, body: bytes, server: str = "TestService"):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Server", server)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        type(self).requests.append(
            (self.command, self.path, self.headers.get("Authorization", "")))
        if self.headers.get("Authorization") != f"Bearer {GOOD_TOKEN}":
            self._send(401, b'{"ok":false,"error":"unauthorized"}')
            return False
        return True

    def do_GET(self):
        if not self._authorized():
            return
        if self.path == "/vantage/v1/discover":
            self._send(200, _envelope("ai_studio", "discover",
                                      {"capabilities": ["inference", "models"]}))
        else:
            self._send(404, b'{"ok":false,"error":"not found"}')

    def do_POST(self):
        if not self._authorized():
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length:
            self.rfile.read(length)
        if self.path == "/vantage/v1/models":
            self._send(200, _envelope("ai_studio", "list_models",
                                      {"models": [{"id": "m-1"}, {"id": "m-2"}]}))
        else:
            self._send(404, b'{"ok":false,"error":"not found"}')


@pytest.fixture()
def service():
    _Service.requests = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Service)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("VANTAGE_CRED_TEST_PREFIX", f"vnt-test-{uuid.uuid4().hex[:12]}")
    app = FastAPI()
    app.include_router(interop_routes.build_router(require_auth))
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers.update(AUTH)
    return c


def test_a_stored_credential_verifies_over_a_real_authenticated_call(client, service):
    cid = f"pytest-{uuid.uuid4().hex[:8]}"
    client.post("/interop/connections", json={
        "connection_id": cid, "service": "ai_studio",
        "endpoint": service, "secret": GOOD_TOKEN, "scope": "inference"})

    resp = client.post(f"/interop/connections/{cid}/test")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True, body
    assert body["status"] == "available"
    assert "m-1" in body.get("models", [])
    # The service saw a real bearer header, not an anonymous probe.
    assert any(auth == f"Bearer {GOOD_TOKEN}" for _, _, auth in _Service.requests)


def test_a_wrong_secret_is_reported_not_hidden(client, service):
    cid = f"pytest-{uuid.uuid4().hex[:8]}"
    client.post("/interop/connections", json={
        "connection_id": cid, "service": "ai_studio",
        "endpoint": service, "secret": "WRONG-TOKEN", "scope": "inference"})
    body = client.post(f"/interop/connections/{cid}/test").json()
    assert body["ok"] is False
    assert body["status"] != "available"


def test_a_non_loopback_endpoint_is_refused_before_sending(client):
    cid = f"pytest-{uuid.uuid4().hex[:8]}"
    # Store a non-loopback endpoint directly via the store (the route validates
    # on save too, but this proves the use path also refuses).
    from jarvis.security.credential_store import get_credential_store
    get_credential_store().add_connection(
        connection_id=cid, service="ai_studio",
        endpoint="http://evil.example.com:17801", secret="x", scope="")
    body = client.post(f"/interop/connections/{cid}/test").json()
    assert body["ok"] is False
    assert body["status"] == "REFUSED"


def test_execute_refuses_without_a_real_approval(client):
    # Unknown confirmation id -> refused, nothing sent.
    r = client.post("/interop/actionmesh/execute", json={
        "action": "open_app", "confirmation_id": "does-not-exist"})
    assert r.status_code == 404

    # No confirmation at all -> 403.
    r = client.post("/interop/actionmesh/execute", json={"action": "open_app"})
    assert r.status_code == 403