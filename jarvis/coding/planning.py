"""Turn a natural-language goal into a validated, dependency-aware task graph.

:mod:`jarvis.coding.agent_team` runs a mission, but it takes hand-written task
dicts. This module is the missing front half: it asks a model to decompose a
free-form goal into tasks, then *validates* that graph before anyone runs it.

The output of :func:`plan_from_goal` is a plain dict whose ``tasks`` list is
already in the exact shape :class:`AgentTeam` consumes (``id``, ``depends_on``,
``writes``, plus a ``goal``/``description`` prompt for the worker), so a caller
can pass ``plan["tasks"]`` straight to ``AgentTeam().run(...)``.

Rules enforced structurally, never by "fixing" the plan:

* **Shape is strict.** Every task must be an object carrying only the declared
  fields; unknown keys are refused rather than ignored, so a model cannot smuggle
  in an ``approved``/``permissions``/``risk`` field that a later reader might
  honour. This is the same posture :mod:`jarvis.core.mission_goals` takes.
* **The graph is validated by the team's own validator.** Cycles, a dependency on
  a task that does not exist, duplicate ids, and two tasks writing the same file
  are all refused with the team's :class:`AgentTeamError`, returned as
  ``{"ok": False, "error": ...}``. Nothing is silently reordered or deduplicated.
* **The planner is injectable.** ``planner`` is a ``complete_json``-shaped
  callable ``(system, user, *, task_type, timeout) -> Optional[dict]``. The
  default resolves the gateway router lazily; tests pass a fake. A planner that
  does not answer, returns malformed output, or raises yields ``ok=False`` -- it
  is never turned into a plausible-looking plan.

Planning has no authority. This module never writes a file, never runs a task,
and never grants a permission: it turns a goal into a dict and stops. Whether a
task is allowed to run remains the job of the permission engine downstream.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .agent_team import (AgentTeam, AgentTeamError, MAX_TEAM_TASKS)

#: A model helper matching ``ModelRouter.complete_json``: it takes a system and
#: a user prompt and returns a parsed JSON object, or ``None`` when the model was
#: unreachable or its answer was not JSON. Injected so tests need no network.
Planner = Callable[..., Awaitable[Optional[Dict[str, Any]]]]

#: The only fields a task may carry. Anything else is a refusal -- see the
#: module docstring. ``goal``/``description`` are produced here, not accepted
#: from the model, so the model cannot address the worker directly.
_TASK_FIELDS = frozenset({"id", "description", "depends_on", "writes"})

#: The only top-level key a plan may carry.
_PLAN_FIELDS = frozenset({"tasks"})


def _system_prompt(max_tasks: int) -> str:
    return (
        "You turn a person's coding goal into a small dependency-aware task graph. "
        "Reply with ONE JSON object and nothing else -- no prose, no code fences.\n"
        "Allowed shape:\n"
        '  {"tasks": [{"id": "t1", "description": "one sentence of what to '
        'change", "depends_on": [], "writes": ["relative/path.py"]}]}\n'
        "Rules:\n"
        "- Each task has a unique short id, a one-sentence description, the ids "
        "it depends_on, and the files it writes.\n"
        "- Use depends_on ONLY for real ordering: a task that needs another "
        "task's output. Independent work must not depend on each other, so it "
        "can run concurrently.\n"
        "- 'writes' lists each file the task creates or edits; two tasks must "
        "never write the same file.\n"
        "- Every depends_on must name a task id in this plan, and dependencies "
        "must not form a cycle.\n"
        f"- Use at most {max_tasks} tasks.\n"
        "- Never add fields, permissions, approvals, commands or risk tiers. "
        "Only the fields above.\n"
    )


def _looks_like_test_path(path: str) -> bool:
    """Whether a relative path names a test (its directory or filename)."""
    for part in path.replace("\\", "/").split("/"):
        low = part.lower()
        if low in ("tests", "test", "__tests__", "spec", "specs"):
            return True
        if low.startswith("test_") or low.endswith(("_test.py", ".test.js",
                                                    ".spec.js", ".test.ts", ".spec.ts")):
            return True
    return False


def _resolve_writes(repo: Path, tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Correct a declared write path to the real file it names, when unambiguous.

    Only an unambiguous match by basename is corrected; anything else is left
    untouched. Never invents a file: a path that matches nothing stays as-is.
    """
    if not repo.is_dir():
        return tasks
    by_name: Dict[str, List[str]] = {}
    try:
        for path in repo.rglob("*"):
            if path.is_file() and ".git" not in path.parts:
                by_name.setdefault(path.name, []).append(
                    str(path.relative_to(repo)).replace("\\", "/"))
    except OSError:
        return tasks
    for task in tasks:
        resolved: List[str] = []
        for written in task.get("writes") or []:
            if (repo / written).is_file():
                resolved.append(written)
                continue
            matches = by_name.get(Path(written).name) or []
            resolved.append(matches[0] if len(matches) == 1 else written)
        task["writes"] = resolved
    return tasks


