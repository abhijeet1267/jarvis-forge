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

class TestTheProductionPathUsesTheLocalCoder:
    """The disconnect this phase exists to fix.

    Measured 2026-11-30: `_default_worker` resolved only `agent_cli_path`, which
    returns the npx-cached Claude Code. That binary is reachable but not signed
    in, so every task reported BLOCKED -- while LocalCoder, which demonstrably
    generates real diffs, was never tried. A working code generator and a
    dispatcher that refused to work, coexisting because nothing connected them.
    """

    def test_the_default_worker_finds_and_fixes_a_real_bug(self):
        import asyncio, shutil, subprocess, tempfile
        from pathlib import Path

        import pytest

        from jarvis.coding.agent_team import AgentTeam
        from jarvis.tools.local_coder import LocalCoder

        available, detail = LocalCoder().available()
        if not available:
            pytest.skip(f"no local model: {detail}")

        project = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", str(project)], check=True)
        (project / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        subprocess.run(["git", "-C", str(project), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(project), "commit", "-qm", "base"], check=True)

        # worker=None is the REAL path; nothing is injected. A real local model
        # is stochastic: the same prompt can produce a correct fix or a bad one.
        # This is an integration test of the PRODUCTION PATH, so it retries a
        # bounded three times and only fails when the model never produces a
        # correct fix -- a genuine model-quality result, reported as such, not a
        # code defect and not converted into a skip while the model is present.
        import shutil as _sh
        task = None
        attempts = 0
        for attempt in range(3):
            attempts = attempt + 1
            proj = Path(tempfile.mkdtemp())
            _sh.copy(str(project / "calc.py"), str(proj / "calc.py"))
            subprocess.run(["git", "init", "-q", str(proj)], check=True)
            subprocess.run(["git", "-C", str(proj), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(proj), "commit", "-qm", "base"], check=True)
            report = asyncio.run(AgentTeam().run(proj, [{
                "id": "t1", "role": "backend",
                "goal": "Fix the bug in calc.py: add() subtracts instead of adding.",
                "depends_on": [], "writes": ["calc.py"],
            }], worker=None, timeout=240))
            task = report["tasks"][0]
            if task["state"] == "COMPLETED" and task["files_changed"]:
                project = proj
                break
        assert task is not None and task["state"] == "COMPLETED" and task["files_changed"], (
            f"the production path did not complete after {attempts} model attempt(s) — "
            f"model quality, not code: {task.get('error') if task else 'no task'}")

        # The fix lands in the WORKTREE, not the project: isolation is the
        # point, and the original must stay untouched. Reading the worktree is
        # what proves the change is real; reading the project would prove only
        # that isolation failed.
        diff = task.get("diff") or ""
        assert "a + b" in diff, f"the diff does not contain the fix:\n{diff}"
        assert "a - b" in (project / "calc.py").read_text(), (
            "the project directory was modified; isolation failed")


# ---------------------------------------------------------------------------
# 8. opt-in worktree cleanup
# ---------------------------------------------------------------------------

def test_cleanup_removes_a_worktree_only_after_its_branch_is_merged(repo):
    """cleanup=True tidies worktrees whose work is integrated, keeps the rest.

    A worker here makes an UNMERGED commit on its branch, so cleanup must keep
    that worktree (and its branch); a worker that changes nothing leaves a
    branch with no extra commits, which cleanup removes. This pins that cleanup
    can never throw away unmerged work.
    """
    from jarvis.coding.agent_team import AgentTeam
    from jarvis.coding.worktrees import list_worktrees

    async def worker(task, path):
        if task["id"] == "t1":
            (Path(path) / "out.txt").write_text("change\n", encoding="utf-8")
            _git(Path(path), "add", "out.txt")
            _git(Path(path), "-c", "user.email=t@t", "-c", "user.name=t",
                 "commit", "-qm", "t1 work")
        return {"ok": True}

    team = AgentTeam()
    result = asyncio.run(team.run(
        str(repo), [_task("t1"), _task("t2")],
        worker=worker, max_concurrent=1, cleanup=True))

    cleanup = result.get("cleanup") or {}
    removed = set(cleanup.get("removed") or [])
    kept = cleanup.get("kept") or {}
    # t1's branch holds an unmerged commit: it must be KEPT, not removed.
    assert "t1" not in removed, "cleanup removed a worktree with unmerged work"
    assert "t1" in kept, "unmerged work was neither removed nor reported kept"
    # t2 made no change: its worktree is clean to remove.
    assert "t2" in removed, "a no-change worktree was not cleaned up"
    # The surviving worktree is still registered with git: t1's branch was kept,
    # so its checkout must still exist. Branches are named wt/<project>-<hash>,
    # not by task id, so identify it by the task's own reported path.
    remaining_paths = {str(Path(w.get("path") or "")) for w in list_worktrees(str(repo))}
    t1_path = _by_id(result, "t1").get("path")
    assert t1_path and str(Path(t1_path)) in remaining_paths, (
        "t1's worktree was lost even though its branch is unmerged")

async def test_a_cancelled_run_still_cleans_up_what_it_created(repo: Path):
    """A cancelled or timed-out run used to leak every worktree and branch.

    Measured 2026-12-04: cleanup ran only after a successful ``gather``, and the
    ``CancelledError`` handler built its report and re-raised first. The fix runs
    the same safe cleanup on that path -- and this pins that it does not throw
    away a worker's unmerged commit.
    """
    from jarvis.coding.worktrees import list_worktrees

    started = asyncio.Event()

    async def worker(task: dict, path: str) -> dict:
        if task["id"] == "keeper":
            (Path(path) / "kept.txt").write_text("work\n", encoding="utf-8")
            _git(Path(path), "add", "kept.txt")
            _git(Path(path), "-c", "user.email=t@t", "-c", "user.name=t",
                 "commit", "-qm", "keeper work")
        started.set()
        await asyncio.sleep(5)
        return {"ok": True}

    team = AgentTeam()
    run_task = asyncio.ensure_future(
        team.run(repo, [_task("keeper"), _task("cleanup-me")],
                 worker=worker, max_concurrent=2, cleanup=True))
    await started.wait()
    # Give both workers a moment to reach the sleep before cancelling.
    await asyncio.sleep(0.2)
    run_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run_task

    cleanup = (team.last_result or {}).get("cleanup") or {}
    assert cleanup, "a cancelled run with cleanup=True left no cleanup report"
    removed = set(cleanup.get("removed") or [])
    kept = cleanup.get("kept") or {}
    # The unmerged commit is never discarded.
    assert "keeper" not in removed, "a cancelled run threw away unmerged work"
    assert "keeper" in kept, "the unmerged work was neither removed nor reported kept"
    # The no-change task has nothing to lose, so its worktree goes.
    assert "cleanup-me" in removed, "a cancelled run leaked a worktree it created"

    # The kept task's branch still exists in the repository -- the unmerged
    # commit is reachable there, which is the fact that matters. (Its reported
    # `path` is cleared when the dir is removed, so assert on the branch.)
    branch = _by_id(team.last_result, "keeper").get("branch")
    assert branch, "the kept task reports no branch"
    assert _git(repo, "rev-parse", "--verify", branch).returncode == 0, \
        "the kept branch was lost even though its commit is unmerged"
