"""Connect a natural-language goal to a running, isolated mission.

Two proven pieces existed but were never joined:

* :func:`jarvis.coding.planning.plan_from_goal` turns a free-form goal into a
  validated, dependency-ordered task graph.
* :meth:`jarvis.coding.agent_team.AgentTeam.run` executes such a graph, each
  task in its own worktree, concurrent subject to dependencies.

There was no function from "a person typed a goal" to "the team ran". This
module is exactly that seam -- and nothing more:

* **Plan -> validate -> run, in that order.** The graph is re-validated through
  the team's own validator before a single task is dispatched. Execution does
  not begin until the plan is proven runnable, so an invalid graph can never
  partially execute.
* **No authority is added here.** ``plan_from_goal`` already refuses undeclared
  fields (``approved``/``permissions``/``risk``); this module neither adds nor
  consults such fields. Whether a task may run stays the permission engine's
  job downstream -- the plan is not a grant.
* **Failure is reported, never laundered.** A planner that cannot plan, an
  invalid graph, a team run that did not complete, and a run that exceeded its
  budget each yield ``ok=False`` with the stage (and, for a run, the failing
  task) named. There is no path where a failed mission is returned as success.
* **Injectable.** ``planner`` and ``team`` are parameters so tests exercise the
  whole seam with fakes -- no network, no worktrees, no coding agent.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from .agent_team import AgentTeam, AgentTeamError, MAX_TEAM_TASKS
from .planning import plan_from_goal

#: Stages a mission can fail at, in execution order. ``done`` is the only
#: success stage; the rest name where the mission stopped.
STAGE_PLAN = "plan"
STAGE_VALIDATE = "validate"
STAGE_RUN = "run"
STAGE_DONE = "done"


def _validate(team: Any, tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate ``tasks`` with the team's own validator.

    Uses the injected team's ``plan`` when it offers one (so a fake team's
    stricter rules are honoured); otherwise falls back to a fresh
    :class:`AgentTeam`. Raises :class:`AgentTeamError` on an invalid graph.
    """
    validator = getattr(team, "plan", None)
    if callable(validator):
        return validator(tasks)
    return AgentTeam().plan(tasks)


