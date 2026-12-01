"""An idempotency key belongs to the authenticated actor, not to a header.

The route used to derive the deduplication scope from ``X-Vantage-Device-Id``,
which the companion gateway forwards verbatim from the client. That made the
scope caller-chosen: a request could suppress another actor's command (a 409
"already used for a different command") or read their stored record
(``intent=idempotent_replay``) merely by sending the victim's device id
alongside the victim's key.

The scope is now the authenticated credential, digested -- set by
``require_auth`` on ``request.state.auth_scope``. This file drives the real
route with two genuinely distinct session tokens, which is what "two actors"
means here; a test that reuses one token cannot see the difference.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from jarvis.api.app import app
from tests.conftest import AUTH_HEADERS


def _session_client(surface: str = "laptop") -> TestClient:
    """A client holding a *fresh* session token, not the master token.

    The token is minted through the module's own ``_issue_credential`` against
    its own ``_sessions`` table -- the same mechanism every real session goes
    through, so ``require_auth`` validates it exactly as it would a paired
    phone's. Going through ``/auth/session`` would additionally require the
    bootstrap origin gate, which is a different concern from actor identity and
    would make this test skip for the wrong reason.
    """
    import importlib

    api_module = importlib.import_module("jarvis.api.app")
    token = api_module._issue_credential(api_module._sessions,
                                        api_module.SESSION_TTL_SECONDS, surface)
    return TestClient(app, base_url="http://127.0.0.1:8765",
                      headers={"X-JARVIS-Token": token})


def _revoke(client: TestClient) -> None:
    import importlib

    api_module = importlib.import_module("jarvis.api.app")
    api_module._sessions.pop(client.headers["X-JARVIS-Token"], None)


def _post(client, text: str, key: str, session: str, device: str | None = None):
    headers = {"Idempotency-Key": key}
    if device is not None:
        headers["X-Vantage-Device-Id"] = device
    return client.post("/command", headers=headers,
                       json={"text": text, "session_id": session})


def test_two_actors_with_the_same_key_do_not_collide():
    """Actor A's key must not suppress actor B's — even naming A's device."""
    a = _session_client()
    b = _session_client()

    first = _post(a, "open Calculator", "shared-key", "actor-a", device="device-A")
    assert first.status_code == 200, first.text
    assert first.json()["intent"] != "idempotent_replay"

    # B sends the same key AND claims A's device id.
    second = _post(b, "open Calculator", "shared-key", "actor-b", device="device-A")

    assert second.status_code == 200, (
        f"actor B was refused with {second.status_code}: a caller naming another "
        f"actor's device id suppressed their key")
    assert second.json()["intent"] != "idempotent_replay", (
        "actor B received actor A's stored record by naming A's device id")
    assert second.json().get("mission_id") != first.json().get("mission_id"), (
        "two actors reconciled to one mission")


def test_the_device_header_does_not_change_the_outcome():
    """The spoofing header must be inert: same request, different header, same result."""
    a = _session_client()

    one = _post(a, "open Calculator", "inert-key", "inert", device="device-A")
    two = _post(a, "open Calculator", "inert-key", "inert", device="device-ZZZ")

    assert one.status_code == 200 and two.status_code == 200
    assert two.json()["intent"] == "idempotent_replay", (
        "the same actor's repeat was not recognised once the header differed; "
        "the scope still depends on a client-supplied value")


def test_the_same_actor_replay_still_works():
    """The protection must still work for the actor it protects."""
    a = _session_client()
    first = _post(a, "open Calculator", "replay-key", "replay", device="device-A")
    second = _post(a, "open Calculator", "replay-key", "replay", device="device-A")

    assert first.json()["intent"] != "idempotent_replay"
    assert second.json()["intent"] == "idempotent_replay"
    assert second.json()["mission_id"] == first.json()["mission_id"]


def test_a_new_key_is_a_new_command():
    a = _session_client()
    one = _post(a, "open Calculator", "key-1", "newkey")
    two = _post(a, "open Calculator", "key-2", "newkey")

    assert one.json().get("mission_id") != two.json().get("mission_id"), (
        "two distinct keys collapsed into one mission")


# ---------------------------------------------------------------------------
# The two-phone case (2026-11-19)
#
# A phone that reaches the backend *directly* -- the local /phone page, the
# dashboard's phone view -- holds a dashboard session token minted for the
# "phone" surface, and two of those are two credentials. The remote Android
# phone does NOT have this property: it talks to the companion gateway, which
# validates its gateway session and proxies with the master token, so every
# remote phone arrives as one scope. That path is measured in
# tests/test_gateway_actor_identity.py; the tests here pin the direct case,
# where the credential *is* the actor.
# ---------------------------------------------------------------------------
def test_two_phone_surface_sessions_with_the_same_key_do_not_collide():
    """Two phones holding distinct session tokens are two actors.

    The phone surface can reach ``/command`` (both allowlists include it), so
    this is not hypothetical: two local phone pages, or two handsets talking
    to the backend directly, hold different tokens. One must not suppress or
    read the other's keyed command.
    """
    a = _session_client("phone")
    b = _session_client("phone")
    try:
        first = _post(a, "open Calculator", "two-phones-k", "phone-a")
        second = _post(b, "open Calculator", "two-phones-k", "phone-b")
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert second.json()["intent"] != "idempotent_replay", (
            "one phone session was answered from another phone session's record")
        assert second.json().get("mission_id") != first.json().get("mission_id")
    finally:
        _revoke(a)
        _revoke(b)


def test_a_phone_session_and_a_dashboard_session_do_not_collide():
    """Cross-surface: a phone's key is not the dashboard's key.

    Different surfaces mint different tokens; the scope is the token, so the
    surface is irrelevant to the identity -- which is the point. What matters
    is that these are two credentials, and neither can name the other's.
    """
    phone = _session_client("phone")
    dashboard = _session_client("dashboard")
    try:
        p = _post(phone, "open Calculator", "cross-surface-k", "phone")
        d = _post(dashboard, "open Calculator", "cross-surface-k", "dashboard")
        assert p.status_code == 200 and d.status_code == 200
        assert d.json()["intent"] != "idempotent_replay"
        assert d.json().get("mission_id") != p.json().get("mission_id")
    finally:
        _revoke(phone)
        _revoke(dashboard)
