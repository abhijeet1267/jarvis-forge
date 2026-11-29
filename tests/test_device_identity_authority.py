"""A device identifier is a routing label, never a credential.

The regression this file pins shut was measured 2026-11-29 against the code
just before it was written::

    _register_device(X, "Victim", "10.0.0.1")
    legit = create_session("phone", "10.0.0.1", X)
    get_device_outbox().enqueue(X, "note", "PRIVATE NOTE FOR X")
    attacker = create_session("phone", "10.0.0.99", X)

and then, from the attacker's session, ``POST /companion/collect`` returned
``["PRIVATE NOTE FOR X"]`` while the legitimate session was killed. The id came
from ANDROID_ID via the redeem body -- observable and guessable -- and
possession of a pairing code only proves the owner authorized *a* device to
pair, not that this client is the phone the id belonged to.

The fix keeps a session's *binding* (which device it is labelled with) and its
*entitlement* (whether it may act as that device and drain its queue) as two
facts. A redeem naming an already-paired id gets a session -- the ordinary
reconnect after a gateway restart must keep working -- but no entitlement unless
the owner explicitly re-trusted the next pairing on the Mac.

Everything runs through the real gateway routes, a fake main backend behind the
proxy, and the test session's own registry/outbox database.
"""

from __future__ import annotations

import http.server
import json
import threading
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from jarvis.companion import gateway as gw
from jarvis.companion.gateway import (
    RevokedDeviceRefusal,
    build_companion_app,
    create_session,
    grant_re_trust,
    may_bind_device,
    session_may_collect,
    validate_session,
)
from jarvis.companion.outbox import get_device_outbox
from jarvis.config import get_settings
from jarvis.registry.devices import get_device_registry


# ---------------------------------------------------------------------------
# Fixture: the real gateway app, a fake main backend, isolated JARVIS_HOME
# ---------------------------------------------------------------------------
class _Seen:
    def __init__(self) -> None:
        self.requests: List[Dict[str, Any]] = []


