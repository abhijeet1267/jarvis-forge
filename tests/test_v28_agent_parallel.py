"""Dependency-correctness of concurrent mission execution (``run_parallel``).

``MissionRunner.run_parallel`` is the concurrent path: independent steps are
started together, bounded by a semaphore. These tests pin the three properties
that make concurrency *safe* -- the ones that are not about speed:

1. **A dependency is a barrier.** A step never starts before the steps it names
   in ``depends_on`` have finished -- not merely "before the wave ended", since
   two independent steps in one wave finish at different times.
2. **One branch failing stops the branch, not the record.** A tool failure
   settles the mission ``FAILED`` with the tool's own reason (the same verdict
   the sequential ``run`` gives). A gate/lease refusal settles it ``BLOCKED``.
   A gate that *raises* -- a defect, not a policy decision -- must never leave
   the mission wedged in ``running``.
3. **A cancel stops the work.** Cancellation stops steps that have not started
   (including ones already queued behind the concurrency bound), and re-checks
   after each step so a finish cannot be recorded as ``done`` on a cancelled
   mission.

Before the fix these failed as follows (measured, see the class docstring of
each test): a dependency on a *fast* independent sibling started too early
(barrier checked per-wave, not per-step); a tool failure settled ``BLOCKED``
with "refused" in the reason; and a raising gate let ``gather`` propagate the
exception, aborting the run while the mission stayed ``running`` forever.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.core.mission_runner import MissionRunner
from jarvis.core.missions import MissionState


class _Ok:
    ok = True
    message = "ran"


class _Bad:
    ok = False
    message = "tool exploded"


def _allow_all(step, mission):
    return {"allowed": True, "reason": "test gate"}


@pytest.fixture()
def service():
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    return MissionService(get_db())


def _mission(service, *, steps, conditions=None):
    return service.create(
        "parallel correctness",
        conditions=conditions or [{"statement": "x", "verifier": "u"}],
        steps=steps,
    )


def _read(step_id, path, depends_on=None):
    return {"step_id": step_id, "title": step_id, "tool": "read_file",
            "params": {"path": path}, "depends_on": list(depends_on or [])}


# -- 1. a dependency is a per-step barrier ---------------------------------

@pytest.mark.asyncio
async def test_a_step_waits_for_a_fast_independent_sibling_it_depends_on(service, tmp_path):
    """S2 depends on S1; S3 is independent and fast. S2 must wait for S1.

    Both S1 and S3 are eligible in the first wave. A wave-scoped barrier (wait
    for *all* of the wave) also passes this from the outside, but a barrier that
    only checks "has the whole previous wave finished" would let S2 start the
    instant S3 -- the fast sibling -- completes, even though S1 (its actual
    dependency) is still running. This test fails for that implementation: S1
    sleeps 0.25s, S3 returns at once, and S2 records whether it began before S1
    ended.
    """
    order = []

    async def work(step, mission):
        if step.step_id == "S1":
            order.append("S1-start")
            await asyncio.sleep(0.25)
            order.append("S1-end")
        elif step.step_id == "S2":
            order.append("S2-start")
        else:  # S3
            order.append("S3")
        return _Ok()

    mission = _mission(service, steps=[
        _read("S1", str(tmp_path / "s1")),
        _read("S2", str(tmp_path / "s2"), depends_on=["S1"]),
        _read("S3", str(tmp_path / "s3")),
    ])

    await MissionRunner(service, execute_step=work, permission=_allow_all).run_parallel(
        mission.mission_id, max_concurrent=4)

    assert "S1-end" in order, "the dependency never finished"
    assert order.index("S2-start") > order.index("S1-end"), (
        f"S2 started before its dependency S1 finished: {order}")


@pytest.mark.asyncio
async def test_a_dependent_chain_runs_strictly_in_order(service, tmp_path):
    """S1 -> S2 -> S3: each starts only after the previous finished."""
    started = []

    async def work(step, mission):
        started.append(step.step_id)
        await asyncio.sleep(0.03)
        return _Ok()

    mission = _mission(service, steps=[
        _read("S1", str(tmp_path / "s1")),
        _read("S2", str(tmp_path / "s2"), depends_on=["S1"]),
        _read("S3", str(tmp_path / "s3"), depends_on=["S2"]),
    ])

    await MissionRunner(service, execute_step=work, permission=_allow_all).run_parallel(
        mission.mission_id, max_concurrent=4)

    assert started == ["S1", "S2", "S3"], f"a link in the chain was reordered: {started}"


# -- 2. failure propagation ------------------------------------------------

@pytest.mark.asyncio
async def test_a_tool_failure_settles_failed_not_blocked(service, tmp_path):
    """A tool that returns failure is a FAILED mission, with its own reason.

    Measured before the fix: ``run_parallel`` treated every non-empty outcome
    reason -- including a plain tool failure -- as a refusal and settled
    ``BLOCKED`` with "step S1 was refused: tool exploded". That is the wrong
    verdict: nothing refused it; the tool ran and failed. The sequential
    ``run`` gets this right; the concurrent path must agree.
    """
    mission = _mission(service, steps=[
        _read("S1", str(tmp_path / "s1")),
        _read("S2", str(tmp_path / "s2")),
    ])

    result = await MissionRunner(
        service, execute_step=lambda s, m: _Bad(), permission=_allow_all
    ).run_parallel(mission.mission_id, max_concurrent=4)

    assert result.state == MissionState.FAILED.value, (
        f"a tool failure settled {result.state!r}, not failed")
    assert "tool exploded" in result.reason
    assert "refused" not in result.reason.lower()


@pytest.mark.asyncio
async def test_a_refused_gate_settles_blocked(service, tmp_path):
    """A closed gate is still BLOCKED -- the fix must not turn refusals into failures."""
    mission = _mission(service, steps=[
        _read("S1", str(tmp_path / "s1")),
        _read("S2", str(tmp_path / "s2")),
    ])

    result = await MissionRunner(
        service, execute_step=lambda s, m: _Ok(),
        permission=lambda s, m: {"allowed": False, "reason": "outside the mission scope"},
    ).run_parallel(mission.mission_id, max_concurrent=4)

    assert result.state == MissionState.BLOCKED.value
    assert "outside the mission scope" in result.reason


@pytest.mark.asyncio
async def test_a_gate_that_raises_does_not_wedge_the_mission(service, tmp_path):
    """A gate defect must not leave the mission stuck in ``running``.

    Measured before the fix: a gate that raised for S2 propagated out of
    ``asyncio.gather`` (``return_exceptions=False``), so ``run_parallel``
    aborted before any terminal transition. The mission stayed ``running`` and
    S2 stayed ``pending`` -- a row nothing would ever move again. A raising gate
    is a refused step: fail closed into a terminal state with the reason named.
    """
    def gate(step, mission):
        if step.step_id == "S2":
            raise RuntimeError("gate blew up")
        return {"allowed": True, "reason": "ok"}

    mission = _mission(service, steps=[
        _read("S1", str(tmp_path / "s1")),
        _read("S2", str(tmp_path / "s2")),
    ])

    result = await MissionRunner(
        service, execute_step=lambda s, m: _Ok(), permission=gate
    ).run_parallel(mission.mission_id, max_concurrent=4)

    assert result.state in (MissionState.BLOCKED.value, MissionState.FAILED.value), (
        f"a raising gate left the mission in {result.state!r}")
    assert MissionState(result.state) in (
        MissionState.BLOCKED, MissionState.FAILED)
    stored = service.get(mission.mission_id)
    assert stored.state != MissionState.RUNNING.value, "the mission was wedged in running"


# -- 3. cancellation stops queued and unstarted work -----------------------

@pytest.mark.asyncio
async def test_a_cancel_stops_steps_queued_behind_the_concurrency_bound(service, tmp_path):
    """max_concurrent=1: S2/S3 are queued. Cancel during S1. They must not run.

    Measured before the fix: the semaphore was acquired *before* the cancel
    check, so once S1 finished and released its slot, S2 and S3 started anyway
    and were recorded ``done`` -- on a mission already ``cancelled``. All three
    steps executed. Cancellation must prevent the queued steps from starting.
    """
    executed = []

    async def work(step, mission):
        executed.append(step.step_id)
        if step.step_id == "S1":
            service.transition(mission.mission_id, MissionState.CANCELLED,
                               actor="operator", reason="stopped by the operator")
        await asyncio.sleep(0.02)
        return _Ok()

    mission = _mission(service, steps=[
        _read("S1", str(tmp_path / "s1")),
        _read("S2", str(tmp_path / "s2")),
        _read("S3", str(tmp_path / "s3")),
    ])

    result = await MissionRunner(service, execute_step=work, permission=_allow_all).run_parallel(
        mission.mission_id, max_concurrent=1)

    assert result.state == MissionState.CANCELLED.value
    assert executed == ["S1"], (
        f"steps ran after the mission was cancelled: {executed}")


@pytest.mark.asyncio
async def test_a_cancelled_mission_never_records_later_work_as_done(service, tmp_path):
    """The cancel must not be overwritten by a ``done`` from a sibling finishing.

    With two independent steps in flight, cancelling during S1 while S2 is still
    a-await must leave S2 not marked ``done`` on the record and the mission
    ``cancelled``. This is the parallel analogue of the mid-run-cancel guard the
    sequential path already has.
    """
    async def work(step, mission):
        if step.step_id == "S1":
            service.transition(mission.mission_id, MissionState.CANCELLED,
                               actor="operator", reason="stop")
        await asyncio.sleep(0.03)
        return _Ok()

    mission = _mission(service, steps=[
        _read("S1", str(tmp_path / "s1")),
        _read("S2", str(tmp_path / "s2")),
    ])

    result = await MissionRunner(service, execute_step=work, permission=_allow_all).run_parallel(
        mission.mission_id, max_concurrent=4)

    assert result.state == MissionState.CANCELLED.value
    stored = service.get(mission.mission_id)
    statuses = {s.step_id: s.status for s in stored.steps}
    assert statuses["S2"] != "done", (
        f"a step was recorded done after the mission was cancelled: {statuses}")
