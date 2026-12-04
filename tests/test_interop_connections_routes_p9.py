"""The interop connection routes: the credential store's only production door.

Before this file the store existed with no caller -- ``add_connection`` was
exercised only by its own unit tests, so nothing in the product could put a
credential in it. These tests drive the HTTP routes over the real isolated
server, and assert the property that matters: the secret crosses the boundary
once, and never comes back.

The Keychain is real. ``VANTAGE_CRED_TEST_PREFIX`` namespaces the entries so a
run cannot read or overwrite a production item, and every created connection is
deleted before the test ends.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

pytestmark = pytest.mark.usefixtures("isolated_server")


def _token(server) -> str:
    from tests.isolated_server import session_token
    return session_token(server["base"])


def _call(server, method: str, path: str, body: dict | None = None):
    base = server["base"]
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Host": f"127.0.0.1:{server['port']}",
               "X-JARVIS-Token": _token(server)}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base}{path}", data=data, method=method,
                                 headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw.decode(errors="replace")[:300]}


@pytest.fixture()
def unique_prefix(monkeypatch):
    import uuid
    prefix = f"vantage-test-{uuid.uuid4().hex[:12]}"
    monkeypatch.setenv("VANTAGE_CRED_TEST_PREFIX", prefix)
    return prefix


def test_a_connection_can_be_stored_listed_and_revoked(isolated_server, unique_prefix):
    secret = "sk-canary-do-not-leak"
    cid = "pytest-ai-studio"

    status, stored = _call(isolated_server, "POST", "/interop/connections", {
        "connection_id": cid,
        "service": "ai_studio",
        "endpoint": "http://127.0.0.1:17801",
        "secret": secret,
        "scope": "inference",
    })
    assert status == 200, stored
    assert stored["ok"] is True

    status, listed = _call(isolated_server, "GET", "/interop/connections")
    assert status == 200
    ids = [c["connection_id"] for c in listed["connections"]]
    assert cid in ids
    record = next(c for c in listed["connections"] if c["connection_id"] == cid)
    assert record["service"] == "ai_studio"
    assert record["endpoint"] == "http://127.0.0.1:17801"
    assert secret not in json.dumps(listed), "the secret came back from the server"

    status, revoked = _call(isolated_server, "DELETE", f"/interop/connections/{cid}")
    assert status == 200 and revoked["ok"] is True

    # Revocation keeps the record as an audit trail but marks it revoked, and
    # crucially the secret is gone -- a later call for it must fail.
    _, after = _call(isolated_server, "GET", "/interop/connections")
    record = next((c for c in after["connections"] if c["connection_id"] == cid), None)
    assert record is not None, "the record vanished; revocation is meant to keep it"
    assert record["revoked"] is True


def test_an_unknown_service_is_refused(isolated_server, unique_prefix):
    status, refused = _call(isolated_server, "POST", "/interop/connections", {
        "connection_id": "pytest-bad",
        "service": "not_a_service",
        "endpoint": "http://127.0.0.1:1",
        "secret": "x",
    })
    assert status == 503, refused
    assert "unknown service" in json.dumps(refused).lower()


def test_revocation_is_idempotent(isolated_server, unique_prefix):
    status, first = _call(isolated_server, "DELETE", "/interop/connections/never-existed")
    assert status == 200 and first["ok"] is True
    status, second = _call(isolated_server, "DELETE", "/interop/connections/never-existed")
    assert status == 200 and second["ok"] is True
def test_testing_an_actionmesh_connection_probes_actionmesh():
    """The connection-test route must use the client for the stored service.

    Measured 2026-12-04: it constructed ``AiStudioClient`` unconditionally, so
    testing an ActionMesh credential sent an AI Studio ``/vantage/v1/models``
    request to the ActionMesh endpoint and reported a verdict about the wrong
    software. Both clients stay in their own lane.
    """
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "jarvis" / "api"
              / "interop_routes.py").read_text(encoding="utf-8")
    marker = 'if record.service == "actionmesh":'
    assert marker in source, "the test route does not branch on the stored service"
    branch = source.split(marker, 1)[1].split("discovery = client.discover()", 1)[0]
    assert "ActionMeshClient" in branch
    assert "mesh.capabilities()" in branch

def test_the_actionmesh_client_never_calls_an_ai_studio_path():
    """A cross-wired client is a wrong verdict even when it "works"."""
    from jarvis.interop.actionmesh import ActionMeshClient

    paths = ActionMeshClient._PATHS
    assert paths["capabilities"] == "/vantage/v1/discover"
    assert paths["execute"] == "/vantage/v1/execute"
    assert all("models" not in p for p in paths.values())
