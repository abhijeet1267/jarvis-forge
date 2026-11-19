"""A crashed request must report UNKNOWN, not "still in progress" forever.

The deduplication record is written before the command runs and updated after it
finishes. If the process dies in between, the row stays in a non-terminal state
with no owner. The route used to read that as "another request is in flight" and
say so -- indefinitely. Measured: a record left at ``executing`` two hours
earlier still answered "still in progress".

"Still in progress" is a claim about a live process. When the process is gone,
the honest answer is that the outcome is unknown -- and crucially, the command is
still not retried, because the effect may already have landed. A retry is the one
thing that must not happen; a human deciding to resend with a new key is a
deliberate act and produces a new key.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from jarvis.api.app import app
from jarvis.core.idempotency import (
    IN_FLIGHT_BUDGET_S,
    IdempotencyStore,
    _age_seconds,
    fingerprint_request,
)
from jarvis.db.database import get_db
from tests.conftest import AUTH_HEADERS, TEST_TOKEN


@pytest.fixture
def client():
    return TestClient(app, base_url="http://127.0.0.1:8765", headers=AUTH_HEADERS)


def _seed(scope: str, key: str, text: str, session: str, *, age: str) -> None:
    """Write a record as a crashed process would have left it.

    ``scope`` must be the credential-derived scope the route uses; for the
    master-token client the conftest authenticates with, that is the digest of
    ``TEST_TOKEN``. Deriving it here rather than hardcoding ``laptop_main`` keeps
    this test honest when the scope contract changes: a wrong scope would make
    the route miss the seeded record and the test would silently stop exercising
    the crashed-request path.
    """
    import importlib

    api_module = importlib.import_module("jarvis.api.app")
    store = IdempotencyStore(get_db())
    fingerprint = fingerprint_request(
        {"text": text, "source": "text", "session_id": session})
    store.claim(scope, key, fingerprint)
    with store.db.cursor() as cur:
        cur.execute(
            "UPDATE idempotency_records SET state='executing', "
            "updated_at=datetime('now', ?) WHERE scope=? AND idem_key=?",
            (age, scope, key),
        )


def _master_scope() -> str:
    """The idempotency scope a master-token caller gets."""
    import importlib

    api_module = importlib.import_module("jarvis.api.app")
    return "master:" + api_module._token_digest(TEST_TOKEN)


def _post(client, key: str, text: str, session: str):
    return client.post("/command", headers={"Idempotency-Key": key},
                       json={"text": text, "source": "text", "session_id": session})


def test_a_record_older_than_the_budget_reports_unknown(client):
    _seed(_master_scope(), "stale-1", "open Calculator", "stale-sess", age="-2 hours")
    response = _post(client, "stale-1", "open Calculator", "stale-sess")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["intent"] == "idempotent_unknown", (
        f"a crashed record was reported as {body['intent']!r}")
    assert body["unknown"] is True


def test_a_stale_record_is_never_executed_again(client):
    """The whole point: unknown means unknown, not "run it and see"."""
    _seed(_master_scope(), "stale-2", "open Calculator", "stale-sess-2", age="-2 hours")
    body = _post(client, "stale-2", "open Calculator", "stale-sess-2").json()

    assert body.get("mission_id", "") == "", (
        "the unknown-outcome path created or bound a mission, which means it "
        "executed the command again")
    assert body["intent"] == "idempotent_unknown"


def test_a_fresh_record_still_says_in_progress(client):
    """The negative half: live work must not be mislabelled as unknown."""
    _seed(_master_scope(), "fresh-1", "open Calculator", "fresh-sess", age="-1 seconds")
    body = _post(client, "fresh-1", "open Calculator", "fresh-sess").json()

    assert body["intent"] == "idempotent_in_flight", (
        f"fresh in-flight work was reported as {body['intent']!r}")
    assert body["unknown"] is False


def test_the_age_helper_treats_an_unreadable_timestamp_as_old():
    """An unparseable timestamp must not read as "just now"."""
    assert _age_seconds("not a timestamp") == float("inf")
    assert _age_seconds("") == float("inf")


def test_the_budget_is_positive_and_bounded():
    assert 0 < IN_FLIGHT_BUDGET_S <= 3600, (
        "an in-flight budget outside (0, 1h] either strands live work or calls "
        "a long-hung command unknown while it may still complete")
