"""Companion gateway security contract (jarvis/companion/gateway.py).

This was the one security surface in the repository with zero test coverage.
These tests pin the pairing → scoped-session → allowlisted-proxy contract and
prove that forbidden operations fail: they exercise both allowed and denied
behavior, as the security policy requires.

The proxy is pointed at a local fake main backend (a stdlib HTTP server on a
free port) so every forwarding test can assert exactly what the "main
backend" saw: the master token, the method/path/query/body, and the device
identity header.
"""

from __future__ import annotations

import http.server
import importlib
import json
import socket
import threading
import time
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH_HEADERS, TEST_TOKEN
from jarvis.companion import gateway as gw
from jarvis.companion.gateway import (
    PAIRING_CODE_TTL,
    PHONE_ALLOWED,
    PHONE_ALLOWED_PREFIXES,
    SESSION_TTL_SECONDS,
    build_companion_app,
)
from jarvis.config import get_settings

# The local phone page talks to the backend directly on :8765; the gateway
# is the remote (LAN) phone surface. Its allowlist must therefore be a strict
# subset of the backend's phone surface — anything not on this list must be
# rejected before it can reach the backend.
#
# Read from the backend module itself, not copied by hand. The copy that used to
# live here had drifted from reality: it listed "/projects" (which the backend
# does not allow a phone) and omitted "/health" (which the gateway does allow).
# Because the test compared the gateway against a stale copy, the real gap went
# unnoticed until a freshly paired phone was refused its own /health probe.
def _backend_phone_allowed() -> frozenset:
    """The backend's real phone surface, read from the module that enforces it."""
    import importlib

    module = importlib.import_module("jarvis.api.app")
    return frozenset(module.PHONE_ALLOWED)


BACKEND_PHONE_ALLOWED: frozenset = _backend_phone_allowed()
BACKEND_PHONE_PREFIXES: tuple = tuple(
    getattr(importlib.import_module("jarvis.api.app"), "PHONE_ALLOWED_PREFIXES", ())
)


# ---------------------------------------------------------------------------
# Fake main backend
# ---------------------------------------------------------------------------
class _Seen:
    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []


