"""Interop status/test routes (P9): discovery, honest status, no credentials.

The V38 integrations are optional side apps. The native Settings/Devices views
need to *show* whether each is reachable and *test* it, but they must never be
told a service is "connected" when only reachability was established, and no
route may send or accept a credential (there is no secure store yet). These
tests pin exactly that:

* every route is authenticated (``401`` with no token);
* ``/interop/services`` is a well-formed summary and identifies ``:1234`` as LM
  Studio from a **faked** response, never the live machine;
* ``/interop/status`` reports ``401`` as ``REACHABLE_AUTH_REQUIRED`` — reachable,
  unauthenticated — and never as success;
* ``/interop/test`` refuses an unknown service (``422``) and any credential-like
  body field (``422``) without probing.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from jarvis.api import interop_routes
from jarvis.interop.service_discovery import ProbeResult
from jarvis.api.app import app
from tests.conftest import TEST_TOKEN

BASE = "http://127.0.0.1"
HEADERS = {"X-JARVIS-Token": TEST_TOKEN}


@pytest.fixture
def client():
    return TestClient(app, base_url=BASE)


# --------------------------------------------------------------------------
# Every route requires auth.
# --------------------------------------------------------------------------

@pytest.mark.parametrize("method,path,body", [
    ("get", "/interop/services", None),
    ("get", "/interop/status", None),
    ("post", "/interop/test", {"service": "ai_studio"}),
])
def test_routes_require_a_token(client, method, path, body):
    response = getattr(client, method)(path, json=body) if body is not None \
        else getattr(client, method)(path)
    assert response.status_code == 401


# --------------------------------------------------------------------------
# /interop/services: a well-formed summary; :1234 identified as LM Studio from
# a FAKE response (no live dependency).
# --------------------------------------------------------------------------

def test_services_is_well_formed_and_identifies_lm_studio(client, monkeypatch):
    def fake_probe(port, path):
        if port == 1234 and path == "/api/v0/models":
            # Two LM-native fields are enough for the fingerprint.
            return ProbeResult(
                status=200,
                body='{"data": [{"id": "qwen", "type": "llm", '
                     '"publisher": "local", "quantization": "Q4"}]}',
            )
        return None  # everything else: nothing listening on this fake machine

    monkeypatch.setattr(app.state, "interop_discovery_probe", fake_probe,
                        raising=False)

    body = client.get("/interop/services", headers=HEADERS).json()
    services = body["services"]
    assert isinstance(services, list) and services

    required = {"name", "port", "alive", "kind", "configured", "auth_required_hint"}
    for entry in services:
        assert required <= set(entry)

    by_name = {entry["name"]: entry for entry in services}
    assert by_name["lm_studio"]["port"] == 1234
    assert by_name["lm_studio"]["alive"] is True
    assert by_name["lm_studio"]["kind"] == "lm_studio"
    # A dead port is reported dead, not guessed from its number.
    assert by_name["ai_studio"]["alive"] is False
    assert by_name["ai_studio"]["kind"] == "unknown"


# --------------------------------------------------------------------------
# /interop/status: a 401 is REACHABLE_AUTH_REQUIRED, never success.
# --------------------------------------------------------------------------

def test_status_reports_401_as_auth_required_not_success(client, monkeypatch):
    monkeypatch.delenv("JARVIS_AI_STUDIO_URL", raising=False)
    monkeypatch.delenv("JARVIS_ACTIONMESH_URL", raising=False)
    monkeypatch.setattr(interop_routes, "_probe_base_url",
                        lambda url, **kw: {"status": 401})

    body = client.get("/interop/status", headers=HEADERS).json()
    services = {entry["name"]: entry for entry in body["services"]}
    assert set(services) == {"ai_studio", "actionmesh"}

    for record in services.values():
        assert record["state"] == "REACHABLE_AUTH_REQUIRED"
        assert record["state"] != "REACHABLE"
        assert record["http_status"] == 401
        # No credential exists in this flow; authentication is never claimed.
        assert record["authenticated"] is False
        assert "requires a credential" in record["detail"]


def test_status_reports_unreachable_when_nothing_answers(client, monkeypatch):
    monkeypatch.delenv("JARVIS_AI_STUDIO_URL", raising=False)
    monkeypatch.delenv("JARVIS_ACTIONMESH_URL", raising=False)
    monkeypatch.setattr(interop_routes, "_probe_base_url", lambda url, **kw: None)

    body = client.get("/interop/status", headers=HEADERS).json()
    for record in body["services"]:
        assert record["state"] == "UNREACHABLE"
        assert record["authenticated"] is False


def test_status_reports_not_configured_for_a_non_loopback_address(client, monkeypatch):
    # A non-loopback configured URL is refused before any socket opens -> the
    # integration is not configured (and, in particular, nothing left the box).
    monkeypatch.setenv("JARVIS_AI_STUDIO_URL", "http://example.com:17801")
    monkeypatch.delenv("JARVIS_ACTIONMESH_URL", raising=False)

    called = []
    monkeypatch.setattr(interop_routes, "_probe_base_url",
                        lambda url, **kw: called.append(url))

    body = client.get("/interop/status", headers=HEADERS).json()
    record = {r["name"]: r for r in body["services"]}["ai_studio"]
    assert record["state"] == "NOT_CONFIGURED"
    assert record["configured"] is False
    # The refused non-loopback URL never reached the probe. (ActionMesh's own
    # loopback default may still be probed -- that is a different service.)
    assert not any("example.com" in url for url in called)


# --------------------------------------------------------------------------
# /interop/test: rejects unknown service and any credential-like field (422),
# and never sends a credential on the happy path.
# --------------------------------------------------------------------------

def test_test_route_rejects_unknown_service(client, monkeypatch):
    called = []
    monkeypatch.setattr(interop_routes, "_probe_base_url",
                        lambda url, **kw: called.append(url))
    response = client.post("/interop/test", headers=HEADERS,
                           json={"service": "not_a_service"})
    assert response.status_code == 422
    assert called == []  # nothing was probed for an unknown target


@pytest.mark.parametrize("field", ["token", "credential", "api_key",
                                   "authorization", "password"])
def test_test_route_refuses_a_credential_in_the_body(client, monkeypatch, field):
    called = []
    monkeypatch.setattr(interop_routes, "_probe_base_url",
                        lambda url, **kw: called.append(url))
    response = client.post("/interop/test", headers=HEADERS,
                           json={"service": "ai_studio", field: "super-secret"})
    assert response.status_code == 422
    # The secret was not echoed back (no credential in the error path).
    assert "super-secret" not in response.text
    assert called == []


def test_test_route_probes_without_a_credential(client, monkeypatch):
    monkeypatch.delenv("JARVIS_AI_STUDIO_URL", raising=False)
    seen = []

    def fake_probe(url, **kw):
        seen.append(url)
        return {"status": 401}

    monkeypatch.setattr(interop_routes, "_probe_base_url", fake_probe)

    body = client.post("/interop/test", headers=HEADERS,
                       json={"service": "ai_studio"}).json()
    assert body["state"] == "REACHABLE_AUTH_REQUIRED"
    assert body["authenticated"] is False
    # The probe was made against a loopback origin, and the route offers no
    # parameter for a credential (there is nothing to attach one with).
    assert seen and seen[0].startswith("http://127.0.0.1:")
    assert body["port"] == 17801


def test_probe_helper_sends_no_authorization_header(monkeypatch):
    """The real probe is constructed with only ``Accept`` -- no credential seam."""
    captured = {}

    class _FakeResponse:
        status = 401

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_open(request, timeout):
        captured["headers"] = dict(request.header_items())
        captured["url"] = request.full_url
        return _FakeResponse()

    class _Opener:
        def open(self, request, timeout):
            return fake_open(request, timeout)

    monkeypatch.setattr(interop_routes, "_no_redirect_opener", lambda: _Opener())

    answer = interop_routes._probe_base_url("http://127.0.0.1:17801")
    assert answer == {"status": 401}
    lowered = {k.lower() for k in captured["headers"]}
    assert "authorization" not in lowered
    assert "cookie" not in lowered
    assert captured["url"] == "http://127.0.0.1:17801" + interop_routes.DISCOVERY_PATH
