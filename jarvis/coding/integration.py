"""Integrate a finished AgentTeam run back into the project, safely.

``jarvis.coding.agent_team`` runs each mission task in its own worktree on its
own branch, but nothing brings those branches together afterwards. This module
is that step, and its rules are structural rather than advisory:

* **Planning reads git, never the report's claims.** A task marked ``COMPLETED``
  is turned into a *branch* and the exact set of files that branch changed
  (``git diff --name-only`` against the fork point), not the ``diff`` text or
  ``files_changed`` count the report happens to carry.
* **Two branches touching the same path is a conflict to report.** Overlapping
  writers are a source-ownership problem for a human to resolve; the plan flags
  them and ``apply`` skips them, it never force-merges over one.
* **A dirty working tree is refused.** ``apply`` will not run against a checkout
  that already has uncommitted or untracked changes -- doing so would silently
  overwrite the user's work -- and it names every dirty path when it refuses.
* **The only write is a merge.** No force-push, no reset, no clean. A merge that
  conflicts is aborted back to the pre-merge state and reported, and the remaining
  branches are left untouched rather than forced.
* **A missing branch is skipped, not fatal.** A branch that has been deleted
  since the run is reported in ``skipped`` and the rest of the plan still runs.

The functions are synchronous: git operations are local and fast, and the
callers (tools, tests) can await a thread if they need to.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..logging_setup import get_logger
from .agent_team import COMPLETED
from .worktrees import list_worktrees

log = get_logger("coding.integration")

#: Local git calls; bounded so a hung index lock cannot wedge integration.
GIT_TIMEOUT_SECONDS = 30.0


class IntegrationError(Exception):
    """An integration step refused or failed, with a sentence saying why."""


def _git(root: Path, *args: str, timeout: float = GIT_TIMEOUT_SECONDS) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=timeout,
        )
    except FileNotFoundError as exc:  # git itself is not installed
        raise IntegrationError(f"git is not available: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise IntegrationError(f"git {' '.join(args)} timed out after {timeout}s") from exc


def _repo_root(project: Any) -> Path:
    """The repository top level for ``project``, or :class:`IntegrationError`."""
    path = Path(str(project)).expanduser()
    if not path.is_dir():
        raise IntegrationError(f"{path} is not a directory, so it cannot be a git repository.")
    completed = _git(path, "rev-parse", "--show-toplevel")
    if completed.returncode != 0 or not completed.stdout.strip():
        raise IntegrationError(f"{path} is not inside a git repository.")
    return Path(completed.stdout.strip()).resolve()


def _dirty_files(root: Path) -> List[str]:
    """Every path ``git status`` reports as modified, added, or untracked."""
    completed = _git(root, "status", "--porcelain")
    if completed.returncode != 0:
        raise IntegrationError(
            f"could not read the working tree status of {root}: "
            f"{(completed.stderr or completed.stdout).strip()}")
    paths: List[str] = []
    for line in completed.stdout.splitlines():
        if not line.strip():
            continue
        entry = line[3:]
        # A rename shows as "old -> new"; the destination is what matters.
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1]
        paths.append(entry.strip().strip('"'))
    return paths


def _branch_exists(root: Path, branch: str) -> bool:
    completed = _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
    return completed.returncode == 0


def _resolve_branch(root: Path, task: Dict[str, Any]) -> Optional[str]:
    """The branch a task ran on, from its own metadata, then from a worktree path.

    The report has no branch field, so a caller attaches ``branch`` (or a
    ``path``/``worktree`` to a live worktree) per task. Returns ``None`` when
    neither can be resolved -- the task is then reported, never guessed.
    """
    branch = task.get("branch")
    if isinstance(branch, str) and branch.strip():
        return branch.strip()

    raw_path = task.get("path") or task.get("worktree")
    if not raw_path:
        return None
    target = Path(str(raw_path)).expanduser().resolve()
    try:
        entries = list_worktrees(root)
    except Exception:  # noqa: BLE001 - resolution is best-effort, never fatal here
        return None
    for entry in entries:
        try:
            if Path(entry["path"]).resolve() == target:
                return entry.get("branch") or None
        except OSError:
            continue
    return None


def _changed_files(root: Path, branch: str) -> Tuple[bool, List[str]]:
    """(branch_exists, files) changed on ``branch`` since its fork from HEAD.

    Files come from git, not the report: the diff is taken against the merge
    base of ``HEAD`` and ``branch`` so changes inherited from HEAD are excluded.
    """
    if not _branch_exists(root, branch):
        return False, []
    base = _git(root, "merge-base", "HEAD", branch)
    if base.returncode != 0 or not base.stdout.strip():
        # Unrelated histories: fall back to a three-dot diff against HEAD.
        diff = _git(root, "diff", "--name-only", f"HEAD...{branch}")
    else:
        diff = _git(root, "diff", "--name-only", base.stdout.strip(), branch)
    if diff.returncode != 0:
        return True, []
    files = [line.strip() for line in diff.stdout.splitlines() if line.strip()]
    return True, files


def _under_declared(changed: str, declared: set) -> bool:
    """Whether ``changed`` is a directory-descendant of a declared directory.

    A declared write of ``pkg/`` should permit ``pkg/mod.py``; a declared file
    ``pkg/a.py`` permits only itself. This lets a task declare a directory it
    owns without listing every file the model may add under it.
    """
    for d in declared:
        base = d.rstrip("/")
        if base and changed.startswith(base + "/"):
            return True
    return False


def _current_head(root: Path) -> str:
    completed = _git(root, "rev-parse", "HEAD")
    return completed.stdout.strip() if completed.returncode == 0 else ""


def plan_integration(project: Any, report: Dict[str, Any]) -> Dict[str, Any]:
    """Work out which completed tasks can be merged, and which collide.

    Returns ``{"ok", "steps": [{task_id, branch, files, conflicts}],
    "blocked_reason"}``. A step is ``conflicts``-flagged when another step also
    touches one of its paths; the plan never resolves such a collision itself.
    A completed task whose branch is gone is still listed (with empty ``files``)
    so ``apply`` can report it as skipped instead of silently dropping it.
    """
    try:
        root = _repo_root(project)
    except IntegrationError as exc:
        return {"ok": False, "steps": [], "blocked_reason": str(exc)}

    tasks = report.get("tasks") if isinstance(report, dict) else None
    if not isinstance(tasks, list):
        return {"ok": False, "steps": [],
                "blocked_reason": "the report has no 'tasks' list to integrate."}

    steps: List[Dict[str, Any]] = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        if task.get("state") != COMPLETED:
            continue
        branch = _resolve_branch(root, task)
        if branch is None:
            continue  # cannot integrate what we cannot locate
        exists, files = _changed_files(root, branch)
        if exists and not files:
            continue  # completed but produced no changes: nothing to merge
        # Final ownership check: a task may only change the files it DECLARED in
        # `writes`. The coder scopes the edit, but the diff is taken from git, so
        # a worker adapter that bypassed the coder (a shell-capable CLI agent)
        # could still touch something else. Refuse such a task before integration
        # rather than let an out-of-scope change land. An empty declaration means
        # the old behaviour (no ownership claim) and is left as-is.
        declared = {str(w).strip() for w in (task.get("writes") or []) if str(w).strip()}
        out_of_scope = sorted(
            f for f in files
            if declared and f not in declared and not _under_declared(f, declared))
        if out_of_scope:
            steps.append({
                "task_id": str(task.get("id")),
                "branch": branch,
                "files": files,
                "conflicts": [],
                "out_of_scope": out_of_scope,
                "worktree": str(task.get("path") or task.get("worktree") or ""),
            })
            continue
        steps.append({
            "task_id": str(task.get("id")),
            "branch": branch,
            "files": files,
            "conflicts": [],
            "worktree": str(task.get("path") or task.get("worktree") or ""),
        })

    # Path -> the tasks that touch it. Two owners of one path is a conflict.
    owners: Dict[str, List[str]] = {}
    for step in steps:
        for path in step["files"]:
            owners.setdefault(path, []).append(step["task_id"])
    for step in steps:
        for path in step["files"]:
            others = [tid for tid in owners[path] if tid != step["task_id"]]
            if others:
                step["conflicts"].append({"path": path, "tasks": others})

    blocked = ""
    if any(step["conflicts"] for step in steps):
        blocked = ("some tasks touch the same paths; those steps are flagged as "
                   "conflicts and will not be applied automatically.")
    return {"ok": True, "steps": steps, "blocked_reason": blocked}


def preview(project: Any, report: Dict[str, Any]) -> Dict[str, Any]:
    """What integration WOULD change: per-task branch and files, nothing written.

    A read-only view of :func:`plan_integration`'s steps.
    """
    plan = plan_integration(project, report)
    entries = [
        {"task_id": step["task_id"], "branch": step["branch"],
         "files": list(step["files"]), "conflicts": list(step["conflicts"]),
         "out_of_scope": list(step.get("out_of_scope") or [])}
        for step in plan.get("steps", [])
    ]
    return {"ok": plan["ok"], "entries": entries,
            "blocked_reason": plan.get("blocked_reason", "")}


def apply_integration(project: Any, plan: Dict[str, Any], *,
                      approve: bool = False) -> Dict[str, Any]:
    """Merge the plan's branches into the current branch, if approved.

    ``approve=False`` is a dry run: the plan is returned and nothing is touched.
    With ``approve=True`` the working tree must be clean (else the call is
    refused and the dirty paths are named); each non-conflicting branch is
    merged in order, stopping at the first merge conflict -- which is aborted
    back to the pre-merge state and reported, never forced.
    """
    if not isinstance(plan, dict) or not plan.get("ok"):
        reason = (plan.get("blocked_reason") if isinstance(plan, dict) else None) \
            or "there is no valid plan to apply."
        return {"ok": False, "applied": [], "skipped": [], "error": reason,
                "dry_run": not approve, "plan": plan}

    if not approve:
        would = [{"task_id": s["task_id"], "branch": s["branch"], "files": list(s["files"])}
                 for s in plan.get("steps", []) if not s.get("conflicts")]
        return {"ok": True, "dry_run": True, "plan": plan,
                "applied": [], "skipped": [], "error": None, "would_apply": would}

    try:
        root = _repo_root(project)
    except IntegrationError as exc:
        return {"ok": False, "applied": [], "skipped": [], "error": str(exc),
                "dry_run": False}

    dirty = _dirty_files(root)
    if dirty:
        return {
            "ok": False, "applied": [], "skipped": [], "dry_run": False,
            "dirty_files": dirty,
            "error": ("refusing to integrate: the working tree has uncommitted changes "
                      f"that would be overwritten: {', '.join(dirty)}"),
        }

    applied: List[str] = []
    skipped: List[Dict[str, str]] = []
    error: Optional[str] = None
    conflict_blocked = False
    stop = False

    for step in plan.get("steps", []):
        task_id = step["task_id"]
        branch = step["branch"]

        if stop:
            skipped.append({"task_id": task_id,
                            "reason": "not attempted after an earlier merge conflict"})
            continue

        if step.get("out_of_scope"):
            skipped.append({"task_id": task_id,
                            "reason": "changed files outside its declared writes: "
                                      + ", ".join(step["out_of_scope"])})
            continue

        if step.get("conflicts"):
            paths = ", ".join(c["path"] for c in step["conflicts"])
            skipped.append({"task_id": task_id,
                            "reason": f"conflicts with another task on: {paths}"})
            conflict_blocked = True
            continue

        if not _branch_exists(root, branch):
            skipped.append({"task_id": task_id,
                            "reason": f"branch {branch!r} does not exist"})
            continue

        merged = _git(root, "merge", "--no-ff", "--no-edit", branch)
        if merged.returncode != 0:
            detail = (merged.stderr or merged.stdout).strip()
            _git(root, "merge", "--abort")  # restore the pre-merge state
            skipped.append({"task_id": task_id,
                            "reason": f"merge of {branch!r} conflicted: {detail}"})
            error = f"merge of {branch!r} conflicted; aborted and stopped: {detail}"
            stop = True
            conflict_blocked = True
            continue

        applied.append(branch)
        # The branch is now merged into the project. Remove its worktree here,
        # where the merge has actually happened: AgentTeam cleans up BEFORE this
        # runs, so at that moment no branch is merged yet and every productive
        # worktree is "kept" -- the documented cleanup never occurred (measured
        # 2026-12-04). `remove_worktree` is branch-safe (keeps an unmerged branch),
        # so a no-op here is harmless; a failure never fails the integration.
        wt = step.get("worktree")
        if wt:
            try:
                from .worktrees import remove_worktree
                remove_worktree(root, wt)
            except Exception:  # noqa: BLE001 - cleanup is best-effort
                pass

    ok = error is None and not conflict_blocked
    if ok is False and error is None:
        error = "some tasks were skipped because they conflict; resolve them by hand."

    log.info("integration applied", extra_fields={
        "project": str(root), "applied": len(applied),
        "skipped": len(skipped), "ok": ok})
    return {"ok": ok, "applied": applied, "skipped": skipped,
            "error": error, "dry_run": False}