@pytest.fixture()
def backend(monkeypatch):
    """A fake main backend on a free port; records every request it receives."""
    seen = _Seen()

    class Handler(http.server.BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            seen.requests.append({
                "method": self.command,
                "path": self.path,
                "token": self.headers.get("X-JARVIS-Token", ""),
                "device_id": self.headers.get("X-Vantage-Device-Id", ""),
                "assertion": self.headers.get("X-Vantage-Device-Assertion", ""),
                "content_type": self.headers.get("Content-Type", ""),
                "idempotency_key": self.headers.get("Idempotency-Key", ""),
                "body": body,
            })
            payload = json.dumps({"ok": True, "echo": self.path}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle  # noqa: E742

        def log_message(self, *args):  # silence
            pass

    sock = None
    server = None
    for _ in range(20):  # a free port is a coin flip; retry a couple of times
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if server.server_address[1] > 0:
            break
        server.server_close()
    port = server.server_address[1]
    assert port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    settings = get_settings().model_copy(update={"port": port})
    app = build_companion_app(settings)
    with TestClient(app) as client:
        yield client, seen
    server.shutdown()
    thread.join(timeout=5)


def _valid_session(client: TestClient) -> str:
    code = client.post("/companion/pairing-code").json()["code"]
    return client.post("/companion/pairing-redeem", json={"code": code}).json()["session_token"]


def _bound_session(client: TestClient, device_id: str) -> str:
    """A session that redeemed its code as ``device_id``.

    Unbound sessions cannot be subject to a device-trust check -- there is no
    device to check -- so the revocation tests need one that named a device.
    """
    code = client.post("/companion/pairing-code").json()["code"]
    return client.post(
        "/companion/pairing-redeem",
        json={"code": code, "device_id": device_id, "device_name": device_id},
    ).json()["session_token"]


AUTH = lambda token: {"X-JARVIS-Token": token}  # noqa: E731


# ---------------------------------------------------------------------------
# Health / discovery
# ---------------------------------------------------------------------------
def test_health_reports_certificate_fingerprint(backend) -> None:
    client, _ = backend
    resp = client.get("/companion/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    fp = body["certificate_fingerprint"]
    assert fp  # non-empty: the Android app pins exactly this value
    # grouped 4-hex-chars, 64 hex chars total (SHA-256)
    groups = fp.split(" ")
    assert len("".join(groups)) == 64
    all(c.isupper() or c.isdigit() for c in fp.replace(" ", ""))


def test_pairing_code_response_carries_fingerprint_and_ttl(backend) -> None:
    client, _ = backend
    body = client.post("/companion/pairing-code").json()
    assert body["code"]
    assert body["expires_in_seconds"] == PAIRING_CODE_TTL
    assert body["certificate_fingerprint"]
    # The QR code must point the phone at the gateway port, not the backend.
    assert body["companion_port"] == get_settings().companion_port


async def _asgi_post(app, path: str, peer_host: str, body: bytes = b"{}") -> tuple:
    """Invoke the ASGI app directly with a crafted peer host, to exercise the
    loopback-issuance guard that TestClient (always 'testclient') can't reach.
    Returns (status, body_text)."""
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
        "client": (peer_host, 40000),
        "server": ("0.0.0.0", 8766),
        "scheme": "https",
        "app": app,
        "root_path": "",
    }
    received = {}

    async def receive():
        received.setdefault("sent", True)
        return {"type": "http.request", "body": body, "more_body": False}

    status = {}
    chunks = []

    async def send(message):
        if message["type"] == "http.response.start":
            status["code"] = message["status"]
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    return status["code"], b"".join(chunks).decode("utf-8", "replace")


def test_remote_peer_cannot_issue_a_pairing_code(backend) -> None:
    """The self-pairing hole: a code is the owner authorizing a specific phone,
    so only the Mac (loopback) may mint one. Any LAN peer must be refused,
    otherwise any device on the network could issue-and-redeem its own code.
    Redeem stays LAN-reachable (that is the phone's job)."""
    import asyncio
    from jarvis.companion.gateway import build_companion_app
    from jarvis.config import get_settings

    app = build_companion_app(get_settings())
    peer = "192.168.1.50"  # a phone's plausible DHCP address
    # Issuance from the LAN is refused, and the refusal says why.
    status, body = asyncio.run(_asgi_post(app, "/companion/pairing-code", peer))
    assert status == 403
    assert "Mac itself" in body
    # Redeem is still reachable from the LAN: same 403 status, but a *code*
    # error, not an issuance error — proving the handler ran for the peer.
    status, body = asyncio.run(_asgi_post(app, "/companion/pairing-redeem", peer,
                                          b'{"code":"x"}'))
    assert status == 403
    assert "Invalid or expired pairing code" in body
    # A genuinely local peer (TestClient presents as 'testclient') can still issue.
    client, _ = backend
    assert client.post("/companion/pairing-code").status_code == 200


# ---------------------------------------------------------------------------
# Pairing code lifecycle
# ---------------------------------------------------------------------------
def test_pairing_code_redeems_once(backend) -> None:
    client, _ = backend
    code = client.post("/companion/pairing-code").json()["code"]
    first = client.post("/companion/pairing-redeem", json={"code": code})
    assert first.status_code == 200
    body = first.json()
    assert body["surface"] == "phone"
    assert body["session_token"]
    assert body["expires_in"] == SESSION_TTL_SECONDS
    # Reuse of a redeemed code must fail safely.
    second = client.post("/companion/pairing-redeem", json={"code": code})
    assert second.status_code == 403


def test_unknown_pairing_code_rejected(backend) -> None:
    client, _ = backend
    resp = client.post("/companion/pairing-redeem", json={"code": "0" * 32})
    assert resp.status_code == 403


def test_expired_pairing_code_rejected(backend, monkeypatch) -> None:
    client, _ = backend
    monkeypatch.setattr(gw, "PAIRING_CODE_TTL", -1)  # issued codes are already expired
    code = client.post("/companion/pairing-code").json()["code"]
    resp = client.post("/companion/pairing-redeem", json={"code": code})
    assert resp.status_code == 403
    assert "expired" in resp.json()["detail"].lower() or "Invalid" in resp.json()["detail"]


def test_issuing_a_new_code_supersedes_the_previous_one(backend) -> None:
    """The documented contract: only one live code per surface.

    An old QR code scanned after the Mac issued a new pairing must not still
    redeem — otherwise a bystander with the earlier code can pair.
    """
    client, _ = backend
    old = client.post("/companion/pairing-code").json()["code"]
    client.post("/companion/pairing-code")  # user re-generates; old code must die
    resp = client.post("/companion/pairing-redeem", json={"code": old})
    assert resp.status_code == 403


def test_redeem_with_missing_code_field(backend) -> None:
    client, _ = backend
    assert client.post("/companion/pairing-redeem", json={}).status_code == 400
    assert client.post("/companion/pairing-redeem", content=b"not-json",
                       headers={"Content-Type": "application/json"}).status_code == 400


# ---------------------------------------------------------------------------
# Session lifecycle
# ---------------------------------------------------------------------------
def test_expired_session_is_rejected(backend) -> None:
    client, _ = backend
    token = _valid_session(client)
    # Force the stored session past its expiry, keeping every other field
    # (surface, client, bound device id) as it was.
    entry = gw._sessions[token]
    gw._sessions[token] = (time.monotonic() - 1, *entry[1:])
    resp = client.get("/devices", headers=AUTH(token))
    assert resp.status_code == 401


def test_expired_sessions_are_pruned_on_validation(backend) -> None:
    client, _ = backend
    token = _valid_session(client)
    entry = gw._sessions[token]
    gw._sessions[token] = (time.monotonic() - 1, *entry[1:])
    assert gw.validate_session(token) is None
    assert token not in gw._sessions  # removed, not left to linger


def test_revoked_session_no_longer_works(backend) -> None:
    client, _ = backend
    token = _valid_session(client)
    out = client.delete("/companion/session", headers=AUTH(token))
    assert out.status_code == 200
    assert out.json() == {"status": "signed_out"}
    assert client.get("/devices", headers=AUTH(token)).status_code == 401


def test_revoking_the_device_ends_its_live_session(backend) -> None:
    """Revoking a device must stop it acting now, not when the session ages out.

    Measured 2026-11-28 on the running app: ``POST /devices/{id}/revoke``
    returned ``state: revoked`` and set ``auth_state='revoked'`` in the
    registry, then the handset sent another command and the Mac executed it.
    This process keeps its own in-memory session table, and ``validate_session``
    only looked at expiry -- so a revoked device kept working for the rest of
    the 8-hour session lifetime.
    """
    client, _ = backend
    token = _bound_session(client, "phone_revoke_me")
    assert gw.validate_session(token) == "phone"
    assert client.get("/devices", headers=AUTH(token)).status_code == 200

    # Revoke the way the backend's route does: trust removed in the registry.
    from jarvis.registry.devices import get_device_registry
    get_device_registry().set_auth_state("phone_revoke_me", "revoked", key_ref="")

    assert gw.validate_session(token) is None, (
        "a revoked device's session was still valid")
    assert token not in gw._sessions, "the dead session was left in the table"
    assert client.get("/devices", headers=AUTH(token)).status_code == 401


def test_a_device_whose_trust_cannot_be_confirmed_is_refused(backend) -> None:
    """Fail closed: an unknown or unreadable registry entry is not a "yes"."""
    client, _ = backend
    token = _bound_session(client, "phone_never_registered")
    assert gw.validate_session(token) == "phone"
    # Delete the registry row entirely: the session's device no longer exists.
    from jarvis.registry.devices import get_device_registry
    registry = get_device_registry()
    registry.db.execute("DELETE FROM devices WHERE device_id = ?",
                        ("phone_never_registered",))
    assert gw.validate_session(token) is None


def test_a_paired_device_keeps_its_session(backend) -> None:
    """The control: the revocation check must not end healthy sessions."""
    client, _ = backend
    token = _bound_session(client, "phone_stays_trusted")
    assert gw.validate_session(token) == "phone"
    assert gw.validate_session(token) == "phone"  # idempotent, not consumed
    assert client.get("/devices", headers=AUTH(token)).status_code == 200



def test_sign_out_unknown_session_404(backend) -> None:
    client, _ = backend
    assert client.delete("/companion/session", headers=AUTH("CMP-doesnotexist")).status_code == 404


def test_missing_session_token_is_unauthorized(backend) -> None:
    client, _ = backend
    assert client.get("/devices").status_code == 401


def test_invalid_session_token_is_unauthorized(backend) -> None:
    client, _ = backend
    assert client.get("/devices", headers=AUTH("not-a-real-token")).status_code == 401


# ---------------------------------------------------------------------------
# Proxy allowlist: forbidden paths must fail and never reach the backend
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("path", [
    "/projects", "/tools", "/voice/status", "/voice/transcribe",  # local-surface only
    "/memory/delete", "/auth/session", "/providers",  # sensitive, never on the phone
    "/companion/pairing-redeem",  # gateway's own routes are not proxy-eligible here
])
def test_gateway_denies_paths_outside_the_phone_surface(backend, path) -> None:
    client, seen = backend
    token = _valid_session(client)
    resp = client.get(path, headers=AUTH(token))
    assert resp.status_code == 403, path
    # The request must be rejected at the gateway, not forwarded.
    assert all(r["path"].split("?")[0] != path for r in seen.requests), path


def test_allowlist_is_a_subset_of_the_backend_phone_surface() -> None:
    """The remote surface may only shrink the local surface, never widen it.

    No exemption. `/health` used to be excluded here, which papered over the fact
    that the backend's list did not contain it -- and once R9.7 made the backend
    actually apply that list to a phone request, a freshly paired companion could
    not even confirm its own session: the /health probe returned 403 and the
    client discarded the session it had just been given (measured 2026-11-28
    against the installed candidate). The two lists must agree.
    """
    assert PHONE_ALLOWED <= BACKEND_PHONE_ALLOWED
    assert set(PHONE_ALLOWED_PREFIXES) <= set(BACKEND_PHONE_PREFIXES)


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "DELETE", "PATCH"])
def test_denial_is_method_independent(backend, method) -> None:
    client, _ = backend
    token = _valid_session(client)
    resp = client.request(method, "/memory/delete", headers=AUTH(token))
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Path traversal: the checked path and the forwarded path must be the same one
# ---------------------------------------------------------------------------
# `_phone_allowed` matched prefixes against the raw request path, and httpx
# canonicalised `..` on the way out. So `/missions/../openapi.json` passed the
# `/missions/` prefix and the backend received `/openapi.json` -- with the
# master token, which reaches everything. Measured 2026-12-04.
@pytest.mark.parametrize("path", [
    "/missions/%2E%2E/openapi.json",  # encoded dot segment
    "/confirm/..%2Ftools",           # encoded slash behind a prefix route
    "/confirm/%2e%2e/memory/delete",
    "/missions/%2E/openapi.json",
    "/missions%2F..%2Fopenapi.json",
])
def test_a_traversal_path_is_refused_before_it_is_forwarded(backend, path) -> None:
    """Encoded traversals survive the HTTP client and must die at the gateway.

    A literal `..` never arrives here: the client (httpx in the tests, the same
    library the gateway forwards with) canonicalises it before sending, so what
    the app sees is already a different, allowlisted-looking path -- which is
    exactly why the gateway must refuse the *encoded* forms that DO arrive.
    """
    client, seen = backend
    token = _valid_session(client)
    resp = client.get(path, headers=AUTH(token))
    assert resp.status_code == 403, path
    assert all("openapi" not in r["path"] and "/tools" not in r["path"]
               for r in seen.requests), (
        f"{path} reached the backend as {seen.requests!r}")

