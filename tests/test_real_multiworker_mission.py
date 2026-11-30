"""A GENUINE multi-worker mission, run by two REAL local models at once.

Earlier rounds of this project proved ``AgentTeam``'s overlap only with a fake
worker: an injected ``asyncio.sleep`` caller. That shows the dispatcher *can*
schedule two tasks at once; it does not show that two real coding workers, each
calling a real local model, ever hold a slot simultaneously.

This module uses no injected worker. ``worker=None`` routes every task through
``jarvis.coding.agent_team._default_worker``, which now reaches the real local
model adapter (``jarvis.tools.local_coder.LocalCoder`` -> LM Studio on
``127.0.0.1:1234``). Two independent tasks each fix a real bug in a real file in
their own git worktree, and the assertions read the *actual* run report -- the
measured ``time.monotonic`` intervals, the real ``git diff`` from each worktree,
and the untouched original project.

Measured 2026-11-30: LM Studio serves concurrent inference -- two chat requests
that each take ~0.8s finish in ~0.8s wall, not ~1.6s -- so overlap is possible;
this test proves it happens *through the dispatcher*, not just at the server.

What is asserted, from the report only:

1. ``peak_concurrent >= 2``.
2. The two tasks' ``[start, finish]`` intervals genuinely intersect:
   ``max(a.start, b.start) < min(a.finish, b.finish)`` -- printed as real numbers.
3. Each task is ``COMPLETED`` and its worktree diff contains its real fix.
4. The ORIGINAL project files are unchanged (worktree isolation held).
5. A third task that depends on both starts only after both have finished.

If no local model can run, the test is SKIPPED with the real reason (recorded
by the dispatcher as ``BLOCKED``), never faked into a pass.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from jarvis.coding.agent_team import BLOCKED, COMPLETED, AgentTeam
from jarvis.tools.local_coder import LocalCoder

# Real model calls, two of them concurrent plus a dependent third: a few
# seconds each. The dispatcher's own ``timeout`` is per-task; this generous
# value only bites if the model server wedges.
MODEL_TIMEOUT = 240.0

# --- the two bugs, exactly as written into the disposable repo -------------

MATHX_BUGGY = "def add(a, b):\n    return a - b\n"
STRX_BUGGY = "def reverse(s):\n    return s\n"

# What a correct fix must contain (a substring the diff's added line carries).
MATHX_FIX_TOKEN = "a + b"
STRX_FIX_TOKEN = "s[::-1]"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=60)


def _make_repo(tmp_path: Path) -> Path:
    """A throwaway git repo with two buggy modules, committed as the baseline."""
    project = tmp_path / "project"
    project.mkdir()
    assert _git(project, "init", "-q", "-b", "main").returncode == 0
    _git(project, "config", "user.email", "mission@example.invalid")
    _git(project, "config", "user.name", "Vantage Mission")
    (project / "mathx.py").write_text(MATHX_BUGGY, encoding="utf-8")
    (project / "strx.py").write_text(STRX_BUGGY, encoding="utf-8")
    assert _git(project, "add", "-A").returncode == 0
    assert _git(project, "commit", "-qm", "baseline: two modules, one bug each").returncode == 0
    return project


def _by_id(result: dict, tid: str) -> dict:
    return next(t for t in result["tasks"] if t["id"] == tid)


def _task(tid: str, *, goal: str, writes: list, depends_on=None) -> dict:
    return {"id": tid, "role": "worker", "goal": goal,
            "depends_on": depends_on or [], "writes": writes}


def test_two_real_local_models_fix_two_bugs_concurrently(tmp_path: Path):
    available, detail = LocalCoder().available()
    if not available:
        pytest.skip(f"no local coding model is reachable, so the mission cannot run: {detail}")

    project = _make_repo(tmp_path)
    # Snapshot the originals; isolation means these must be byte-identical after.
    original_mathx = (project / "mathx.py").read_text(encoding="utf-8")
    original_strx = (project / "strx.py").read_text(encoding="utf-8")

    tasks = [
        _task("fix_math", writes=["mathx.py"],
              goal="Fix the bug in mathx.py: add() subtracts instead of adding. "
                   "It must return a + b."),
        _task("fix_str", writes=["strx.py"],
              goal="Fix the bug in strx.py: reverse() returns the same string "
                   "unchanged. It must return the reversed string."),
        # Depends on BOTH, so its start must follow both finishes.
        _task("combine", depends_on=["fix_math", "fix_str"], writes=["summary.txt"],
              goal="Write a one-line summary.txt noting that mathx.add and "
                   "strx.reverse were both fixed."),
    ]

    result = _run_mission(project, tasks)

    # --- the report is real --------------------------------------------------
    states = {t["id"]: t["state"] for t in result["tasks"]}
    if states["fix_math"] == BLOCKED or states["fix_str"] == BLOCKED:
        reason = _by_id(result, "fix_math")["error"] or _by_id(result, "fix_str")["error"]
        pytest.skip(f"the dispatcher reported the model BLOCKED: {reason}")

    a = _by_id(result, "fix_math")
    b = _by_id(result, "fix_str")

    # (1) two workers held a slot at once.
    print(f"\npeak_concurrent = {result['peak_concurrent']}")
    print(f"reported overlaps = {result['overlaps']}")
    assert result["peak_concurrent"] >= 2, (
        f"peak_concurrent was {result['peak_concurrent']}, not >= 2")

    # (2) the two independent tasks genuinely overlapped, proven by the numbers.
    assert a["start"] is not None and b["start"] is not None, "a task never started"
    lo = max(a["start"], b["start"])
    hi = min(a["finish"], b["finish"])
    print(f"math interval = [{a['start']:.3f}, {a['finish']:.3f}] "
          f"({a['finish'] - a['start']:.3f}s)")
    print(f"str  interval = [{b['start']:.3f}, {b['finish']:.3f}] "
          f"({b['finish'] - b['start']:.3f}s)")
    print(f"overlap lo={lo:.3f} hi={hi:.3f} => {'<' if lo < hi else '>='} "
          f"overlap={'YES' if lo < hi else 'NO'} ({hi - lo:.3f}s shared)")
    assert lo < hi, (
        f"the two tasks did not overlap: math=[{a['start']:.3f},{a['finish']:.3f}] "
        f"str=[{b['start']:.3f},{b['finish']:.3f}]")

    # (3) each task completed and its worktree diff carries its real fix.
    assert a["state"] == COMPLETED, f"fix_math did not complete: {a['error']}"
    assert b["state"] == COMPLETED, f"fix_str did not complete: {b['error']}"
    print(f"\nmath diff:\n{a['diff']}")
    print(f"str diff:\n{b['diff']}")
    assert MATHX_FIX_TOKEN in a["diff"], (
        f"mathx fix missing from diff (wanted {MATHX_FIX_TOKEN!r}):\n{a['diff']}")
    assert STRX_FIX_TOKEN in b["diff"], (
        f"strx fix missing from diff (wanted {STRX_FIX_TOKEN!r}):\n{b['diff']}")
    assert a["files_changed"] >= 1 and b["files_changed"] >= 1

    # (4) the original project was NOT modified: worktrees isolate the edits.
    assert (project / "mathx.py").read_text(encoding="utf-8") == original_mathx, (
        "the project's mathx.py changed; worktree isolation failed")
    assert (project / "strx.py").read_text(encoding="utf-8") == original_strx, (
        "the project's strx.py changed; worktree isolation failed")

    # (5) the dependent task began only after BOTH independent tasks finished.
    c = _by_id(result, "combine")
    print(f"\ncombine start = {c['start']}, "
          f"max(fix finishes) = {max(a['finish'], b['finish']):.3f}, "
          f"state = {c['state']}")
    if c["start"] is not None:
        assert c["start"] >= max(a["finish"], b["finish"]), (
            f"combine started at {c['start']:.3f} before both prerequisites "
            f"finished (max finish {max(a['finish'], b['finish']):.3f})")
    # The dependency ordering is what the dispatcher must honour regardless of
    # whether the third model call itself succeeded.
    assert c["start"] is None or c["start"] >= max(a["finish"], b["finish"])


def _run_mission(project: Path, tasks: list) -> dict:
    """Run the mission through the real dispatcher (no injected worker)."""
    import asyncio
    return asyncio.run(
        AgentTeam().run(project, tasks, worker=None, max_concurrent=2,
                        timeout=MODEL_TIMEOUT))