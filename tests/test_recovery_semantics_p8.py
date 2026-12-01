"""P8 worker D: interruption + recovery semantics for approved jobs.

Scope: the *durability* and *honesty* of the job state around an approved
action's lifecycle, exercised with the real ``TaskManager``, the real
``PermissionEngine`` and the real ``JarvisCore`` against the suite's isolated
temp ``JARVIS_HOME`` -- no external process is launched. The coding agent is
replaced with a spy so ``run_coding_agent`` never reaches a model or a
worktree.

The questions this file answers, each pinned by an assertion:

1. Is a durable job row created BEFORE the approved action executes?
2. Does ``reconcile_after_restart`` move a crash-left ``running`` row to an
   *honest* state (``incomplete``/``unverified``), never to ``succeeded`` or a
   standing ``running``?
3. Does a denial / claim-loser / lost-claim record stay terminal -- i.e. a
   denied or unclaimed confirmation never falls through to ``agent.execute``?
4. Does a ``cancelled`` job stay cancelled (the bug this file also fixes)?

What is deliberately NOT tested here (needs real processes / a real crash; see
the worker report): crash *during* a worktree modification, crash *after* a side
effect but before the completion write, and restart while an external process is
still alive. Those require killing a process at a precise point and observing an
external world; a mock would not be evidence, so they are reported NOT TESTED
rather than faked.

Measured 2026-12-01, before the fix in ``TaskManager.refresh_status``: cancel a
job mid-execution, the execution then completes and writes its step + refresh,
and the job flips ``cancelled`` -> ``done``. That is a cancelled job resurrected
as finished work -- the exact "falsely reads succeeded after a decision" class.
``test_a_cancelled_job_is_not_resurrected_by_a_late_success`` is the regression,
and ``test_without_the_fix_refresh_resurrects_a_cancelled_job`` is the negative
control that keeps it load-bearing.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.core.models import ActionStatus, PlannedAction, PolicyDecision
from jarvis.core.tasks import TaskManager, job_status_for


# ---------------------------------------------------------------------------
# harness
# ---------------------------------------------------------------------------

class _SpyCodingAgent:
    """Stands in for the coding agent; counts runs. Never launches anything."""

    def __init__(self) -> None:
        self.calls = 0

    def owns(self, tool: str) -> bool:  # noqa: ARG002 - owns everything
        return True

    async def execute(self, action, ctx):  # noqa: ARG002 - unused ctx
        from jarvis.tools.base import ok

        self.calls += 1
        return ok(action.tool, "the spy coding agent ran",
                  device=action.device, verified=True)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    """A TaskManager over a database of its own -- nothing touches the session DB."""
    from jarvis.db import database as db_module

    fresh = db_module.Database(path=tmp_path / "recovery.db")
    monkeypatch.setattr(db_module, "_DB", fresh)
    return TaskManager()


@pytest.fixture()
def core(tmp_path, monkeypatch):
    """The real JarvisCore against the isolated temp home, with a spy coding agent."""
    from jarvis.config import get_settings
    from jarvis.core.orchestrator import JarvisCore

    monkeypatch.setattr(get_settings(), "file_workspace", str(tmp_path))
    c = JarvisCore()
    original = c.agents
    spy = _SpyCodingAgent()
    c.agents = {"spy": spy}
    c._p8_spy = spy  # convenience handle for the tests
    try:
        yield c
    finally:
        c.agents = original


def _park(core, prompt: str = "add a function that reverses a list") -> str:
    """Park a ``run_coding_agent`` action for approval through the real engine."""
    result = core.policy.evaluate(PlannedAction(
        tool="run_coding_agent", params={"prompt": prompt}, device="laptop_main"))
    assert result.decision is PolicyDecision.CONFIRM, result.reason
    assert result.confirmation_id, "evaluate did not mint a confirmation"
    return result.confirmation_id


def _orphan(store: TaskManager, goal: str = "an interrupted job",
            steps=("step_a", "step_b")) -> str:
    """A job a killed process could leave: opened, `running`, steps untouched."""
    job_id = store.create(goal, list(steps)).job_id
    store.set_status(job_id, "running")
    return job_id


# ---------------------------------------------------------------------------
# 1. the job row exists BEFORE execution
# ---------------------------------------------------------------------------
def test_a_durable_job_row_exists_before_the_approved_action_executes(core):
    """The row is opened, then the agent runs -- so a crash mid-run leaves a row.

    Proven from *inside* the executing agent: at the instant ``execute`` is
    called, a job row for THIS action must already exist and carry the
    approval's provenance. If the row were opened after execution, the action's
    own row would be absent and a crash would leave no trace of the work.

    The assertion is "the approval's job row exists at execute time", not "the
    table holds exactly one row" — a prior test in the same session can leave its
    own job rows behind, and counting absolute rows made this fail only when run
    after another suite (measured 2026-12-01: p5 + this file → 2 == 1). The row
    is identified by the ``approved_job_id`` the orchestrator stamps on the ctx,
    which is exactly the provenance link the test means to prove.
    """
    cid = _park(core)
    seen = {}

    class _PeekSpy(_SpyCodingAgent):
        async def execute(self, action, ctx):
            seen["job_id_at_execute"] = getattr(ctx, "approved_job_id", "")
            # Does the approval's own row exist *now*? Query the exact id, not a
            # global count, so unrelated rows from earlier tests are irrelevant.
            seen["own_row_at_execute"] = (
                core.db.query("SELECT COUNT(*) AS n FROM tasks WHERE job_id = ?",
                              (seen["job_id_at_execute"],))[0]["n"]
                if seen["job_id_at_execute"] else 0)
            return await super().execute(action, ctx)

    core.agents = {"spy": _PeekSpy()}
    asyncio.run(core.resolve_confirmation(cid, True, "sess-a",
                                          approver_surface="dashboard"))
    core.agents = {"spy": core._p8_spy}

    assert seen["job_id_at_execute"], "the approval ran with no job id provenance"
    assert seen["own_row_at_execute"] == 1, (
        "the approval's job row did not exist when the action ran")
    job = core.tasks.get(seen["job_id_at_execute"])
    assert job is not None, "the approval ran with no tracked job"
    assert job["goal"], "the job row has no goal"
    # The row is linked back to the approval that opened it.
    linked = core.tasks.step_for_confirmation(cid)
    assert linked is not None and linked["job_id"] == seen["job_id_at_execute"], linked


def test_an_interrupted_approved_run_leaves_a_reconcilable_row(core):
    """Simulate the crash after the row is opened but before settlement.

    This is exactly the on-disk shape a kill -9 produces: the job row exists,
    `running`, its step `pending`, and the process is gone. We build it the way
    the approval path does (``tasks.create`` for a tracked tool) and then, at
    the *next* start, ``reconcile_after_restart`` must move it to ``incomplete``
    -- never leave it ``running`` and never call it ``done``.
    """
    job = core.tasks.create(goal="approved coding run", steps=["Approved: run_coding_agent"])
    assert core.tasks.get(job.job_id)["status"] == "running"

    moved = core.tasks.reconcile_after_restart()

    assert job.job_id in moved
    after = core.tasks.get(job.job_id)["status"]
    assert after == "incomplete", after


# ---------------------------------------------------------------------------
# 2. reconcile is honest about each crash shape it CAN see
# ---------------------------------------------------------------------------
def test_crash_before_execution_yields_incomplete(store):
    """Opened, never advanced: steps `pending` -> `incomplete` (not started, not failed)."""
    job_id = _orphan(store)
    assert [s["status"] for s in store.get(job_id)["steps"]] == ["pending", "pending"]
    store.reconcile_after_restart()
    assert store.get(job_id)["status"] == job_status_for(["pending", "pending"]) == "incomplete"


def test_crash_after_execution_claim_yields_incomplete_not_running(store):
    """A step left `running` (execution claimed, outcome never written) -> `incomplete`.

    The step stays `running` (we do not fabricate an outcome), but the JOB must
    not stay `running`, because `running` means "a live process owns this right
    now" and nothing does. `incomplete` is the honest aggregate.
    """
    job_id = _orphan(store, steps=("run_coding_agent",))
    store.update_step(job_id, "run_coding_agent", ActionStatus.RUNNING, "claimed, not settled")
    assert store.get(job_id)["status"] == "running"

    store.reconcile_after_restart()

    assert store.get(job_id)["status"] == "incomplete"


def test_crash_after_a_verified_step_but_before_finish_is_not_succeeded(store):
    """One step succeeded, the next never started -> `incomplete`, never `done`.

    A crash between two steps must not read as finished: the second step is
    still `pending`, and the aggregation must refuse to call that done.
    """
    job_id = store.create("two steps", ["step_a", "step_b"]).job_id
    store.update_step(job_id, "step_a", ActionStatus.SUCCEEDED, "ok", seq=0)
    store.set_status(job_id, "running")          # the crash left the job running

    store.reconcile_after_restart()

    status = store.get(job_id)["status"]
    assert status == "incomplete", status
    assert status not in ("done", "succeeded"), "a half-finished job read as success"


def test_an_unverified_outcome_after_restart_is_unverified_not_succeeded(store):
    """A step that ran but was never observed aggregates to `unverified`, not `done`."""
    job_id = _orphan(store, steps=("run_coding_agent",))
    store.update_step(job_id, "run_coding_agent", ActionStatus.UNVERIFIED, "ran, not observed")
    store.set_status(job_id, "running")

    store.reconcile_after_restart()

    assert store.get(job_id)["status"] == "unverified"


def test_reconcile_leaves_a_still_running_job_of_this_process_alone(store):
    """The sweep runs at the start boundary; a paused job is a person's choice, not a crash mark."""
    paused = _orphan(store, "paused work")
    store.set_status(paused, "paused")
    store.reconcile_after_restart()
    assert store.get(paused)["status"] == "paused", "a paused job was swept as if it crashed"