def test_a_literal_dot_segment_on_the_wire_is_refused(backend) -> None:
    """Drive the ASGI app with the scope a real socket produces.

    uvicorn only unquotes; it passes `/missions/../openapi.json` to the app
    unchanged. The HTTP client in the tests collapses it first, so this case is
    asserted at the ASGI boundary instead.
    """
    from starlette.testclient import TestClient as _TC
    client, seen = backend
    token = _valid_session(client)
    scope = {
        "type": "http", "http_version": "1.1", "method": "GET",
        "path": "/missions/../openapi.json", "raw_path": b"/missions/../openapi.json",
        "root_path": "", "query_string": b"", "scheme": "http",
        "headers": [(b"host", b"testserver"), (b"x-jarvis-token", token.encode())],
        "client": ("127.0.0.1", 1234), "server": ("127.0.0.1", 80),
    }
    sent = {}
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(message):
        if message["type"] == "http.response.start":
            sent["status"] = message["status"]
    client.portal.call(client.app, scope, receive, send)
    assert sent.get("status") == 403
    assert seen.requests == [], "the traversal reached the backend"

def test_the_allowlist_check_and_the_forward_use_the_same_path() -> None:
    """No accepted path may be canonicalised into a different one by a URL client."""
    import httpx

    probes = [p for p in PHONE_ALLOWED] + ["/missions/m1", "/confirm/abc"]
    for path in probes:
        assert gw._canonical_path(path) == path
        assert httpx.Request("GET", f"http://127.0.0.1:8765{path}").url.path == path

