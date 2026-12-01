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

    # Durable mission state outranks the git heuristic. A `git log` tells you
    # what was committed; it says nothing about work that was started and left
    # unfinished, which is the thing "continue my project" is actually asking
    # about — measured 2026-11-24: this tool answered every "continue" with a
    # commit summary and never looked at a parked mission.
    #
    # Missions do not record a workspace id (the orchestrator creates them with
    # `scope={}`), so the join is the project path appearing in the mission's
    # own request text. That is a weaker join than a foreign key and is treated
    # as evidence to show, never as an order to act: a mission that merely
    # mentions this folder is worth surfacing, and the person decides.
    unfinished: List[dict] = []
    try:
        from ..core.missions import _from_row
        from ..db.database import get_db

        # `incomplete_missions` answers a different question: what a relaunch
        # should surface. It excludes DRAFT (never started) and
        # PARTIALLY_COMPLETED (terminal, so "finished" to the state machine).
        # Both are exactly what "continue my project" means — a draft was never
        # run, and a partially-completed mission is the classic half-finished
        # work. Measured 2026-11-24: a draft mission for this project was
        # invisible to this tool.
        RESUMABLE = ("draft", "planned", "running", "verifying", "paused",
                     "awaiting_approval", "blocked", "recovering",
                     "partially_completed", "failed")
        placeholders = ", ".join("?" for _ in RESUMABLE)
        rows = get_db().query(
            f"SELECT * FROM missions WHERE state IN ({placeholders}) "
            "ORDER BY updated_at DESC LIMIT 25", RESUMABLE)
        missions = [_from_row(r) for r in rows] if rows else []

        root_l = root.lower()
        for mission in missions:
            request_text = str(getattr(mission, "request", "") or "")
            scope = getattr(mission, "scope", {}) or {}
            same_workspace = bool(scope.get("workspace_id")) and \
                scope.get("workspace_id") == workspace.workspace_id
            if same_workspace:
                # An authoritative link recorded when the mission was created.
                association = "workspace"
            elif root_l and root_l in request_text.lower():
                # A legacy mission that only mentions this project's path. Kept
                # as a candidate, but marked unconfirmed: a string in a request
                # is not an association, and a consequential resume must not be
                # bound to another project's work on the strength of it.
                association = "mentioned"
            else:
                continue
            open_steps = [
                {"title": s.title, "tool": s.tool, "status": s.status}
                for s in getattr(mission, "steps", [])
                if getattr(s, "status", "") in ("pending", "running", "failed")
            ]
            state = mission.state.value if hasattr(mission.state, "value") else str(mission.state)
            unfinished.append({
                "mission_id": mission.mission_id,
                "state": state,
                "request": request_text[:200],
                "reason": str(getattr(mission, "reason", "") or "")[:160],
                "association": association,
                "open_steps": open_steps[:6],
            })
        # An authoritative link outranks a text mention, so the suggested next
        # step is taken from work this project actually owns.
        unfinished.sort(key=lambda m: 0 if m["association"] == "workspace" else 1)
    except Exception:
        # Mission state is an enhancement to the answer, never a reason for the
        # tool to fail: a store that cannot be read must not hide the git facts.
        unfinished = []

    if not git_installed:
        next_step = (
            "git is not installed here, so the history cannot be read — "
            "explore the project files directly."
        )
    elif unfinished:
        first = unfinished[0]
        open_titles = ", ".join(s["title"] for s in first["open_steps"][:3]) or "no named step"
        if first.get("association") == "workspace":
            next_step = (
                f"Resume the unfinished mission {first['mission_id']} "
                f"({first['state']}): {open_titles}."
            )
        else:
            # No recorded link: the mission was matched because it mentions this
            # folder. Say so, and ask before resuming — a match in a sentence is
            # not proof this project owns the work.
            next_step = (
                f"A mission mentions this project and is unfinished — {first['mission_id']} "
                f"({first['state']}): {open_titles}. It is not linked to this project, "
                "so confirm before resuming it."
            )
    elif changed_files:
        next_step = f"{len(changed_files)} uncommitted change(s) — review them before continuing."
    elif recent_commits:
        next_step = f"Working tree is clean — resume from the last commit: {recent_commits[0]}"
    elif is_git_repo:
        next_step = "The repository has no commits yet — make the first commit to establish a baseline."
    else:
        next_step = "This folder is not a git repository — open it in the Coding Agent to see what is inside."

    if unfinished:
        history_note = (f"{len(unfinished)} unfinished mission(s); "
                        + (f"last commit {recent_commits[0]!r}" if recent_commits else "no commits yet"))
    elif recent_commits:
        history_note = f"last commit {recent_commits[0]!r}"
    elif is_git_repo:
        history_note = "no commits yet"
    else:
        history_note = "no git history"
    message = (
        f"{display} at {root}: {len(changed_files)} uncommitted change(s), {history_note}. "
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
        unfinished_missions=unfinished,
        next_step=next_step,
    )


