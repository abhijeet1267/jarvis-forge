"""Route-level idempotency under genuine concurrency.

``tests/test_idempotency_core.py`` proves that ``IdempotencyStore.claim`` admits
exactly one winner across threads. That is a property of the store, driven
directly, with one SQLite connection per thread. What it does not prove is the
property the product actually promises: **two simultaneous HTTP submissions of
the same logical command** -- same ``Idempotency-Key``, same body -- run the
side effect once, create one mission, and reconcile the second response to the
first. This file drives that through the real ``POST /command`` route with the
process-wide core and its real SQLite-backed store, not a dict stand-in.

How the concurrency is real rather than nominal:

* Two ``TestClient`` instances are created outside a ``with`` block. Starlette's
  transport starts a **fresh blocking portal** (a new thread with its own
  asyncio event loop) for each such request, so the two posts execute on two
  separate event loops at the same time -- a harder schedule than production's
  single uvicorn loop, where a synchronous SQLite call blocks the loop anyway.
* Both threads wait on a ``threading.Barrier`` immediately before posting, so
  the requests are issued at the same instant rather than one after the other.
* The tool handler sleeps briefly, widening the window in which the second
  request can arrive *while the first execution is in flight* -- the path that
  answers ``idempotent_in_flight``. Whether the second request sees
  ``idempotent_in_flight`` or ``idempotent_replay`` depends only on timing;
  both are correct "did not perform" answers, and the assertions accept either
  while insisting on exactly one performer.

Every key, session id and command text is a fresh uuid4 per test. The database
is shared across the pytest session (``JARVIS_HOME`` is one temp home), so a
fixed value would collide with itself on a second run; the unique text also
makes the mission count exact -- it counts missions whose ``request`` is this
run's text, through ``get_core().missions`` (the real service), never a local
counter.

Limitation, stated rather than implied: this covers concurrent duplicate
*delivery*. It does not cover a process kill between the claim and the
``completed`` update -- there is no crash-recovery test here. A killed
execution would leave the record non-terminal; a retry then answers
``idempotent_in_flight`` while the record is fresh and ``idempotent_unknown``
once it outlives ``IN_FLIGHT_BUDGET_S``, and in neither case re-runs the
command. Those two answers are pinned by ``tests/test_idempotency_unknown_outcome.py``,
and that a claimed record survives across two interpreter processes by
``tests/test_idempotency_restart.py``; a kill *between claim and completion*
inside one request is not exercised by any of the three.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from jarvis.api.app import app, get_core
from jarvis.core.models import ActionResult
from tests.conftest import AUTH_HEADERS

#: A real, harmless READ-tier tool this sentence routes to (verified against
#: the live planner and registry). READ needs no confirmation, so neither
#: concurrent request parks waiting for an approval.
TOOL = "list_workspaces"

#: The intents the route returns when it did *not* perform the command. A
#: response outside this set means the command ran on that request.
#:
#: ``idempotent_unknown`` is the stale-record answer: a claim older than the
#: route's in-flight budget (``IN_FLIGHT_BUDGET_S``) is reported as an unknown
#: outcome rather than as "still in progress" (tests/test_idempotency_unknown_outcome.py).
#: It cannot occur in these tests -- every claim here is fresh -- but it is a
#: non-performing answer, and this set must stay the complete list.
NOT_PERFORMED = {"idempotent_replay", "idempotent_in_flight", "idempotent_unknown"}


def _client() -> TestClient:
    # Same origin every route test uses: the security middleware refuses a
    # non-loopback Host. No ``with``: each request gets its own portal/event
    # loop, which is what makes two threads genuinely concurrent.
    return TestClient(app, base_url="http://127.0.0.1:8765", headers=AUTH_HEADERS)


def _post(client: TestClient, text: str, session: str, key: str | None):
    headers = {}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/command", headers=headers,
                       json={"text": text, "session_id": session})


@pytest.fixture()
def counted_tool():
    """Make the side effect countable and put the real handler back afterwards.

    ``get_core()`` is the process-wide instance every route dispatches through;
    a stub left installed would change what later tests see. The stub sleeps so
    the overlap window is real, and counts invocations so "one execution" is
    measured directly in addition to being inferred from the responses.
    """
    core = get_core()
    saved = dict(core.tools._handlers)
    calls = {"n": 0}
    # The handler runs on two different event loops in two threads. CPython's
    # GIL does not make ``+=`` atomic, and a lost increment could mask a double
    # execution -- the one thing this counter exists to catch.
    lock = threading.Lock()

    async def handler(ctx, **kw):
        with lock:
            calls["n"] += 1
            n = calls["n"]
        await asyncio.sleep(0.03)
        return ActionResult(ok=True, tool=TOOL,
                            message=f"{TOOL} call {n}", verified=True)

    core.tools._handlers[TOOL] = handler
    try:
        yield core, calls
    finally:
        core.tools._handlers.clear()
        core.tools._handlers.update(saved)


def _post_pair_concurrently(text: str, session: str,
                            keys: list[str | None]) -> list:
    """Issue the two identical-body posts at the same instant, from two threads."""
    assert len(keys) == 2
    barrier = threading.Barrier(2, timeout=10)
    results: list = [None, None]
    errors: list[BaseException] = []

    def worker(index: int, key: str | None) -> None:
        client = _client()
        try:
            barrier.wait()
            results[index] = _post(client, text, session, key)
        except BaseException as exc:  # noqa: BLE001 -- surface, don't swallow
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(worker, i, k) for i, k in enumerate(keys)]
        for future in futures:
            future.result(timeout=30)

    assert not errors, f"a concurrent submission raised: {errors!r}"
    assert all(r is not None for r in results), "a concurrent post returned nothing"
    return results


def _missions_for(core, text: str):
    """Missions whose request is exactly ``text``, via the real mission service.

    ``limit`` is 200 and the list is newest-first; the missions this test just
    created are at the head of it, and other tests' missions cannot carry this
    run's uuid-bearing text.
    """
    return [m for m in core.missions.list(limit=200) if m.request == text]


# ---------------------------------------------------------------------------
# 1. One key, two simultaneous submissions: one execution, one mission.
# ---------------------------------------------------------------------------

def test_simultaneous_duplicate_submissions_execute_once_and_share_one_mission(
        counted_tool):
    core, calls = counted_tool
    key = f"idem-conc-{uuid.uuid4().hex}"
    text = f"list the workspaces {uuid.uuid4().hex}"
    session = f"idem-conc-{uuid.uuid4().hex}"

    responses = _post_pair_concurrently(text, session, [key, key])
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]

    payloads = [r.json() for r in responses]
    intents = [p["intent"] for p in payloads]
    performed = [p for p in payloads if p["intent"] not in NOT_PERFORMED]
    assert len(performed) == 1, (
        "exactly one of two simultaneous submissions must perform the command; "
        f"got intents {intents}")
    assert calls["n"] == 1, (
        f"the side effect ran {calls['n']} times for one logical command")

    performer = performed[0]
    assert performer["mission_id"], "the performing response carried no mission"

    # The other response either replayed (mission recorded) or answered
    # in-flight (the original had not written its mission yet). Whatever it
    # carried must be the performer's mission -- never a second one.
    bound = [p for p in payloads if p["mission_id"]]
    assert bound, "neither response was reconciled to a mission"
    assert {p["mission_id"] for p in bound} == {performer["mission_id"]}, (
        f"responses reconciled to different missions: "
        f"{[p['mission_id'] for p in payloads]}")

    missions = _missions_for(core, text)
    assert len(missions) == 1, (
        f"{len(missions)} missions were created for one logical command; "
        f"ids: {[m.mission_id for m in missions]}")
    assert missions[0].mission_id == performer["mission_id"], (
        "the one mission is not the one the performing response named")
    assert core.missions.get(performer["mission_id"]) is not None


# ---------------------------------------------------------------------------
# 2. Different keys, same text: two submissions, two side effects, two missions.
# ---------------------------------------------------------------------------

def test_simultaneous_submissions_with_different_keys_both_execute(counted_tool):
    """A dedupe that ignored the key would collapse these; it must not.

    The keys differ, so both claims are ``new`` regardless of timing -- this is
    deterministic, and it proves suppression is scoped to the key and not to the
    command text.
    """
    core, calls = counted_tool
    text = f"list the workspaces {uuid.uuid4().hex}"
    session = f"idem-conc-{uuid.uuid4().hex}"
    keys = [f"idem-conc-{uuid.uuid4().hex}", f"idem-conc-{uuid.uuid4().hex}"]

    responses = _post_pair_concurrently(text, session, keys)
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]

    payloads = [r.json() for r in responses]
    intents = [p["intent"] for p in payloads]
    assert all(i not in NOT_PERFORMED for i in intents), (
        f"a different-key submission was treated as a duplicate; got {intents}")
    assert calls["n"] == 2, (
        f"the side effect ran {calls['n']} times for two keyed submissions")

    mission_ids = {p["mission_id"] for p in payloads}
    assert "" not in mission_ids, "a performed response carried no mission"
    assert len(mission_ids) == 2, (
        f"two keys produced one mission: {mission_ids}")

    missions = _missions_for(core, text)
    assert len(missions) == 2, (
        f"{len(missions)} missions for two keyed submissions")
    assert {m.mission_id for m in missions} == mission_ids


# ---------------------------------------------------------------------------
# 3. No key: both submissions execute (the ~18 existing callers are untouched).
# ---------------------------------------------------------------------------

def test_simultaneous_submissions_without_a_key_both_execute(counted_tool):
    """Concurrent delivery must not silently deduplicate keyless callers.

    Suppression is opt-in by header. Two keyless submissions -- even arriving
    simultaneously -- are two submissions, exactly as they are sequentially
    (``tests/test_command_idempotency_route.py::test_no_key_keeps_the_old_behaviour``).
    """
    core, calls = counted_tool
    text = f"list the workspaces {uuid.uuid4().hex}"
    session = f"idem-conc-{uuid.uuid4().hex}"

    responses = _post_pair_concurrently(text, session, [None, None])
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]

    payloads = [r.json() for r in responses]
    intents = [p["intent"] for p in payloads]
    assert all(i not in NOT_PERFORMED for i in intents), (
        f"a keyless submission was deduplicated; existing callers would change; "
        f"got {intents}")
    assert calls["n"] == 2, (
        f"the side effect ran {calls['n']} times for two keyless submissions")

    mission_ids = {p["mission_id"] for p in payloads}
    assert "" not in mission_ids, "a performed response carried no mission"
    assert len(mission_ids) == 2, (
        f"two keyless submissions shared one mission: {mission_ids}")

    missions = _missions_for(core, text)
    assert len(missions) == 2, (
        f"{len(missions)} missions for two keyless submissions")
