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

The second half of the same question is the reason this file grew: age is not
liveness. ``updated_at`` is written at claim and again only when the command
finishes, so a legitimately long execution is *frozen* at its claim time. A
six-minute command would be called UNKNOWN at minute five while its process was
alive and working -- the same falsehood, inverted. The tests below reproduce
that window with a short monkeypatched budget and pin the fix: the process
records the keys it is executing, and a duplicate answered from that record of
life is in-flight, not unknown.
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


# ---------------------------------------------------------------------------
# Age is not liveness: a long execution must not be called UNKNOWN.
#
# The record's `updated_at` is written at claim and again only when the command
# finishes (jarvis/api/app.py, /command: claim -> `await core.handle(...)` ->
# `update_state`), so an execution lasting longer than the budget is
# indistinguishable from a crash *by timestamp alone*. These tests reproduce
# that with a short budget rather than waiting five minutes, and pin that the
# route answers from evidence of a live owner instead.
# ---------------------------------------------------------------------------

#: A budget small enough to cross inside one test. It is monkeypatched on the
#: module the route imports, so the route's own comparison is the one under test.
SHORT_BUDGET = 0.5


def _age_record(scope: str, key: str, seconds: float) -> str:
    """Backdate a record's ``updated_at`` as a frozen execution would leave it.

    Returns the stored ``updated_at`` so a caller can prove it did *not* move --
    the refresh question is answered by reading the row, not by trusting the
    route's comment.
    """
    store = IdempotencyStore(get_db())
    with store.db.cursor() as cur:
        cur.execute(
            "UPDATE idempotency_records SET updated_at=datetime('now', ?) "
            "WHERE scope=? AND idem_key=?",
            (f"-{seconds} seconds", scope, key),
        )
        row = cur.execute(
            "SELECT updated_at FROM idempotency_records "
            "WHERE scope=? AND idem_key=?",
            (scope, key),
        ).fetchone()
    return row["updated_at"]


@pytest.fixture()
def short_budget(monkeypatch):
    """Make the in-flight budget short for one test.

    Patched on ``jarvis.core.idempotency`` itself: the route does its import and
    reads ``IN_FLIGHT_BUDGET_S`` from that module at call time, so this changes
    the number the route actually compares against.
    """
    import jarvis.core.idempotency as idem

    monkeypatch.setattr(idem, "IN_FLIGHT_BUDGET_S", SHORT_BUDGET)
    return SHORT_BUDGET


def test_a_long_running_execution_past_the_budget_is_not_reported_unknown(client,
                                                                         short_budget):
    """The defect this test exists for, reproduced with the owner still alive.

    A record aged past the budget with a live owner -- this process is inside
    the execution for that key -- must be answered as in-flight. Before the fix
    it was answered UNKNOWN purely because the clock advanced, even though the
    process that owned it was working at that instant.
    """
    import jarvis.core.idempotency as idem

    scope, key = _master_scope(), "long-running-1"
    _seed(scope, key, "open Calculator", "long-sess", age="-1 seconds")
    stored = _age_record(scope, key, SHORT_BUDGET + 30)

    # The owner is alive: this is exactly the state /command is in between the
    # claim and the final `update_state`.
    with idem.execution_in_progress(scope, key):
        body = _post(client, key, "open Calculator", "long-sess").json()

    assert body["intent"] == "idempotent_in_flight", (
        "a command whose process is alive and working was reported as "
        f"{body['intent']!r} because its claim timestamp was old")
    assert body["unknown"] is False
    # The spawned record is unchanged by the read -- answering a duplicate must
    # not touch it (that would forge a liveness signal for the next reader).
    assert IdempotencyStore(get_db()).get(scope, key).updated_at == stored


def test_a_record_with_no_live_owner_past_the_budget_is_unknown(client,
                                                               short_budget):
    """The negative half: the fix must not turn every old record in-flight.

    Same age as the test above and no owner, which is what a crashed process
    leaves. It must still report UNKNOWN -- the guarantee that existed before
    this change has to survive it.
    """
    scope, key = _master_scope(), "crash-vs-long-1"
    _seed(scope, key, "open Calculator", "crash-sess", age="-1 seconds")
    _age_record(scope, key, SHORT_BUDGET + 30)

    body = _post(client, key, "open Calculator", "crash-sess").json()
    assert body["intent"] == "idempotent_unknown", (
        "an old record with no live owner was reported as "
        f"{body['intent']!r}; the liveness check must not vouch for dead work")
    assert body["unknown"] is True


def test_the_owner_registry_is_empty_once_execution_ends():
    """The registry must not leak: a stale entry would vouch for dead work.

    This is the property that makes the fix safe. If an exception, a
    cancellation or a nested call left an entry behind, every later duplicate
    for that key would be told "in progress" forever -- the original defect
    wearing the fix's clothes.
    """
    import jarvis.core.idempotency as idem

    scope, key = "registry-scope", "registry-key"
    assert idem.is_executing_here(scope, key) is False

    with pytest.raises(RuntimeError):
        with idem.execution_in_progress(scope, key):
            assert idem.is_executing_here(scope, key) is True
            raise RuntimeError("an execution that failed mid-way")

    assert idem.is_executing_here(scope, key) is False, (
        "an execution that raised left its key registered as live")


