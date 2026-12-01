"""V28.4: blocking tool handlers actually overlap under ``run_parallel``.

The problem this pins, measured on the tree before the fix: ``MissionRunner
.run_parallel`` overlaps *awaits* on one event loop, not synchronous work. Two
``compress_path`` steps over a 96k-file tree took 12.09s in parallel and 12.14s
in sequence, the second starting exactly when the first ended. The fix lives in
``jarvis/api/missions_routes.py::_executor_factory``: it resolves each step's
handler, and when that handler's coroutine cannot yield to the loop (read from
its bytecode) and its spec carries no shared-state tag, it runs the step on a
worker thread via ``asyncio.to_thread``. The runner's gate, lease, ordering,
cancellation and recording are untouched -- only the thread changes.

What each test proves, and the controlled blocking body it uses:

1. ``test_blocking_steps_run_concurrently_and_wall_clock_collapses`` -- N
   independent steps whose handler ``time.sleep(1.0)`` with no ``await``. Before
   the fix the wall clock is ~N seconds (they serialise on the loop); after, ~1
   second. The test drives the real ``_executor_factory`` and compares an
   off-loop run against a forced on-loop run of the *same* handler, so it proves
   the executor's decision is what changed the number, not the harness.

2. ``test_a_dependent_chain_of_blocking_steps_keeps_its_order`` -- ordering is
   preserved when steps block: S2 must not start before S1 finishes, even though
   they now run on threads. Ordering is the runner's, and moving the body to a
   thread must not reorder it.

3. ``test_cancel_still_stops_blocking_steps_queued_behind_the_bound`` --
   cancellation still prevents queued blocking steps from starting
   (``max_concurrent=1``): S2/S3 never reach the handler.

4. ``test_a_raising_blocking_handler_settles_failed_not_wedged`` -- a blocking
   handler that raises still settles the mission ``FAILED``; the thread does not
   swallow it.

5. ``test_a_shared_state_tool_is_not_moved_off_the_loop`` and
   ``test_only_a_coroutine_that_cannot_suspend_is_treated_as_blocking`` -- the
   dispatch decision itself: a shared-state tag keeps a tool on the loop, and
   only a coroutine with no suspension point in its bytecode is "blocking".

The body is ``time.sleep``, not a real 96k-file tree: a controlled, known
duration is what makes the wall-clock assertion stable. The production
``_executor_factory`` is used unchanged (only ``_may_run_off_loop`` is patched
to force the on-loop reference), so the measurement exercises the real decision.

Why ``tests/test_v283_multi_agent_goal.py``'s blocking-tool test was updated:
that test (formerly ``test_cpu_bound_tools_do_not_overlap``) drove the runner
with its own hand-written blocking executor and asserted the two bodies did
*not* overlap. It now asserts that they *do* -- because the runner dispatches a
never-suspending executor to a worker thread (``MissionRunner._dispatch_executor``),
which is the production dispatch path. The two files measure the same property
from opposite sides: V283 pins the end-to-end behaviour through the runner,
V284 pins the dispatch decision itself (``_never_suspends`` /
``_may_run_off_loop``) and the executor's off-loop dispatch.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from jarvis.core.mission_runner import MissionRunner
from jarvis.core.missions import MissionState

SLEEP = 1.0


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


def _core():
    from jarvis.core.orchestrator import JarvisCore

    return JarvisCore()


def _register_blocking(core, name="cpu_block", *, tags=("files", "write"),
                       sleep=SLEEP, raise_: bool = False):
    """Register a handler that blocks with no ``await`` -- the loop-hogging shape.

    It is ``async def`` (so the agent path awaits it and its bytecode is what
    ``_handler_never_suspends`` inspects) but its body never yields: a real
    ``time.sleep`` the event loop cannot schedule around. ``name`` is passed
    through as a kwarg so a handler can identify its own step.
    """
    from jarvis.core.models import RiskLevel, ToolSpec
    from jarvis.tools.base import ok

    async def handler(ctx, step_id="", **_):
        time.sleep(sleep)
        if raise_:
            raise RuntimeError("the blocking handler blew up")
        return ok(name, "slept", device=ctx.device_id, step_id=step_id,
                  verified=True)

    core.tools.register(
        ToolSpec(name=name, description="blocking test tool", agent="laptop",
                 risk=RiskLevel.READ, tags=tuple(tags)), handler)
    return handler


def _independent_steps(n, tool="cpu_block"):
    return [{"step_id": f"S{i}", "title": f"S{i}", "tool": tool,
             "params": {"step_id": f"S{i}"}, "depends_on": []}
            for i in range(1, n + 1)]


# -- 1. the fix: blocking steps overlap, wall clock collapses ---------------

@pytest.mark.asyncio
async def test_blocking_steps_run_concurrently_and_wall_clock_collapses(service):
    """N blocking steps finish in ~1x the sleep, not N x, after the fix.

    Measured on this tree with the fix: 4 steps x 1.0s -> ~1.0s off-loop,
    ~4.0s on-loop. The two runs use the *same* executor and handler; the only
    difference is ``_may_run_off_loop`` forced False for the reference, so the
    assertion isolates the executor's dispatch decision.
    """
    import jarvis.api.missions_routes as routes

    core = _core()
    _register_blocking(core)
    n = 4
    factory = routes._executor_factory(core)

    async def run_once(label):
        mission = service.create(label, conditions=[], steps=_independent_steps(n))
        t0 = time.perf_counter()
        result = await MissionRunner(
            service, execute_step=factory, permission=_allow_all
        ).run_parallel(mission.mission_id, max_concurrent=n)
        return time.perf_counter() - t0, result

    off_elapsed, off_result = await run_once("off")

    original = routes._may_run_off_loop
    routes._may_run_off_loop = lambda core, tool: False
    try:
        on_elapsed, on_result = await run_once("on")
    finally:
        routes._may_run_off_loop = original

    assert off_result.state in (MissionState.PARTIALLY_COMPLETED.value,
                                MissionState.COMPLETED.value), off_result.state
    assert on_result.state in (MissionState.PARTIALLY_COMPLETED.value,
                               MissionState.COMPLETED.value), on_result.state

    # Before-fix baseline: they serialise, so ~n seconds.
    assert on_elapsed >= n * SLEEP * 0.85, (
        f"the on-loop reference did not serialise as expected "
        f"({on_elapsed:.2f}s for {n}x{SLEEP}s); the comparison is not discriminating")
    # After-fix: they overlap, so ~1 second (allow scheduling slack).
    assert off_elapsed < 1.7, (
        f"blocking steps did not overlap off the loop: {off_elapsed:.2f}s "
        f"for {n} steps of {SLEEP}s (on-loop reference was {on_elapsed:.2f}s)")
    # And the effect is real: materially faster than the serial reference.
    assert off_elapsed < on_elapsed * 0.6, (
        f"off-loop {off_elapsed:.2f}s not materially below on-loop {on_elapsed:.2f}s")


# -- 2. ordering preserved through threads ---------------------------------

@pytest.mark.asyncio
async def test_a_dependent_chain_of_blocking_steps_keeps_its_order(service):
    """S1 -> S2 -> S3 with blocking bodies: each starts only after the last ends.

    Moving the handler to a thread must not reorder a chain. A recorded start/end
    log asserts each dependent step starts after its prerequisite finished.
    """
    core = _core()
    order = []
    lock = threading.Lock()

    from jarvis.core.models import RiskLevel, ToolSpec
    from jarvis.tools.base import ok

    async def tagged(ctx, step_id="", **_):
        with lock:
            order.append(f"{step_id}-start")
        time.sleep(0.20)
        with lock:
            order.append(f"{step_id}-end")
        return ok("cpu_tagged", "slept", device=ctx.device_id, verified=True)

    core.tools.register(
        ToolSpec(name="cpu_tagged", description="b", agent="laptop",
                 risk=RiskLevel.READ, tags=("files", "write")), tagged)

    steps = [
        {"step_id": "S1", "title": "S1", "tool": "cpu_tagged",
         "params": {"step_id": "S1"}, "depends_on": []},
        {"step_id": "S2", "title": "S2", "tool": "cpu_tagged",
         "params": {"step_id": "S2"}, "depends_on": ["S1"]},
        {"step_id": "S3", "title": "S3", "tool": "cpu_tagged",
         "params": {"step_id": "S3"}, "depends_on": ["S2"]},
    ]
    mission = service.create("chain", conditions=[], steps=steps)
    from jarvis.api.missions_routes import _executor_factory
    result = await MissionRunner(service, execute_step=_executor_factory(core),
                                 permission=_allow_all).run_parallel(
        mission.mission_id, max_concurrent=4)

    assert result.state in (MissionState.PARTIALLY_COMPLETED.value,
                            MissionState.COMPLETED.value), result.state
    assert order == ["S1-start", "S1-end", "S2-start", "S2-end",
                     "S3-start", "S3-end"], f"a chain link was reordered: {order}"


# -- 3. cancellation still stops queued blocking steps ----------------------

@pytest.mark.asyncio
async def test_cancel_still_stops_blocking_steps_queued_behind_the_bound(service):
    """max_concurrent=1, S1 blocks in its handler; S2/S3 are queued. Cancel
    during S1 -> S2/S3 never reach the handler.

    The handler runs on a worker thread, so it signals "S1 started" with a
    ``threading.Event``; the canceller waits off the loop for it and then cancels.
    """
    core = _core()
    executed = []
    started = threading.Event()

    from jarvis.core.models import RiskLevel, ToolSpec
    from jarvis.tools.base import ok

    async def handler(ctx, step_id="", **kw):
        executed.append(step_id)
        if step_id == "S1":
            started.set()
            time.sleep(0.40)
        return ok("cpu_block", "slept", device=ctx.device_id, verified=True)

    core.tools.register(
        ToolSpec(name="cpu_block", description="b", agent="laptop",
                 risk=RiskLevel.READ, tags=("files", "write")), handler)

    steps = [
        {"step_id": "S1", "title": "S1", "tool": "cpu_block",
         "params": {"step_id": "S1"}, "depends_on": []},
        {"step_id": "S2", "title": "S2", "tool": "cpu_block",
         "params": {"step_id": "S2"}, "depends_on": []},
        {"step_id": "S3", "title": "S3", "tool": "cpu_block",
         "params": {"step_id": "S3"}, "depends_on": []},
    ]
    mission = service.create("cancel", conditions=[], steps=steps)

    async def canceller():
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, started.wait)
        service.transition(mission.mission_id, MissionState.CANCELLED,
                           actor="operator", reason="stopped")

    from jarvis.api.missions_routes import _executor_factory
    runner = MissionRunner(service, execute_step=_executor_factory(core),
                           permission=_allow_all)
    result, _ = await asyncio.gather(
        runner.run_parallel(mission.mission_id, max_concurrent=1), canceller())

    assert result.state == MissionState.CANCELLED.value, result.state
    assert executed == ["S1"], f"a queued step ran after cancel: {executed}"
    # The queued steps are recorded as cancelled-before-execution, not left pending.
    stored = service.get(mission.mission_id)
    for sid in ("S2", "S3"):
        step = next(s for s in stored.steps if s.step_id == sid)
        assert step.status != "done"
        assert "cancelled-before-execution" in step.detail, step.detail


# -- 4. a raising blocking handler settles FAILED, not wedged ---------------

@pytest.mark.asyncio
async def test_a_raising_blocking_handler_settles_failed_not_wedged(service):
    core = _core()
    _register_blocking(core, name="cpu_boom", tags=("files", "write"),
                       sleep=0.05, raise_=True)
    mission = service.create("boom", conditions=[],
                             steps=_independent_steps(1, tool="cpu_boom"))
    from jarvis.api.missions_routes import _executor_factory
    result = await MissionRunner(service, execute_step=_executor_factory(core),
                                 permission=_allow_all).run_parallel(
        mission.mission_id, max_concurrent=2)
    assert result.state == MissionState.FAILED.value, result.state
    assert "blew up" in result.reason, result.reason


# -- 5. the dispatch decision ---------------------------------------------

def test_a_shared_state_tool_is_not_moved_off_the_loop():
    """A non-suspending handler whose spec carries a shared-state tag stays on
    the loop, so two can never interleave real cursor/keyboard/robot actions."""
    from jarvis.api.missions_routes import _may_run_off_loop

    core = _core()
    for tags in (("system", "desktop", "pointer", "actuation"),
                 ("robotics", "motion"), ("safety",)):
        name = "shared_" + "_".join(tags)
        _register_blocking(core, name=name, tags=tags, sleep=0.01)
        assert _may_run_off_loop(core, name) is False, (
            f"a shared-state tool {name!r} was allowed off the loop")
    # And a plain file tool is allowed off.
    _register_blocking(core, name="plain_files", tags=("files", "write"), sleep=0.01)
    assert _may_run_off_loop(core, "plain_files") is True


def test_only_a_coroutine_that_cannot_suspend_is_treated_as_blocking():
    from jarvis.api.missions_routes import _handler_never_suspends

    async def blocking(ctx, **_):
        time.sleep(0.01)
        return _Ok()

    async def suspending(ctx, **_):
        await asyncio.sleep(0.01)
        return _Ok()

    def sync_fn(ctx, **_):
        return _Ok()

    assert _handler_never_suspends(blocking) is True
    assert _handler_never_suspends(suspending) is False
    assert _handler_never_suspends(sync_fn) is False