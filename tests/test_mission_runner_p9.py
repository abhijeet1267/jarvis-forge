"""The seam from a typed goal to a running mission, pinned with fakes.

:func:`jarvis.coding.mission_runner.run_mission_from_goal` is the missing link
between :func:`plan_from_goal` (goal -> validated task graph) and
:meth:`AgentTeam.run` (graph -> isolated concurrent execution). What is asserted
here is *ordering and honesty*, not concurrency (that is
``test_agent_team_concurrency_p9.py``'s job):

  (a) A valid plan reaches ``team.run`` with exactly the planned tasks, and the
      topological order the planner produced -- and only after validation.
  (b) An invalid plan (a cycle) never reaches ``team.run`` and is reported at
      stage ``plan`` (or ``validate``), never as success.
  (c) A plan that passes the planner but is refused by the team validator stops
      at stage ``validate`` and executes nothing.
  (d) Tasks are handed to the team in dependency order, not the raw list order.
  (e) A team run that did not complete every task propagates as ``ok=False``
      with the failing task named -- never a fabricated success.
  (f) ``max_tasks`` is honoured: an over-large plan is refused before any run.

The planner and team are both fakes: the planner returns canned JSON (the real
``plan_from_goal`` still validates it), and the fake team records what it was
given. No network, no worktrees, no coding agent.
"""

from __future__ import annotations

import asyncio
import socket

import pytest

from jarvis.coding.agent_team import AgentTeam, AgentTeamError, COMPLETED, FAILED
from jarvis.coding.mission_runner import run_mission_from_goal


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------

class FakePlanner:
    """A ``complete_json``-shaped planner that returns a canned payload."""

    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def __call__(self, system, user, *, task_type=None, timeout=None):
        self.calls.append({"system": system, "user": user,
                           "task_type": task_type, "timeout": timeout})
        return self.payload


class FakeTeam:
    """Records ``plan``/``run`` calls; never touches git or a worker.

    ``plan`` delegates to the real :class:`AgentTeam` validator by default, so
    the graph rules are honest; ``plan_raises`` models a team whose validator is
    stricter. ``run`` returns ``run_result`` (or raises when ``run_raises``).
    """

    def __init__(self, *, plan_raises=None, run_result=None, run_raises=None):
        self.plan_calls = []
        self.run_calls = []
        self.last_result = None
        self._plan_raises = plan_raises
        self._run_result = run_result
        self._run_raises = run_raises

    def plan(self, tasks):
        self.plan_calls.append(tasks)
        if self._plan_raises is not None:
            raise AgentTeamError(self._plan_raises)
        return AgentTeam().plan(tasks)

    async def run(self, project, tasks, **kwargs):
        self.run_calls.append({"project": project, "tasks": tasks, "kwargs": kwargs})
        if self._run_raises is not None:
            raise self._run_raises
        if self._run_result is not None:
            return self._run_result
        return {
            "ok": True,
            "tasks": [{"id": t["id"], "state": COMPLETED} for t in tasks],
            "peak_concurrent": 1,
            "overlaps": [],
            "cancelled": False,
        }


def _task(tid, *, depends_on=None, writes=None):
    return {"id": tid, "description": f"do {tid}",
            "depends_on": depends_on or [], "writes": writes or [f"{tid}.py"]}


# --------------------------------------------------------------------------
# (a) + (d): a valid plan reaches team.run, exactly, in dependency order
# --------------------------------------------------------------------------

async def test_valid_plan_reaches_team_with_exact_tasks_and_order():
    # Raw order is deliberately NOT topological: t3 -> t2 -> t1.
    payload = {"tasks": [
        _task("t3", depends_on=["t2"], writes=["c.py"]),
        _task("t1", writes=["a.py"]),
        _task("t2", depends_on=["t1"], writes=["b.py"]),
    ]}
    planner = FakePlanner(payload)
    team = FakeTeam()
    project = "/tmp/some-project"

    result = await run_mission_from_goal("build the thing", project,
                                         planner=planner, team=team)

    assert result["ok"] is True
    assert result["stage"] == "done"
    # Exactly one run, with the project passed straight through.
    assert len(team.run_calls) == 1
    assert team.run_calls[0]["project"] == project
    # Validation happened before the run (team.plan was consulted).
    assert len(team.plan_calls) == 1

    received_ids = [t["id"] for t in team.run_calls[0]["tasks"]]
    # (d) dependency order, not raw order (which was t3, t1, t2).
    assert received_ids == ["t1", "t2", "t3"]
    # The tasks are exactly those plan_from_goal produced, same objects/order.
    assert team.run_calls[0]["tasks"] == result["plan"]["tasks"]
    assert result["order"] == ["t1", "t2", "t3"]
    assert result["plan"]["count"] == 3


# --------------------------------------------------------------------------
# (b): a cyclic plan never reaches team.run
# --------------------------------------------------------------------------

