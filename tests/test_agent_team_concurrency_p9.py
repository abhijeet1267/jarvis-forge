"""Phase IX: the multi-task dispatcher runs a real, isolated, concurrent team.

What is real here (not mocked): every task gets a real git worktree through
``jarvis.coding.worktrees.create_worktree`` inside a throwaway repository, its
``git diff`` is collected by real git from that worktree, and every timing
assertion is a measured ``time.monotonic`` stamp. The only thing faked is the
*worker* -- a tiny async callable -- so concurrency is observed without a
network or a coding agent.

The five claims from the task, and where each is proven:

  (a) Two independent tasks OVERLAP in time -- their [start, finish] intervals
      intersect -- i.e. genuine concurrency, not serialization.
      -> test_independent_tasks_overlap_in_time
  (b) A task that ``depends_on`` A never starts before A finishes.
      -> test_a_dependent_does_not_start_before_its_dependency_finishes
  (c) A failed task marks its dependents BLOCKED; they never run.
      -> test_a_failing_task_blocks_its_dependents_which_never_run
  (d) Each task ran in a DISTINCT worktree path (never a shared checkout).
      -> test_independent_tasks_overlap_in_time (paths captured per task)
  (e) The collected result carries each task's diff and success signal.
      -> test_result_collects_each_tasks_own_diff

The fake worker's total ``sleep`` budget across the module is well under one
second (0.02-0.15s per task); wall time is dominated by real ``git worktree``
creation, not by the sleeps.

On (a): a plain sleep alone would let a *serialized* dispatcher still pass by
luck. So the two workers rendezvous on a shared ``asyncio.Event`` -- each waits
until BOTH are inside a worker at once before it proceeds. A serialized
dispatcher cannot satisfy the rendezvous: the first worker times out, returns a
failure, and the intervals provably do not intersect, so the test fails.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path

import pytest

from jarvis.coding.agent_team import (
    BLOCKED,
    COMPLETED,
    FAILED,
    AgentTeam,
)


# ---------------------------------------------------------------------------
# helpers / fixtures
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


def _task(tid: str, *, depends_on=None, writes=None, goal="do the work") -> dict:
    return {"id": tid, "role": "worker", "goal": goal,
            "depends_on": depends_on or [], "writes": writes or []}


def _by_id(result: dict, tid: str) -> dict:
    return next(t for t in result["tasks"] if t["id"] == tid)


def _intervals_intersect(a: dict, b: dict) -> bool:
    """Whether two tasks' dispatch [start, finish] intervals genuinely overlap."""
    return (a["start"] is not None and a["finish"] is not None
            and b["start"] is not None and b["finish"] is not None
            and max(a["start"], b["start"]) < min(a["finish"], b["finish"]))


# ---------------------------------------------------------------------------
# (a) + (d): independent tasks overlap, each in its own distinct worktree
# ---------------------------------------------------------------------------


