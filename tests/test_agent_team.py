"""The agent team dispatcher, proven against real worktrees with fake workers.

What is real here: every task gets a real worktree through
``jarvis.coding.worktrees.create_worktree`` in a throwaway git repository, its
``git diff`` is collected from that worktree by real git, and the timings the
tests assert on are measured ``time.monotonic`` stamps. What is faked is only
the *worker* -- a small async callable -- so concurrency can be observed without
a network or a real coding agent.

The core claims checked:

1. Two independent tasks really overlap (peak concurrency >= 2, and their
   [start, finish] intervals intersect).
2. A dependent task does not start before its dependency finishes.
3. A cycle is refused by ``plan`` (and an unknown dependency is too).
4. Two tasks writing the same path are refused by ``plan``.
5. A failing task marks its dependents BLOCKED, never COMPLETED.
6. Cancelling a run settles every task CANCELLED, not COMPLETED.
7. ``max_concurrent`` is respected (the simultaneous count never exceeds it).

Plus two supporting checks: a plan orders dependencies before dependents, and
each task's ``git diff`` is collected from its own worktree as evidence.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path

import pytest

from jarvis.coding.agent_team import (
    BLOCKED,
    CANCELLED,
    COMPLETED,
    FAILED,
    AgentTeam,
    AgentTeamError,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=60)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A throwaway git repository with one commit and one tracked file."""
    project = tmp_path / "project"
    project.mkdir()
    assert _git(project, "init", "-q", "-b", "main").returncode == 0
    _git(project, "config", "user.email", "test@example.invalid")
    _git(project, "config", "user.name", "Vantage Test")
    (project / "README.md").write_text("baseline\n", encoding="utf-8")
    _git(project, "add", "README.md")
    assert _git(project, "commit", "-qm", "baseline").returncode == 0
    return project


def _states(result: dict) -> dict:
    return {t["id"]: t["state"] for t in result["tasks"]}


def _by_id(result: dict, tid: str) -> dict:
    return next(t for t in result["tasks"] if t["id"] == tid)


def _overlap(a: dict, b: dict) -> bool:
    """Whether two tasks' [start, finish] intervals intersect."""
    return a["start"] is not None and b["start"] is not None and \
        max(a["start"], b["start"]) < min(a["finish"], b["finish"])


def _task(tid: str, *, depends_on=None, writes=None, goal="do the work") -> dict:
    return {"id": tid, "role": "worker", "goal": goal,
            "depends_on": depends_on or [], "writes": writes or []}


# ---------------------------------------------------------------------------
# 1. independent tasks overlap
# ---------------------------------------------------------------------------


async def test_two_independent_tasks_really_overlap(repo: Path):
    """Peak concurrency reaches 2, and the intervals provably intersect.

    The assertion is not the counter alone: the worker writes one line to its
    worktree, and the two [start, finish] monotonic intervals are compared --
    ``max(starts) < min(finishes)`` means one started before the other finished,
    i.e. they were genuinely running at the same time, not merely scheduled
    back to back.
    """

    async def worker(task: dict, path: str) -> dict:
        # Overlap a real, visible operation in each worktree.
        (Path(path) / f"{task['id']}.txt").write_text("done\n", encoding="utf-8")
        await asyncio.sleep(0.2)
        return {"ok": True}

    team = AgentTeam()
    result = await team.run(
        repo,
        [_task("a", writes=["out_a.txt"]), _task("b", writes=["out_b.txt"])],
        worker=worker, max_concurrent=3)

    assert result["peak_concurrent"] >= 2, result["peak_concurrent"]
    a, b = _by_id(result, "a"), _by_id(result, "b")
    assert _overlap(a, b), f"intervals did not intersect: a={a['start']:.3f}-{a['finish']:.3f} " \
                           f"b={b['start']:.3f}-{b['finish']:.3f}"
    assert result["overlaps"], "the overlap report is empty despite concurrent intervals"
    assert _states(result) == {"a": COMPLETED, "b": COMPLETED}


# ---------------------------------------------------------------------------
# 2. dependency ordering
# ---------------------------------------------------------------------------


async def test_a_dependent_does_not_start_before_its_dependency_finishes(repo: Path):
    """The dependent's start is at or after the dependency's finish."""

    async def worker(task: dict, path: str) -> dict:
        await asyncio.sleep(0.15)
        return {"ok": True}

    team = AgentTeam()
    result = await team.run(
        repo,
        [_task("first", writes=["first.txt"]),
         _task("second", depends_on=["first"], writes=["second.txt"])],
        worker=worker, max_concurrent=3)

    first, second = _by_id(result, "first"), _by_id(result, "second")
    assert first["state"] == COMPLETED and second["state"] == COMPLETED
    assert second["start"] >= first["finish"], (
        f"dependent started at {second['start']:.3f} before dependency finished at "
        f"{first['finish']:.3f}")
    # With only one runnable task at a time, they must not overlap.
    assert result["peak_concurrent"] == 1


