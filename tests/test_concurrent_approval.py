"""Concurrent approval of one confirmation must not run the action twice.

"One approval buys one attempt" is a promise the approval path makes in several
places (see ``orchestrator.resolve_confirmation`` and the recovery note it
writes). This file asks whether that promise survives *two approvals of the
same confirmation arriving at once* -- the case a person produces by
double-tapping "Approve", by answering the same prompt on the watch and the
dashboard, or by a retrying client. The unit under test is
:meth:`jarvis.core.orchestrator.JarvisCore.resolve_confirmation`, driven through
the real permission engine, the real task manager and the real database; only
the coding agent is replaced with a spy so no model runs.

Measured 2026-11-30, before the fix these tests pin:

* ``asyncio.gather`` of two approvals on one event loop executed the action
  **once** -- but only because ``resolve_confirmation`` contains no ``await``
  between reading the confirmation as ``pending`` and calling
  ``policy.resolve()``. That is an accident of today's call shape, not a guard.
* Under genuine concurrency (OS threads -- the shape a sync route, an
  ``asyncio.to_thread`` call or a second writer produces) the same approval ran
  the action **12 times out of 12**. ``policy.resolve()`` does
  ``SELECT ... IF pending`` then an unconditional
  ``UPDATE ... WHERE confirmation_id = ?`` (no ``AND state = 'pending'``) across
  separate lock acquisitions, so every thread read ``pending`` and every thread
  wrote ``approved`` and executed.

The fix is a per-process RLock (``orchestrator._CONFIRM_EXECUTION_LOCK``) held
across the conditional resolve, the refusal gate, the tracked-job open and the
execution. The tests below exercise both shapes: the ``gather`` cases the task
named, and the threaded case that is what actually reproduces the defect. The
threaded case is the load-bearing regression guard; the ``gather`` cases document
that the event-loop shape is (today) safe.

Residual, stated rather than hidden: the lock is per process. Two processes
sharing one database are not covered by it -- closing that needs ``resolve`` to
report whether *it* moved the row (``UPDATE ... WHERE state='pending'`` and act
only on ``rowcount == 1``), which belongs in ``security/policy.py`` and is out of
this file's scope. Within the process that owns the gateway -- the deployment
this project ships -- the invariant holds.
"""

from __future__ import annotations

import asyncio
import threading

import pytest


# ---------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------

class _SpyCodingAgent:
    """Stands in for the coding agent and counts how many times it ran.

    ``owns`` claims the whole tool set so ``find_agent`` always resolves here --
    that is what makes "did the action execute?" observable at all. ``execute``
    is an ``async`` method (a real tool handler is), and it records the call
    *before* returning so a race that runs it twice is counted twice.
    """

    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    def owns(self, tool: str) -> bool:  # noqa: ARG002 - owns everything
        return True

    async def execute(self, action, ctx):
        from jarvis.tools.base import ok

        with self._lock:
            self.calls += 1
        # Yield once, like a real handler that awaits I/O would. Harmless for
        # the gather cases; it does not open a window on its own because the
        # decision has already been made by the time execute() is reached.
        await asyncio.sleep(0)
        return ok(action.tool, "the spy coding agent ran", device=action.device,
                  verified=True)


@pytest.fixture()
def core(tmp_path, monkeypatch):
    """The real JarvisCore, against the suite's isolated temp JARVIS_HOME.

    ``file_workspace`` is pointed at ``tmp_path`` for parity with the other
    approval tests; ``run_coding_agent`` itself never reaches the filesystem
    here because its agent is replaced with the spy.
    """
    from jarvis.config import get_settings
    from jarvis.core.orchestrator import JarvisCore

    monkeypatch.setattr(get_settings(), "file_workspace", str(tmp_path))
    return JarvisCore()


@pytest.fixture()
def spy(core):
    """Swap in the spy coding agent and restore the real ones afterwards."""
    original = core.agents
    agent = _SpyCodingAgent()
    core.agents = {"spy": agent}
    try:
        yield agent
    finally:
        core.agents = original


def _park(core, prompt: str = "add a function that reverses a list") -> str:
    """Park a coding action for approval through the real policy engine.

    ``run_coding_agent`` is an EXTERNAL, non-reversible, confirmation-gated
    tool, so ``evaluate`` mints a pending confirmation and nothing else. This is
    the same entry point the planner uses, so the record it produces is the one
    a real approval would act on.
    """
    from jarvis.core.models import PlannedAction, PolicyDecision

    result = core.policy.evaluate(PlannedAction(
        tool="run_coding_agent",
        params={"prompt": prompt},
        device="laptop_main",
    ))
    assert result.decision is PolicyDecision.CONFIRM, result.reason
    assert result.confirmation_id, "evaluate did not mint a confirmation"
    return result.confirmation_id


def _job_count(core) -> int:
    """Total rows in the jobs table, regardless of status."""
    return core.db.query("SELECT COUNT(*) AS n FROM tasks")[0]["n"]


# ---------------------------------------------------------------------------
# 2. two simultaneous approvals (the shape the task names: asyncio.gather)
# ---------------------------------------------------------------------------

def test_two_gathered_approvals_execute_once(core, spy):
    cid = _park(core)

    async def both():
        return await asyncio.gather(
            core.resolve_confirmation(cid, True, "sess-a", approver_surface="dashboard"),
            core.resolve_confirmation(cid, True, "sess-a", approver_surface="dashboard"),
            return_exceptions=True,
        )

    results = asyncio.run(both())

    assert spy.calls == 1, f"the coding action ran {spy.calls} times for one confirmation"
    for r in results:
        assert not isinstance(r, Exception), r
    decisions = sorted(r.decision.value for r in results)
    # Exactly one executes; the other is told, coherently, that it is already
    # answered -- never a second EXECUTE and never a silent empty reply.
    assert decisions == ["BLOCK", "EXECUTE"], decisions
    loser = next(r for r in results if r.decision.value == "BLOCK")
    assert "already" in loser.reply.lower(), loser.reply


