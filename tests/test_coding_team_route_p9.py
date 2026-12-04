"""``POST /coding/team``: the plan/approve/run handshake the Developer Team view uses.

The route used to be a dead end. It evaluated the policy gate, always came back
``needs_confirmation`` because ``run_coding_agent`` is not reversible, and had
no way to resume -- so the native Developer Team screen could never start a
run. And what it *did* run was not a plan: it cloned the goal into N identical
tasks. Both are pinned here.

These call the route function directly rather than over HTTP. That is the right
boundary: the thing under test is the route's own logic -- that it plans instead
of cloning, that a plan comes back with a confirmation, that an unknown
confirmation is refused, and that the stored plan is the one resumed. The HTTP
transport itself is covered by every other route test in the suite.

Planning is stubbed at ``plan_from_goal`` because a deterministic test must not
depend on a model being loaded. Everything downstream of the plan is real.
"""
from __future__ import annotations

import sys

import pytest

from jarvis.core.models import PolicyDecision


def _api_module():
    """The app MODULE. ``jarvis.api.app`` as an attribute is the FastAPI instance
    (the package re-exports it), so the module has to come from sys.modules."""
    import jarvis.api.app as _pkg_attr  # noqa: F401  (ensures it is imported)
    return sys.modules["jarvis.api.app"]

PLAN = {
    "ok": True,
    "tasks": [
        {"id": "t1", "writes": ["wrap.py"], "depends_on": []},
        {"id": "t2", "writes": ["indent.py"], "depends_on": []},
        {"id": "t3", "writes": ["report.py"], "depends_on": ["t1", "t2"]},
    ],
    "order": ["t1", "t2", "t3"],
    "count": 3,
}


@pytest.fixture()
def stub_planner(monkeypatch):
    import jarvis.coding.planning as planning

    async def fake_plan(goal, *, repo=None, planner=None, max_tasks=6, timeout=30.0):
        return dict(PLAN)

    monkeypatch.setattr(planning, "plan_from_goal", fake_plan)
    return PLAN


@pytest.fixture()
def confirm_gate(monkeypatch):
    """Make the policy gate return CONFIRM with a known id, as it does in production."""
    app_module = _api_module()

    class _Gate:
        decision = PolicyDecision.CONFIRM
        confirmation_id = "confirm-team-1"
        reason = "Running a team of coding workers needs approval."

    class _Policy:
        def evaluate(self, *_a, **_k):
            return _Gate()

        def get_confirmation(self, confirmation_id: str):
            # The route refuses to resume a plan whose approval is not "approved".
            return {"confirmation_id": confirmation_id, "state": "approved"}

    class _Core:
        policy = _Policy()

    monkeypatch.setattr(app_module, "get_core", lambda: _Core())
    app_module._TEAM_PLANS.clear()
    yield
    app_module._TEAM_PLANS.clear()


def test_a_team_run_returns_the_derived_plan_and_a_confirmation(
        tmp_path, stub_planner, confirm_gate):
    import asyncio
    answer = asyncio.run(_api_module().coding_team(
        {"goal": "implement the text-wrapping package", "path": str(tmp_path), "tasks": 3},
        _=None))
    assert answer["mode"] == "plan"
    plan = answer["plan"]
    # A real graph, not N copies of the goal.
    assert [t["id"] for t in plan["tasks"]] == ["t1", "t2", "t3"]
    assert plan["tasks"][2]["depends_on"] == ["t1", "t2"]
    assert answer["needs_confirmation"] is True
    assert answer["confirmation_id"] == "confirm-team-1"
    # The plan is remembered against the approval it belongs to.
    assert "confirm-team-1" in _api_module()._TEAM_PLANS


def test_a_bad_goal_is_refused_honestly(tmp_path, monkeypatch, confirm_gate):
    import jarvis.coding.planning as planning
    import asyncio

    async def no_plan(goal, **kwargs):
        return {"ok": False, "goal": goal, "error": "the planner did not produce a plan"}

    monkeypatch.setattr(planning, "plan_from_goal", no_plan)
    answer = asyncio.run(_api_module().coding_team(
        {"goal": "something vague", "path": str(tmp_path)}, _=None))
    assert answer["ok"] is False
    assert "plan" in answer["error"]


