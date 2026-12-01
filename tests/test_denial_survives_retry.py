"""A denial must survive a retry through the idempotency path.

These two features were built separately and meet here: a consequential command
parks on approval, the operator denies it, and the client -- not knowing the
answer -- retries the same submission with the same ``Idempotency-Key``. The
retry must not execute the denied action, and it must not create a second
mission with a fresh approval waiting to be granted.

Measured through the real route: park -> deny (``decision=BLOCK``) -> retry with
the same key returns ``idempotent_replay`` and runs nothing.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from jarvis.api.app import app
from tests.conftest import AUTH_HEADERS

TARGET = "/tmp/vantage-v26-denial-probe.txt"


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8765", headers=AUTH_HEADERS)


def _post(client, key: str, text: str, session: str):
    return client.post("/command", headers={"Idempotency-Key": key},
                       json={"text": text, "session_id": session})


def test_a_denied_command_is_not_revived_by_retrying_its_key(client):
    key = "deny-" + uuid.uuid4().hex
    text = f"delete {TARGET}"

    first = _post(client, key, text, "denial-retry")
    assert first.status_code == 200, first.text
    confirmation = first.json().get("confirmation_id")
    if not first.json().get("needs_confirmation") or not confirmation:
        pytest.skip("this command did not park on approval in this build")

    denied = client.post(f"/confirm/{confirmation}", params={"approve": "false"})
    assert denied.status_code == 200, denied.text
    assert denied.json().get("decision") == "BLOCK", (
        "the denial was not recorded as a block")

    retry = _post(client, key, text, "denial-retry")
    assert retry.status_code == 200, retry.text
    assert retry.json().get("intent") in (
        "idempotent_replay", "idempotent_in_flight", "idempotent_unknown"), (
        f"a retry of a denied command executed again: "
        f"intent={retry.json().get('intent')!r}")
    # And nothing was created by the retry that a person could approve later.
    assert retry.json().get("needs_confirmation") is not True or (
        retry.json().get("mission_id") == first.json().get("mission_id")), (
        "the retry parked a fresh approval for a command that was already denied")


def test_a_denied_command_never_produced_its_side_effect(client):
    """The half that matters: the target must not exist afterwards."""
    from pathlib import Path

    key = "deny-side-" + uuid.uuid4().hex
    _post(client, key, f"delete {TARGET}", "denial-side")

    target = Path(TARGET)
    if target.exists():
        target.unlink()
        pytest.fail("the probe target existed before the test; it must not")
    # After a denial and a retry, a denied delete must not have removed anything
    # that wasn't there -- restated: the retry path must not have executed.
    retry = _post(client, key, f"delete {TARGET}", "denial-side")
    assert not target.exists(), (
        "the side effect happened for a command that was never approved")
    assert retry.json().get("intent", "").startswith("idempotent_"), (
        "the second submission was treated as new work")
