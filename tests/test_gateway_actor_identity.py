"""Does a phone behind the gateway have its own idempotency identity?

The question (2026-11-19): ``/command`` scopes an ``Idempotency-Key`` to
``request.state.auth_scope``, which ``require_auth`` sets to
``"session:" + sha256(token)[:32]`` for a live session and
``"master:" + sha256(token)[:32]`` for the master token. The companion gateway
is a proxy: it validates the phone's gateway session and then forwards to the
backend ``with the MASTER API TOKEN``. If that is the only credential the
backend sees, then *every* phone arrives as ``master:<digest>`` and two phones
that happen to use the same key would share one record -- one could suppress
the other's command, or read back its mission id.

The chain, read out of the source:

    phone --(CMP-... session)--> gateway --(master token)--> backend /command

1. ``POST /companion/pairing-redeem`` calls ``create_session(surface, client)``
   and returns ``session_token`` to the phone
   (jarvis/companion/gateway.py:285-303). That token is a gateway credential;
   it is never presented to the backend.
2. ``proxy()`` validates it with ``validate_session`` (gateway.py:328-333),
   refuses paths outside ``PHONE_ALLOWED``, and builds a *fresh* header dict:
   ``{"X-JARVIS-Token": token_store.token(), ...}`` (gateway.py:351-355). The
   phone's own ``X-JARVIS-Token`` is not copied.
3. ``require_auth`` therefore finds no live session for the presented master
   token and sets ``"master:" + _token_digest(presented)``
   (jarvis/api/app.py:568-574).

So the concern is real *as a statement about the credential*: the backend does
see one identity for every proxied phone. Whether it is a collision depends on
what else distinguishes the requests:

* the forwarded header dict is an explicit allowlist (gateway.py:351-386) and
  ``Idempotency-Key`` is **not on it**, so a phone's key never reaches the
  backend through the gateway at all; and
* the gateway's own ``PHONE_ALLOWED`` includes ``/command``, so the route is
  reachable, but only keyless -- which the route treats as "no dedupe
  requested" (jarvis/api/app.py:1106-1109).

These tests measure both halves through the real components:

* a real HTTP relay listens on a free port; the **real gateway application**
  (``build_companion_app``) is pointed at it and proxies a paired phone's
  request over a genuine socket;
* the relay forwards the gateway's *forwarded* headers into the **real backend
  app** (``jarvis.api.app.app``), so ``/command``, ``require_auth``, the
  idempotency route and the real core all execute; and
* an ASGI wrapper around the real app captures ``scope["state"]`` after each
  request, which is where ``require_auth`` writes ``auth_scope`` (Starlette's
  ``Request.state`` is backed by ``scope["state"]``).

What is NOT covered here, stated rather than implied: a phone cannot be made to
send ``Idempotency-Key`` through this gateway, so "two phones' keys collide"
is unfalsifiable end-to-end -- there is no key on the wire to collide. If the
proxy ever starts forwarding that header (or a future transport does), the
tripwire below fires and the master-token scope becomes a live cross-phone
namespace. That ordering -- measure the fixed side, trip on the dangerous side
-- is the point of the file.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import threading
import uuid
from typing import Any, Dict, List, Tuple

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from jarvis.api.app import app
from jarvis.companion.gateway import (
    build_companion_app,
    create_session,
    revoke_session,
)
from jarvis.config import get_settings
from tests.conftest import TEST_TOKEN


SENTENCE = "list the workspaces"


# ---------------------------------------------------------------------------
# The real backend app, wrapped so the scope it computed can be read
# ---------------------------------------------------------------------------
def _scope_for(headers: Dict[str, str], path: str = "/command") -> str:
    """Compute the ``auth_scope`` the real backend would set for these headers.

    Used only for *direct* callers (no gateway). It awaits the real
    ``require_auth`` -- not a re-implementation -- and reads the same state
    attribute the route reads (``jarvis/api/app.py:1123``).
    """
    app_module = importlib.import_module("jarvis.api.app")

    raw: List[tuple] = [
        (name.lower().encode("latin-1"), value.encode("latin-1"))
        for name, value in headers.items()
    ]
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "root_path": "",
        "server": ("127.0.0.1", 8765),
        "client": ("testclient", 50000),
        "headers": raw,
    }
    request = Request(scope)

    async def _run() -> str:
        await app_module.require_auth(request)
        return str(getattr(request.state, "auth_scope", "") or "")

    return asyncio.run(_run())


class _ScopeCapturingApp:
    """The real app, plus one observation: what ``auth_scope`` it computed.

    ``require_auth`` writes ``request.state.auth_scope``; Starlette backs
    ``Request.state`` with ``scope["state"]``, and the same scope dict travels
    through the middleware stack to the route. Reading it after the response
    therefore reports the value the route actually consulted.
    """

    def __init__(self) -> None:
        self.captured: List[Dict[str, Any]] = []

    async def __call__(self, scope, receive, send) -> None:
        await app(scope, receive, send)
        if scope.get("type") == "http":
            self.captured.append({
                "path": scope.get("path"),
                "state": dict(scope.get("state") or {}),
            })


# ---------------------------------------------------------------------------
# A real relay socket: gateway -> relay -> real backend app
# ---------------------------------------------------------------------------
class _Relay:
    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []
        self.scope_app = _ScopeCapturingApp()

    def forward(self, method: str, path: str, headers: Dict[str, str],
                body: bytes) -> Tuple[int, Dict[str, Any]]:
        """Send the gateway's request into the real backend and answer it."""
        self.scope_app.captured.clear()

        async def _send():
            transport = httpx.ASGITransport(app=self.scope_app)
            async with httpx.AsyncClient(transport=transport,
                                         base_url="http://127.0.0.1") as client:
                return await client.request(method, path, headers=headers,
                                            content=body)

        response = asyncio.run(_send())
        state = self.scope_app.captured[0]["state"] if self.scope_app.captured else {}
        try:
            payload = response.json()
        except Exception:
            payload = {"detail": response.text[:500]}
        return response.status_code, {"json": payload, "scope": state.get("auth_scope", "")}