# ---------------------------------------------------------------------------
# 3. denial / claim-loser are terminal -- nothing falls through to execute
# ---------------------------------------------------------------------------
def test_a_denied_confirmation_does_not_execute(core):
    """Denying an approval must not run the action. One denial, zero executions."""
    cid = _park(core)
    resp = asyncio.run(core.resolve_confirmation(cid, False, "sess-a",
                                                 approver_surface="dashboard"))
    assert core._p8_spy.calls == 0, "a denied action executed"
    assert resp.decision is PolicyDecision.BLOCK
    assert core.policy.get_confirmation(cid)["state"] == "denied"
    # A second approval attempt on the denied record is refused too.
    again = asyncio.run(core.resolve_confirmation(cid, True, "sess-b",
                                                  approver_surface="dashboard"))
    assert core._p8_spy.calls == 0, "approving a denied record executed it"
    assert again.decision is PolicyDecision.BLOCK


def test_a_claim_loser_does_not_execute(core):
    """Whichever resolver loses the atomic claim must act on nothing.

    ``policy.resolve`` returns ``claimed=False`` to the loser; the orchestrator's
    ``if approve and not claimed`` guard is what turns that into "did not run".
    We drive the loser path directly so the guard -- not the per-process lock --
    is what is proven.
    """
    cid = _park(core)
    # First claim: wins the row.
    winner = core.policy.resolve(cid, True, approver_session="s1", approver_surface="dashboard")
    assert winner["claimed"] is True
    # Second claim on the same confirmation: must lose.
    loser = core.policy.resolve(cid, True, approver_session="s2", approver_surface="dashboard")
    assert loser["claimed"] is False, "two resolvers both claimed one confirmation"
    # And acting through the orchestrator on the now-settled record executes nothing.
    resp = asyncio.run(core.resolve_confirmation(cid, True, "s3",
                                                 approver_surface="dashboard"))
    assert core._p8_spy.calls == 0, "the claim loser executed the action"
    assert resp.decision is PolicyDecision.BLOCK