# ---------------------------------------------------------------------------
# 4. five simultaneous approvals (gather)
# ---------------------------------------------------------------------------

def test_five_gathered_approvals_execute_once(core, spy):
    cid = _park(core)

    async def five():
        return await asyncio.gather(*[
            core.resolve_confirmation(cid, True, f"sess-{i}", approver_surface="dashboard")
            for i in range(5)
        ], return_exceptions=True)

    results = asyncio.run(five())

    assert spy.calls == 1, f"the coding action ran {spy.calls} times for one confirmation"
    for r in results:
        assert not isinstance(r, Exception), r
    executes = [r for r in results if r.decision.value == "EXECUTE"]
    assert len(executes) == 1, [r.decision.value for r in results]
    for r in results:
        if r.decision.value != "EXECUTE":
            assert "already" in r.reply.lower(), r.reply


# ---------------------------------------------------------------------------
# 5. exactly ONE job row for the approval
# ---------------------------------------------------------------------------

def test_concurrent_approvals_create_exactly_one_job(core, spy):
    cid = _park(core)
    before = _job_count(core)

    async def five():
        return await asyncio.gather(*[
            core.resolve_confirmation(cid, True, f"sess-{i}", approver_surface="dashboard")
            for i in range(5)
        ], return_exceptions=True)

    asyncio.run(five())

    # One approval opens exactly one tracked job (orchestrator opens it for
    # _TRACKED_JOB_TOOLS before executing). Two would mean the loser side also
    # opened a job -- work that appears in the jobs surface but never runs.
    assert _job_count(core) - before == 1, \
        f"{_job_count(core) - before} job rows created for one approval"
    assert spy.calls == 1


# ---------------------------------------------------------------------------
# THE CASE THAT ACTUALLY REPRODUCES THE DEFECT: genuine OS-thread concurrency
# ---------------------------------------------------------------------------

def test_threaded_concurrent_approvals_execute_once(core, spy):
    """12 OS threads approving one confirmation must run the action once.

    This is the shape ``asyncio.gather`` does *not* exercise. Before the fix it
    executed the action 12 times out of 12 (measured 2026-11-30), because
    ``policy.resolve()`` reads ``pending`` and then writes ``approved`` without
    an ``AND state = 'pending'`` guard, so every thread won its own race. It is
    the regression guard for the RLock that now serialises the decision.

    Each thread runs its own event loop and hits a ``Barrier`` first, so they
    enter ``resolve_confirmation`` together rather than one after another.
    """
    cid = _park(core)
    n = 12
    barrier = threading.Barrier(n)
    decisions: list = [None] * n
    errors: list = []

    def approve(i: int) -> None:
        try:
            barrier.wait(timeout=10)
            response = asyncio.run(core.resolve_confirmation(
                cid, True, f"thread-{i}", approver_surface="dashboard"))
            decisions[i] = response.decision.value
        except Exception as exc:  # noqa: BLE001 - surfaced by the assertions below
            errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=approve, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, errors
    assert spy.calls == 1, f"the coding action ran {spy.calls} times under {n} threads"
    assert decisions.count("EXECUTE") == 1, decisions
    assert decisions.count("BLOCK") == n - 1, decisions


# ---------------------------------------------------------------------------
# 6. the restart boundary
# ---------------------------------------------------------------------------

def test_approval_after_restart_executes_once_and_does_not_duplicate_the_job(core, spy):
    """A confirmation parked before a restart, then approved, runs once.

    ``reconcile_after_restart`` is the startup repair that moves crash-left
    ``running`` jobs to their honest state. It must not touch the confirmation,
    and the later approval must neither fail nor open a second job. To make the
    boundary non-trivial we leave a stale ``running`` job behind first (the exact
    thing reconcile exists to fix) and assert reconcile corrects *it* while
    leaving the parked confirmation answerable.
    """
    # A stale job a dead process left mid-flight: status 'running', steps never
    # advanced. This is what reconcile_after_restart is for.
    stale = core.tasks.create("a task a crash interrupted", ["do a thing"])
    assert core.tasks.get(stale.job_id)["status"] == "running"

    cid = _park(core)

    # The process restarts: reconcile runs, and must fix the stale row.
    moved = core.tasks.reconcile_after_restart()
    assert stale.job_id in moved, "reconcile did not correct the crash-left job"
    assert core.tasks.get(stale.job_id)["status"] == "incomplete"
    # The confirmation is untouched by restart repair -- still answerable.
    assert core.policy.get_confirmation(cid)["state"] == "pending"

    jobs_before = _job_count(core)

    async def approve_twice():
        return await asyncio.gather(
            core.resolve_confirmation(cid, True, "sess-r", approver_surface="dashboard"),
            core.resolve_confirmation(cid, True, "sess-r", approver_surface="dashboard"),
            return_exceptions=True,
        )

    results = asyncio.run(approve_twice())

    assert spy.calls == 1, f"the coding action ran {spy.calls} times after restart"
    assert not any(isinstance(r, Exception) for r in results), results
    # Exactly one NEW job for this approval -- the stale (now 'incomplete') job
    # was recycled or left alone, never duplicated into a second pending row.
    assert _job_count(core) - jobs_before == 1, \
        f"{_job_count(core) - jobs_before} job rows created by the approval after restart"
    executes = [r for r in results if r.decision.value == "EXECUTE"]
    assert len(executes) == 1, [r.decision.value for r in results]