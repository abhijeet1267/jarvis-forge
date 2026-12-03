"""Git worktree isolation for coding-agent runs.

A coding agent pointed at the user's checkout edits the user's checkout: their
uncommitted work is in the blast radius. A git worktree gives the same baseline
commit a second, independent working directory on its own branch, so an agent
can be run (and its diff reviewed) without the source tree being touched at all.

The rules here are structural, not advisory:

* **The project must be a git repository.** ``git worktree add`` refuses
  otherwise, and so does this module, with a sentence that says why.
* **The target must not exist.** measured: ``git worktree add`` happily creates
  a worktree *inside* an existing empty directory and refuses a non-empty one,
  so "already exists" is checked here for both -- one predictable rule beats
  two git behaviours.
* **The baseline is resolved to a commit SHA first.** A branch name is a moving
  target; an agent that starts from "main" today and "main" tomorrow is not
  isolated from the user's other work.
* **Removal is safe by default.** ``git worktree remove`` refuses a dirty
  worktree (measured: ``fatal: ... contains modified or untracked files``) and
  so does this module unless ``force`` is passed; the branch is then deleted
  with ``git branch -d``, never ``-D``, so commits that exist nowhere else are
  kept and the refusal is reported rather than hidden.
* **The source repository's working tree is never written to.** Only
  ``git worktree`` subcommands run there; no checkout, reset or clean.

Every function is synchronous: git worktree operations are local and fast, and
the callers (tools, tests) are either synchronous or can await a thread.
"""

from __future__ import annotations

import re
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..logging_setup import get_logger

log = get_logger("coding.worktrees")

#: Local git calls; bounded so a hung index lock cannot wedge a request.
GIT_TIMEOUT_SECONDS = 30.0

#: Branches created here carry this prefix; ``remove_worktree`` only deletes a
#: branch it recognises as its own, and only with the safe ``-d`` form.
BRANCH_PREFIX = "wt/"

_SLUG_RE = re.compile(r"[^a-z0-9]+")


class WorktreeError(Exception):
    """A worktree operation refused or failed, with a sentence saying why."""