async def resume_project_mission(ctx: ToolContext, mission_id: str = "") -> Any:
    """Actually resume one unfinished mission of the open project.

    ``project_continuation`` reports that a project has unfinished work; this is
    the half that acts on it. Kept as a separate tool rather than a parameter on
    the report for two reasons:

    * the report is documented read-only and is registered at ``RiskLevel.READ``.
      Giving it a parameter that executes would make a read tool able to change
      the world, and every caller that reads it would be holding a capability it
      never asked for;
    * this one runs a plan, so it must be gated on its own.

    Execution still goes through ``MissionRunner``, which re-checks the
    permission engine per step and records what it did -- so "resume" is not a
    way around the approval a fresh step would need. A mission that parks for
    approval parks again here; this never grants authority the person has not
    given.

    The mission must belong to this project. Without that check, "continue my
    project" would be a way to run any unfinished mission on the machine.
    """
    from ..api.missions_routes import _audit, _executor_factory, _gate_factory
    from ..coding.workspace import get_workspace_registry
    from ..core.mission_runner import MissionRunner
    from ..core.missions import MissionState

    if ctx.core is None:
        return fail(TOOL, "Project continuation needs the running core to resume work.",
                    device=ctx.device_id)

    mission_id = (mission_id or "").strip()
    if not mission_id:
        return fail(TOOL, "Which mission should I resume? Give me its id.",
                    device=ctx.device_id)

    mission = ctx.core.missions.get(mission_id)
    if mission is None:
        return fail(TOOL, f"There is no mission {mission_id!r}.",
                    device=ctx.device_id)

    # The same resumable set the report uses. A terminal mission is over, and
    # resuming one would replay work the person already finished or cancelled.
    if MissionState(mission.state) in (MissionState.CANCELLED, MissionState.COMPLETED,
                                       MissionState.FAILED,
                                       MissionState.PARTIALLY_COMPLETED):
        return fail(
            TOOL,
            f"Mission {mission_id} is already {mission.state}; there is nothing to "
            "resume. Start a new request instead.",
            device=ctx.device_id)

    # It must belong to the open project. A mission created with no scope has no
    # project, and is therefore not this project's work.
    recorder = get_workspace_registry()
    open_workspaces = recorder.all()
    scope = getattr(mission, "scope", {}) or {}
    mission_workspace = str(scope.get("workspace_id") or "")
    if not mission_workspace:
        return fail(
            TOOL,
            f"Mission {mission_id} is not linked to a project, so 'continue my "
            "project' is not the right way to resume it.",
            device=ctx.device_id)
    if not any(ws.workspace_id == mission_workspace for ws in open_workspaces):
        return fail(
            TOOL,
            f"Mission {mission_id} belongs to a project that is not open.",
            device=ctx.device_id)

    runner = MissionRunner(
        ctx.core.missions,
        execute_step=_executor_factory(ctx.core),
        permission=_gate_factory(ctx.core),
        audit=_audit(),
        confirmations=ctx.core.policy.get_confirmation,
    )

    try:
        resumed = await runner.run(mission_id)
    except Exception as exc:
        return fail(TOOL, f"Could not resume {mission_id}: {exc}",
                    device=ctx.device_id)

    state = resumed.state.value if hasattr(resumed.state, "value") else str(resumed.state)
    counts = resumed.condition_summary()
    detail = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()) if v) or "no conditions"
    return ok(
        TOOL,
        f"Resumed {mission_id}: now {state} ({detail}).",
        device=ctx.device_id,
        mission_id=mission_id,
        state=state,
        verdict=resumed.verdict(),
        conditions=counts,
        steps=[{"step_id": s.step_id, "status": s.status,
                "detail": (s.detail or "")[:160]} for s in resumed.steps],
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
    (
        ToolSpec(
            name="resume_project_mission",
            description=(
                "Resume one unfinished mission that belongs to the open project. "
                "Every step still goes through the permission engine."
            ),
            agent="laptop_center",
            # LOW, not READ: this executes a plan. HIGH enough to be gated on its
            # own, and each step is still checked individually by the runner.
            risk=RiskLevel.LOW,
            parameters={"mission_id": "the id of the unfinished mission to resume"},
            required_parameters=("mission_id",),
            tags=["project", "continuation", "resume", "mission"],
        ),
        resume_project_mission,
    ),
]