def test_the_owner_registry_is_reentrant_and_drops_only_on_the_last_exit():
    """A nested window must not clear the outer one's claim.

    `_execute_plan` and the route can nest (a retry inside a request), and a
    depth-blind registry would remove the entry on the inner exit while the
    outer execution is still running.
    """
    import jarvis.core.idempotency as idem

    scope, key = "registry-scope", "nested-key"
    with idem.execution_in_progress(scope, key):
        with idem.execution_in_progress(scope, key):
            assert idem.is_executing_here(scope, key) is True
        assert idem.is_executing_here(scope, key) is True, (
            "the inner window removed the outer execution's claim")
    assert idem.is_executing_here(scope, key) is False


def test_a_duplicate_answered_unknown_does_not_refresh_the_record(client,
                                                                 short_budget):
    """UNKNOWN is an answer, not an action: it must not move the clock.

    If the unknown branch wrote `updated_at`, a crashed record would look fresh
    after every poll and the UNKNOWN report would never fire again -- or, worse,
    would hide a genuinely stuck command from the operator. This pins that the
    answer is read-only.
    """
    scope, key = _master_scope(), "unknown-readonly-1"
    _seed(scope, key, "open Calculator", "readonly-sess", age="-1 seconds")
    stored = _age_record(scope, key, SHORT_BUDGET + 30)

    first = _post(client, key, "open Calculator", "readonly-sess").json()
    after_first = IdempotencyStore(get_db()).get(scope, key).updated_at
    second = _post(client, key, "open Calculator", "readonly-sess").json()
    after_second = IdempotencyStore(get_db()).get(scope, key).updated_at

    assert first["intent"] == second["intent"] == "idempotent_unknown"
    assert after_first == after_second == stored, (
        "answering UNKNOWN wrote to the record; the answer is not an action")


# ---------------------------------------------------------------------------
# End-to-end: the execution window is real, and `updated_at` is frozen in it.
# ---------------------------------------------------------------------------

def test_updated_at_is_frozen_while_the_command_executes(client, monkeypatch,
                                                         short_budget):
    """The frozen-timestamp defect, measured through the real route.

    ``list_workspaces`` is a real READ command whose handler is replaced with
    one that pauses mid-execution. While it is paused -- the command is
    claimed, not finished -- the record's ``updated_at`` is still at its claim
    value, and a duplicate arriving in that window must be answered in-flight
    even after that value is backdated past the budget.

    The handler is put back afterwards; it is the process-wide registry every
    route test shares.
    """
    import asyncio
    import threading

    from fastapi.testclient import TestClient

    from jarvis.api.app import app, get_core
    from jarvis.core.models import ActionResult

    core = get_core()
    saved = dict(core.tools._handlers)
    inside = threading.Event()
    release = threading.Event()
    calls = {"n": 0}
    lock = threading.Lock()

    async def slow_handler(ctx, **kw):
        with lock:
            calls["n"] += 1
        inside.set()
        # A long execution, stood in for by a wait the test controls.
        while not release.is_set():
            await asyncio.sleep(0.01)
        return ActionResult(ok=True, tool="list_workspaces",
                            message="listed", verified=True)

    scope, key = _master_scope(), "frozen-at-claim-1"
    text, session = "list the workspaces", "frozen-sess"
    core.tools._handlers["list_workspaces"] = slow_handler
    try:
        result: dict = {}

        def post_first():
            # A private client and no `with`: Starlette starts a fresh portal
            # for this request, so it can stay parked inside the handler while
            # the duplicate is answered on another thread.
            poster = TestClient(app, base_url="http://127.0.0.1:8765",
                                headers=AUTH_HEADERS)
            result["first"] = _post(poster, key, text, session)

        worker = threading.Thread(target=post_first)
        worker.start()
        try:
            assert inside.wait(timeout=10), "the slow handler never started"
            claimed_at = IdempotencyStore(get_db()).get(scope, key).updated_at
            # Pretend the claim is old: this is a six-minute execution at
            # minute five, where the route used to consult only the clock.
            backdated = _age_record(scope, key, SHORT_BUDGET + 30)

            duplicate = _post(client, key, text, session).json()
            during = IdempotencyStore(get_db()).get(scope, key).updated_at

            assert duplicate["intent"] == "idempotent_in_flight", (
                "a duplicate arrived while the command was still executing and "
                f"was answered {duplicate['intent']!r}")
            assert duplicate["unknown"] is False
            assert backdated != claimed_at, (
                "the test's backdating did not land")
            assert during == backdated, (
                "the record's updated_at moved while the command was still "
                "executing; the test below would not prove the fix")
            assert calls["n"] == 1, (
                f"the side effect ran {calls['n']} times; the duplicate "
                "re-executed the command")
        finally:
            release.set()
            worker.join(timeout=20)

        assert not worker.is_alive(), "the first request never finished"
        assert result["first"].status_code == 200, result["first"].text
    finally:
        release.set()
        core.tools._handlers.clear()
        core.tools._handlers.update(saved)

    # And once it finished, the record is terminal and carries the mission.
    final = IdempotencyStore(get_db()).get(scope, key)
    assert final.state == "completed", (
        f"the finished command's record is {final.state!r}, so a duplicate "
        "would be told a false story about it")
    assert final.mission_id, (
        "the completed record was not bound to the mission it produced")
