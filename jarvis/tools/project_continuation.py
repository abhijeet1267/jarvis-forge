"""Project continuation: pick up an open project exactly where it stopped.

Answers the questions a person actually asks when returning to work -- "what
did we do last time", "what changed", "continue this project" -- from the one
place that holds live project state: the open-workspace registry plus the
workspace's real git history.

Read-only by construction. Every git query is a fixed argv through
:func:`tools.base.run_command` -- no shell, and no user string reaches the
process table. A workspace whose folder has vanished is *reported* as
``available: false`` rather than raising: a registry entry can outlive its
directory (deleted, unmounted, drive ejected), and a status question must not
crash on that.
"""

from __future__ import annotations

import os
import shutil
from typing import Any, List, Tuple

from ..core.models import RiskLevel, ToolSpec
from .base import ToolContext, fail, ok, run_command

TOOL = "project_continuation"


async def _git(root: str, *args: str) -> Tuple[int, str]:
    """Best-effort read-only git query; ``(1, "")`` when it cannot run.

    Same guard as ``laptop_center._git_status``: ``git -C <gone> cwd=<gone>``
    cannot even spawn, so bail before spending a process -- and never let a
    best-effort read crash its caller.
    """
    if not root or not os.path.isdir(root) or not shutil.which("git"):
        return 1, ""
    code, out, _err = await run_command(["git", "-C", root, *args], timeout=8, cwd=root)
    return code, out


def _porcelain_path(line: str) -> str:
    """The path out of one ``git status --porcelain`` line (``XY path``).

    ``run_command`` strips the whole stdout, which eats the leading space of
    the *first* line (``" M a.txt"`` -> ``"M a.txt"``), so a fixed 3-character
    slice turns ``a.txt`` into ``.txt``. The status is at most two characters
    followed by one separator space; find that separator at index 2, then 1.
    """
    if len(line) > 3 and line[2] == " ":
        path = line[3:]
    elif len(line) > 2 and line[1] == " ":
        path = line[2:]
    else:
        path = line.strip()
    path = path.strip()
    if " -> " in path:  # rename/copy entries are "old -> new"
        path = path.split(" -> ", 1)[1].strip()
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        path = path[1:-1]
    return path


async def project_continuation(ctx: ToolContext, project: str = "") -> Any:
    """Answer "what did we do last time / what changed / continue this project".

    ``project`` is a workspace id or display name. Empty means "the project
    that is open", accepted only when exactly one workspace is open; zero or
    several is answered with a failure naming what to open.
    """
    from ..coding.workspace import get_workspace_registry

    registry = get_workspace_registry()
    ref = (project or "").strip()
    if ref:
        workspace = registry.resolve(ref)
        if workspace is None:
            return fail(
                TOOL,
                f"No open project named {ref!r}. Open it first with the Coding Agent.",
                device=ctx.device_id,
            )
    else:
        open_workspaces = registry.all()
        if not open_workspaces:
            return fail(
                TOOL,
                "No project is open, so there is nothing to continue. Open one with the Coding Agent first.",
                device=ctx.device_id,
            )
        if len(open_workspaces) > 1:
            names = ", ".join(sorted(ws.display for ws in open_workspaces))
            return fail(
                TOOL,
                f"More than one project is open ({names}). Tell me which one to continue.",
                device=ctx.device_id,
            )
        workspace = open_workspaces[0]

    root = str(workspace.root) if workspace.root is not None else ""
    display = workspace.display

    # A registry entry can outlive its directory. Report it plainly instead of
    # inspecting a path that is gone -- and never raise.
    if not root or not os.path.isdir(root):
        return ok(
            TOOL,
            f"{display}: the project folder no longer exists ({root or 'unknown path'}). "
            "Re-open the folder to continue.",
            device=ctx.device_id,
            workspace_id=workspace.workspace_id,
            project=display,
            root=root,
            available=False,
            is_git_repo=False,
            recent_commits=[],
            changed_count=0,
            changed_files=[],
            next_step="Re-open the project folder with the Coding Agent; it is not on disk.",
        )

    git_installed = bool(shutil.which("git"))
    # `status` succeeds in a repo even before the first commit, so it is the
    # git-ness probe; `log` then fails (code 128) on an empty history, which
    # leaves `recent_commits` empty rather than treating that as an error.
    status_code, status_out = await _git(root, "status", "--porcelain")
    is_git_repo = status_code == 0
    changed_files: List[str] = [
        _porcelain_path(line) for line in status_out.splitlines() if line.strip()
    ]
    log_code, log_out = await _git(root, "log", "--oneline", "-5")
    recent_commits: List[str] = (
        [line.strip() for line in log_out.splitlines() if line.strip()] if log_code == 0 else []
    )

    if not git_installed:
        next_step = (
            "git is not installed here, so the history cannot be read — "
            "explore the project files directly."
        )
    elif changed_files:
        next_step = f"{len(changed_files)} uncommitted change(s) — review them before continuing."
    elif recent_commits:
        next_step = f"Working tree is clean — resume from the last commit: {recent_commits[0]}"
    elif is_git_repo:
        next_step = "The repository has no commits yet — make the first commit to establish a baseline."
    else:
        next_step = "This folder is not a git repository — open it in the Coding Agent to see what is inside."

    if recent_commits:
        history = f"last commit {recent_commits[0]!r}"
    elif is_git_repo:
        history = "no commits yet"
    else:
        history = "no git history"
    message = (
        f"{display} at {root}: {len(changed_files)} uncommitted change(s), {history}. "
        f"Next: {next_step}"
    )
    return ok(
        TOOL,
        message,
        device=ctx.device_id,
        workspace_id=workspace.workspace_id,
        project=display,
        root=root,
        available=True,
        is_git_repo=is_git_repo,
        recent_commits=recent_commits,
        changed_count=len(changed_files),
        changed_files=changed_files,
        next_step=next_step,
    )


SPECS = [
    (
        ToolSpec(
            name=TOOL,
            description=(
                "Pick up an open project where it stopped: recent commits, uncommitted "
                "changes, and the next step."
            ),
            agent="laptop_center",
            risk=RiskLevel.READ,
            parameters={"project": "project name or workspace id (empty when one project is open)"},
            tags=["project", "continuation", "resume", "git", "read"],
        ),
        project_continuation,
    ),
]