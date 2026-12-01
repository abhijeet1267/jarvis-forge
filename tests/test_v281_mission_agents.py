"""Decomposition into specialised agent branches, proven parallel by the real runner.

This module under test (``jarvis.core.mission_agents``) is a *pure* plan builder:
it emits step dicts in the shape ``MissionRunner.run_parallel`` consumes and
executes nothing. These tests therefore check two separate things:

1. **Structure** -- ``decompose`` yields at least three independent branches
   (no mutual ``depends_on``), one integrator that depends on them, distinct
   agent names, each branch carrying the tool it will call, ids that wire the
   integrator to every worker's steps, and a deterministic, model-free default.
2. **Real concurrency** -- the plan is handed to the actual ``MissionRunner``
   and run with ``parallel=True`` against an in-process mission service with an
   injected slow, async ``execute_step``. We assert the measured wall-clock of
   the parallel path is materially below the sequential path (and below a
   serial lower bound), and that ``merge`` accounts for every branch's status.

``merge`` is also pinned on its honesty rule directly: an incomplete or failed
branch is never reported as ``done``.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from jarvis.core.mission_agents import (AgentBranch, collect_results, decompose,
                                        merge)
from jarvis.core.mission_runner import MissionRunner
from jarvis.core.missions import MissionState


# -- harness ----------------------------------------------------------------
class _Ok:
    ok = True
    message = "ran"


def _allow_all(step, mission):
    return {"allowed": True, "reason": "test gate"}


@pytest.fixture()
def service():
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    return MissionService(get_db())


def _context(tmp_path):
    """Real, harmless files the project/files/research branches can read."""
    readme = tmp_path / "README.md"
    readme.write_text("# Demo project\n\nHow to use it.\n", encoding="utf-8")
    notes = tmp_path / "notes.md"
    notes.write_text("background notes\n", encoding="utf-8")
    files_dir = tmp_path / "files"
    files_dir.mkdir()
    (files_dir / "a.txt").write_text("a\n", encoding="utf-8")
    (files_dir / "b.txt").write_text("b\n", encoding="utf-8")
    return {
        "root": str(tmp_path),
        "readme": str(readme),
        "notes": str(notes),
        "files_dir": str(files_dir),
    }


def _create_mission(service, branches):
    """Create a mission from decomposed branches exactly as the lead will."""
    steps = [dict(step) for branch in branches for step in branch.steps]
    return service.create(
        "prepare the review package",
        conditions=[{"statement": "every branch ran", "verifier": "test"}],
        steps=steps,
    )


# -- 1. structure -----------------------------------------------------------
def test_decompose_yields_three_independent_branches_and_one_integrator(tmp_path):
    branches = decompose("prepare the review package for this project", _context(tmp_path))

    workers = [b for b in branches if b.agent != "verify"]
    integrators = [b for b in branches if b.agent == "verify"]
    assert len(workers) >= 3, f"expected >=3 independent branches, got {[b.agent for b in workers]}"
    assert len(integrators) == 1, "exactly one integration branch is expected"

    # Independent branches by construction: no worker depends on another.
    names = {b.agent for b in branches}
    for worker in workers:
        assert worker.depends_on == [], (
            f"worker {worker.agent!r} declared a branch dependency: {worker.depends_on}")
        # ...and no worker *step* depends on any other worker's step either.
        for step in worker.steps:
            for dep in step["depends_on"]:
                owner = dep.rsplit("-", 1)[0]
                assert owner == worker.agent, (
                    f"independent step {step['step_id']!r} depends on another branch: {dep!r}")

    integrator = integrators[0]
    # The integrator waits for every worker, at the branch level...
    assert set(integrator.depends_on) == {b.agent for b in workers}
    # ...and at the step level, so the scheduler actually orders it after them.
    worker_step_ids = {sid for b in workers for sid in b.step_ids()}
    integrator_deps = set(integrator.steps[0]["depends_on"])
    assert integrator_deps == worker_step_ids, (
        "the integration step is not wired to every worker's step ids")

    # Distinct names, and every branch carries the tool it intends to call.
    assert len(names) == len(branches), "agent names are not distinct"
    for branch in branches:
        assert branch.agent
        assert branch.tool, f"branch {branch.agent!r} carries no tool"
        assert branch.tool == branch.steps[0]["tool"], (
            f"branch {branch.agent!r} tool does not match its first step")

    # Steps are in the runner's exact shape.
    for branch in branches:
        for step in branch.steps:
            assert {"step_id", "tool", "params", "depends_on"} <= set(step)
            assert isinstance(step["params"], dict)
            assert isinstance(step["depends_on"], list)


def test_decompose_is_deterministic_and_model_free(tmp_path):
    ctx = _context(tmp_path)
    first = decompose("prepare the review package", ctx)
    second = decompose("prepare the review package", ctx)
    # No model call: same input, same plan, every time.
    assert [b.to_dict() for b in first] == [b.to_dict() for b in second]


def test_an_injected_planner_replaces_the_rules_but_is_wired_the_same_way():
    seen = {}

    def planner(goal, context):
        seen["goal"] = goal
        return [
            {"agent": "alpha", "role": "a", "tool": "get_time",
             "steps": [{"step_id": "alpha-1", "tool": "get_time", "params": {}}]},
            {"agent": "beta", "role": "b", "tool": "get_time",
             "steps": [{"step_id": "beta-1", "tool": "get_time", "params": {}}]},
            {"agent": "join", "role": "j", "tool": "system_status",
             "steps": [{"step_id": "join-1", "tool": "system_status", "params": {}}],
             "depends_on": ["alpha", "beta"]},
        ]

    branches = decompose("anything", {}, planner=planner)
    assert seen["goal"] == "anything"
    assert [b.agent for b in branches] == ["alpha", "beta", "join"]
    # The injected dependency is translated onto the step the scheduler reads.
    join = next(b for b in branches if b.agent == "join")
    assert set(join.steps[0]["depends_on"]) == {"alpha-1", "beta-1"}


def test_decompose_rejects_a_plan_with_duplicate_ids():
    def bad_planner(goal, context):
        return [
            {"agent": "x", "steps": [{"step_id": "x-1", "tool": "get_time"}]},
            {"agent": "y", "steps": [{"step_id": "x-1", "tool": "get_time"}]},
        ]

    with pytest.raises(ValueError):
        decompose("g", {}, planner=bad_planner)


# -- 2. real concurrency through MissionRunner ------------------------------
@pytest.mark.asyncio
async def test_parallel_run_is_measured_faster_than_sequential(service, tmp_path):
    """Build the mission from decompose() and run it both ways; compare clocks.

    The step body is intentionally slow (``delay`` seconds) so the ordering
    difference dominates both the fixed per-run bookkeeping (DB transitions
    between waves) and any scheduling noise. With three independent workers in
    one wave and the integrator in the next, the theoretical minimum is two
    waves of work -- a parallel/serial ratio near 0.5. The parallel wall-clock
    must be well below both the sequential measurement and the serial lower
    bound (``n_steps * delay``), while still producing a completed record.
    """
    delay = 0.50
    ctx = _context(tmp_path)
    branches = decompose("prepare the review package for this project", ctx)
    total_steps = sum(len(b.steps) for b in branches)
    assert total_steps >= 4, "expected several steps to overlap"
    serial_lower_bound = total_steps * delay

    async def slow_step(step, mission):
        await asyncio.sleep(delay)
        return _Ok()

    # Sequential reference.
    seq_mission = _create_mission(service, branches)
    t0 = time.perf_counter()
    seq_result = await MissionRunner(
        service, execute_step=slow_step, permission=_allow_all
    ).run(seq_mission.mission_id)
    sequential_elapsed = time.perf_counter() - t0
    assert seq_result.state == MissionState.PARTIALLY_COMPLETED.value  # conditions unverified

    # Parallel run of the same plan (fresh mission; ids are the same shape).
    par_mission = _create_mission(service, branches)
    t0 = time.perf_counter()
    par_result = await MissionRunner(
        service, execute_step=slow_step, permission=_allow_all
    ).run_parallel(par_mission.mission_id, max_concurrent=4)
    parallel_elapsed = time.perf_counter() - t0
    assert par_result.state == MissionState.PARTIALLY_COMPLETED.value

    # The integrator ran (it depends on all workers); every step is done.
    stored = service.get(par_mission.mission_id)
    assert all(s.status == "done" for s in stored.steps), (
        f"not every step ran: {[(s.step_id, s.status) for s in stored.steps]}")

    # Measured, not asserted abstractly: parallel must beat serial.
    assert parallel_elapsed < sequential_elapsed, (
        f"parallel {parallel_elapsed:.3f}s not faster than sequential {sequential_elapsed:.3f}s")
    # And it must genuinely overlap: the independent workers collapse into one
    # wave, so the run is bounded by (waves * delay), not (steps * delay).
    assert parallel_elapsed < serial_lower_bound * 0.75, (
        f"parallel {parallel_elapsed:.3f}s was not below 75% of the serial "
        f"lower bound {serial_lower_bound:.3f}s -- steps did not overlap")


@pytest.mark.asyncio
async def test_merge_after_a_real_run_accounts_for_every_branch(service, tmp_path):
    """collect_results + merge over a finished mission name every branch."""
    ctx = _context(tmp_path)
    branches = decompose("prepare the review package for this project", ctx)

    async def quick(step, mission):
        return _Ok()

    mission = _create_mission(service, branches)
    await MissionRunner(service, execute_step=quick, permission=_allow_all).run_parallel(
        mission.mission_id, max_concurrent=4)
    stored = service.get(mission.mission_id)

    results = collect_results(stored, branches)
    assert set(results) == {b.agent for b in branches}

    merged = merge(results)
    # Every branch is present in the artifact, and all are done here.
    assert len(merged["branches"]) == len(branches)
    assert {b["agent"] for b in merged["branches"]} == {b.agent for b in branches}
    assert merged["verdict"] == "complete"
    assert merged["complete"] is True
    assert merged["incomplete"] == []


# -- 3. merge honesty in isolation ------------------------------------------
def test_merge_marks_an_incomplete_branch_incomplete_not_done():
    results = {
        "project": {"role": "r", "tool": "read_file",
                     "steps": [{"step_id": "project-1", "tool": "read_file",
                                "status": "done", "detail": "read ok"}]},
        "files": {"role": "r", "tool": "list_directory",
                   "steps": [{"step_id": "files-1", "tool": "list_directory",
                              "status": "pending", "detail": ""}]},
        "verify": {"role": "r", "tool": "system_status",
                    "steps": [{"step_id": "verify-1", "tool": "system_status",
                               "status": "done", "detail": "ok"}]},
    }
    merged = merge(results)
    by_agent = {b["agent"]: b for b in merged["branches"]}
    assert by_agent["project"]["status"] == "done"
    assert by_agent["files"]["status"] == "incomplete"
    assert by_agent["files"]["complete"] is False
    assert merged["incomplete"] == ["files"]
    assert merged["verdict"] == "incomplete"
    assert merged["complete"] is False
    # The summary must name the incomplete branch rather than claiming success.
    assert "files" in merged["summary"]
    assert "not reported as done" in merged["summary"]


def test_merge_cannot_be_fooled_by_a_failed_step_behind_a_claimed_status():
    """A branch claiming done while one of its steps failed is still not done."""
    results = {
        "project": {"status": "done", "tool": "read_file",
                     "steps": [
                         {"step_id": "project-1", "tool": "read_file",
                          "status": "done", "detail": ""},
                         {"step_id": "project-2", "tool": "read_file",
                          "status": "failed", "detail": "permission denied"},
                     ]},
    }
    merged = merge(results)
    assert merged["branches"][0]["status"] == "failed"
    assert merged["complete"] is False
    assert "permission denied" in merged["summary"]


def test_merge_of_no_branches_is_empty_not_complete():
    merged = merge({})
    assert merged["verdict"] == "empty"
    assert merged["complete"] is False
    assert merged["branches"] == []


def test_agent_branch_step_ids_are_branch_prefixed():
    branch = AgentBranch(agent="project", role="r", tool="read_file",
                         steps=[{"step_id": "project-1", "tool": "read_file"}])
    assert branch.step_ids() == ["project-1"]
    # collect_results infers the agent from the id prefix when none are given.
    class _Step:
        def __init__(self, sid):
            self.step_id, self.tool, self.status, self.detail = sid, "t", "done", ""
    class _Mission:
        steps = [_Step("project-1"), _Step("project-2"), _Step("verify-1")]
    inferred = collect_results(_Mission())
    assert set(inferred) == {"project", "verify"}