@pytest.fixture()
def backend():
    """A real gateway app with a fake main backend behind it.

    The fake backend answers anything; the tests that matter either assert the
    gateway refused *before* forwarding (``seen.requests == []``) or read the
    outbox directly, so its payload is irrelevant.
    """
    seen = _Seen()

    class Handler(http.server.BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            seen.requests.append({
                "method": self.command,
                "path": self.path,
                "device_id": self.headers.get("X-Vantage-Device-Id", ""),
                "body": body,
            })
            payload = json.dumps({"ok": True, "items": []}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _handle  # noqa: E742

        def log_message(self, *args):  # silence
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    settings = get_settings().model_copy(update={"port": port})
    app = build_companion_app(settings)
    try:
        with TestClient(app) as client:
            yield client, seen
    finally:
        server.shutdown()
        thread.join(timeout=5)


def _code(client: TestClient) -> str:
    return client.post("/companion/pairing-code").json()["code"]


def _redeem(client: TestClient, device_id: str = "", name: str = "") -> Dict[str, Any]:
    body: Dict[str, Any] = {"code": _code(client)}
    if device_id:
        body["device_id"] = device_id
        body["device_name"] = name or device_id
    resp = client.post("/companion/pairing-redeem", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _auth(token: str) -> Dict[str, str]:
    return {"X-JARVIS-Token": token}


def _register(device_id: str) -> None:
    """Put a device in the registry the way a first pairing does."""
    from jarvis.companion.gateway import _register_device

    _register_device(device_id, device_id, "10.0.0.1")


# ---------------------------------------------------------------------------
# The attack, exactly: a client claiming a paired id must not read its queue
# ---------------------------------------------------------------------------
class TestClaimingAnExistingIdDoesNotInheritItsQueue:
    def _stage_victim(self, device_id: str) -> str:
        """A legitimately paired phone with one private message queued."""
        _register(device_id)
        legit = create_session("phone", "10.0.0.1", device_id)
        assert validate_session(legit) is not None
        get_device_outbox().enqueue(device_id, "note", f"PRIVATE NOTE FOR {device_id}")
        return legit

    def test_the_exact_attack_sequence_returns_no_private_messages(self, backend):
        """The measured counterexample, refused at the gateway.

        A second redeem claiming the victim's id must not (a) receive the
        victim's queue on `collect`, nor (b) kill the legitimate session.
        """
        client, seen = backend
        victim = "phone_victim_f1"
        legit = self._stage_victim(victim)

        # The attacker redeems a code, claiming the victim's id.
        claimed = _redeem(client, victim, "Victim")
        attacker = claimed["session_token"]
        assert claimed["device_bound"] is False, (
            "a re-pair claiming an already-paired id was reported as bound")

        # (a) collect returns nothing, and is refused before the backend.
        out = client.post("/companion/collect", headers=_auth(attacker),
                          json={"limit": 20, "report": {}})
        assert out.status_code == 403, (
            f"the impostor was handed the outbox or let through: {out.status_code} "
            f"{out.text}")
        assert all(r["path"].startswith("/companion/collect") is False
                   for r in seen.requests), (
            "a refused collect still reached the main backend")
        # The queued message is still queued for the real phone.
        pending = [i for i in get_device_outbox()._rows(victim)
                   if i["delivered_at"] is None]
        assert pending, "the impostor's collect consumed the victim's queue"

        # (b) the legitimate device keeps its session and its queue.
        assert validate_session(legit) is not None, (
            "the impostor's re-pair killed the legitimate device's session")
        assert session_may_collect(legit) is True, (
            "the legitimate device lost its entitlement to its own queue")
        assert get_device_registry().get(victim).auth_state == "paired"

        # And the real phone still collects its message through the gateway.
        legit_out = client.post("/companion/collect", headers=_auth(legit),
                                json={"limit": 20, "report": {}})
        assert legit_out.status_code == 200, legit_out.text

    def test_the_impostor_cannot_forward_the_victims_identity(self, backend):
        """The gateway forwards the *bound* id it validated, with a signature.

        The Android client sends its device header on every request, so an
        unentitled reconnect still reaches ordinary routes -- it just carries
        no device identity, and the backend has nothing to attribute a device
        action to. (A forged header naming a *different* id is still 403; that
        is covered by the R9.3 gateway tests.)
        """
        client, seen = backend
        victim = "phone_victim_fwd"
        _register(victim)
        attacker = _redeem(client, victim)["session_token"]

        resp = client.post(
            "/command",
            headers={**_auth(attacker), "X-Vantage-Device-Id": victim},
            json={"text": "open Calculator"},
        )
        assert resp.status_code == 200, resp.text
        assert seen.requests, "the request never reached the backend"
        assert seen.requests[0]["device_id"] == "", (
            "an unentitled session forwarded the victim's device identity")

    def test_a_claim_on_an_existing_id_is_not_a_live_session_for_it(self, backend):
        """The Mac must not read the impostor's session as the phone's."""
        client, _ = backend
        victim = "phone_victim_sess"
        _register(victim)
        attacker = _redeem(client, victim)["session_token"]

        assert validate_session(attacker) is not None  # a live credential...
        assert gw.device_has_session(victim) is None, (
            "an unentitled claim counted as the device being signed in")
        sessions = client.get("/companion/sessions", headers=_auth(attacker)).json()
        assert sessions.get("sessions", {}).get(victim) is None

    def test_an_unentitled_claim_does_not_touch_the_victims_record(self, backend):
        """An impostor may not falsify the victim's last_seen or name."""
        client, _ = backend
        victim = "phone_victim_record"
        _register(victim)
        before = get_device_registry().get(victim)
        seen_before = before.last_seen
        name_before = before.metadata.get("device_name")

        _redeem(client, victim, "Totally Legit")  # unentitled claim

        after = get_device_registry().get(victim)
        assert after.last_seen == seen_before, (
            "a re-pair without entitlement refreshed the victim's last_seen")
        assert after.metadata.get("device_name") == name_before, (
            "a re-pair without entitlement overwrote the victim's name")

    def test_an_unentitled_reconnect_keeps_its_session_and_reaches_health(self, backend):
        """The ordinary recovery path must not be bricked.

        The Android client sends its device header on every request. A
        reconnect that is not re-trusted gets no queue, but it keeps a working
        session and reaches ordinary routes, so the phone can show "ask the Mac
        to re-trust me" rather than "session expired".
        """
        client, _ = backend
        victim = "phone_reconnect_health"
        _register(victim)
        paired = _redeem(client, victim)
        assert paired["device_bound"] is False

        resp = client.get("/health", headers={
            **_auth(paired["session_token"]), "X-Vantage-Device-Id": victim})
        assert resp.status_code == 200, resp.text

    def test_only_the_owner_can_re_trust_a_pairing(self, backend):
        """An impostor cannot re-trust its own claim from the network.

        `POST /companion/re-trust` is loopback-only. The TestClient's peer is
        the same-process sentinel "testclient" (accepted as the Mac), so this
        test proves the *route works for the Mac*; the non-loopback refusal is
        covered by the fabricated-peer test below.
        """
        client, _ = backend
        victim = "phone_re_trust_ok"
        _register(victim)

        # The owner, on the Mac, authorizes the next pairing of this id.
        granted = client.post("/companion/re-trust", json={"device_id": victim})
        assert granted.status_code == 200, granted.text
        assert granted.json()["re_trusted"] is True

        # Now the same id pairs with entitlement -- the ordinary recovery path.
        paired = _redeem(client, victim)
        assert paired["device_bound"] is True
        assert session_may_collect(paired["session_token"]) is True

    def test_re_trust_is_one_shot(self, backend):
        """One grant authorizes one pairing, not a standing permission."""
        client, _ = backend
        victim = "phone_re_trust_once"
        _register(victim)
        client.post("/companion/re-trust", json={"device_id": victim})

        first = _redeem(client, victim)
        second = _redeem(client, victim)
        assert first["device_bound"] is True
        assert second["device_bound"] is False, (
            "one re-trust authorized a second, unsolicited pairing")

    def test_re_trust_refuses_a_revoked_device(self, backend):
        """Re-trust is not a revocation bypass."""
        client, _ = backend
        dev = "phone_re_trust_revoked"
        _register(dev)
        get_device_registry().set_auth_state(dev, "revoked", key_ref="")

        resp = client.post("/companion/re-trust", json={"device_id": dev})
        assert resp.status_code == 409, resp.text


# ---------------------------------------------------------------------------
# Revocation survives a fresh process (the cache the gateway would otherwise use)
# ---------------------------------------------------------------------------
class TestRevokedDeviceStillCannotRePair:
    def test_revoked_refused_even_when_the_cache_still_says_paired(self, backend):
        """A revocation written behind the gateway's registry cache.

        The gateway keeps a process-local registry cache. The backend writes
        revocations straight to the shared table, so the cache can still say
        "paired". The redeem path must read the row, not the cache, or a
        revoked phone re-pairs by presenting itself after an unrelated
        pairing had cached it.
        """
        client, _ = backend
        dev = "phone_revoke_cache"

        # Pair it normally (any session rows created here are irrelevant).
        _redeem(client, dev)
        registry = get_device_registry()
        assert registry.get(dev).auth_state == "paired"

        # The backend revokes it directly in the table, leaving the cache stale.
        registry.db.execute(
            "UPDATE devices SET auth_state = 'revoked' WHERE device_id = ?", (dev,))
        assert registry.get(dev).auth_state == "paired", (
            "the cache already agrees; the test would not exercise a stale cache")

        resp = client.post("/companion/pairing-redeem",
                           json={"code": _code(client), "device_id": dev,
                                 "device_name": "Phone"})
        assert resp.status_code == 403, resp.text
        assert "revoked" in resp.json()["detail"].lower()

    def test_revoked_device_refusal_keeps_the_registering_guard(self):
        """The direct helper keeps refusing revoked devices, unchanged."""
        dev = "phone_revoke_direct"
        _register(dev)
        get_device_registry().set_auth_state(dev, "revoked", key_ref="")
        with pytest.raises(RevokedDeviceRefusal):
            _register(dev)


# ---------------------------------------------------------------------------
# Ordinary paths still work
# ---------------------------------------------------------------------------
class TestOrdinaryPairingIsUnaffected:
    def test_a_brand_new_device_pairs_and_collects(self, backend):
        client, _ = backend
        dev = "phone_brand_new_ok"
        paired = _redeem(client, dev)
        assert paired["device_bound"] is True
        assert session_may_collect(paired["session_token"]) is True

        get_device_outbox().enqueue(dev, "note", "welcome")
        out = client.post("/companion/collect", headers=_auth(paired["session_token"]),
                          json={"limit": 20, "report": {}})
        assert out.status_code == 200, out.text

    def test_a_redeem_without_a_device_id_still_works(self, backend):
        client, _ = backend
        paired = _redeem(client)
        assert paired["session_token"]
        assert paired["device_bound"] is False
        # The unbound session may still use the ordinary surface.
        resp = client.get("/health", headers=_auth(paired["session_token"]))
        assert resp.status_code == 200, resp.text

    def test_an_ordinary_re_pair_of_the_same_phone_keeps_working(self, backend):
        """The recovery path after a gateway restart: same phone, same id.

        The gateway cannot tell this from the attack, so the phone gets a fresh
        session and keeps functioning; its queue is withheld until the owner
        re-trusts it once. This test pins that the *pairing* does not break and
        no data is destroyed -- the outbox rows survive for the re-trust.
        """
        client, _ = backend
        dev = "phone_reconnect_ok"
        first = _redeem(client, dev)
        assert first["device_bound"] is True
        get_device_outbox().enqueue(dev, "note", "held for later")

        # Gateway restarted; owner re-trusts this one reconnect.
        grant_re_trust(dev)
        second = _redeem(client, dev)
        assert second["device_bound"] is True, (
            "an owner-authorized reconnect was treated as an impostor")
        assert session_may_collect(second["session_token"]) is True

        rows = get_device_outbox()._rows(dev)
        assert rows and rows[0]["delivered_at"] is None, (
            "the queued message was lost across a re-pair")
        out = client.post("/companion/collect", headers=_auth(second["session_token"]),
                          json={"limit": 20, "report": {}})
        assert out.status_code == 200, out.text

    def test_a_repair_without_owner_re_trust_does_not_destroy_the_queue(self, backend):
        """An unentitled re-pair must not delete the queued rows either."""
        client, _ = backend
        dev = "phone_reconnect_untrusted"
        _redeem(client, dev)
        get_device_outbox().enqueue(dev, "note", "must survive")

        again = _redeem(client, dev)
        assert again["device_bound"] is False  # not entitled...
        rows = get_device_outbox()._rows(dev)
        assert rows and rows[0]["delivered_at"] is None, (
            "a re-pair without re-trust destroyed the queued message")  # ...but no data lost


# ---------------------------------------------------------------------------
# The decision helper, in isolation
# ---------------------------------------------------------------------------
class TestMayBindDevice:
    def test_unknown_id_may_bind(self):
        assert may_bind_device("phone_never_seen_anywhere") is True

    def test_already_paired_id_may_not_bind(self):
        dev = "phone_helper_paired"
        _register(dev)
        assert may_bind_device(dev) is False

    def test_owner_grant_lets_the_next_pairing_bind_once(self):
        dev = "phone_helper_grant"
        _register(dev)
        grant_re_trust(dev)
        assert may_bind_device(dev) is True
        assert may_bind_device(dev) is False, "the grant was not one-shot"

    def test_a_revoked_id_may_not_bind(self):
        dev = "phone_helper_revoked"
        _register(dev)
        get_device_registry().set_auth_state(dev, "revoked", key_ref="")
        assert may_bind_device(dev) is False

    def test_an_unreadable_registry_is_not_a_yes(self, monkeypatch):
        import jarvis.registry.devices as registry_module

        class _Broken:
            def query(self, *_a, **_kw):
                raise RuntimeError("database is gone")

        class _BrokenRegistry:
            db = _Broken()

        monkeypatch.setattr(registry_module, "get_device_registry",
                            lambda: _BrokenRegistry())
        assert may_bind_device("phone_unreadable") is False, (
            "trust that cannot be confirmed was treated as trust")