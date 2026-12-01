"""The cancellation / settle contract of the mission runner, made explicit.

The three defects fixed earlier (a ran-and-failed step settling BLOCKED, a gate
that raised wedging the mission in ``running``, and a cancel letting queued
steps run) are pinned by ``tests/test_v28_agent_parallel.py`` and
``tests/test_v28_parallel_missions.py``. These tests cover what those left weak:

* cancellation is re-checked before each wave *and* immediately before a step
  starts, so the window between wave selection and step start is closed;
* the recorded outcome names which of several *different* things happened
  instead of collapsing them (refused-before-execution, executed-and-failed,
  executed-but-unverifiable, gate-exception, explicit cancellation, timeout);
* a step already applied under an idempotency key is not applied twice;
* and the mission never settles in ``running`` when no work remains.

The headline test (:func:`test_cancel_while_a_step_is_in_flight_stops_the_queue_and_records_the_truth`)
uses a real write to distinct files under ``tmp_path`` and a real ``sleep`` to
hold S1 in flight, so "did it run" is checkable on disk rather than inferred
from a counter.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.core.mission_runner import MissionRunner
from jarvis.core.missions import MissionState


class _Ok:
    ok = True

    def __init__(self, message: str = "ran") -> None:
        self.message = message


class _Bad:
    ok = False
    message = "the tool ran and failed"


def _allow_all(step, mission):
    return {"allowed": True, "reason": "test gate"}


@pytest.fixture()
def service():
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    return MissionService(get_db())


def _write_step(step_id, path, *, depends_on=None, idempotency_key=""):
    return {
        "step_id": step_id,
        "title": step_id,
        "tool": "write_file",
        "params": {"path": str(path)},
        "depends_on": list(depends_on or []),
        "idempotency_key": idempotency_key,
    }


# -- the required regression: cancel while S1 is in flight -----------------

@pytest.mark.asyncio
async def test_cancel_while_a_step_is_in_flight_stops_the_queue_and_records_the_truth(
        service, tmp_path):
    """Cancel during a slow-but-running S1; S2/S3 are queued behind it.

    With ``max_concurrent=1`` only S1 is in flight, so S2 and S3 are queued and
    must never begin. The mission must settle in a terminal state (not
    ``running``), and S1 -- which did run to completion and write its file --
    must have its *true* outcome recorded rather than being left ``running`` or
    silently dropped.
    """
    s1 = tmp_path / "s1.txt"
    s2 = tmp_path / "s2.txt"
    s3 = tmp_path / "s3.txt"
    paths = {"S1": s1, "S2": s2, "S3": s3}

    started = asyncio.Event()
    executed = []

    async def work(step, mission):
        executed.append(step.step_id)
        if step.step_id == "S1":
            started.set()
            await asyncio.sleep(0.30)          # hold S1 in flight
            paths["S1"].write_text("S1 really ran", encoding="utf-8")
            return _Ok("wrote s1")
        # S2/S3 must never reach here.
        paths[step.step_id].write_text("ran", encoding="utf-8")
        return _Ok("wrote " + step.step_id)

    mission = service.create(
        "in-flight cancel",
        conditions=[{"statement": "each file holds its step's content",
                     "verifier": "file content"}],
        steps=[_write_step("S1", s1), _write_step("S2", s2),
               _write_step("S3", s3)],
    )

    async def canceller():
        await started.wait()
        await asyncio.sleep(0.05)              # ensure S1 is mid-sleep
        service.transition(mission.mission_id, MissionState.CANCELLED,
                           actor="operator", reason="stopped by the operator")

    runner = MissionRunner(service, execute_step=work, permission=_allow_all)
    result, _ = await asyncio.gather(
        runner.run_parallel(mission.mission_id, max_concurrent=1), canceller())

    # 1. S2 and S3 never began: no execution, no side-effect file, not "done".
    assert executed == ["S1"], f"queued steps began after cancel: {executed}"
    assert not s2.exists(), "S2 wrote a side effect after the mission was cancelled"
    assert not s3.exists(), "S3 wrote a side effect after the mission was cancelled"
    stored = service.get(mission.mission_id)
    status = {s.step_id: s.status for s in stored.steps}
    assert status["S2"] != "done" and status["S3"] != "done", (
        f"a queued step was recorded done: {status}")
    # The record must say explicitly *why* S2/S3 did not run: they were
    # cancelled before execution, not merely left pending (which would read as
    # "still to come" on a mission that is over).
    for sid in ("S2", "S3"):
        s = next(x for x in stored.steps if x.step_id == sid)
        assert "[outcome: cancelled-before-execution]" in s.detail, (
            f"{sid} did not record that it was cancelled before execution: {s.detail!r}")

    # 2. The mission settles in a terminal state -- never left "running".
    assert result.state == MissionState.CANCELLED.value, (
        f"the mission settled {result.state!r}, not cancelled")
    assert result.state != MissionState.RUNNING.value

    # 3. The receipt records S1's true outcome. It RAN and wrote its file, so
    #    the record must say so (its effect is present and was not undone) --
    #    not leave the step "running" with no detail.
    assert s1.exists() and "S1 really ran" in s1.read_text(encoding="utf-8"), (
        "S1 was supposed to have run; the fixture is wrong")
    s1_step = next(s for s in stored.steps if s.step_id == "S1")
    assert s1_step.status in ("done", "failed"), (
        f"S1 ran but its outcome was not recorded (status={s1_step.status!r})")
    assert s1_step.detail, "S1's record lost the outcome detail"
    assert "executed" in s1_step.detail.lower() or "succeeded" in s1_step.detail.lower(), (
        f"S1's record does not say it executed: {s1_step.detail!r}")


# -- the outcome vocabulary: these are different verdicts ------------------

@pytest.mark.asyncio
async def test_executed_and_failed_is_distinguished_from_refused_before_execution(
        service, tmp_path):
    """A tool that ran and failed is FAILED; a gate refusal is BLOCKED. The
    record must name which one happened, not just settle the same way."""
    def bad_tool(step, mission):
        return _Bad()

    failed_mission = service.create(
        "tool failure",
        conditions=[{"statement": "x", "verifier": "y"}],
        steps=[_write_step("S1", tmp_path / "a.txt")],
    )
    failed = await MissionRunner(
        service, execute_step=bad_tool, permission=_allow_all
    ).run_parallel(failed_mission.mission_id)
    assert failed.state == MissionState.FAILED.value
    failed_step = next(s for s in service.get(failed_mission.mission_id).steps
                       if s.step_id == "S1")
    assert "[outcome: executed-and-failed]" in failed_step.detail, (
        f"an executed tool failure was not labelled as such: {failed_step.detail!r}")

    refused_mission = service.create(
        "gate refusal",
        conditions=[{"statement": "x", "verifier": "y"}],
        steps=[_write_step("S1", tmp_path / "b.txt")],
    )
    refused = await MissionRunner(
        service, execute_step=lambda s, m: _Ok(),
        permission=lambda s, m: {"allowed": False, "reason": "outside the mission scope"},
    ).run_parallel(refused_mission.mission_id)
    assert refused.state == MissionState.BLOCKED.value, (
        "a refusal must still BLOCK -- the safety invariant was weakened")
    refused_step = next(s for s in service.get(refused_mission.mission_id).steps
                        if s.step_id == "S1")
    assert "[outcome: refused-before-execution]" in refused_step.detail, (
        f"a refusal was not labelled as such: {refused_step.detail!r}")


@pytest.mark.asyncio
async def test_a_gate_that_raises_is_recorded_as_a_gate_exception_not_a_refusal(
        service, tmp_path):
    """A raising gate is a defect, not a policy decision. It must fail closed
    into FAILED and be labelled ``gate-exception`` -- distinct from a refusal,
    which BLOCKS."""
    def gate(step, mission):
        if step.step_id == "S2":
            raise RuntimeError("gate blew up")
        return {"allowed": True, "reason": "ok"}

    mission = service.create(
        "gate defect",
        conditions=[{"statement": "x", "verifier": "y"}],
        steps=[_write_step("S1", tmp_path / "s1.txt"),
               _write_step("S2", tmp_path / "s2.txt", depends_on=["S1"])],
    )
    result = await MissionRunner(
        service, execute_step=lambda s, m: _Ok(), permission=gate
    ).run_parallel(mission.mission_id)

    assert result.state == MissionState.FAILED.value, (
        f"a raising gate settled {result.state!r}; a defect must fail closed, not BLOCK")
    s2 = next(s for s in service.get(mission.mission_id).steps if s.step_id == "S2")
    assert "[outcome: gate-exception]" in s2.detail, (
        f"a raising gate was not labelled as a gate-exception: {s2.detail!r}")


@pytest.mark.asyncio
async def test_a_step_that_exceeds_its_timeout_is_recorded_as_a_timeout(service, tmp_path):
    """A bounded, cooperative timeout must stop waiting and record the honest
    outcome: the step did not finish within the bound."""
    async def slow(step, mission):
        await asyncio.sleep(0.40)
        return _Ok()

    target = tmp_path / "slow.txt"
    mission = service.create(
        "slow step",
        conditions=[{"statement": "x", "verifier": "y"}],
        steps=[_write_step("S1", target)],
    )
    result = await MissionRunner(
        service, execute_step=slow, permission=_allow_all
    ).run_parallel(mission.mission_id, step_timeout=0.10)

    assert result.state == MissionState.FAILED.value, (
        f"a timed-out step settled {result.state!r}")
    assert result.state != MissionState.RUNNING.value
    s1 = next(s for s in service.get(mission.mission_id).steps if s.step_id == "S1")
    assert s1.status == "failed"
    assert "[outcome: timeout]" in s1.detail, (
        f"a timeout was not labelled as such: {s1.detail!r}")


# -- no duplicate side effects on retry ------------------------------------

@pytest.mark.asyncio
async def test_a_step_applied_under_an_idempotency_key_is_not_applied_twice(
        service, tmp_path):
    """Two steps sharing an idempotency key describe one effect. Once the first
    has run, the second must not repeat the side effect."""
    target = tmp_path / "once.txt"
    executed = []

    def work(step, mission):
        executed.append(step.step_id)
        # Append so a duplicate is visible as a second line.
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        target.write_text(existing + step.step_id + "\n", encoding="utf-8")
        return _Ok()

    mission = service.create(
        "idempotent write",
        conditions=[{"statement": "written once", "verifier": "file content"}],
        steps=[_write_step("S1", target, idempotency_key="K-write-once"),
               _write_step("S2", target, depends_on=["S1"],
                           idempotency_key="K-write-once")],
    )
    await MissionRunner(
        service, execute_step=work, permission=_allow_all
    ).run_parallel(mission.mission_id)

    assert executed == ["S1"], (
        f"a step sharing an idempotency key re-applied its side effect: {executed}")
    assert target.read_text(encoding="utf-8") == "S1\n", (
        "the side effect was applied more than once")
    s2 = next(s for s in service.get(mission.mission_id).steps if s.step_id == "S2")
    assert s2.status == "skipped", (
        f"the redundant step was not recorded as skipped: {s2.status!r}")


@pytest.mark.asyncio
async def test_the_sequential_path_also_honours_the_idempotency_key(service, tmp_path):
    """The duplicate-write guard must hold on ``run`` too, not only ``run_parallel``."""
    target = tmp_path / "once_seq.txt"
    executed = []

    def work(step, mission):
        executed.append(step.step_id)
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        target.write_text(existing + step.step_id + "\n", encoding="utf-8")
        return _Ok()

    mission = service.create(
        "idempotent write, sequential",
        conditions=[{"statement": "written once", "verifier": "file content"}],
        steps=[_write_step("S1", target, idempotency_key="K-seq"),
               _write_step("S2", target, depends_on=["S1"], idempotency_key="K-seq")],
    )
    await MissionRunner(service, execute_step=work, permission=_allow_all).run(
        mission.mission_id)

    assert executed == ["S1"], f"the sequential path re-applied the effect: {executed}"
    assert target.read_text(encoding="utf-8") == "S1\n"


@pytest.mark.asyncio
async def test_sequential_cancel_mid_step_settles_terminal_and_records_the_truth(
        service, tmp_path):
    """The same in-flight-cancel guarantees must hold on the sequential path.

    S1 runs and cancels the mission *after* it produces its effect. The mission
    must settle ``cancelled`` (never raise out of ``run`` nor sit in
    ``running``), S1's true success must be on the record, and S2 must not run.
    """
    s1 = tmp_path / "seq_s1.txt"
    s2 = tmp_path / "seq_s2.txt"
    executed = []

    def work(step, mission):
        executed.append(step.step_id)
        if step.step_id == "S1":
            s1.write_text("done", encoding="utf-8")
            service.transition(mission.mission_id, MissionState.CANCELLED,
                               actor="operator", reason="stopped")
            return _Ok("wrote s1")
        s2.write_text("ran", encoding="utf-8")
        return _Ok()

    mission = service.create(
        "sequential in-flight cancel",
        conditions=[{"statement": "x", "verifier": "y"}],
        steps=[_write_step("S1", s1), _write_step("S2", s2)],
    )
    result = await MissionRunner(service, execute_step=work, permission=_allow_all).run(
        mission.mission_id)

    assert result.state == MissionState.CANCELLED.value, result.reason
    assert executed == ["S1"], f"a step ran after cancellation: {executed}"
    assert not s2.exists(), "S2 produced a side effect after the mission was cancelled"
    s1_step = next(s for s in service.get(mission.mission_id).steps if s.step_id == "S1")
    assert s1_step.status == "done", (
        f"S1's true success was not recorded: {s1_step.status!r}")
    assert "succeeded" in s1_step.detail, (
        f"S1's record does not say it succeeded: {s1_step.detail!r}")


@pytest.mark.asyncio
async def test_a_clean_run_leaves_no_work_and_never_stays_running(service, tmp_path):
    """Deterministic settle: after every step is done the mission is terminal."""
    async def work(step, mission):
        await asyncio.sleep(0.01)
        return _Ok()

    mission = service.create(
        "clean run",
        conditions=[{"statement": "x", "verifier": "y"}],
        steps=[_write_step("S1", tmp_path / "a"), _write_step("S2", tmp_path / "b")],
    )
    result = await MissionRunner(
        service, execute_step=work, permission=_allow_all
    ).run_parallel(mission.mission_id)

    assert result.state != MissionState.RUNNING.value
    assert result.state in (MissionState.COMPLETED.value,
                            MissionState.PARTIALLY_COMPLETED.value)
    stored = service.get(mission.mission_id)
    assert all(s.status == "done" for s in stored.steps), (
        f"a finished run left a step not done: "
        f"{[(s.step_id, s.status) for s in stored.steps]}")