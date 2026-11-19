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