@pytest.fixture()
def relay(monkeypatch):
    """A real socket in front of the real backend app; the gateway dials it."""
    import http.server

    relay = _Relay()

    class Handler(http.server.BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            forwarded = {name: self.headers.get(name, "") for name in self.headers}
            status, result = relay.forward(self.command, self.path, forwarded, body)
            relay.requests.append({
                "method": self.command,
                "path": self.path,
                "token": forwarded.get("X-JARVIS-Token", ""),
                "device_id": forwarded.get("X-Vantage-Device-Id", ""),
                "idempotency_key": forwarded.get("Idempotency-Key", ""),
                "scope": result["scope"],
                "status": status,
                "body": body,
                "json": result["json"],
            })
            payload = json.dumps(result["json"]).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle  # noqa: E742

        def log_message(self, *args):  # silence
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    assert port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    settings = get_settings().model_copy(update={"port": port})
    gateway_app = build_companion_app(settings)
    with TestClient(gateway_app) as client:
        yield client, relay
    server.shutdown()
    thread.join(timeout=5)


def _paired(client: TestClient, device_id: str = "") -> str:
    """Pair a phone through the real gateway routes and return its session token."""
    code = client.post("/companion/pairing-code").json()["code"]
    body: Dict[str, Any] = {"code": code}
    if device_id:
        body["device_id"] = device_id
    redeemed = client.post("/companion/pairing-redeem", json=body)
    assert redeemed.status_code == 200, redeemed.text
    token = redeemed.json()["session_token"]
    assert token and token != TEST_TOKEN
    return token


def _post(client: TestClient, token: str, text: str, session: str,
          key: str | None = None, device: str | None = None):
    headers = {"X-JARVIS-Token": token}
    if key is not None:
        headers["Idempotency-Key"] = key
    if device is not None:
        headers["X-Vantage-Device-Id"] = device
    return client.post("/command", headers=headers,
                       json={"text": text, "session_id": session})


# ---------------------------------------------------------------------------
# 1. Two distinct gateway sessions: same or different scope? (measured)
# ---------------------------------------------------------------------------
def test_two_distinct_gateway_sessions_produce_the_same_backend_scope(relay):
    """MEASURED: identical, because the gateway forwards the master token.

    Phone A and phone B are two independent pairings with two different gateway
    tokens. The real backend computes the *same* ``auth_scope`` for both: the
    scope names the proxy, not the phone. This is the concern as stated,
    confirmed through the real route rather than argued from the source.
    """
    client, backend = relay
    token_a = _paired(client, device_id="phone-a")
    token_b = _paired(client, device_id="phone-b")
    assert token_a != token_b

    first = _post(client, token_a, SENTENCE, "a", device="phone-a")
    second = _post(client, token_b, SENTENCE, "b", device="phone-b")
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text

    scopes = [row["scope"] for row in backend.requests]
    assert len(scopes) == 2
    assert scopes[0], "the real backend did not record an auth_scope"
    assert scopes[0] == scopes[1], (
        "two paired phones produced different auth scopes; the gateway must be "
        "forwarding something that distinguishes them -- re-read the chain")
    assert scopes[0].startswith("master:"), (
        f"the phones did not arrive as the master token: {scopes[0]!r}")

    # The session tokens really are not the credentials on the wire.
    for row in backend.requests:
        assert row["token"] == TEST_TOKEN
        assert row["token"] not in (token_a, token_b)


# ---------------------------------------------------------------------------
# 2. The tripwire: the key is never forwarded
# ---------------------------------------------------------------------------
def test_the_gateway_does_not_forward_idempotency_keys(relay):
    """The phone's ``Idempotency-Key`` is dropped by the proxy.

    The forwarded header dict is an allowlist built fresh
    (jarvis/companion/gateway.py:351-386), not a copy of the phone's request.
    If that ever becomes a passthrough -- or this header is added to the
    allowlist -- the shared master scope above turns into a live cross-phone
    namespace. This test is the tripwire for that change.
    """
    client, backend = relay
    token = _paired(client, device_id="phone-key")

    resp = _post(client, token, SENTENCE, "k", key="phone-key-1",
                 device="phone-key")
    assert resp.status_code == 200, resp.text
    assert len(backend.requests) == 1
    assert backend.requests[0]["idempotency_key"] == "", (
        "the gateway forwarded the phone's Idempotency-Key: every proxied phone "
        "now shares master:<digest>, so this is a live cross-phone collision "
        "channel -- see the module docstring")


def test_the_gateway_forwards_the_device_header_it_does_allow(relay):
    """The contrast that makes the tripwire meaningful: an allowed header arrives.

    ``X-Vantage-Device-Id`` is explicitly copied (gateway.py:371-372), so the
    absence in the test above is about the allowlist, not about the relay
    failing to see forwarded headers.
    """
    client, backend = relay
    token = _paired(client, device_id="phone-dev")
    resp = _post(client, token, SENTENCE, "d", device="phone-dev")
    assert resp.status_code == 200, resp.text
    assert backend.requests[0]["device_id"] == "phone-dev"


# ---------------------------------------------------------------------------
# 3. The concern's failure mode, driven end to end through the real gateway
# ---------------------------------------------------------------------------
def test_two_gateway_phones_with_the_same_key_do_not_collide(relay):
    """Same key, same text, two phones: both commands run -- no suppression.

    This is the scenario the concern describes ("two different phones using the
    same idempotency key"). Through the real gateway the key does not reach the
    backend, so the route takes its keyless path twice: two real missions, no
    ``idempotent_replay``, and the second phone is not handed the first's
    mission id.
    """
    client, backend = relay
    token_a = _paired(client, device_id="phone-ka")
    token_b = _paired(client, device_id="phone-kb")
    shared = f"same-key-{uuid.uuid4().hex}"

    first = _post(client, token_a, SENTENCE, "a", key=shared, device="phone-ka")
    second = _post(client, token_b, SENTENCE, "b", key=shared, device="phone-kb")
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text

    a, b = first.json(), second.json()
    assert a["intent"] != "idempotent_replay", a
    assert b["intent"] != "idempotent_replay", (
        "the second phone was answered from a stored record: one phone "
        f"suppressed another's command ({b})")
    assert a.get("mission_id") and b.get("mission_id")
    assert a["mission_id"] != b["mission_id"], (
        "two phones' commands reconciled to one mission")


def test_a_gateway_phone_cannot_read_anothers_record_by_replaying_its_key(relay):
    """A phone cannot name another device, so it cannot even attempt this replay.

    The read-back variant was: send the *victim's* key and exact text, hoping to
    be answered ``idempotent_replay`` with the victim's mission id. Since R9.3
    the attack is refused one step earlier — a session may only present the
    device it redeemed its code as — which is the stronger outcome. The key is
    still dropped by the proxy, checked below for the request that does succeed.
    """
    client, backend = relay
    victim = _paired(client, device_id="victim")
    attacker = _paired(client, device_id="attacker")
    victim_key = f"victim-key-{uuid.uuid4().hex}"

    raised = _post(client, victim, SENTENCE, "victim", key=victim_key,
                   device="victim")
    assert raised.status_code == 200, raised.text

    attack = _post(client, attacker, SENTENCE, "attacker", key=victim_key,
                   device="victim")
    # R9.3: the attacker's session is bound to "attacker" and cannot claim to be
    # "victim" at all, so the request is refused at the gateway before the
    # backend sees it. That is a stronger answer than "your key was dropped".
    assert attack.status_code == 403, (
        f"a companion asserted another device's identity: {attack.status_code} {attack.text}")

    for row in backend.requests:
        assert row["idempotency_key"] == ""


# ---------------------------------------------------------------------------
# 4. The backend's own scope still separates two direct sessions
# ---------------------------------------------------------------------------
def test_two_direct_session_tokens_get_different_scopes():
    """Without a proxy, the credential is the actor and the scopes differ.

    This is the property the gateway path cannot have while it substitutes the
    master token. It holds for every direct caller -- dashboard pages, the
    native app's sessions, a local phone page.
    """
    app_module = importlib.import_module("jarvis.api.app")
    token_a = app_module._issue_credential(
        app_module._sessions, app_module.SESSION_TTL_SECONDS, "dashboard")
    token_b = app_module._issue_credential(
        app_module._sessions, app_module.SESSION_TTL_SECONDS, "dashboard")
    try:
        scope_a = _scope_for({"X-JARVIS-Token": token_a})
        scope_b = _scope_for({"X-JARVIS-Token": token_b})
        master = _scope_for({"X-JARVIS-Token": TEST_TOKEN})
    finally:
        app_module._sessions.pop(token_a, None)
        app_module._sessions.pop(token_b, None)

    assert scope_a.startswith("session:") and scope_b.startswith("session:")
    assert scope_a != scope_b
    assert master.startswith("master:")
    assert master not in (scope_a, scope_b)


def test_a_dashboard_actor_and_a_gateway_phone_do_not_collide_on_one_key(relay):
    """Dashboard (session scope, key forwarded) vs phone (master scope, no key).

    The dashboard's own request carries the key and is deduplicated in its
    ``session:<digest>`` scope. The phone's request through the gateway carries
    no key and runs fresh. Neither can see the other's record.
    """
    app_module = importlib.import_module("jarvis.api.app")
    dashboard_token = app_module._issue_credential(
        app_module._sessions, app_module.SESSION_TTL_SECONDS, "dashboard")
    direct = TestClient(app, base_url="http://127.0.0.1:8765",
                        headers={"X-JARVIS-Token": dashboard_token})
    try:
        shared = f"across-surfaces-{uuid.uuid4().hex}"
        dash = direct.post("/command", headers={"Idempotency-Key": shared},
                           json={"text": SENTENCE, "session_id": "dashboard"})
        assert dash.status_code == 200, dash.text
        assert dash.json()["intent"] != "idempotent_replay"

        client, backend = relay
        phone_token = _paired(client, device_id="phone-cross")
        phone = _post(client, phone_token, SENTENCE, "phone", key=shared,
                      device="phone-cross")
        assert phone.status_code == 200, phone.text
        assert phone.json()["intent"] != "idempotent_replay", (
            "the gateway phone was answered from the dashboard actor's record")
        assert phone.json()["mission_id"] != dash.json()["mission_id"]
        assert backend.requests[0]["idempotency_key"] == ""
        assert backend.requests[0]["scope"].startswith("master:")
    finally:
        app_module._sessions.pop(dashboard_token, None)


# ---------------------------------------------------------------------------
# 5. A revoked gateway session cannot use the proxy
# ---------------------------------------------------------------------------
def test_a_revoked_gateway_session_cannot_reach_the_backend(relay):
    """The phone's authorisation really is the gateway session, not the master token.

    Removing the session proves the other half of "the scope names the proxy":
    the proxy is trusted because it validated a session, and it stops being
    trusted for that session on revoke.
    """
    token = create_session("phone", client="revoked-test")
    client, backend = relay
    try:
        revoke_session(token)
        resp = client.get("/devices", headers={"X-JARVIS-Token": token})
        assert resp.status_code == 401, resp.text
        assert backend.requests == []
    finally:
        revoke_session(token)


# ---------------------------------------------------------------------------
# 6. The collision this file exists to prevent, pinned at the store contract
# ---------------------------------------------------------------------------
def test_master_scope_collides_if_two_claims_use_one_key():
    """Grounds the reasoning: one scope + one key is one record.

    This is what "collision" means in ``IdempotencyStore`` terms
    (jarvis/core/idempotency.py:188-229). It drives the store directly, not
    ``/command``, because with the key correctly dropped no routed request can
    reach it -- that is the fix. If a future change forwards the key, the
    shared master scope makes this exact sequence happen between two phones.
    """
    from jarvis.api.app import get_core
    from jarvis.core.idempotency import IdempotencyStore, fingerprint_request

    store = getattr(get_core(), "_idempotency", None)
    if store is None:
        store = IdempotencyStore(get_core().db)
        get_core()._idempotency = store

    scope = _scope_for({"X-JARVIS-Token": TEST_TOKEN})
    assert scope.startswith("master:")
    key = f"shared-master-key-{uuid.uuid4().hex}"
    fingerprint = fingerprint_request({"text": SENTENCE})

    first = store.claim(scope, key, fingerprint)
    second = store.claim(scope, key, fingerprint)
    assert first.status == "new"
    assert second.status == "existing", (
        "two claims at one master scope did not collide; the store contract "
        "changed and this module's reasoning needs re-measuring")