def test_an_unknown_confirmation_is_refused_not_executed(tmp_path, stub_planner, confirm_gate):
    """An approval id the backend never issued must never start a run."""
    import asyncio
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(_api_module().coding_team(
            {"goal": "x", "path": str(tmp_path), "confirmation_id": "does-not-exist"},
            _=None))
    assert excinfo.value.status_code == 410
    assert "approval" in str(excinfo.value.detail).lower()


def test_resuming_runs_exactly_the_stored_plan(tmp_path, stub_planner, confirm_gate, monkeypatch):
    """The resumed plan must be the one shown and approved, not a fresh one."""
    import asyncio
    import jarvis.coding.agent_team as team_mod

    seen = {}

    async def fake_run(self, project, tasks, **kwargs):
        seen["tasks"] = tasks
        return {"ok": True, "tasks": [], "peak_concurrent": 2}

    monkeypatch.setattr(team_mod.AgentTeam, "run", fake_run)

    # First plan it (records the plan against the confirmation).
    asyncio.run(_api_module().coding_team(
        {"goal": "g", "path": str(tmp_path), "tasks": 3}, _=None))
    # Now approve-and-run with that confirmation.
    answer = asyncio.run(_api_module().coding_team(
        {"goal": "g", "path": str(tmp_path), "confirmation_id": "confirm-team-1"}, _=None))
    assert answer["ok"] is True
    assert [t["id"] for t in seen["tasks"]] == ["t1", "t2", "t3"]
    assert answer["approved_plan"]["order"] == ["t1", "t2", "t3"]
def test_the_route_clamps_to_the_shared_caps(tmp_path, stub_planner, confirm_gate):
    """A request asking for more than the caps gets exactly the cap, not a silent other.

    The caps live once in ``agent_team`` (``MAX_TEAM_TASKS``/``MAX_TEAM_CONCURRENCY``)
    so this route and the native steppers cannot drift apart again — measured
    2026-12-04: the view offered more than the route accepted. This pins that the
    route passes the named constant through to the planner rather than a literal.
    """
    import asyncio
    from jarvis.coding.agent_team import MAX_TEAM_CONCURRENCY, MAX_TEAM_TASKS

    seen = {}

    import jarvis.coding.planning as planning

    async def capturing_plan(goal, *, repo=None, planner=None, max_tasks=6, timeout=30.0):
        seen["max_tasks"] = max_tasks
        return dict(PLAN)

    original = planning.plan_from_goal
    planning.plan_from_goal = capturing_plan
    try:
        asyncio.run(_api_module().coding_team(
            {"goal": "x", "path": str(tmp_path),
             "tasks": 99, "max_concurrent": 99},
            _=None))
    finally:
        planning.plan_from_goal = original

    assert seen["max_tasks"] == MAX_TEAM_TASKS
    assert (MAX_TEAM_TASKS, MAX_TEAM_CONCURRENCY) == (6, 4), \
        "the caps are the measured accepted values; changing them needs UI sync"

def test_a_denied_confirmation_does_not_run_the_team(tmp_path, confirm_gate, monkeypatch):
    """A denied (or still-pending) approval must not resume the stored plan.

    Measured 2026-12-04: the resume branch popped the plan and ran the team with
    no check of the confirmation's state, so a DENIED confirmation still executed.
    """
    import asyncio
    app = _api_module()
    app._TEAM_PLANS["confirm-team-1"] = {"goal": "x", "tasks": [], "order": []}

    class _Policy:
        def evaluate(self, *_a, **_k):
            raise AssertionError("a resume must not re-plan or re-gate")
        def get_confirmation(self, confirmation_id):
            return {"confirmation_id": confirmation_id, "state": "denied"}

    class _Core:
        policy = _Policy()

    monkeypatch.setattr(app, "get_core", lambda: _Core())
    import pytest as _pytest
    with _pytest.raises(Exception) as caught:
        asyncio.run(app.coding_team(
            {"goal": "x", "path": str(tmp_path), "confirmation_id": "confirm-team-1"},
            _=None))
    assert "403" in str(caught.value), "a denied plan must be refused before it runs"
    # The plan is preserved for a later honest approval, not popped by the refusal.
    assert "confirm-team-1" in app._TEAM_PLANS