def test_an_expired_confirmation_does_not_execute(core, monkeypatch):
    """An approval that outlived its window mints nothing and runs nothing."""
    cid = _park(core)
    # Force expiry by making every pending confirmation look older than the window.
    monkeypatch.setattr(type(core.policy), "is_expired", lambda self, rec: True)
    resp = asyncio.run(core.resolve_confirmation(cid, True, "sess-a",
                                                 approver_surface="dashboard"))
    assert core._p8_spy.calls == 0, "an expired approval executed the action"
    assert resp.decision is PolicyDecision.BLOCK
    assert "expired" in resp.reply.lower(), resp.reply


# ---------------------------------------------------------------------------
# 4. cancellation is terminal (the state-accuracy bug fixed in this file)
# ---------------------------------------------------------------------------
def test_a_cancelled_job_is_not_resurrected_by_a_late_success(store):
    """Cancel during an approved execution, then the execution settles `succeeded`.

    The cancel is a person's decision. The execution's own success write must not
    recompute the job back to `done` -- that is a cancelled job reported as
    finished work. The job stays `cancelled`.
    """
    job_id = store.create("coding", ["Approved: run_coding_agent"]).job_id
    assert store.cancel(job_id).status == "cancelled"

    # The execution returns and the approval path settles its step.
    store.update_step(job_id, "Approved: run_coding_agent",
                      ActionStatus.SUCCEEDED, "done", seq=0)
    store.refresh_status(job_id)

    assert store.get(job_id)["status"] == "cancelled", \
        "a cancelled job was recomputed back to a live/done state"


def test_without_the_fix_refresh_resurrects_a_cancelled_job(store, monkeypatch):
    """Negative control: a bare recompute (the pre-fix behaviour) DOES resurrect it.

    This asserts the bug so the fix above stays load-bearing. If ``refresh_status``
    ever stops honouring the cancel decision, the other test fails and this one
    explains why it is not vacuous.
    """
    job_id = store.create("coding", ["Approved: run_coding_agent"]).job_id
    store.cancel(job_id)
    store.update_step(job_id, "Approved: run_coding_agent",
                      ActionStatus.SUCCEEDED, "done", seq=0)

    # Recompute the old way: straight from the steps, ignoring the decision.
    status = job_status_for(store.step_statuses(job_id))
    assert status == "done", "the pre-fix recompute no longer resurrects a cancel"


def test_a_cancelled_job_is_terminal_across_a_restart(store):
    """Cancel is durable: a restart's reconcile leaves it cancelled, does not sweep it."""
    job_id = _orphan(store, "interrupted then cancelled")
    store.cancel(job_id)
    assert store.reconcile_after_restart() == []
    assert store.get(job_id)["status"] == "cancelled"
