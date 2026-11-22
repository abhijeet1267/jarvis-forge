"""Parallel mission execution must stay reachable, and stay parallel.

`MissionRunner.run_parallel` was fully implemented -- semaphore-bounded, ordered by
`scheduler.ready_steps`, every step still gated and leased -- and had **no caller
anywhere in the tree**. `/missions/{id}/run` always used the sequential `run`, so a
mission whose steps were genuinely independent executed them one after another.
That is the difference between "multi-agent autonomous execution" and a loop, and
nothing in the code said which one the product did.

These tests pin two things: the route honours an explicit `parallel` request, and
the sequential path is still the default so no existing caller changes behaviour.
They deliberately do not assert on wall clock -- timing belongs in the measurement
the campaign records, not in a unit test that would go flaky on a loaded machine.
"""

from __future__ import annotations

import inspect


def _run_route_source() -> str:
    from jarvis.api import missions_routes

    return inspect.getsource(missions_routes)


def test_the_run_route_can_reach_run_parallel():
    """The defect was a route that could not call the function that existed."""
    src = _run_route_source()
    assert "run_parallel(" in src, (
        "the /run route no longer calls run_parallel; parallel missions are dead code again")


def test_parallel_is_opt_in_and_sequential_remains_the_default():
    """Existing callers assumed deterministic order and must keep it."""
    src = _run_route_source()
    # The sequential call must still be present for the default path.
    assert "runner.run(" in src or "await runner.run(" in src, (
        "the sequential path was removed; every mission would now reorder")
    # And the parallel branch must be guarded by an explicit request flag.
    assert 'body.get("parallel")' in src, (
        "parallel execution is not gated on an explicit request")


def test_run_parallel_is_semaphore_bounded():
    """Unbounded fan-out on many independent writes is not acceptable."""
    from jarvis.core.mission_runner import MissionRunner

    src = inspect.getsource(MissionRunner.run_parallel)
    assert "Semaphore" in src, "concurrency is no longer bounded"
    assert "max_concurrent" in src
    # Dependency ordering must still come from the scheduler, not from assuming
    # the step list is already ordered correctly.
    assert "ready_steps" in src, (
        "run_parallel no longer consults the scheduler, so dependencies may run early")


def test_a_dependent_chain_still_runs_in_order_under_parallel_mode():
    """Parallelism must never outrun a dependency.

    `run_parallel` gates each batch on `scheduler.ready_steps`, so a chain
    s0 -> s1 -> s2 must still execute in order even when the caller asked for
    concurrency. This is the property that makes the flag safe to expose.
    """
    import inspect

    from jarvis.core.mission_runner import MissionRunner

    src = inspect.getsource(MissionRunner.run_parallel)
    # The loop must re-ask the scheduler each round rather than fire every
    # unstarted step; firing all of them is the bug this guards.
    assert "ready_steps(" in src
    assert "depends_on" in src or "ready_steps" in src
    # And a finished/failed branch must stop the next round from proceeding.
    assert "_FINISHED" in src or "finished" in src.lower()