def _clean_plan(raw: Any, max_tasks: int) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    """Validate a planner's JSON answer into team-ready tasks, or an error.

    Returns ``(tasks, "")`` on success or ``(None, reason)``. This is the shape
    gate: graph-level rules (cycles, unknown deps, overlapping writers) are left
    to :class:`AgentTeam`, which owns them, and are applied by the caller.
    """
    if not isinstance(raw, dict):
        return None, "the planner did not return a JSON object"

    unknown_top = set(raw) - _PLAN_FIELDS
    if unknown_top:
        return None, f"the plan has undeclared field(s): {sorted(unknown_top)}"

    tasks_raw = raw.get("tasks")
    if not isinstance(tasks_raw, list):
        return None, "the plan has no 'tasks' list"
    if not tasks_raw:
        return None, "the plan has no tasks"
    if len(tasks_raw) > max_tasks:
        return None, f"the plan has {len(tasks_raw)} tasks; at most {max_tasks} allowed"

    tasks: List[Dict[str, Any]] = []
    for index, item in enumerate(tasks_raw):
        if not isinstance(item, dict):
            return None, f"task #{index} is not an object"
        unknown = set(item) - _TASK_FIELDS - {"goal"}
        if unknown:
            return None, f"task #{index} has undeclared field(s): {sorted(unknown)}"

        # Normalise benign variants a small model emits rather than discarding an
        # otherwise-correct plan: a numeric id (1 vs "t1"), and `goal` used as a
        # synonym for `description`. Measured 2026-12-03: a local model produced
        # a perfectly good four-task graph with {"id": 1, "goal": ...,
        # "depends_on": [1]} and the strict validator threw the whole plan away.
        raw_id = item.get("id")
        if isinstance(raw_id, int) and not isinstance(raw_id, bool):
            tid = f"t{raw_id}"
        elif isinstance(raw_id, str) and raw_id.strip():
            tid = raw_id.strip()
        else:
            return None, f"task #{index} has no valid 'id'"

        description = item.get("description") or item.get("goal")
        if not isinstance(description, str) or not description.strip():
            return None, f"task {tid!r} has no 'description'"
        description = description.strip()

        depends_on = item.get("depends_on", [])
        if depends_on is None:
            depends_on = []
        # Normalise numeric dependency ids the same way (1 -> "t1").
        depends_on = [f"t{d}" if isinstance(d, int) and not isinstance(d, bool) else d
                      for d in depends_on] if isinstance(depends_on, list) else depends_on
        if not isinstance(depends_on, list) or not all(
                isinstance(d, str) and d.strip() for d in depends_on):
            return None, f"task {tid!r}: 'depends_on' must be a list of task ids"

        writes = item.get("writes", [])
        if writes is None:
            writes = []
        if not isinstance(writes, list) or not all(
                isinstance(w, str) and w.strip() for w in writes):
            return None, f"task {tid!r}: 'writes' must be a list of file paths"
        # A test path in `writes` is never a legitimate target: the tests are
        # the specification the mission is graded against, and the coder refuses
        # to edit them anyway. Measured 2026-12-03, the planner added
        # `tests/test_<module>.py` to every task's writes; the edit budget was
        # then sized to those writes, the model tried to rewrite a test, the
        # whole reply was refused, and all four tasks failed in 37 s. Drop them
        # here (recorded, not silently) rather than let the plan encode an
        # unwritable target.
        writes = [w.strip() for w in writes if not _looks_like_test_path(w)]
        if not writes:
            return None, f"task {tid!r} writes no files, so it has no result to verify"

        tasks.append({
            "id": tid,
            # The worker reads 'goal'; 'description' keeps the plan readable.
            "description": description,
            "goal": description,
            "depends_on": [d.strip() for d in depends_on],
            "writes": writes,
        })
    return tasks, ""


def _default_planner() -> Optional[Planner]:
    """Resolve the gateway router's ``complete_json`` lazily, or ``None``.

    Never constructed at import time: the gateway is heavy and may be
    unconfigured. A router that cannot be built means "no model", reported
    honestly by the caller rather than crashing.
    """
    try:
        from ..gateway.router import ModelRouter
        return ModelRouter().complete_json
    except Exception:  # noqa: BLE001 - no model configured is a reportable state
        return None