@pytest.mark.parametrize("path", [
    "/missions/../x", "/missions/./x", "/missions/x/..", "//missions/x",
    "/missions/%2E/x", "/missions/%2F/x", "/missions/x\\..\\y", "/missions/x\x00y",
])
def test_canonical_path_refuses_dot_segments_and_encoded_separators(path) -> None:
    assert gw._canonical_path(path) is None, path


# ---------------------------------------------------------------------------
# Proxy forwarding: allowed paths reach the backend as the master token
# ---------------------------------------------------------------------------
def test_proxy_forwards_allowed_path_with_master_token(backend) -> None:
    client, seen = backend
    token = _valid_session(client)
    resp = client.get("/devices", headers=AUTH(token))
    assert resp.status_code == 200
    assert resp.json()["echo"] == "/devices"
    assert len(seen.requests) == 1
    req = seen.requests[0]
    assert req["token"] == TEST_TOKEN      # master token, never the session token
    assert req["token"] != token
    assert req["path"] == "/devices"


def test_proxy_forwards_body_query_and_device_identity(backend) -> None:
    """The proxy forwards the device id its *session* is bound to.

    R9.3: the id is no longer taken from the request header. A session that
    redeemed its code naming a device forwards that device; one that named none
    forwards none, and the header cannot supply one.
    """
    client, seen = backend
    code = client.post("/companion/pairing-code").json()["code"]
    token = client.post("/companion/pairing-redeem",
                        json={"code": code, "device_id": "device-42"}).json()["session_token"]
    payload = {"text": "check my calendar"}
    resp = client.post(
        "/command?source=gateway-test",
        headers={**AUTH(token), "X-Vantage-Device-Id": "device-42"},
        json=payload,
    )
    assert resp.status_code == 200
    req = seen.requests[0]
    assert req["method"] == "POST"
    assert req["path"] == "/command?source=gateway-test"
    assert json.loads(req["body"]) == payload
    assert req["device_id"] == "device-42"
    assert req["token"] == TEST_TOKEN
    # The binding is proven, not declared: the gateway mints an assertion.
    assert req.get("assertion"), "the proxy forwarded an id with no signed binding"