def _first_incomplete(results: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The first task record that did not reach ``COMPLETED``, if any."""
    records = results.get("tasks") if isinstance(results, dict) else None
    if not isinstance(records, list):
        return None
    for record in records:
        if isinstance(record, dict) and record.get("state") != "COMPLETED":
            return record
    return None


def _record_mission_outcome(stage: str, ok: bool, detail: str = "") -> None:
    """File a mission-level outcome against the configured model, best-effort.

    The capability registry already records per-edit structured-output evidence;
    this adds the mission-level fact a coordinator needs -- did this model
    actually PLAN and COMPLETE a substantial mission -- so selection can learn
    from it. Never raises; evidence must not break a run.
    """
    try:
        from ..config import get_settings
        from ..interop.capability_registry import DEFAULT_REGISTRY
        model = str(getattr(get_settings(), "llm_model", "") or "").strip()
        endpoint = str(getattr(get_settings(), "llm_base_url", "") or "").strip()
        if not model:
            return
        DEFAULT_REGISTRY.record(model, task=f"mission:{stage}", endpoint=endpoint,
                                structured_ok=bool(ok),
                                failure_reason=(detail or "")[:200])
    except Exception:  # noqa: BLE001 - evidence is best-effort
        pass


async def run_mission_from_goal(
    goal: str,
    project: Any,
    *,
    planner: Any = None,
    team: Any = None,
    max_tasks: int = MAX_TEAM_TASKS,
    budget: Optional[float] = None,
    plan_timeout: float = 120.0,
) -> Dict[str, Any]:
    """Plan ``goal`` into tasks and run them as a team of isolated workers.

    ``project`` is passed straight to ``AgentTeam.run`` (it names the source
    repository from which each task's worktree is cut).

    Returns a dict whose ``stage`` says how far the mission got:

    * ``{"ok": False, "stage": "plan", "error": ...}`` -- the goal could not be
      planned (empty goal, no planner, malformed output, or a graph that
      ``plan_from_goal`` already refused, e.g. a cycle).
    * ``{"ok": False, "stage": "validate", "error": ...}`` -- the plan passed the
      planner but the team's validator refused it. Nothing was executed.
    * ``{"ok": False, "stage": "run", "error", "failing", "plan", "results",
      "order"}`` -- the team ran but did not complete every task (a task failed
      or blocked, or the run exceeded ``budget``), or the run raised.
    * ``{"ok": True, "stage": "done", "plan", "results", "order"}`` -- every task
      completed.

    ``budget``, when a positive number, is an overall wall-clock bound (seconds)
    on the team run; exceeding it yields ``ok=False, stage="run"`` rather than
    waiting forever.

    ``plan_timeout`` bounds the planner call. It exists because ``plan_from_goal``
    defaults to 30 s, which a local reasoning model routinely exceeds on its first
    call (measured 2026-12-02: a correct plan took 25.7 s warm and timed out cold),
    and a caller with a longer mission budget had no way to pass one through --
    the run failed at the plan stage before any worker started.
    """
    # -- plan ---------------------------------------------------------------
    # plan_from_goal resolves a default planner lazily when planner is None.
    plan = await plan_from_goal(goal, planner=planner, max_tasks=max_tasks,
                                timeout=float(plan_timeout))
    if not plan.get("ok"):
        _record_mission_outcome(STAGE_PLAN, False, str(plan.get("error") or ""))
        return {"ok": False, "stage": STAGE_PLAN,
                "error": plan.get("error") or "the goal could not be planned"}
    _record_mission_outcome(STAGE_PLAN, True)

    tasks = plan["tasks"]
    order = plan["order"]

    if budget is not None and (not isinstance(budget, (int, float))
                               or isinstance(budget, bool) or budget <= 0):
        return {"ok": False, "stage": STAGE_PLAN,
                "error": "budget must be a positive number of seconds"}

    # -- validate (again, through the team) BEFORE anything runs -------------
    team = team if team is not None else AgentTeam()
    try:
        _validate(team, tasks)
    except AgentTeamError as exc:
        return {"ok": False, "stage": STAGE_VALIDATE, "error": str(exc)}

    # -- run ----------------------------------------------------------------
    runner = team.run(project, tasks)
    try:
        if budget is not None:
            results = await asyncio.wait_for(runner, timeout=float(budget))
        else:
            results = await runner
    except asyncio.TimeoutError:
        return {"ok": False, "stage": STAGE_RUN,
                "error": f"the mission exceeded its {budget:g}s budget",
                "failing": None, "plan": plan, "order": order,
                "results": getattr(team, "last_result", None)}
    except AgentTeamError as exc:
        return {"ok": False, "stage": STAGE_RUN, "error": str(exc),
                "failing": None, "plan": plan, "order": order,
                "results": getattr(team, "last_result", None)}
    except Exception as exc:  # noqa: BLE001 - a run failure is a reportable result
        return {"ok": False, "stage": STAGE_RUN,
                "error": f"the team run raised {type(exc).__name__}: {exc}",
                "failing": None, "plan": plan, "order": order,
                "results": getattr(team, "last_result", None)}

    if not isinstance(results, dict) or not results.get("ok"):
        failing = _first_incomplete(results if isinstance(results, dict) else {})
        if failing is not None:
            detail = failing.get("error") or "did not complete"
            error = f"task {failing.get('id')!r} {detail}"
        else:
            error = "the team did not complete every task"
        return {"ok": False, "stage": STAGE_RUN, "error": error,
                "failing": failing, "plan": plan, "order": order,
                "results": results}

    return {"ok": True, "stage": STAGE_DONE,
            "plan": plan, "results": results, "order": order}
