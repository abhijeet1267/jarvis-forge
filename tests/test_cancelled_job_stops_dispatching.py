"""P0 found by the performance/reliability audit, 2026-12-04: a cancel did not stop the plan.

``TaskManager.cancel`` only flips the job row to ``cancelled``. The ordinary
command pipeline's execution loop (``JarvisCore._execute_plan``) never re-read
that row, so a two-action plan kept dispatching after the cancel and
``self_state`` reported "the job is cancelled ... stopped" -- a false claim, and
``emergency_stop`` shares the same cancel path. The mission runner already
re-checks between steps; this pins the ordinary pipeline to do the same.

The first action cancels the job itself, then the loop must see it and skip the
second action instead of running it.
"""
from __future__ import annotations

import asyncio

from jarvis.core.models import (
    ActionResult,
    CommandRequest,
    PlannedAction,
)
from jarvis.core.planner import Plan


def _run_cancelling_two_step(core):
    """A 2-action plan whose FIRST action cancels the job mid-run."""
    calls = {"get_time": 0, "get_battery_status": 0}
    job_seen = {}

    async def first(ctx, **kw):
        calls["get_time"] += 1
        # Cancel the job the moment the first action runs, before the loop
        # advances to the second action.
        core.tasks.cancel(job_seen["id"])
        return ActionResult(ok=True, tool="get_time", message="time done", verified=True)

    async def second(ctx, **kw):
        calls["get_battery_status"] += 1
        return ActionResult(ok=True, tool="get_battery_status",
                            message="battery done", verified=True)

    core.tools._handlers["get_time"] = first
    core.tools._handlers["get_battery_status"] = second

    original_parse = core.planner.parse
    original_create = core.tasks.create

    def capturing_create(*a, **k):
        report = original_create(*a, **k)
        job_seen["id"] = report.job_id
        return report

    core.planner.parse = lambda *a, **k: Plan(
        goal="time then battery", intent="workflow", planner="rules", actions=[
            PlannedAction(step_id=1, tool="get_time", params={}, device="laptop_main"),
            PlannedAction(step_id=2, tool="get_battery_status", params={}, device="laptop_main"),
        ])
    core.tasks.create = capturing_create
    try:
        response = asyncio.run(core.handle(
            CommandRequest(text="time then battery", source="p0-cancel")))
    finally:
        core.planner.parse = original_parse
        core.tasks.create = original_create
    return response, calls, job_seen


def test_a_cancel_between_steps_stops_the_remaining_actions(core):
    """"nothing further will be dispatched" must be true, not just claimed."""
    response, calls, job_seen = _run_cancelling_two_step(core)
    assert calls["get_time"] == 1, "the first action did not run"
    assert calls["get_battery_status"] == 0, (
        "a cancelled job still dispatched the second action -- the cancel is a "
        "false claim")
    assert "cancel" in response.reply.lower(), response.reply
    job = core.tasks.get(job_seen["id"])
    assert job["status"] == "cancelled"