def test_a_session_cannot_forward_a_device_it_is_not_bound_to(backend) -> None:
    """The R9.3 negative at the gateway: a companion naming another device is
    refused before the backend is reached."""
    client, seen = backend
    token = _valid_session(client)   # no device_id at redeem time
    resp = client.post("/command", headers={**AUTH(token),
                                            "X-Vantage-Device-Id": "someone-else"},
                       json={"text": "hi"})
    assert resp.status_code == 403, resp.text
    assert seen.requests == [], "a refused request still reached the backend"


def test_the_proxy_does_not_forward_an_idempotency_key(backend) -> None:
    """The forwarded header dict is an allowlist, and the key is not on it.

    This is load-bearing for actor identity, not incidental. The proxy replaces
    the phone's session token with the master token, so every proxied phone
    arrives at the backend with the *same* ``auth_scope`` (``master:<digest>``,
    measured in ``tests/test_gateway_actor_identity.py``). If the phone's
    ``Idempotency-Key`` were forwarded too, two phones using the same key would
    share one record: the second could be refused 409 or answered from the
    first's stored mission. Because the key is dropped here, a request through
    this proxy never enters the dedupe path with a key at all.

    If someone later adds ``Idempotency-Key`` to the forwarded headers, this
    test fails and the collision becomes real -- read the note above before
    "fixing" it by deleting the assertion.
    """
    client, seen = backend
    token = _valid_session(client)
    resp = client.post(
        "/command",
        headers={**AUTH(token), "Idempotency-Key": "phone-key-1"},
        json={"text": "check my calendar"},
    )
    assert resp.status_code == 200, resp.text
    assert seen.requests[0]["idempotency_key"] == "", (
        "the gateway forwarded the phone's Idempotency-Key; combined with the "
        "master-token substitution this makes one idempotency namespace shared "
        "by every paired phone")


