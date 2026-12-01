"""``plan_from_goal``: a natural-language goal becomes a validated task graph.

What is real here: the graph validation is the team's own
``AgentTeam().plan`` -- the same code that gatekeeps a real run -- so these
tests exercise the actual cycle / unknown-dependency / overlapping-writer rules,
not a reimplementation. What is faked is only the *planner*: a small async
callable that returns a canned JSON plan, so the tests need no model or network.

The claims checked:

1. A valid plan is produced and its ``depends_on`` is preserved and ordered.
2. A cyclic plan is REJECTED (``ok=False``), not repaired.
3. A dependency on a task that does not exist is REJECTED.
4. Two tasks writing the same file is REJECTED.
5. Malformed planner output yields ``ok=False`` -- no crash, no fabricated plan.
6. The produced plan is directly consumable by ``AgentTeam`` (shape test).
"""

from __future__ import annotations

import asyncio
from typing import Any, List, Optional

from jarvis.coding.agent_team import AgentTeam
from jarvis.coding.planning import plan_from_goal


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _planner_returning(payload: Any):
    """A fake planner that ignores its prompts and returns ``payload``."""

    async def _planner(system: str, user: str, *, task_type: str = "planning",
                       timeout: float = 30.0) -> Optional[dict]:
        return payload

    return _planner


def _plan(tasks: List[dict]) -> dict:
    return {"tasks": tasks}


# ---------------------------------------------------------------------------
# 1. valid plan
# ---------------------------------------------------------------------------

def test_valid_plan_has_correct_depends_on():
    payload = _plan([
        {"id": "schema", "description": "add the users table",
         "depends_on": [], "writes": ["db/schema.sql"]},
        {"id": "api", "description": "add a users endpoint",
         "depends_on": ["schema"], "writes": ["api/users.py"]},
        {"id": "ui", "description": "render the users list",
         "depends_on": ["api"], "writes": ["ui/users.tsx"]},
    ])

    out = asyncio.run(plan_from_goal("build a users feature",
                                     planner=_planner_returning(payload)))

    assert out["ok"] is True, out
    assert out["count"] == 3
    by_id = {t["id"]: t for t in out["tasks"]}
    assert by_id["schema"]["depends_on"] == []
    assert by_id["api"]["depends_on"] == ["schema"]
    assert by_id["ui"]["depends_on"] == ["api"]
    # Topological order: every dependency before its dependent.
    order = out["order"]
    assert order.index("schema") < order.index("api") < order.index("ui")
    # The worker prompt field is present for each task.
    assert all(t["goal"] == t["description"] for t in out["tasks"])
    # No authority fields leak in.
    for task in out["tasks"]:
        assert set(task) <= {"id", "description", "goal", "depends_on", "writes"}


# ---------------------------------------------------------------------------
# 2. cycle rejected
# ---------------------------------------------------------------------------

def test_cyclic_plan_is_rejected():
    payload = _plan([
        {"id": "a", "description": "one", "depends_on": ["c"], "writes": ["a.py"]},
        {"id": "b", "description": "two", "depends_on": ["a"], "writes": ["b.py"]},
        {"id": "c", "description": "three", "depends_on": ["b"], "writes": ["c.py"]},
    ])
    out = _run(payload)
    assert out["ok"] is False
    assert "cycle" in out["error"].lower()
    assert "tasks" not in out  # never a fabricated plan


# ---------------------------------------------------------------------------
# 3. dependency on a missing task rejected
# ---------------------------------------------------------------------------

def test_dependency_on_missing_task_is_rejected():
    payload = _plan([
        {"id": "a", "description": "one", "depends_on": ["ghost"], "writes": ["a.py"]},
    ])
    out = _run(payload)
    assert out["ok"] is False
    assert "unknown task" in out["error"].lower()
    assert "ghost" in out["error"]


# ---------------------------------------------------------------------------
# 4. two tasks owning the same file rejected
# ---------------------------------------------------------------------------

def test_overlapping_writers_are_rejected():
    payload = _plan([
        {"id": "a", "description": "one", "depends_on": [], "writes": ["shared.py"]},
        {"id": "b", "description": "two", "depends_on": [], "writes": ["./shared.py"]},
    ])
    out = _run(payload)
    assert out["ok"] is False
    assert "write" in out["error"].lower()
    assert "shared.py" in out["error"]


# ---------------------------------------------------------------------------
# 5. malformed / unusable planner output -> ok=False, no crash
# ---------------------------------------------------------------------------

def test_planner_missing_returns_not_ok():
    async def _none(system, user, *, task_type="planning", timeout=30.0):
        return None
    out = asyncio.run(plan_from_goal("x", planner=_none))
    assert out["ok"] is False
    assert "did not produce" in out["error"]


def test_planner_raising_returns_not_ok():
    async def _boom(system, user, *, task_type="planning", timeout=30.0):
        raise RuntimeError("model offline")
    out = asyncio.run(plan_from_goal("x", planner=_boom))
    assert out["ok"] is False
    assert "raised" in out["error"]
    assert "RuntimeError" in out["error"]


def test_malformed_shapes_yield_not_ok():
    # Not a dict at all; no 'tasks'; tasks not a list; a task missing an id;
    # an undeclared field the model tried to smuggle in; an empty task list.
    bad_payloads = [
        ["not", "a", "dict"],
        {"plan": []},
        {"tasks": "nope"},
        {"tasks": [{"description": "no id", "writes": ["a.py"]}]},
        {"tasks": [{"id": "a", "description": "d", "writes": ["a.py"],
                    "permissions": ["sudo"]}]},
        {"tasks": []},
        {"tasks": [{"id": "a", "description": "d", "writes": ["a.py"]}],
         "approved": True},
    ]
    for payload in bad_payloads:
        out = _run(payload)
        assert out["ok"] is False, payload
        assert out["error"], payload
        assert "tasks" not in out, payload


def test_too_many_tasks_rejected():
    tasks = [{"id": f"t{i}", "description": f"d{i}", "depends_on": [],
              "writes": [f"f{i}.py"]} for i in range(8)]
    out = _run(_plan(tasks))
    assert out["ok"] is False
    assert "at most" in out["error"]


def test_empty_goal_rejected():
    out = asyncio.run(
        plan_from_goal("   ", planner=_planner_returning(_plan([]))))
    assert out["ok"] is False
    assert "empty" in out["error"]


# ---------------------------------------------------------------------------
# 6. integration: the plan is directly consumable by AgentTeam
# ---------------------------------------------------------------------------

def test_plan_is_consumable_by_agent_team():
    payload = _plan([
        {"id": "schema", "description": "add the users table",
         "depends_on": [], "writes": ["db/schema.sql"]},
        {"id": "api", "description": "add a users endpoint",
         "depends_on": ["schema"], "writes": ["api/users.py"]},
    ])
    out = _run(payload)
    assert out["ok"] is True

    # The team validates the produced tasks with the same rules it will run
    # them with; a clean plan passes and yields a stable launch order.
    planned = AgentTeam().plan(out["tasks"])
    assert planned["ok"] is True
    assert planned["order"] == out["order"]
    assert {t["id"] for t in planned["tasks"]} == {"schema", "api"}


# ---------------------------------------------------------------------------
# run helper
# ---------------------------------------------------------------------------

def _run(payload: Any):
    import asyncio
    return asyncio.run(plan_from_goal("build it", planner=_planner_returning(payload)))
