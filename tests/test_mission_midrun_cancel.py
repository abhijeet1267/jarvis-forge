"""A cancel that lands mid-run must stop the steps that have not started.

The terminal-state guard stops a mission that is *already* terminal when a run
begins. It said nothing about a cancel arriving while the loop is between
steps -- the ordinary case for a person pressing Stop.

Measured before the guard below existed (``mission_runner.py``): cancel during
S1 left ``executed == ['S1', 'S2']``, rewrote BOTH steps to ``done`` while the
mission stayed ``cancelled``, and only then raised
``cancelled -> verifying is not a legal transition`` -- the error came *after*
the side effect. That is the same class of defect as the pre-run guard, one
level deeper.

The fix re-reads the mission before each step. These tests are the regression
cover; the second one is the negative half, so the guard cannot be "passes
because nothing runs".
"""

from __future__ import annotations

import pytest

from jarvis.core.mission_runner import MissionRunner
from jarvis.core.missions import MissionState


class _Ok:
    ok = True
    message = "did the work"


def _allow_all(step, mission):
    return {"allowed": True, "reason": "test gate"}


@pytest.fixture()
def service():
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    return MissionService(get_db())


def _two_step(service):
    return service.create(
        "mid-run cancel",
        conditions=[{"statement": "the work happened", "verifier": "file content"}],
        steps=[{"title": "first", "tool": "write_file"},
               {"title": "second", "tool": "write_file"}],
    )


@pytest.mark.asyncio
async def test_a_cancel_between_steps_stops_the_next_step(service):
    """Step 1 cancels the mission. Step 2 must not run at all."""
    executed = []

    def first_step_cancels(step, mission):
        executed.append(step.step_id)
        service.transition(mission.mission_id, MissionState.CANCELLED,
                           actor="operator", reason="stopped by the operator")
        return _Ok()

    mission = _two_step(service)
    runner = MissionRunner(service, execute_step=first_step_cancels,
                           permission=_allow_all)

    result = await runner.run(mission.mission_id)

    assert result.state == MissionState.CANCELLED.value, (
        f"the mission is not cancelled after a mid-run cancel: {result.state!r}")
    assert executed == ["S1"], (
        f"a step ran after the mission was cancelled: {executed}")

    # The step that never ran must not be rewritten to "done": the record has to
    # say truthfully what happened.
    stored = service.get(mission.mission_id)
    statuses = {s.step_id: s.status for s in stored.steps}
    assert statuses["S2"] != "done", (
        f"the stranded step was recorded as done: {statuses}")


@pytest.mark.asyncio
async def test_without_any_cancel_both_steps_run(service):
    """The negative half: the guard must not stop a healthy mission."""
    executed = []

    def run_step(step, mission):
        executed.append(step.step_id)
        return _Ok()

    mission = _two_step(service)
    runner = MissionRunner(service, execute_step=run_step, permission=_allow_all)

    result = await runner.run(mission.mission_id)

    assert executed == ["S1", "S2"], f"a healthy mission stopped early: {executed}"
    assert result.state != MissionState.CANCELLED.value