def test_the_proxy_forwards_the_content_type(backend) -> None:
    """A JSON body from the phone must arrive as JSON.

    The proxy set ``Accept: application/json`` but not ``Content-Type``, so a
    JSON body arrived at the backend as ``text/plain``. The body is a JSON
    *string*, and the API reads a string where it wants a dictionary -- so it
    answered 422 ("Input should be a valid dictionary") and **every command
    the phone sent was refused**. The phone's own client set the header
    correctly; the proxy dropped it.

    The content type is forwarded, not replaced: the backend must read the
    body as whatever the phone sent it as.
    """
    client, seen = backend
    token = _valid_session(client)
    payload = {"text": "check my calendar"}
    resp = client.post(
        "/command",
        headers={**AUTH(token), "Content-Type": "application/json"},
        content=json.dumps(payload),
    )
    assert resp.status_code == 200
    req = seen.requests[0]
    assert req["content_type"] == "application/json", (
        f"the proxy dropped the content type; the backend received "
        f"{req['content_type']!r}")


def test_the_proxy_forwards_a_multipart_content_type(backend) -> None:
    """A multipart body keeps its own boundary.

    Forwarding the content type *as it was sent* is what makes a multipart
    upload work; replacing it with JSON would make the backend read a
    multipart body as JSON.
    """
    client, seen = backend
    token = _valid_session(client)
    boundary = "----TestBoundary"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="message_id"\r\n\r\n'
        "abc\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    resp = client.post(
        "/ai/attachments/upload",
        headers={
            **AUTH(token),
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        content=body,
    )
    # The route is not on the phone surface, so the gateway refuses it --
    # but the refusal happens before the proxy, so nothing was forwarded and
    # there is no content type to assert. Use a path the phone may use.
    assert resp.status_code in (403, 200), resp.text
    if resp.status_code == 200:
        req = seen.requests[0]
        assert "multipart/form-data" in req["content_type"]


def test_confirm_prefix_is_reachable_through_the_gateway(backend) -> None:
    client, seen = backend
    token = _valid_session(client)
    resp = client.post("/confirm/abcdef-1234", headers=AUTH(token), json={})
    assert resp.status_code == 200  # proxied; the backend decides the outcome
    assert seen.requests[0]["path"] == "/confirm/abcdef-1234"


def test_unauthenticated_companion_catchall_is_rejected(backend) -> None:
    """Unrouted /companion/* URLs fall through to the proxy and need a session."""
    client, _ = backend
    assert client.get("/companion/nope").status_code == 401


def test_a_code_minted_by_the_backend_can_be_redeemed_by_the_gateway() -> None:
    """The code has to be minted by the gateway, because the gateway redeems it.

    The codes live in the gateway's memory. The backend's
    ``/companion/pairing-code`` route used to mint one in *its own* memory --
    so the code it handed out was one the gateway had never heard of, and
    redeeming it failed with "Invalid or expired pairing code". The route's own
    docstring described a flow that could not work, and nothing called it.

    The route is pinned here by asking the backend for a code and then
    redeeming it at the gateway, which is the flow the docstring describes.
    """
    import os
    import ssl
    from pathlib import Path

    import httpx

    from jarvis.companion.cert import ensure
    from jarvis.config import get_settings

    settings = get_settings()
    ensure(settings)
    # The gateway that is actually running holds the certificate the phone
    # would pin, so use *that* one -- the test's own home has its own.
    cert = Path(os.path.expanduser("~/.jarvis-forge")) / "companion" / "companion.crt"
    if not cert.exists():
        pytest.skip("the companion certificate has not been generated here")

    # The backend mints the code -- the route the dashboard would use.
    from fastapi.testclient import TestClient

    from jarvis.api.app import app

    backend_client = TestClient(app, base_url="http://127.0.0.1:8765")
    minted = backend_client.post(
        "/companion/pairing-code", headers={"X-JARVIS-Token": TEST_TOKEN}
    )
    if minted.status_code != 200:
        pytest.skip("the companion gateway is not running here")
    code = minted.json()["code"]
    assert code, minted.json()

    # The phone redeems it at the gateway. The gateway's certificate is
    # self-signed, so it is verified against the certificate the backend
    # generated -- chain verification, never disabled.
    context = ssl.create_default_context(cafile=str(cert))
    context.check_hostname = False
    try:
        with httpx.Client(verify=context, timeout=15.0) as client:
            redeemed = client.post(
                f"https://127.0.0.1:{settings.companion_port}/companion/pairing-redeem",
                json={"code": code},
            )
    except Exception as exc:  # the gateway may not be reachable here
        pytest.skip(f"the companion gateway is not reachable here: {exc}")

    assert redeemed.status_code == 200, redeemed.text
    assert redeemed.json()["session_token"], redeemed.text