# ---------------------------------------------------------------------------
# 3-4. plan() refusals
# ---------------------------------------------------------------------------


def test_a_cycle_is_rejected_by_plan():
    team = AgentTeam()
    with pytest.raises(AgentTeamError) as excinfo:
        team.plan([_task("a", depends_on=["b"]), _task("b", depends_on=["a"])])
    assert "cycle" in str(excinfo.value)


def test_an_unknown_dependency_is_rejected_by_plan():
    team = AgentTeam()
    with pytest.raises(AgentTeamError) as excinfo:
        team.plan([_task("a", depends_on=["ghost"])])
    assert "unknown" in str(excinfo.value)


def test_two_tasks_writing_the_same_path_is_rejected_by_plan():
    """Overlapping writers are a source-ownership conflict, not a race."""
    team = AgentTeam()
    with pytest.raises(AgentTeamError) as excinfo:
        team.plan([_task("a", writes=["src/shared.py"]),
                   _task("b", writes=["src/shared.py"])])
    message = str(excinfo.value)
    assert "shared.py" in message and "both write" in message


def test_a_plan_orders_dependencies_before_dependents():
    team = AgentTeam()
    plan = team.plan([_task("c", depends_on=["b"]),
                      _task("a"),
                      _task("b", depends_on=["a"])])
    assert plan["order"].index("a") < plan["order"].index("b")
    assert plan["order"].index("b") < plan["order"].index("c")


# ---------------------------------------------------------------------------
# 5. failure containment
# ---------------------------------------------------------------------------


async def test_a_failing_task_marks_its_dependents_blocked(repo: Path):
    async def worker(task: dict, path: str) -> dict:
        if task["id"] == "root":
            return {"ok": False, "error": "the compiler exploded"}
        return {"ok": True}

    team = AgentTeam()
    result = await team.run(
        repo,
        [_task("root", writes=["root.txt"]),
         _task("child", depends_on=["root"], writes=["child.txt"])],
        worker=worker, max_concurrent=3)

    states = _states(result)
    assert states["root"] == FAILED
    assert states["child"] == BLOCKED, states
    assert states["child"] != COMPLETED
    assert result["ok"] is False
    # The dependent never ran, so it has no start time and no diff.
    child = _by_id(result, "child")
    assert child["start"] is None
    assert child["diff"] == ""


# ---------------------------------------------------------------------------
# 6. cancellation
# ---------------------------------------------------------------------------


async def test_cancellation_ends_in_cancelled_not_completed(repo: Path):
    started = asyncio.Event()

    async def worker(task: dict, path: str) -> dict:
        started.set()
        await asyncio.sleep(5)  # long enough to be cancelled mid-flight
        return {"ok": True}

    team = AgentTeam()
    run_task = asyncio.ensure_future(
        team.run(repo, [_task("slow", writes=["slow.txt"])],
                 worker=worker, max_concurrent=3))
    await started.wait()
    run_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run_task

    assert team.last_result is not None, "a cancelled run must still leave a report"
    task = team.last_result["tasks"][0]
    assert task["state"] == CANCELLED, task["state"]
    assert task["state"] != COMPLETED
    assert team.last_result["cancelled"] is True
    assert team.last_result["ok"] is False


# ---------------------------------------------------------------------------
# 7. bounded concurrency
# ---------------------------------------------------------------------------


async def test_max_concurrent_is_respected(repo: Path):
    """No more than ``max_concurrent`` workers hold a slot at once."""
    state = {"current": 0, "peak": 0}

    async def worker(task: dict, path: str) -> dict:
        state["current"] += 1
        state["peak"] = max(state["peak"], state["current"])
        try:
            await asyncio.sleep(0.15)
        finally:
            state["current"] -= 1
        return {"ok": True}

    tasks = [_task(f"t{i}", writes=[f"t{i}.txt"]) for i in range(6)]
    team = AgentTeam()
    result = await team.run(repo, tasks, worker=worker, max_concurrent=2)

    assert result["peak_concurrent"] <= 2, result["peak_concurrent"]
    assert state["peak"] <= 2, state["peak"]
    assert all(s == COMPLETED for s in _states(result).values())
    assert len(result["tasks"]) == 6


# ---------------------------------------------------------------------------
# evidence: the diff is collected from the real worktree
# ---------------------------------------------------------------------------


async def test_each_task_records_its_git_diff_as_evidence(repo: Path):
    async def worker(task: dict, path: str) -> dict:
        (Path(path) / "added.py").write_text("print('hello')\n", encoding="utf-8")
        return {"ok": True}

    team = AgentTeam()
    result = await team.run(repo, [_task("edit", writes=["added.py"])],
                            worker=worker, max_concurrent=3)
    task = _by_id(result, "edit")
    assert task["state"] == COMPLETED
    assert task["files_changed"] == 1
    assert "added.py" in task["diff"]
    assert "+print('hello')" in task["diff"]
    # The source repository is untouched: a worktree isolates the edit.
    assert not (repo / "added.py").exists()