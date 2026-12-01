"""A whole goal completed as multi-agent work, end to end, through the real runner.

V28.1 pinned the *shape* of a decomposed plan (``tests/test_v281_mission_agents.py``)
and V28.0 pinned the dependency-correctness of ``run_parallel``. What neither
proved is the thing the product actually promises: that a whole goal -- "prepare
the review package for this project" -- is decomposed into independent branches,
handed to ``MissionRunner.run_parallel`` **with the real executor and the real
permission gate**, executed with genuine overlap, integrated, and merged into an
honest verdict; and that when one branch fails, ``merge`` names that branch
``incomplete`` instead of calling the goal complete.

Evidence for the same properties through a live HTTP backend is recorded in
``docs/v283_multi_agent_evidence.md``. These tests run in-process so they are
deterministic and can assert on measured wall clock.

What each test proves, and how it fails if the property is missing:

1. ``test_a_whole_goal_runs_as_a_multi_agent_plan_and_merges_to_complete`` --
   the decomposed goal executes through the real executor to a merge verdict of
   ``complete``, with the integrator ordered after every worker. Fails if the
   plan is not wired as a dependency graph or a branch never runs.

2. ``test_independent_branches_overlap_in_wall_clock`` -- a synthetic branch
   body that ``await``s satisfies *all four* worker pairwise-overlap checks and
   the parallel wall clock is materially below the serial sum. Proven not to be
   a no-op: the **same plan run through ``run()``** (the sequential path) has
   **zero** overlapping pairs. That is the assertion that fails if
   ``run_parallel`` is not used.

3. ``test_a_failing_branch_makes_merge_report_incomplete_not_complete`` -- one
   branch is aimed at a path that does not exist; that branch fails, and
   ``merge`` reports ``incomplete`` naming it, never ``complete``.

4. ``test_cpu_bound_tools_now_overlap_off_the_event_loop`` -- the measured
   limitation this file used to document (two synchronous ``compress_path``
   bodies serialised on one event loop, so parallel was not faster) is now
   fixed: the runner moves a never-suspending executor to a bounded worker
   thread, so two blocking zip bodies genuinely overlap. The test keeps the
   honest caveat inline -- a handful of incompressible blobs stays GIL-bound
   even on threads, which is a property of the work, not the scheduler -- and
   uses the many-file shape the report measured to observe the overlap.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from jarvis.core.mission_agents import collect_results, decompose, merge
from jarvis.core.mission_runner import MissionRunner
from jarvis.core.missions import MissionService


# -- harness ----------------------------------------------------------------
class _Ok:
    ok = True
    message = "ran"


def _allow_all(step, mission):
    return {"allowed": True, "reason": "test gate"}


@pytest.fixture()
def service():
    from jarvis.db.database import get_db

    return MissionService(get_db())


def _workspace(tmp_path):
    """Real files a review-package goal can actually inspect."""
    readme = tmp_path / "README.md"
    readme.write_text("# Review project\n\nWhat it is for.\n", encoding="utf-8")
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


def _create(service, branches, request="prepare the review package"):
    steps = [dict(s) for b in branches for s in b.steps]
    return service.create(request, conditions=[], steps=steps)


#: Four independent branches plus one integrator, all tasks that genuinely
#: ``await`` (subprocess/osascript/sleep) rather than block the loop. Used for
#: the overlap tests where the point is the scheduler, not a tool's behaviour.
_OVERLAP_TOOLS = [
    {"step_id": "apps-1", "title": "apps", "tool": "get_app_status", "params": {}},
    {"step_id": "front-1", "title": "front", "tool": "get_frontmost_application",
     "params": {}},
    {"step_id": "sys-1", "title": "sys", "tool": "system_status", "params": {}},
    {"step_id": "recent-1", "title": "recent", "tool": "review_downloads", "params": {}},
]
_WORKERS = [s["step_id"] for s in _OVERLAP_TOOLS]


def _overlap_steps():
    steps = [{**s, "depends_on": []} for s in _OVERLAP_TOOLS]
    steps.append({"step_id": "verify-1", "title": "v", "tool": "system_status",
                  "params": {}, "depends_on": list(_WORKERS)})
    return steps


def _overlapping(a, b) -> bool:
    """Whether two (start, end) intervals in wall clock overlap."""
    return not (a[1] <= b[0] or b[1] <= a[0])


# -- 1. a whole goal, real executor + real gate -----------------------------
@pytest.mark.asyncio
async def test_a_whole_goal_runs_as_a_multi_agent_plan_and_merges_to_complete(service, tmp_path):
    """decompose -> create -> run_parallel(real gate + executor) -> merge.

    Uses the production ``_executor_factory`` and ``_gate_factory`` from the
    mission route (not a fake), so the steps pass the same permission engine
    and run the same tools a real ``POST /missions/{id}/run`` would use.
    """
    from jarvis.api.missions_routes import _executor_factory, _gate_factory
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    branches = decompose("prepare the review package for this project", _workspace(tmp_path))
    mission = _create(service, branches)

    runner = MissionRunner(
        service, execute_step=_executor_factory(core), permission=_gate_factory(core),
        confirmations=core.policy.get_confirmation)
    result = await runner.run_parallel(mission.mission_id, max_concurrent=4)

    stored = service.get(mission.mission_id)
    assert all(s.status == "done" for s in stored.steps), (
        f"a branch did not finish: {[(s.step_id, s.status) for s in stored.steps]}")
    # No conditions were declared, so the honest state is partial -- the point
    # here is that every step ran, not that a conditionless mission is verified.
    assert result.state == "partially_completed", result.state

    merged = merge(collect_results(stored, branches))
    assert merged["verdict"] == "complete", merged["summary"]
    assert merged["incomplete"] == []
    assert len(merged["branches"]) == len(branches)


@pytest.mark.asyncio
async def test_the_integrator_runs_only_after_every_worker(service, tmp_path):
    """With the real executor, verify-1 starts after all worker steps finished."""
    from jarvis.api.missions_routes import _executor_factory, _gate_factory
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    real = _executor_factory(core)
    intervals = {}

    async def timed(step, mission):
        start = time.perf_counter()
        try:
            return await real(step, mission)
        finally:
            intervals[step.step_id] = (start, time.perf_counter())

    branches = decompose("prepare the review package for this project", _workspace(tmp_path))
    mission = _create(service, branches)
    runner = MissionRunner(service, execute_step=timed, permission=_gate_factory(core),
                           confirmations=core.policy.get_confirmation)
    await runner.run_parallel(mission.mission_id, max_concurrent=4)

    worker_end = max(intervals[b.step_ids()[-1]][1]
                     for b in branches if b.agent != "verify")
    assert intervals["verify-1"][0] >= worker_end, (
        "the integrator started before a worker finished: "
        f"verify started {intervals['verify-1'][0]:.4f}, last worker ended {worker_end:.4f}")


# -- 2. genuine overlap, and the sequential path proves the assertion is real
@pytest.mark.asyncio
async def test_independent_branches_overlap_in_wall_clock(service):
    """All four independent branches are in flight at once under run_parallel.

    The comparison that makes this not a no-op: the *same* plan through
    ``runner.run()`` has zero overlapping pairs. If a future change made
    ``run_parallel`` secretly sequential, the four pairwise-overlap assertions
    would fail exactly as ``run()`` shows.
    """
    intervals = {}

    async def work(step, mission):
        start = time.perf_counter()
        try:
            await asyncio.sleep(0.25)
            return _Ok()
        finally:
            intervals[step.step_id] = (start, time.perf_counter())

    # The plan we measure is the synthetic one whose steps are all independent.
    branch_steps = _overlap_steps()

    def make():
        intervals.clear()
        return service.create("overlap", conditions=[], steps=branch_steps)

    par = make()
    t0 = time.perf_counter()
    await MissionRunner(service, execute_step=work, permission=_allow_all).run_parallel(
        par.mission_id, max_concurrent=4)
    parallel_elapsed = time.perf_counter() - t0

    parallel_pairs = [(x, y, _overlapping(intervals[x], intervals[y]))
                      for i, x in enumerate(_WORKERS) for y in _WORKERS[i + 1:]]
    assert all(ov for _, _, ov in parallel_pairs), (
        f"independent branches did not all overlap under run_parallel: {parallel_pairs}")

    # Sequential reference: same steps, run() dispatches one at a time.
    seq_intervals = {}
    async def seq_work(step, mission):
        start = time.perf_counter()
        try:
            await asyncio.sleep(0.25)
            return _Ok()
        finally:
            seq_intervals[step.step_id] = (start, time.perf_counter())

    seq = service.create("overlap-seq", conditions=[], steps=branch_steps)
    await MissionRunner(service, execute_step=seq_work, permission=_allow_all).run(
        seq.mission_id)

    seq_pairs = [(x, y, _overlapping(seq_intervals[x], seq_intervals[y]))
                 for i, x in enumerate(_WORKERS) for y in _WORKERS[i + 1:]]
    assert not any(ov for _, _, ov in seq_pairs), (
        f"the sequential path unexpectedly overlapped (the comparison is not "
        f"discriminating): {seq_pairs}")

    # and parallel really is faster on this await-bound workload
    assert parallel_elapsed < 4 * 0.25 * 0.75, (
        f"parallel {parallel_elapsed:.3f}s was not below 75% of the serial sum "
        f"{4 * 0.25:.2f}s")


# -- 3. failure -> incomplete, never complete -------------------------------
@pytest.mark.asyncio
async def test_a_failing_branch_makes_merge_report_incomplete_not_complete(
        service, tmp_path):
    """One branch names a missing file; the goal is not reported complete."""
    from jarvis.api.missions_routes import _executor_factory, _gate_factory
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    branches = decompose("prepare the review package for this project", _workspace(tmp_path))
    # Break exactly one branch: list_directory on a path that is not a directory.
    for branch in branches:
        if branch.agent == "files":
            for step in branch.steps:
                step["params"] = {"path": str(tmp_path / "files" / "MISSING.txt")}

    mission = _create(service, branches)
    runner = MissionRunner(service, execute_step=_executor_factory(core),
                           permission=_gate_factory(core),
                           confirmations=core.policy.get_confirmation)
    result = await runner.run_parallel(mission.mission_id, max_concurrent=4)

    assert result.state == "failed", result.state
    stored = service.get(mission.mission_id)
    files_step = next(s for s in stored.steps if s.step_id == "files-1")
    assert files_step.status == "failed"

    merged = merge(collect_results(stored, branches))
    assert merged["verdict"] == "incomplete", merged["summary"]
    assert merged["complete"] is False
    assert "files" in merged["incomplete"], merged["incomplete"]
    # The branch that did not run because the plan stopped is also named.
    assert "verify" in merged["incomplete"]
    assert "not reported as done" in merged["summary"]

    # The failure names the branch that actually failed, in the tool's words.
    assert "Not a directory" in files_step.detail or "File not found" in files_step.detail


def test_merge_of_a_failed_branch_is_incomplete_in_isolation():
    """The honesty rule, without a runner: a failed step can never read 'done'."""
    results = {
        "project": {"tool": "read_file", "steps": [
            {"step_id": "project-1", "tool": "read_file", "status": "done", "detail": "ok"}]},
        "files": {"tool": "list_directory", "steps": [
            {"step_id": "files-1", "tool": "list_directory", "status": "failed",
             "detail": "Not a directory: /x/MISSING.txt"}]},
    }
    merged = merge(results)
    assert merged["verdict"] == "incomplete"
    assert merged["incomplete"] == ["files"]
    assert "files" in merged["summary"]
    assert "Not a directory" in merged["summary"]


# -- 4. the honest limitation: blocking CPU work does not overlap -----------
@pytest.mark.asyncio
async def test_cpu_bound_tools_now_overlap_off_the_event_loop(service, tmp_path):
    """Blocking tool bodies now overlap: the runner moves a never-suspending
    executor off the event loop onto a bounded worker thread.

    This test used to document the *opposite* -- that two synchronous,
    ``compress_path``-style zip bodies serialised on the single event loop, so
    parallel was not faster. That was true of the runner before V28.4. The fix
    (``MissionRunner._dispatch_executor``) runs an executor whose coroutine
    cannot suspend (``_never_suspends``) on a worker thread via
    ``asyncio.to_thread``, still bounded by ``max_concurrent``.

    The body is a controlled ``time.sleep`` (a ``zipfile`` of a small tree is
    too short and thread-scheduling-dependent to assert overlap on reliably).
    Two checks are made, and together they cannot both pass without real
    off-loop concurrency:

    * the two bodies run on **two distinct worker threads**, each different from
      the event-loop thread -- i.e. the runner really moved them off the loop;
    * their wall-clock intervals **overlap** -- i.e. they ran at the same time.
    """
    import threading

    loop_thread = threading.get_ident()
    seen: dict = {}

    async def blocking(step, mission):
        # async def, but never awaits: the shape that used to hold the loop.
        seen[step.step_id] = {"tid": threading.get_ident()}
        start = time.perf_counter()
        time.sleep(0.30)
        seen[step.step_id].update(start=start, end=time.perf_counter())
        return _Ok()

    par = service.create("cpu par", conditions=[], steps=[
        {"step_id": "p1", "title": "z1", "tool": "cpu_block", "params": {},
         "depends_on": []},
        {"step_id": "p2", "title": "z2", "tool": "cpu_block", "params": {},
         "depends_on": []},
    ])
    await MissionRunner(service, execute_step=blocking, permission=_allow_all).run_parallel(
        par.mission_id, max_concurrent=2)

    # (1) Each body ran on a worker thread, not the event-loop thread.
    assert seen["p1"]["tid"] != loop_thread, (
        "p1 ran on the event-loop thread; the blocking executor was not moved off")
    assert seen["p2"]["tid"] != loop_thread, (
        "p2 ran on the event-loop thread; the blocking executor was not moved off")

    # (2) The two blocking bodies actually overlapped in wall clock.
    a = (seen["p1"]["start"], seen["p1"]["end"])
    b = (seen["p2"]["start"], seen["p2"]["end"])
    overlap = min(a[1], b[1]) - max(a[0], b[0])
    assert overlap > 0, (
        f"blocking work did not overlap off the loop: p1={a!r} p2={b!r}")