async def test_independent_tasks_overlap_in_time(repo: Path):
    """Two independent tasks run AT THE SAME TIME, in two different worktrees.

    The rendezvous makes the concurrency structural: neither worker proceeds
    until both are simultaneously inside. A serialized dispatcher would time out
    the rendezvous and fail -- so this cannot pass by accident.
    """
    active: set = set()
    both_in_flight = asyncio.Event()
    mu = asyncio.Lock()
    paths: dict = {}
    entry: dict = {}
    exit_: dict = {}

    async def worker(task: dict, path: str) -> dict:
        paths[task["id"]] = path
        entry[task["id"]] = time.monotonic()
        async with mu:
            active.add(task["id"])
            if len(active) >= 2:
                both_in_flight.set()
        try:
            await asyncio.wait_for(both_in_flight.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            exit_[task["id"]] = time.monotonic()
            return {"ok": False,
                    "error": "serialized: the peer task never ran concurrently"}
        # Both are in flight now; hold that state briefly so the intervals the
        # dispatcher records overlap unambiguously.
        (Path(path) / f"{task['id']}.txt").write_text("done\n", encoding="utf-8")
        await asyncio.sleep(0.05)
        exit_[task["id"]] = time.monotonic()
        return {"ok": True}

    result = await AgentTeam().run(
        repo,
        [_task("a", writes=["out_a.txt"]), _task("b", writes=["out_b.txt"])],
        worker=worker, max_concurrent=3)

    a, b = _by_id(result, "a"), _by_id(result, "b")

    # (a) genuine concurrency: the dispatcher's own intervals intersect.
    assert result["peak_concurrent"] >= 2, (
        f"peak_concurrent was {result['peak_concurrent']}; the two tasks did not "
        "hold a concurrency slot together")
    assert _intervals_intersect(a, b), (
        f"dispatcher intervals did not intersect: "
        f"a={a['start']}->{a['finish']} b={b['start']}->{b['finish']}")
    # The worker's own stamps confirm simultaneous execution independently of
    # the dispatcher's bookkeeping.
    assert entry["a"] < exit_["b"] and entry["b"] < exit_["a"], (
        f"worker-level intervals did not overlap: entry={entry} exit={exit_}")
    assert result["overlaps"], "the overlap report is empty despite concurrency"
    assert {t["state"] for t in result["tasks"]} == {COMPLETED}
    assert result["ok"] is True

    # (d) each task ran in its own, real, distinct worktree -- not the project,
    # not a shared checkout.
    assert set(paths) == {"a", "b"}
    assert len(set(paths.values())) == 2, f"tasks shared a worktree: {paths}"
    project = str(repo)
    for tid, path in paths.items():
        assert path != project, f"task {tid} ran in the project itself"
        assert Path(path).is_dir(), f"task {tid} worktree {path} is not a directory"
        assert not Path(path) == repo, tid
        # The project's own checkout was never written to.
    assert not (repo / "a.txt").exists() and not (repo / "b.txt").exists()


# ---------------------------------------------------------------------------
# (b): a dependent does not start before its dependency finishes
# ---------------------------------------------------------------------------


async def test_a_dependent_does_not_start_before_its_dependency_finishes(repo: Path):
    """``second`` depends on ``first``; it must begin only after ``first`` ends."""
    log: list = []

    async def worker(task: dict, path: str) -> dict:
        log.append((task["id"], "enter", time.monotonic()))
        await asyncio.sleep(0.15 if task["id"] == "first" else 0.02)
        log.append((task["id"], "exit", time.monotonic()))
        return {"ok": True}

    result = await AgentTeam().run(
        repo,
        [_task("first", writes=["first.txt"]),
         _task("second", depends_on=["first"], writes=["second.txt"])],
        worker=worker, max_concurrent=3)

    first, second = _by_id(result, "first"), _by_id(result, "second")
    assert first["state"] == COMPLETED and second["state"] == COMPLETED
    # Dispatcher bookkeeping: the dependent starts no earlier than the
    # dependency finished.
    assert second["start"] >= first["finish"], (
        f"dependent started at {second['start']} before dependency finished at "
        f"{first['finish']}")
    # Worker-level cross-check: second entered strictly after first exited.
    exit_first = next(t for tid, phase, t in log if tid == "first" and phase == "exit")
    enter_second = next(t for tid, phase, t in log if tid == "second" and phase == "enter")
    assert enter_second >= exit_first, (
        f"dependent entered at {enter_second} before dependency exited at {exit_first}")
    # Only ever one runnable task at a time, so no overlap.
    assert result["peak_concurrent"] == 1
    assert not _intervals_intersect(first, second)


# ---------------------------------------------------------------------------
# (c): a failed task blocks its dependents; they never run
# ---------------------------------------------------------------------------


async def test_a_failing_task_blocks_its_dependents_which_never_run(repo: Path):
    """A failed prerequisite marks every dependent BLOCKED and runs none of them."""
    ran: list = []

    async def worker(task: dict, path: str) -> dict:
        ran.append(task["id"])
        if task["id"] == "root":
            return {"ok": False, "error": "the compiler exploded"}
        return {"ok": True}

    result = await AgentTeam().run(
        repo,
        [_task("root", writes=["root.txt"]),
         _task("child", depends_on=["root"], writes=["child.txt"]),
         _task("grandchild", depends_on=["child"], writes=["grandchild.txt"])],
        worker=worker, max_concurrent=3)

    states = {t["id"]: t["state"] for t in result["tasks"]}
    assert states["root"] == FAILED, states
    assert states["child"] == BLOCKED, states
    # Blocking is transitive: a dependent of a blocked task is blocked too.
    assert states["grandchild"] == BLOCKED, states
    # The dependents were never dispatched to the worker.
    assert ran == ["root"], f"a blocked dependent ran: worker saw {ran}"
    child = _by_id(result, "child")
    assert child["start"] is None and child["diff"] == ""
    assert result["ok"] is False


# ---------------------------------------------------------------------------
# (e): the result collects each task's own diff
# ---------------------------------------------------------------------------


async def test_result_collects_each_tasks_own_diff(repo: Path):
    """Each task's ``git diff`` is read from ITS OWN worktree into the result."""
    async def worker(task: dict, path: str) -> dict:
        (Path(path) / f"{task['id']}_note.txt").write_text(
            f"content for {task['id']}\n", encoding="utf-8")
        return {"ok": True}

    result = await AgentTeam().run(
        repo,
        [_task("alpha", writes=["alpha_note.txt"]),
         _task("beta", writes=["beta_note.txt"])],
        worker=worker, max_concurrent=3)

    assert result["ok"] is True
    alpha, beta = _by_id(result, "alpha"), _by_id(result, "beta")
    for task in (alpha, beta):
        assert task["state"] == COMPLETED
        assert task["files_changed"] >= 1, task
        assert task["diff"], f"no diff collected for {task['id']}"
    # Each diff records ITS OWN file, not the other's: evidence is per worktree.
    assert "alpha_note.txt" in alpha["diff"] and "+content for alpha" in alpha["diff"]
    assert "beta_note.txt" in beta["diff"] and "+content for beta" in beta["diff"]
    assert "beta_note.txt" not in alpha["diff"]
    assert "alpha_note.txt" not in beta["diff"]
    # Isolation: the source repository was never written to.
    assert not (repo / "alpha_note.txt").exists()
    assert not (repo / "beta_note.txt").exists()
