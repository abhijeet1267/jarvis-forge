"""Integration of a finished team run, proven against real git repositories.

What is real here: every branch is a real branch in a throwaway git repository,
created through ``create_worktree`` and committed to with real git; the files
``plan_integration`` reports come from ``git diff --name-only``; and
``apply_integration`` performs a real ``git merge``. Nothing about git is
mocked -- the whole point of this module is to be safe against real git state.

The claims checked:

1. A dry run (``approve=False``) changes nothing -- same log, same status.
2. A dirty working tree is REFUSED, with the dirty paths named, and nothing is
   applied.
3. Two non-conflicting branches both merge, and the merged tree really contains
   both tasks' files.
4. Two tasks touching the SAME path are reported as a conflict and not merged.
5. A task whose branch has since been deleted is reported as skipped, not crashed.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from jarvis.coding.agent_team import COMPLETED, FAILED
from jarvis.coding.integration import (
    apply_integration,
    plan_integration,
    preview,
)
from jarvis.coding.worktrees import create_worktree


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
    _git(project, "config", "commit.gpgsign", "false")
    (project / "README.md").write_text("baseline\n", encoding="utf-8")
    _git(project, "add", "README.md")
    assert _git(project, "commit", "-qm", "baseline").returncode == 0
    return project


def _branch_with_changes(repo: Path, tmp_path: Path, name: str, files: dict) -> str:
    """Create a branch off main, commit ``files`` (path -> text), return branch.

    Uses a real worktree so the main checkout is never touched, exactly as a
    worker run does.
    """
    target = tmp_path / f"wt-{name}"
    wt = create_worktree(repo, commit="HEAD", target=target, branch=f"wt/{name}")
    for rel, text in files.items():
        dest = Path(wt.path) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    _git(Path(wt.path), "add", "-A")
    assert _git(Path(wt.path), "commit", "-qm", f"task {name}").returncode == 0
    return wt.branch


def _report(entries) -> dict:
    """A minimal AgentTeam-shaped report from (id, branch, state) triples."""
    tasks = []
    for tid, branch, state in entries:
        tasks.append({"id": tid, "state": state, "diff": "", "files_changed": 0,
                      "error": None, "branch": branch})
    return {"ok": True, "tasks": tasks}


def _tree_paths(repo: Path, ref: str = "HEAD") -> set:
    out = _git(repo, "ls-tree", "-r", "--name-only", ref).stdout
    return {line for line in out.splitlines() if line}


# ---------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------


def test_dry_run_changes_nothing(repo: Path, tmp_path: Path):
    branch = _branch_with_changes(repo, tmp_path, "a", {"a.txt": "from a\n"})
    report = _report([("t1", branch, COMPLETED)])

    head_before = _git(repo, "rev-parse", "HEAD").stdout.strip()
    log_before = _git(repo, "log", "--oneline").stdout
    status_before = _git(repo, "status", "--porcelain").stdout

    plan = plan_integration(repo, report)
    assert plan["ok"] is True
    result = apply_integration(repo, plan, approve=False)
    assert result["ok"] is True and result["dry_run"] is True
    assert result["applied"] == []

    assert _git(repo, "rev-parse", "HEAD").stdout.strip() == head_before
    assert _git(repo, "log", "--oneline").stdout == log_before
    assert _git(repo, "status", "--porcelain").stdout == status_before


def test_dirty_working_tree_is_refused_and_named(repo: Path, tmp_path: Path):
    branch = _branch_with_changes(repo, tmp_path, "a", {"a.txt": "from a\n"})
    report = _report([("t1", branch, COMPLETED)])
    plan = plan_integration(repo, report)

    (repo / "README.md").write_text("user edit\n", encoding="utf-8")
    (repo / "scratch.txt").write_text("untracked\n", encoding="utf-8")
    head_before = _git(repo, "rev-parse", "HEAD").stdout.strip()

    result = apply_integration(repo, plan, approve=True)

    assert result["ok"] is False
    assert result["applied"] == []
    assert set(result["dirty_files"]) == {"README.md", "scratch.txt"}
    assert "README.md" in result["error"] and "scratch.txt" in result["error"]
    # Nothing merged: HEAD unchanged and the merge target still absent.
    assert _git(repo, "rev-parse", "HEAD").stdout.strip() == head_before
    assert "a.txt" not in _tree_paths(repo)


def test_two_nonconflicting_branches_both_merge(repo: Path, tmp_path: Path):
    branch_a = _branch_with_changes(repo, tmp_path, "a", {"a.txt": "from a\n"})
    branch_b = _branch_with_changes(repo, tmp_path, "b", {"b.txt": "from b\n"})
    report = _report([("ta", branch_a, COMPLETED), ("tb", branch_b, COMPLETED)])

    plan = plan_integration(repo, report)
    assert plan["ok"] is True
    assert plan["blocked_reason"] == ""
    assert all(not s["conflicts"] for s in plan["steps"])

    result = apply_integration(repo, plan, approve=True)
    assert result["ok"] is True, result
    assert set(result["applied"]) == {branch_a, branch_b}

    # The merged tree really contains both tasks' files with their content.
    assert "a.txt" in _tree_paths(repo) and "b.txt" in _tree_paths(repo)
    assert (repo / "a.txt").read_text(encoding="utf-8") == "from a\n"
    assert (repo / "b.txt").read_text(encoding="utf-8") == "from b\n"


def test_same_file_in_two_tasks_is_a_conflict_not_merged(repo: Path, tmp_path: Path):
    branch_a = _branch_with_changes(repo, tmp_path, "a", {"shared.txt": "from a\n"})
    branch_b = _branch_with_changes(repo, tmp_path, "b", {"shared.txt": "from b\n"})
    report = _report([("ta", branch_a, COMPLETED), ("tb", branch_b, COMPLETED)])

    plan = plan_integration(repo, report)
    assert plan["ok"] is True
    flagged = [s for s in plan["steps"] if s["conflicts"]]
    assert {s["task_id"] for s in flagged} == {"ta", "tb"}
    assert plan["blocked_reason"] != ""

    # preview surfaces the same conflict without writing.
    head_before = _git(repo, "rev-parse", "HEAD").stdout.strip()
    view = preview(repo, report)
    assert any(e["conflicts"] for e in view["entries"])
    assert _git(repo, "rev-parse", "HEAD").stdout.strip() == head_before

    result = apply_integration(repo, plan, approve=True)
    assert result["ok"] is False
    assert result["applied"] == []  # neither conflicting branch was merged
    assert {s["task_id"] for s in result["skipped"]} == {"ta", "tb"}
    assert "shared.txt" not in _tree_paths(repo)


def test_deleted_branch_is_skipped_not_crashed(repo: Path, tmp_path: Path):
    branch_a = _branch_with_changes(repo, tmp_path, "a", {"a.txt": "from a\n"})
    branch_gone = _branch_with_changes(repo, tmp_path, "gone", {"gone.txt": "x\n"})
    report = _report([("ta", branch_a, COMPLETED), ("tgone", branch_gone, COMPLETED)])

    plan = plan_integration(repo, report)
    # Both branches still exist at plan time.
    assert {s["task_id"] for s in plan["steps"]} == {"ta", "tgone"}

    # Delete the branch the way a cleaned-up worktree run would. It is checked
    # out in its worktree, so remove that worktree first, then delete the ref.
    _git(repo, "worktree", "remove", "--force", str(tmp_path / "wt-gone"))
    assert _git(repo, "branch", "-D", branch_gone).returncode == 0
    assert _git(repo, "show-ref", "--verify", "--quiet",
                f"refs/heads/{branch_gone}").returncode != 0

    result = apply_integration(repo, plan, approve=True)

    assert result["applied"] == [branch_a]
    skipped_ids = {s["task_id"]: s["reason"] for s in result["skipped"]}
    assert "tgone" in skipped_ids
    assert "does not exist" in skipped_ids["tgone"]
    assert "a.txt" in _tree_paths(repo)
    assert "gone.txt" not in _tree_paths(repo)


def test_only_completed_tasks_are_planned(repo: Path, tmp_path: Path):
    branch_a = _branch_with_changes(repo, tmp_path, "a", {"a.txt": "from a\n"})
    report = _report([("ta", branch_a, COMPLETED), ("tb", "wt/nope", FAILED)])
    plan = plan_integration(repo, report)
    assert [s["task_id"] for s in plan["steps"]] == ["ta"]

def test_a_task_changing_an_undeclared_file_is_not_integrated(repo: Path, tmp_path: Path):
    """Final diff validation: a worker may only change its declared writes.

    The coder scopes the edit, but the diff is taken from git, so a shell-capable
    adapter could touch a file it did not own. Such a task must be refused before
    integration, not silently merged (measured defect, directive P0 §12).
    """
    branch = _branch_with_changes(repo, tmp_path, "sneaky",
                                  {"a.txt": "declared\n", "b.txt": "UNDECLARED\n"})
    report = {"ok": True, "tasks": [{
        "id": "t1", "state": COMPLETED, "diff": "", "files_changed": 2,
        "error": None, "branch": branch, "writes": ["a.txt"],
    }]}
    plan = plan_integration(repo, report)
    assert plan["ok"] is True
    step = plan["steps"][0]
    assert step.get("out_of_scope") == ["b.txt"], step

    result = apply_integration(repo, plan, approve=True)
    # The out-of-scope task is skipped, and b.txt never lands in the project.
    assert result["applied"] == []
    assert not (repo / "b.txt").exists(), "an undeclared file was integrated"


def test_a_task_within_its_declared_writes_integrates(repo: Path, tmp_path: Path):
    branch = _branch_with_changes(repo, tmp_path, "good", {"a.txt": "ok\n"})
    report = {"ok": True, "tasks": [{
        "id": "t1", "state": COMPLETED, "diff": "", "files_changed": 1,
        "error": None, "branch": branch, "writes": ["a.txt"],
    }]}
    plan = plan_integration(repo, report)
    assert plan["steps"][0].get("out_of_scope") is None
    result = apply_integration(repo, plan, approve=True)
    assert result["ok"] is True and (repo / "a.txt").read_text() == "ok\n"