def _git(root: Path, *args: str, timeout: float = GIT_TIMEOUT_SECONDS) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=timeout,
        )
    except FileNotFoundError as exc:  # git itself is not installed
        raise WorktreeError(f"git is not available: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError(f"git {' '.join(args)} timed out after {timeout}s") from exc


def _repo_root(project: Any) -> Path:
    """The repository top level for ``project``, or ``WorktreeError``."""
    path = Path(str(project)).expanduser()
    if not path.is_dir():
        raise WorktreeError(f"{path} is not a directory, so it cannot be a git repository.")
    completed = _git(path, "rev-parse", "--show-toplevel")
    if completed.returncode != 0 or not completed.stdout.strip():
        raise WorktreeError(
            f"{path} is not inside a git repository, so a worktree cannot be created from it."
        )
    return Path(completed.stdout.strip()).resolve()


def _slug(text: str, limit: int = 32) -> str:
    slug = _SLUG_RE.sub("-", text.lower()).strip("-")
    return (slug or "repo")[:limit].strip("-") or "repo"


def _branch_exists(root: Path, branch: str) -> bool:
    completed = _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
    return completed.returncode == 0


def _delete_branch(root: Path, branch: str, *, force: bool) -> tuple[bool, str]:
    """(deleted, why not). ``-d`` unless forced: unmerged commits are kept."""
    completed = _git(root, "branch", "-D" if force else "-d", branch)
    if completed.returncode != 0:
        return False, (completed.stderr or completed.stdout).strip()
    return True, ""


@dataclass(frozen=True)
class Worktree:
    """A worktree created by :func:`create_worktree`."""

    project: str
    path: str
    branch: str
    commit: str

    def as_dict(self) -> Dict[str, str]:
        return {"project": self.project, "path": self.path,
                "branch": self.branch, "commit": self.commit}


def create_worktree(
    project: Any,
    *,
    commit: str = "HEAD",
    target: Any = None,
    branch: Optional[str] = None,
) -> Worktree:
    """Create a worktree of ``project`` at an exact commit on a new branch.

    ``commit`` may be any revision git can resolve (a SHA, ``HEAD``,
    ``origin/main``); it is resolved to a full SHA *before* the branch is
    created, so the worktree is pinned to that object. ``target`` defaults to a
    sibling of the repository; it must not exist. The source repository's
    working tree is not modified in any way.
    """
    root = _repo_root(project)

    resolved = _git(root, "rev-parse", "--verify", f"{commit}^{{commit}}")
    if resolved.returncode != 0 or not resolved.stdout.strip():
        raise WorktreeError(f"{commit!r} is not a commit in {root}.")
    sha = resolved.stdout.strip()

    name = branch or f"{BRANCH_PREFIX}{_slug(Path(root).name)}-{uuid.uuid4().hex[:8]}"
    check = _git(root, "check-ref-format", "--branch", name)
    if check.returncode != 0:
        raise WorktreeError(f"{name!r} is not a valid branch name.")
    if _branch_exists(root, name):
        raise WorktreeError(f"Branch {name!r} already exists in {root}.")

    destination = (Path(str(target)).expanduser() if target is not None
                   else root.parent / f"{root.name}-wt-{name.rsplit('/', 1)[-1]}")
    if not destination.is_absolute():
        destination = (Path.cwd() / destination)
    destination = destination.resolve()
    if destination.exists():
        raise WorktreeError(
            f"{destination} already exists, so this tool will not create a worktree there."
        )
    if destination == root:
        raise WorktreeError(f"{destination} is the repository itself, not a new worktree.")
    if root in destination.parents:
        raise WorktreeError(
            f"{destination} is inside the repository {root}; a worktree must live "
            "outside it so it cannot be mistaken for source.")
    if root.is_relative_to(destination):
        raise WorktreeError(f"{destination} contains the repository {root}.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    added = _git(root, "worktree", "add", "-b", name, str(destination), sha)
    if added.returncode != 0:
        # measured: a failed `worktree add` leaves the new branch ref behind.
        # Remove exactly the branch this call created so a failure is clean.
        if _branch_exists(root, name):
            _delete_branch(root, name, force=True)
        detail = (added.stderr or added.stdout).strip()
        raise WorktreeError(f"git worktree add failed: {detail}")
    if not destination.is_dir():
        raise WorktreeError(f"git reported success but {destination} is not a directory.")

    log.info("worktree created", extra_fields={
        "project": str(root), "path": str(destination), "branch": name, "commit": sha})
    return Worktree(project=str(root), path=str(destination), branch=name, commit=sha)


def list_worktrees(project: Any) -> List[Dict[str, Any]]:
    """Every worktree git knows for ``project``, main working tree first.

    Uses ``git worktree list --porcelain`` so paths and branch refs are read
    from git rather than guessed from directory names.
    """
    root = _repo_root(project)
    completed = _git(root, "worktree", "list", "--porcelain")
    if completed.returncode != 0:
        raise WorktreeError((completed.stderr or "git worktree list failed").strip())

    entries: List[Dict[str, Any]] = []
    current: Dict[str, Any] = {}
    for line in completed.stdout.splitlines() + [""]:
        if not line.strip():
            if current:
                entries.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            current["path"] = value
        elif key == "HEAD":
            current["head"] = value
        elif key == "branch":
            ref = value.strip()
            current["branch"] = (ref[len("refs/heads/"):]
                                 if ref.startswith("refs/heads/") else ref)
        elif key == "detached":
            current["detached"] = True
    for index, entry in enumerate(entries):
        entry.setdefault("branch", "")
        entry.setdefault("detached", False)
        entry["is_main"] = index == 0
    return entries


def remove_worktree(project: Any, path: Any, *, force: bool = False) -> Dict[str, Any]:
    """Remove one worktree of ``project`` safely.

    Refuses a path that is not a worktree of this repository, refuses the main
    working tree, and (unless ``force``) lets ``git worktree remove`` refuse a
    dirty worktree so uncommitted agent output is not destroyed silently.

    The branch is deleted only when it carries this module's prefix, and with
    ``git branch -d``: a branch holding commits that are not merged anywhere
    else is kept and the refusal is reported in ``note``.
    """
    root = _repo_root(project)
    destination = Path(str(path)).expanduser().resolve()

    entries = list_worktrees(root)
    match = next((e for e in entries if Path(e["path"]).resolve() == destination), None)
    if match is None:
        raise WorktreeError(f"{destination} is not a worktree of {root}.")
    if match.get("is_main"):
        raise WorktreeError(f"{destination} is the main working tree of {root}; it cannot be removed.")

    args = ["worktree", "remove"]
    if force:
        args.append("--force")

    branch = match.get("branch") or ""
    # Check mergeability BEFORE removing the worktree. `git branch -d` refuses
    # an unmerged branch, but it runs after the worktree is already gone -- so a
    # task with unmerged commits would lose its checkout and strand its branch.
    # Cleanup must never do that, so an unmerged, prefixed branch blocks the
    # removal entirely (the worktree is kept and the reason reported).
    unmerged: Optional[str] = None
    if branch and branch.startswith(BRANCH_PREFIX) and not force:
        merged = _git(root, "branch", "--merged", "HEAD")
        # `git branch` prefixes: `* ` current, `+ ` checked out in another
        # worktree, `  ` otherwise. All three must be stripped or a branch that
        # IS merged reads as unmerged just because a worktree holds it.
        merged_names = {line.strip().lstrip("*+").strip()
                        for line in (merged.stdout or "").splitlines() if line.strip()}
        if branch not in merged_names:
            unmerged = (f"branch {branch!r} holds commits not merged into HEAD; "
                        "the worktree is kept so that work is not lost")

    if unmerged is not None:
        _git(root, "worktree", "prune")
        return {"removed": "", "project": str(root), "branch": branch,
                "branch_deleted": False, "note": unmerged, "kept": True,
                "path": str(destination)}

    removed = _git(root, *args, str(destination))
    if removed.returncode != 0:
        raise WorktreeError(
            f"git worktree remove refused {destination}: "
            f"{(removed.stderr or removed.stdout).strip()}"
        )

    branch_deleted = False
    note = ""
    if branch and branch.startswith(BRANCH_PREFIX):
        branch_deleted, why = _delete_branch(root, branch, force=force)
        if not branch_deleted:
            note = f"branch {branch!r} kept: {why}"
    elif branch:
        note = f"branch {branch!r} left in place (not created by this tool)."
    _git(root, "worktree", "prune")  # drop the now-stale administrative entry

    log.info("worktree removed", extra_fields={
        "project": str(root), "path": str(destination),
        "branch": branch, "branch_deleted": branch_deleted})
    return {"removed": str(destination), "project": str(root), "branch": branch,
            "branch_deleted": branch_deleted, "note": note}