def test_an_explicit_zero_task_count_is_rejected_not_turned_into_three(tmp_path, stub_planner, confirm_gate):
    """`tasks: 0` must not silently become 3 (0 is falsy and `or 3` fired)."""
    import asyncio
    from jarvis.coding.agent_team import MAX_TEAM_TASKS
    import jarvis.coding.planning as planning

    seen = {}
    async def capturing(goal, *, repo=None, planner=None, max_tasks=6, timeout=30.0):
        seen["max_tasks"] = max_tasks
        return dict(PLAN)
    orig = planning.plan_from_goal
    planning.plan_from_goal = capturing
    try:
        asyncio.run(_api_module().coding_team(
            {"goal": "x", "path": str(tmp_path), "tasks": 0}, _=None))
    finally:
        planning.plan_from_goal = orig
    # 0 clamps up to the floor of 1, never the default of 3.
    assert seen["max_tasks"] == 1, seen


def test_non_integer_and_non_object_bodies_are_422_not_500(tmp_path, confirm_gate):
    """`inf`, a string count, and a JSON list/string must be refused, not 500."""
    import asyncio
    import math
    app = _api_module()
    import pytest as _pytest

    for bad in ({"goal": "x", "path": str(tmp_path), "tasks": math.inf},
                {"goal": "x", "path": str(tmp_path), "tasks": "many"},
                [1, 2, 3], "hello", 5):
        with _pytest.raises(Exception) as caught:
            asyncio.run(app.coding_team(bad, _=None))
        detail = str(caught.value)
        assert "422" in detail or "422" in detail.lower() or "Unprocessable" in detail, \
            f"{bad!r} produced {detail}"

def test_a_resume_cannot_retarget_the_plan_at_a_different_project(
        tmp_path, stub_planner, confirm_gate, monkeypatch):
    """An approval authorises a plan for ONE project, not any directory.

    Found by the orchestration audit (2026-12-04): the plan stored against the
    confirmation did not name its directory, and the resume branch ran the plan
    against whatever ``path`` the request carried -- so a plan derived for repo A
    could run and auto-merge into repo B. The approval is bound to its project.
    """
    import asyncio
    import jarvis.coding.agent_team as team_mod

    plan_repo = tmp_path / "repo-a"
    other_repo = tmp_path / "repo-b"
    plan_repo.mkdir()
    other_repo.mkdir()

    ran_against = {}

    async def fake_run(self, project, tasks, **kwargs):
        ran_against["path"] = str(project)
        return {"ok": True, "tasks": [], "peak_concurrent": 1}

    monkeypatch.setattr(team_mod.AgentTeam, "run", fake_run)

    # Plan the goal for repo A, recording the plan against the confirmation.
    asyncio.run(_api_module().coding_team(
        {"goal": "g", "path": str(plan_repo), "tasks": 3}, _=None))
    # Resume while naming repo B -- the approved plan is for A.
    with pytest.raises(Exception) as caught:
        asyncio.run(_api_module().coding_team(
            {"goal": "g", "path": str(other_repo),
             "confirmation_id": "confirm-team-1"}, _=None))
    assert "409" in str(caught.value), \
        f"a plan for {plan_repo} ran against {other_repo}: {caught.value}"
    assert "path" not in ran_against, "the team ran against a project it was not approved for"

    # A mismatched resume must NOT destroy the valid plan waiting for repo-a.
    res = asyncio.run(_api_module().coding_team(
        {"goal": "g", "path": str(plan_repo),
         "confirmation_id": "confirm-team-1"}, _=None))
    assert res["ok"] is True
    assert ran_against.get("path") == str(plan_repo)


def test_team_plan_survives_in_memory_cache_clear_via_sqlite(
        tmp_path, stub_planner, confirm_gate, monkeypatch):
    """Pending coding-team plans persist in SQLite so a restart does not orphan them."""
    import asyncio
    import jarvis.coding.agent_team as team_mod

    repo = tmp_path / "repo-persist"
    repo.mkdir()
    ran = {}

    async def fake_run(self, project, tasks, **kwargs):
        ran["path"] = str(project)
        ran["tasks"] = tasks
        return {"ok": True, "tasks": [], "peak_concurrent": 1}

    monkeypatch.setattr(team_mod.AgentTeam, "run", fake_run)

    api = _api_module()
    asyncio.run(api.coding_team({"goal": "persist me", "path": str(repo), "tasks": 2}, _=None))
    # Simulate a backend restart wiping in-memory state.
    api._TEAM_PLANS.clear()

    res = asyncio.run(api.coding_team(
        {"goal": "persist me", "path": str(repo), "confirmation_id": "confirm-team-1"}, _=None))
    assert res["ok"] is True
    assert ran.get("path") == str(repo)