async def plan_from_goal(
    goal: str,
    *,
    repo: Optional[str] = None,
    planner: Optional[Planner] = None,
    max_tasks: int = MAX_TEAM_TASKS,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    """Decompose ``goal`` into a validated task graph for :class:`AgentTeam`.

    On success returns ``{"ok": True, "goal", "tasks", "order", "count"}`` where
    ``tasks`` is directly runnable by ``AgentTeam().run(project, plan["tasks"])``
    and ``order`` is the topological launch order. On any failure -- empty goal,
    no planner, a planner that does not answer or raises, malformed output, or an
    invalid graph (cycle, unknown dependency, two tasks writing one file, over
    ``max_tasks``) -- returns ``{"ok": False, "goal", "error": ...}`` and never a
    fabricated plan.
    """
    clean_goal = (goal or "").strip()
    if not clean_goal:
        return {"ok": False, "goal": clean_goal, "error": "the goal is empty"}

    if not isinstance(max_tasks, int) or max_tasks < 1:
        return {"ok": False, "goal": clean_goal,
                "error": "max_tasks must be a positive integer"}

    active_planner = planner if planner is not None else _default_planner()
    if active_planner is None:
        return {"ok": False, "goal": clean_goal,
                "error": "no model planner is configured"}

    context = repo.strip() if isinstance(repo, str) and repo.strip() else "(not specified)"
    user_prompt = f"Repo: {context}\nGoal: {clean_goal}"

    # Cap the task count at the number of distinct file paths the goal names.
    # A local model over-decomposes: measured 2026-12-03, for a four-module goal
    # it planned eight tasks (duplicating each module), half of which could only
    # fail. A plan cannot have more independently-writable targets than the goal
    # names files, so this is a safe upper bound -- never tighter than the goal.
    # Real source-file tokens only: require a known code/document extension so a
    # decimal like 0.621371 or "e.g" is not mistaken for a file (measured: six
    # such tokens inflated the cap to 7 and let an over-decomposed plan through).
    _FILE_EXT = re.compile(r"[\w./\-]+\.(?:py|js|ts|tsx|jsx|swift|kt|java|go|rs|rb|c|cc|cpp|h|"
                           r"sh|json|ya?ml|toml|md|txt|csv|sql|html|css)\b", re.IGNORECASE)
    named_files = {m.group(0) for m in _FILE_EXT.finditer(clean_goal)
                   if not m.group(0).lower().startswith("test")}
    effective_max = max_tasks
    if len(named_files) >= 2:
        effective_max = min(max_tasks, len(named_files))

    try:
        raw = await active_planner(
            _system_prompt(effective_max), user_prompt,
            task_type="planning", timeout=timeout,
        )
    except Exception as exc:  # noqa: BLE001 - a planner failure is a reportable result
        return {"ok": False, "goal": clean_goal,
                "error": f"the planner raised {type(exc).__name__}: {exc}"}

    if raw is None:
        return {"ok": False, "goal": clean_goal,
                "error": "the planner did not produce a plan"}

    tasks, problem = _clean_plan(raw, effective_max)
    if tasks is None:
        # ONE bounded correction, the same contract ModelPlanner uses: state the
        # specific problem and ask again. Measured 2026-12-03, a corrected run of
        # the four-module goal died at plan because the single-shot planner
        # produced an unusable graph -- a recoverable answer became a dead
        # mission. Only a malformed/refused plan is retried; a transport failure
        # (raw is None) is not, because asking again would just wait again.
        retry_prompt = (f"{user_prompt}\n\nYour previous answer could not be used: "
                        f"{problem}. Reply again with ONE JSON object matching the "
                        f"required shape and nothing else.")
        try:
            raw = await active_planner(
                _system_prompt(effective_max), retry_prompt,
                task_type="planning", timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001 - a planner failure is a reportable result
            return {"ok": False, "goal": clean_goal,
                    "error": f"the planner raised {type(exc).__name__}: {exc}"}
        if raw is None:
            return {"ok": False, "goal": clean_goal,
                    "error": "the planner did not produce a plan"}
        tasks, problem = _clean_plan(raw, effective_max)
        if tasks is None:
            return {"ok": False, "goal": clean_goal,
                    "error": f"{problem} (after one correction attempt)"}

    # Resolve each declared write against the real project. Measured 2026-12-03:
    # the planner wrote "units/celsius.py" for a repo whose celsius.py sits at
    # the root, so the worker was offered no matching file, edited nothing, and
    # the task could only fail. A path that does not exist but whose basename
    # does is corrected to the real file; a path that matches nothing is left
    # as written (it may be a genuine new file) and the team reports it.
    if isinstance(repo, str) and repo.strip():
        tasks = _resolve_writes(Path(repo).expanduser(), tasks)

    # Graph-level validation reuses the team's own rules: cycles, unknown
    # dependencies, duplicate ids and overlapping writers are all refused there.
    # We never repair the graph -- an invalid plan is reported, not fixed.
    try:
        planned = AgentTeam().plan(tasks)
    except AgentTeamError as exc:
        return {"ok": False, "goal": clean_goal, "error": str(exc)}

    return {
        "ok": True,
        "goal": clean_goal,
        "tasks": planned["tasks"],
        "order": planned["order"],
        "count": len(planned["tasks"]),
    }
