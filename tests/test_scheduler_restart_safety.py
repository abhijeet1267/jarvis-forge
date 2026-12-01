"""A schedule that already ran does not run again because the process restarted.

Scheduler restart safety is subtle: `tick()` runs whatever `store.due()` returns,
and `due()` asks only whether `next_run` has passed. So the whole property rests
on `record_run` advancing `next_run` *durably* -- not in memory, and not only on
the success path. If it did not, every restart would re-fire yesterday's work,
including any consequential action a person had already accepted once.

Measured 2026-11-24: a job ran, a separate process opened the same profile, and
`due()` returned nothing with `run_count` persisted at 1. These tests pin that,
and the guards that keep a schedule from outrunning its own authority.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest

from jarvis.scheduler.runner import SchedulerRunner
from jarvis.scheduler.store import ScheduleStore

@pytest.fixture()
def store():
    return ScheduleStore()

@pytest.fixture()
def runner(store):
    return SchedulerRunner(store)

def _make_due(store, job):
    """Move a job's next run into the past so the next tick picks it up."""
    store.db.execute(
        "UPDATE scheduled_jobs SET next_run = ? WHERE schedule_id = ?",
        ((datetime.now().astimezone() - timedelta(minutes=1)).isoformat(),
         job.schedule_id))

def test_a_job_runs_once_and_advances_its_next_run(store, runner):
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    job = store.create(name="daily battery", schedule_text="every day",
                       action="get_battery_status", params={})
    _make_due(store, job)
    assert len(store.due()) == 1

    outcomes = asyncio.run(runner.tick(core))

    assert any(o.get("schedule_id") == job.schedule_id for o in outcomes)
    updated = store.get(job.schedule_id)
    assert updated.run_count == 1
    assert updated.next_run > datetime.now().astimezone(), (
        "next_run was not advanced; the same job would fire again on the next tick")

def test_a_job_that_already_ran_is_not_due_again(store, runner):
    """The restart property: this is what a relaunch re-reads from disk."""
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    job = store.create(name="daily battery", schedule_text="every day",
                       action="get_battery_status", params={})
    _make_due(store, job)
    asyncio.run(runner.tick(core))

    # A fresh store over the same profile is what a restarted process sees.
    reopened = ScheduleStore()

    assert reopened.due() == [], "a completed job came back as due after a restart"
    persisted = reopened.get(job.schedule_id)
    assert persisted.run_count == 1
    assert persisted.last_result, "the run left no record"

def test_a_second_tick_does_not_run_the_same_job_twice(store, runner):
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    job = store.create(name="daily battery", schedule_text="every day",
                       action="get_battery_status", params={})
    _make_due(store, job)

    asyncio.run(runner.tick(core))
    second = asyncio.run(runner.tick(core))

    assert not any(o.get("schedule_id") == job.schedule_id for o in second)
    assert store.get(job.schedule_id).run_count == 1

# -- a schedule cannot outrun its own authority ----------------------------

def test_a_job_above_its_risk_ceiling_is_refused_not_run(store, runner):
    """A schedule cannot raise its own authority after it was created."""
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.core.models import RiskLevel

    core = JarvisCore()
    job = store.create(name="too risky", schedule_text="every day",
                       action="delete_file", params={"path": "/tmp/x"},
                       max_risk=int(RiskLevel.READ))
    _make_due(store, job)

    outcomes = asyncio.run(runner.tick(core))
    record = next(o for o in outcomes if o.get("schedule_id") == job.schedule_id)

    assert record["outcome"] == "blocked", record
    assert "ceiling" in record["detail"] or "risk" in record["detail"]

def test_a_gated_action_parks_instead_of_approving_itself(store, runner):
    """A schedule must never approve a confirmation on the person's behalf."""
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.core.models import RiskLevel

    core = JarvisCore()
    job = store.create(name="writes a file", schedule_text="every day",
                       action="write_file",
                       params={"path": "/tmp/vantage-sched-probe.txt", "content": "x"},
                       max_risk=int(RiskLevel.DESTRUCTIVE))
    _make_due(store, job)

    outcomes = asyncio.run(runner.tick(core))
    record = next(o for o in outcomes if o.get("schedule_id") == job.schedule_id)

    # Not executed: it needs a person, and the runner does not stand in for one.
    assert record["outcome"] != "executed", record
    assert "confirm" in record["detail"].lower() or record["outcome"] in ("blocked", "pending")
