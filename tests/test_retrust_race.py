"""The owner's re-trust grant authorizes a PAIRING, not a moment in time.

The regression this file pins shut was measured 2026-11-30 against the code
just before it was written::

    _register_device(VICTIM, "Phone", "10.0.0.1")   # the real phone, paired
    grant_re_trust(VICTIM)                          # owner: "allow next pairing"
    code_b = issue_pairing_code()                   # a SECOND, different code
    may_bind_device(VICTIM)                         # -> True

The grant was keyed on ``(device_id, monotonic deadline)`` only, so ANY client
that knew the device id could spend it by redeeming any valid pairing code
inside the window -- not necessarily the phone the owner meant. The owner was
authorising "the next thing that asks".

The fix binds the grant to the pairing code it names: the owner issues a code,
hands it to the phone they intend, and the grant records that code. Only a
redeem presenting that exact code consumes it. This file drives the real
gateway routes and the helper functions.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from jarvis.companion import gateway as gw
from jarvis.companion.gateway import (
    build_companion_app,
    grant_re_trust,
    may_bind_device,
    session_may_collect,
)
from jarvis.config import get_settings
from jarvis.registry.devices import get_device_registry


# ---------------------------------------------------------------------------
# Fixture: the real gateway app, isolated JARVIS_HOME (tests/conftest.py), and
# a clean credential store so no grant or session leaks in from another test.
# ---------------------------------------------------------------------------
@pytest.fixture()
def app_client():
    gw._pairing_codes.clear()
    gw._retrust_windows.clear()
    gw._sessions.clear()
    settings = get_settings()
    app = build_companion_app(settings)
    with TestClient(app) as client:
        yield client
    gw._pairing_codes.clear()
    gw._retrust_windows.clear()
    gw._sessions.clear()


def _issue(client: TestClient) -> str:
    resp = client.post("/companion/pairing-code")
    assert resp.status_code == 200, resp.text
    return resp.json()["code"]


def _redeem(client: TestClient, code: str, device_id: str) -> Dict[str, Any]:
    resp = client.post("/companion/pairing-redeem", json={
        "code": code, "device_id": device_id, "device_name": device_id})
    return {"status": resp.status_code, "body": resp.json() if resp.text else {}}


def _paired(client: TestClient, device_id: str) -> None:
    """Bring a device to the "already paired" state a real phone reaches.

    A brand-new id pairs without any grant (there is nothing to protect yet);
    that is exactly what makes the *next* pairing of the same id a claim that
    needs the owner's re-trust.
    """
    first = _redeem(client, _issue(client), device_id)
    assert first["status"] == 200, first
    assert first["body"]["device_bound"] is True


def _grant(client: TestClient, device_id: str, pairing_code: str = "") -> Any:
    body: Dict[str, Any] = {"device_id": device_id}
    if pairing_code:
        body["pairing_code"] = pairing_code
    return client.post("/companion/re-trust", json=body)


# ---------------------------------------------------------------------------
# The race: a grant for one pairing must not be spendable by another
# ---------------------------------------------------------------------------
class TestAGrantNamesOnePairing:
    def test_grant_for_code_a_does_not_let_an_attacker_with_code_b_act(
            self, app_client):
        """The measured counterexample: grant for A, attacker redeems B."""
        client = app_client
        victim = "phone_race_victim"
        _paired(client, victim)

        code_a = _issue(client)
        granted = _grant(client, victim, code_a)
        assert granted.status_code == 200, granted.text
        assert granted.json()["code_bound"] is True

        # A second mint supersedes code A; the attacker gets their own valid
        # code B and redeems it claiming the victim's id.
        code_b = _issue(client)
        assert code_b != code_a
        attack = _redeem(client, code_b, victim)

        assert attack["status"] == 200, attack
        assert attack["body"]["device_bound"] is False, (
            "a grant issued for pairing A was spent by a redeed of pairing B")
        assert session_may_collect(attack["body"]["session_token"]) is False, (
            "the attacker's session could drain the victim's queue")

    def test_grant_for_code_a_lets_the_intended_device_redeem_it(self, app_client):
        client = app_client
        victim = "phone_race_intended"
        _paired(client, victim)

        intended = _issue(client)
        granted = _grant(client, victim, intended)
        assert granted.status_code == 200, granted.text

        paired = _redeem(client, intended, victim)
        assert paired["status"] == 200, paired
        assert paired["body"]["device_bound"] is True, (
            "the pairing the owner authorised was not entitled")
        assert session_may_collect(paired["body"]["session_token"]) is True


# ---------------------------------------------------------------------------
# The grant stays single-use and expiring
# ---------------------------------------------------------------------------
class TestTheGrantIsOneShotAndExpiring:
    def test_a_consumed_grant_does_not_entitle_a_second_redeem(self, app_client):
        """Single-use: the same (now consumed) code cannot be redeemed twice."""
        client = app_client
        victim = "phone_race_once"
        _paired(client, victim)

        code = _issue(client)
        assert _grant(client, victim, code).status_code == 200
        first = _redeem(client, code, victim)
        assert first["body"]["device_bound"] is True

        # The code itself is single-use, and the grant was consumed with it.
        # Replaying the same code is refused outright; a fresh code is a
        # different pairing and gets no entitlement.
        replay = _redeem(client, code, victim)
        assert replay["status"] == 403, replay
        other = _redeem(client, _issue(client), victim)
        assert other["body"]["device_bound"] is False, (
            "one grant entitled two pairings")

    def test_an_expired_grant_does_not_entitle(self, app_client):
        """A grant whose window has closed is not spendable, even for its code.

        ``grant_re_trust`` floors a TTL at one second (an accidental
        zero-window grant must not silently never work), so this waits past
        that floor rather than weakening the guard.
        """
        client = app_client
        victim = "phone_race_expired"
        _paired(client, victim)

        code = _issue(client)
        grant_re_trust(victim, ttl=1.0, pairing_code=code)
        # Drive the grant past its deadline the way the clock would, without
        # sleeping in the suite: the entry is a (deadline, code, surface)
        # tuple, and the redeem path cleans expired entries on read.
        deadline, granted, surface = gw._retrust_windows[victim]
        gw._retrust_windows[victim] = (time.monotonic() - 1.0, granted, surface)

        expired = _redeem(client, code, victim)
        assert expired["status"] == 200, expired
        assert expired["body"]["device_bound"] is False, (
            "an expired grant still entitled a pairing")

    def test_a_grant_naming_a_non_live_code_is_refused(self, app_client):
        """A grant for a code nobody can redeem is refused, not silently widened."""
        client = app_client
        victim = "phone_race_badcode"
        _paired(client, victim)

        resp = _grant(client, victim, "0" * 32)
        assert resp.status_code == 409, resp.text
        # And nothing was granted behind the refusal.
        next_code = _issue(client)
        assert _redeem(client, next_code, victim)["body"]["device_bound"] is False


# ---------------------------------------------------------------------------
# Preserved behaviour: revocation, brand-new pairing, and the loopback rule
# ---------------------------------------------------------------------------
class TestPreservedBehaviour:
    def test_a_revoked_device_still_cannot_re_pair_with_a_grant(self, app_client):
        client = app_client
        dev = "phone_race_revoked"
        _paired(client, dev)
        get_device_registry().set_auth_state(dev, "revoked", key_ref="")

        # Re-trust itself refuses a revoked device...
        assert _grant(client, dev).status_code == 409
        # ...and a redeem of a fresh code, even one with a grant forged around
        # the route, is refused by the revocation check.
        grant_re_trust(dev)
        resp = _redeem(client, _issue(client), dev)
        assert resp["status"] == 403, resp
        assert "revoked" in resp["body"]["detail"].lower()

    def test_a_brand_new_device_pairs_without_any_grant(self, app_client):
        client = app_client
        fresh = "phone_race_brand_new"
        assert not gw._retrust_windows
        paired = _redeem(client, _issue(client), fresh)
        assert paired["status"] == 200, paired
        assert paired["body"]["device_bound"] is True
        assert session_may_collect(paired["body"]["session_token"]) is True

    def test_an_unnamed_in_process_grant_is_not_a_wildcard(self):
        """A grant keyed under "" is not spendable by an id-less caller."""
        gw._retrust_windows.clear()
        try:
            grant_re_trust("")
            assert may_bind_device("") is False, (
                "an unnamed grant became entitlement for a caller with no id")
        finally:
            gw._retrust_windows.clear()

    def test_re_trust_is_still_loopback_only(self):
        """A LAN peer cannot grant itself the entitlement, code or no code."""
        import asyncio

        app = build_companion_app(get_settings())
        status = asyncio.run(_asgi_post(
            app, "/companion/re-trust", "192.168.1.50",
            b'{"device_id":"phone_from_lan","pairing_code":"x"}'))
        assert status[0] == 403
        assert "Mac itself" in status[1]

    def test_an_unbound_grant_binds_to_the_next_code_issued(self, app_client):
        """The Mac's current flow: allow, then issue the code for the phone.

        The grant binds to the code the Mac mints next, not to every code; a
        later mint is a different pairing and is not entitled.
        """
        client = app_client
        victim = "phone_race_deferred"
        _paired(client, victim)

        assert _grant(client, victim).status_code == 200  # no code named
        code = _issue(client)  # the Mac now mints the phone's code
        paired = _redeem(client, code, victim)
        assert paired["body"]["device_bound"] is True, (
            "a grant issued before minting did not bind to the next code")

        # The grant was one-shot; the next code is not entitled.
        assert _redeem(client, _issue(client), victim)["body"]["device_bound"] is False


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------
async def _asgi_post(app, path: str, peer_host: str, body: bytes):
    """POST to ``app`` with a fabricated network peer (not TestClient's sentinel)."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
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

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    status: List[int] = []
    chunks: List[bytes] = []

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    return status[0], b"".join(chunks).decode("utf-8", "replace")