async def test_cyclic_plan_never_reaches_team_run():
    payload = {"tasks": [
        _task("t1", depends_on=["t2"], writes=["a.py"]),
        _task("t2", depends_on=["t1"], writes=["b.py"]),
    ]}
    planner = FakePlanner(payload)
    team = FakeTeam()

    result = await run_mission_from_goal("impossible", "/tmp/p",
                                         planner=planner, team=team)

    assert result["ok"] is False
    # plan_from_goal's own validation refuses the cycle at the "plan" stage.
    assert result["stage"] in {"plan", "validate"}
    assert team.run_calls == []  # nothing was dispatched
    assert "cycle" in result["error"].lower()


# --------------------------------------------------------------------------
# (c): a plan the team's validator refuses stops at "validate", runs nothing
# --------------------------------------------------------------------------

async def test_plan_refused_by_team_validator_never_runs():
    # A shape-valid, acyclic plan: plan_from_goal accepts it. The *team's*
    # validator is stricter here, so the second gate is what catches it.
    payload = {"tasks": [_task("t1", writes=["a.py"])]}
    planner = FakePlanner(payload)
    team = FakeTeam(plan_raises="refused by the team validator")

    result = await run_mission_from_goal("goal", "/tmp/p",
                                         planner=planner, team=team)

    assert result["ok"] is False
    assert result["stage"] == "validate"
    assert "refused by the team validator" in result["error"]
    assert team.run_calls == []


# --------------------------------------------------------------------------
# (e): a failed task propagates as ok=False with the failing task named
# --------------------------------------------------------------------------

async def test_team_failure_propagates_as_failure_not_success():
    payload = {"tasks": [
        _task("t1", writes=["a.py"]),
        _task("t2", depends_on=["t1"], writes=["b.py"]),
    ]}
    planner = FakePlanner(payload)
    team = FakeTeam(run_result={
        "ok": False,
        "tasks": [
            {"id": "t1", "state": COMPLETED},
            {"id": "t2", "state": FAILED, "error": "worker reported failure: boom"},
        ],
        "peak_concurrent": 1, "overlaps": [], "cancelled": False,
    })

    result = await run_mission_from_goal("goal", "/tmp/p",
                                         planner=planner, team=team)

    assert result["ok"] is False
    assert result["stage"] == "run"
    assert result["failing"]["id"] == "t2"
    assert "t2" in result["error"] and "boom" in result["error"]
    assert result["plan"]["ok"] is True  # the plan itself was fine; the run was not


async def test_team_run_raising_is_reported_as_run_stage_failure():
    payload = {"tasks": [_task("t1", writes=["a.py"])]}
    planner = FakePlanner(payload)
    team = FakeTeam(run_raises=RuntimeError("dispatcher exploded"))

    result = await run_mission_from_goal("goal", "/tmp/p",
                                         planner=planner, team=team)

    assert result["ok"] is False
    assert result["stage"] == "run"
    assert "dispatcher exploded" in result["error"]


# --------------------------------------------------------------------------
# (f): max_tasks is honoured before anything runs
# --------------------------------------------------------------------------

async def test_max_tasks_is_honoured_before_any_run():
    payload = {"tasks": [_task(f"t{i}", writes=[f"f{i}.py"]) for i in range(8)]}
    planner = FakePlanner(payload)
    team = FakeTeam()

    result = await run_mission_from_goal("too big", "/tmp/p",
                                         planner=planner, team=team, max_tasks=6)

    assert result["ok"] is False
    assert result["stage"] == "plan"
    assert team.run_calls == []
    assert team.plan_calls == []


# --------------------------------------------------------------------------
# Empty goal is a plan-stage refusal (reported, not raised)
# --------------------------------------------------------------------------

async def test_empty_goal_is_a_plan_stage_refusal():
    planner = FakePlanner({"tasks": [_task("t1")]})
    team = FakeTeam()

    result = await run_mission_from_goal("   ", "/tmp/p",
                                         planner=planner, team=team)

    assert result["ok"] is False
    assert result["stage"] == "plan"
    assert team.run_calls == []


# --------------------------------------------------------------------------
# Optional live smoke: only if a local model server answers. Plans a trivial
# one-task goal through the REAL default planner; a fake team means nothing is
# executed. Skips honestly when the server is not reachable.
# --------------------------------------------------------------------------

def _model_server_reachable(host="127.0.0.1", port=1234) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _model_server_reachable(),
                    reason="no local model server on 127.0.0.1:1234")
async def test_live_smoke_one_task_goal_plans_through_real_planner():
    from jarvis.coding.planning import plan_from_goal

    plan = await plan_from_goal(
        "Create a file hello.py that prints hello.", max_tasks=3, timeout=60.0)
    if not plan.get("ok"):
        pytest.skip(f"model server present but did not plan: {plan.get('error')}")
    assert plan["count"] >= 1
    assert plan["order"]
