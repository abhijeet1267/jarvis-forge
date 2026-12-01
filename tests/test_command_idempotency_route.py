"""`/command` deduplication, opt-in through the Idempotency-Key header.

The gap this closes: two identical POSTs used to produce two missions and run the
action twice, with no request id anywhere on the path. The fix must not change a
caller that does not ask for it -- there are ~18 of them -- so suppression is
opt-in by header, and these tests pin all three behaviours.

Same TestClient setup as tests/test_command_idempotency.py, so this drives the
real route rather than a stand-in.

Scope is the *authenticated* actor (2026-11-19). The scope used to be
``device_id`` -- taken from the ``X-Vantage-Device-Id`` header the companion
gateway forwards verbatim from the client, or from the request body's own claim
-- so any caller could name another's scope. Reproduced against the real route:
(1) caller B, sending victim's key and the victim's device id in the header, had
its own command refused 409 ("already used for a different command"), i.e. it
suppressed the victim's action; (2) with the victim's exact text it read the
victim's record back as ``intent=idempotent_replay``. The scope is now derived
from the credential the backend itself validated (the live session, or the
master token's surface), never from a header or body field. The tests below pin
both attacks shut, the legitimate replay, and the no-key path.
"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from jarvis.api.app import app, _issue_credential, _sessions, SESSION_TTL_SECONDS
from jarvis.companion.gateway import create_session, revoke_session
from tests.conftest import AUTH_HEADERS, TEST_TOKEN


def _client() -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1:8765", headers=AUTH_HEADERS)


def _post(client, text, key=None, session="idem-test", device=None, headers=None):
    sent = dict(headers or {})
    if key is not None:
        sent["Idempotency-Key"] = key
    if device is not None:
        sent["X-Vantage-Device-Id"] = device
    return client.post("/command", headers=sent,
                       json={"text": text, "session_id": session})


@pytest.fixture
def client():
    return _client()


@pytest.fixture
def dashboard_session():
    """A distinct, live dashboard session credential on the backend.

    Two dashboard *pages* -- two browser tabs, two operator consoles -- are two
    credentials, and that is what "a different authenticated actor" means here.
    """
    token = _issue_credential(_sessions, SESSION_TTL_SECONDS, "dashboard")
    try:
        yield {"X-JARVIS-Token": token}
    finally:
        _sessions.pop(token, None)


@pytest.fixture
def phone_session():
    """A real companion-gateway session token, in the same shape a paired phone holds."""
    token = create_session("phone", client="idem-route-test")
    try:
        yield {"X-JARVIS-Token": token}
    finally:
        revoke_session(token)


def test_a_repeated_key_does_not_run_the_command_twice(client):
    first = _post(client, "open Calculator", key="k-1")
    assert first.status_code == 200, first.text
    second = _post(client, "open Calculator", key="k-1")
    assert second.status_code == 200, second.text

    a, b = first.json(), second.json()
    assert b["intent"] == "idempotent_replay", (
        "the repeat was not recognised as a duplicate: it ran again")
    assert a["mission_id"] and b["mission_id"] == a["mission_id"], (
        "the repeat did not reconcile to the original mission")


def test_the_same_key_with_different_text_is_refused(client):
    _post(client, "open Calculator", key="k-2")
    conflicted = _post(client, "open TextEdit", key="k-2")
    assert conflicted.status_code == 409, (
        "a key reused for different content must be refused, not silently "
        f"treated as a repeat; got {conflicted.status_code}")
    assert "Idempotency-Key" in conflicted.json().get("detail", "")


def test_no_key_keeps_the_old_behaviour(client):
    """Existing callers send no header and must be untouched.

    Two identical no-key requests are two submissions: they get two missions.
    Suppressing that would change 18 callers to fix one.
    """
    a = _post(client, "open Calculator", key=None).json()
    b = _post(client, "open Calculator", key=None).json()
    assert a["intent"] == "open_app" and b["intent"] == "open_app"
    assert a["mission_id"] != b["mission_id"], (
        "a no-key request was deduplicated; existing callers would change")


def test_different_keys_for_the_same_text_both_run(client):
    a = _post(client, "open Calculator", key="k-3a").json()
    b = _post(client, "open Calculator", key="k-3b").json()
    assert a["intent"] == "open_app" and b["intent"] == "open_app"
    assert a["mission_id"] != b["mission_id"]


def test_two_actors_with_the_same_key_do_not_see_each_others_records(client,
                                                                   dashboard_session):
    """Two authenticated actors using the same key must not collide.

    Superseded framing: this used to vary only ``X-Vantage-Device-Id`` and call
    the two calls "two devices". With a credential-derived scope, varying a
    header is by design *not* a different actor -- ``test_the_device_header...``
    and ``test_legitimate_same_actor_replay_still_works`` pin that. What this
    test now asserts is the real property: two genuinely distinct credentials
    do not share a record.
    """
    a = _post(client, "open Calculator", key="shared-key", device="dev-alpha")
    b = _post(client, "open Calculator", key="shared-key", device="dev-beta",
              headers=dashboard_session)
    assert a.status_code == 200 and b.status_code == 200
    assert b.json()["intent"] != "idempotent_replay", (
        "one actor's key suppressed another actor's command")


# ---------------------------------------------------------------------------
# The spoofed-device-id hole (reproduced 2026-11-19, now closed)
#
# The scope used to be ``device_id`` from the X-Vantage-Device-Id header -- the
# one the companion gateway forwards straight from the client -- or the body's
# own ``device_id``. Both are caller-controlled, so a caller could name another
# caller's scope.
# ---------------------------------------------------------------------------

def test_another_actor_cannot_suppress_a_keyed_command_by_spoofing_the_device(client,
                                                                           dashboard_session):
    """Attack 1: the second caller's own command was refused 409.

    Caller A claims ``spoof-k`` on device ``victim-device``. Caller B sends the
    same key, a *different* command, and ``X-Vantage-Device-Id: victim-device``.
    With a client-controlled scope, B's request landed in A's scope with a
    different fingerprint and was refused -- B could make A's command fail.
    With the scope derived from the credential, B's request is in B's own scope:
    it runs.
    """
    first = _post(client, "open Calculator", key="spoof-k", device="victim-device",
                  headers=dashboard_session)
    assert first.status_code == 200, first.text

    attack = _post(client, "open TextEdit", key="spoof-k", device="victim-device")
    assert attack.status_code == 200, (
        "another actor's spoofed device id put its request into the first "
        f"actor's scope (got {attack.status_code}: {attack.text})")
    assert attack.json()["intent"] != "idempotent_replay", (
        "the attacker's different command was answered from the victim's record")


def test_another_actor_cannot_read_a_keyed_command_by_spoofing_the_device(client,
                                                                        dashboard_session):
    """Attack 2: the victim's record was readable as ``idempotent_replay``.

    Same text, same key, spoofed device id: with a client-controlled scope the
    second caller got the victim's mission back. It must run as its own
    submission instead.
    """
    victim = _post(client, "open Calculator", key="spoof-read-k",
                   device="victim-device", headers=dashboard_session)
    assert victim.status_code == 200, victim.text

    attack = _post(client, "open Calculator", key="spoof-read-k",
                   device="victim-device")
    assert attack.status_code == 200, attack.text
    assert attack.json()["intent"] != "idempotent_replay", (
        "a spoofed device id read another actor's idempotency record")
    assert attack.json()["mission_id"] != victim.json()["mission_id"], (
        "the attacker was handed the victim's mission id")


def test_actors_with_identical_claims_still_have_separate_scopes(client, dashboard_session):
    """Even naming the same device in *both* the header and the body is not a scope.

    The body's ``device_id`` is the client's own claim too -- equal claims by
    two actors must not collide.
    """
    a = client.post("/command",
                    headers={**dashboard_session, "Idempotency-Key": "claim-k"},
                    json={"text": "open Calculator", "session_id": "s-a",
                          "device_id": "same-device"})
    b = client.post("/command",
                    headers={"Idempotency-Key": "claim-k"},
                    json={"text": "open Calculator", "session_id": "s-b",
                          "device_id": "same-device"})
    assert a.status_code == 200, a.text
    assert b.status_code == 200, b.text
    assert b.json()["intent"] != "idempotent_replay", (
        "two actors that claim the same device id share an idempotency scope")
    assert a.json()["mission_id"] != b.json()["mission_id"]


# ---------------------------------------------------------------------------
# The legitimate cases the scope change must not break
# ---------------------------------------------------------------------------

def test_legitimate_same_actor_replay_still_works(client, dashboard_session):
    """One actor, one key, one command: the repeat is still a replay.

    The caller also varies the forwarded device header between the two calls --
    a retry through a different path, or the body default after a header -- and
    that must not split the record: the header is not the scope.
    """
    first = _post(client, "open Calculator", key="same-actor-k",
                  device="device-one", headers=dashboard_session)
    second = _post(client, "open Calculator", key="same-actor-k",
                   device="device-two", headers=dashboard_session)
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["intent"] == "idempotent_replay", (
        "a retry by the same authenticated actor with a varying forwarded "
        "device id was not recognised as the same submission")
    assert second.json()["mission_id"] == first.json()["mission_id"]


def test_a_paired_phone_replay_still_works(client):
    """The companion path keeps working: the phone's retry is recognised.

    A phone never presents its gateway token to the backend -- the gateway
    validates it, swaps in the master token, and forwards the device id. So on
    the wire a phone's request authenticates as the master token, exactly as this
    test sends it. The retry carries the same key and the same forwarded device
    id and must reconcile, not run twice.
    """
    first = _post(client, "open Calculator", key="phone-k",
                  device="phone_1234abcd", headers=AUTH_HEADERS)
    second = _post(client, "open Calculator", key="phone-k",
                   device="phone_1234abcd", headers=AUTH_HEADERS)
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["intent"] == "idempotent_replay"
    assert second.json()["mission_id"] == first.json()["mission_id"]


def test_a_gateway_token_cannot_be_used_against_the_backend_directly(client, phone_session):
    """The gateway token is not a backend credential, and the scope change must not
    turn it into one.

    ``create_session`` mints a token for the companion gateway; the gateway never
    forwards it. If the backend ever accepted it -- or derived an actor from it --
    a phone could bypass the gateway's allowlist and connect straight to :8765.
    """
    resp = _post(client, "open Calculator", key="direct-phone-k",
                 device="phone_1234abcd", headers=phone_session)
    assert resp.status_code == 401, (
        f"a gateway session token authenticated against the backend directly: "
        f"{resp.status_code} {resp.text}")


def test_a_master_token_caller_can_replay_its_own_key(client):
    """The laptop CLI/Mac app present the master token; their scope is that credential."""
    first = _post(client, "open Calculator", key="master-k")
    second = _post(client, "open Calculator", key="master-k",
                   headers={"X-JARVIS-Token": TEST_TOKEN})
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["intent"] == "idempotent_replay"
    assert second.json()["mission_id"] == first.json()["mission_id"]


def test_auth_disabled_keeps_deduplication_working(monkeypatch):
    """Local development turns auth off; there is no actor, so the device is used.

    The fallback is the one place the old device-derived scope still applies. It
    only exists when the operator deliberately disabled authentication, and it
    must not make a keyed request error -- deduplication still has to work there.
    """
    # ``app`` in this module is the FastAPI object, so the module is imported by
    # name rather than ``from jarvis.api import app``, which would resolve to the
    # attribute the package re-exports.
    app_module = importlib.import_module("jarvis.api.app")
    settings = app_module.get_settings()
    monkeypatch.setattr(settings, "auth_enabled", False)
    assert settings.auth_enabled is False

    anon = TestClient(app, base_url="http://127.0.0.1:8765")
    first = _post(anon, "open Calculator", key="noauth-k", device="dev-a")
    second = _post(anon, "open Calculator", key="noauth-k", device="dev-a")
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["intent"] == "idempotent_replay", (
        "with auth off, the device fallback scope did not deduplicate the repeat")