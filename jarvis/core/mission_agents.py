"""Decompose a goal into specialised, concurrently-runnable agent branches.

This module is a **pure plan builder**. It executes nothing: it turns a goal plus
a context dict into ``AgentBranch`` values whose steps are in exactly the shape
``MissionRunner.run_parallel`` consumes -- ``step_id``, ``tool``, ``params`` and
``depends_on``. The runner stays the single executor (it gates, leases, runs and
verifies every step); this layer only decides the *shape* of the work:

* independent branches carry no dependency, so the scheduler may overlap them;
* one final *integration* branch depends on every other branch's steps, so it
  runs only once their work is on the record;
* ``merge`` folds the branches' outcomes into one user-readable artifact and,
  critically, refuses to call an incomplete branch "done".

Decomposition is deterministic by default (keyword/intent rules) so tests need
no model call and no network. A caller may inject a ``planner(goal, context)``
callable to get a model-backed decomposition; whatever it returns is normalised
and dependency-wired the same way, so the executor never has to know which path
produced the plan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids a runtime coupling
    from .missions import Mission


#: ``step_id`` prefix separator. An agent name has no hyphen, so the prefix is an
#: unambiguous grouping key when results are read back off a finished mission.
_SEP = "-"


@dataclass
class AgentBranch:
    """One specialised branch of a decomposed goal.

    ``agent`` is the branch's distinct name. ``role`` says what it is for, and
    ``tool`` is the primary tool it intends to call (the tool of its first step).
    ``steps`` are dicts already in the runner's step shape. ``depends_on`` names
    *other agent branches* this one waits for; ``decompose`` translates those
    names into the step-level ``depends_on`` ids the scheduler actually reads.
    """

    agent: str
    role: str
    tool: str
    steps: List[Dict[str, Any]] = field(default_factory=list)
    depends_on: List[str] = field(default_factory=list)

    def step_ids(self) -> List[str]:
        return [str(step.get("step_id") or "") for step in self.steps]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "agent": self.agent,
            "role": self.role,
            "tool": self.tool,
            "steps": [dict(step) for step in self.steps],
            "depends_on": list(self.depends_on),
        }


#: A model-backed decomposition may be injected. It receives the goal and the
#: context and returns branches (``AgentBranch`` or equivalent dicts).
Planner = Callable[[str, Mapping[str, Any]], Sequence[Any]]


# ---------------------------------------------------------------------------
# Deterministic branch library
# ---------------------------------------------------------------------------
def _as_path(value: Any) -> str:
    text = str(value).strip() if value is not None else ""
    return text


def _project_steps(context: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Understand the project: its stated purpose (README) or its layout."""
    readme = _as_path(context.get("readme"))
    root = _as_path(context.get("root"))
    if readme:
        return [{"tool": "read_file", "params": {"path": readme}}]
    if root:
        return [{"tool": "list_directory", "params": {"path": root}}]
    # No location to read: a harmless environment read still runs, and the
    # branch stays a real, executable node rather than an empty placeholder.
    return [{"tool": "system_status", "params": {}}]


def _files_steps(context: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Inventory the files that belong in the package."""
    target = _as_path(context.get("files_dir") or context.get("root"))
    if target:
        return [{"tool": "list_directory", "params": {"path": target}}]
    return [{"tool": "get_time", "params": {}}]


def _research_steps(context: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Collect supporting context and timestamp the package."""
    steps: List[Dict[str, Any]] = [{"tool": "get_time", "params": {}}]
    notes = _as_path(context.get("notes"))
    if notes:
        steps.append({"tool": "read_file", "params": {"path": notes}})
    return steps


#: Ordered catalogue of independent worker branches. Selection is by keyword so
#: it needs no model; the runner never sees this table.
_BRANCHES: Dict[str, Dict[str, Any]] = {
    "project": {
        "role": "Understand the project: its stated purpose and layout.",
        "build": _project_steps,
        "triggers": ("project", "repo", "codebase", "package", "review", "prepare"),
    },
    "files": {
        "role": "Inventory the files that belong in the package.",
        "build": _files_steps,
        "triggers": ("file", "files", "package", "review", "document", "bundle", "artifact"),
    },
    "research": {
        "role": "Collect supporting context and timestamp the package.",
        "build": _research_steps,
        "triggers": ("research", "context", "background", "summary", "report", "review"),
    },
}

#: Padding order used to reach the minimum number of independent branches. A
#: goal that genuinely cannot be split still gets a valid, executable plan; the
#: lead only calls ``decompose`` for goals it believes are multi-part.
_PADDING = ("project", "files", "research")

#: The final branch that integrates the others. It always depends on every
#: independent branch, so its single step runs in a later wave.
_INTEGRATOR = "verify"


def _select_agents(goal: str, context: Mapping[str, Any]) -> List[str]:
    """Which independent branches a goal calls for, deterministically.

    A branch is selected when a trigger word appears in the goal, or when the
    caller forces it via ``context["aspects"]``. The selection is padded (in a
    fixed order) up to three independent branches so a multi-part goal always has
    real parallelism to schedule; it is never padded beyond what the catalogue
    holds.
    """
    haystack = " ".join([str(goal or ""), str(context.get("aspects") or "")]).lower()
    forced = {str(a).strip().lower() for a in (context.get("aspects") or [])
              if str(a).strip()}

    selected: List[str] = []
    for name, spec in _BRANCHES.items():
        if name in forced or any(word in haystack for word in spec["triggers"]):
            selected.append(name)

    for name in _PADDING:
        if len(selected) >= 3:
            break
        if name not in selected:
            selected.append(name)
    return selected


def _make_steps(agent: str, raw_steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Assign stable, branch-prefixed ids in the runner's step shape."""
    steps: List[Dict[str, Any]] = []
    for index, raw in enumerate(raw_steps, start=1):
        params = dict(raw.get("params") or {})
        steps.append({
            "step_id": f"{agent}{_SEP}{index}",
            "title": f"{agent}: {raw.get('tool', '')}",
            "tool": str(raw.get("tool") or ""),
            "params": params,
            "depends_on": list(raw.get("depends_on") or []),
        })
    return steps


def _build_integrator(independent: List[AgentBranch]) -> AgentBranch:
    """The final branch: read-only, and ordered after every independent branch."""
    step = {
        "step_id": f"{_INTEGRATOR}{_SEP}1",
        "title": f"{_INTEGRATOR}: confirm the package is assembled",
        "tool": "system_status",
        "params": {},
        "depends_on": [],
    }
    return AgentBranch(
        agent=_INTEGRATOR,
        role="Integrate the branches and verify the package is complete.",
        tool="system_status",
        steps=[step],
        depends_on=[b.agent for b in independent],
    )


def _wire_dependencies(branches: List[AgentBranch]) -> None:
    """Translate branch-level ``depends_on`` into step-level dependency ids.

    The scheduler reads ``depends_on`` off *steps*, not branches. A branch that
    waits on others therefore has every one of their step ids added to each of
    its own steps. Independent branches name nothing here and stay overlap-able.
    """
    by_agent = {b.agent: b for b in branches}
    for branch in branches:
        dep_ids: List[str] = []
        for name in branch.depends_on:
            dep = by_agent.get(name)
            if dep is not None:
                dep_ids.extend(dep.step_ids())
        if not dep_ids:
            continue
        for step in branch.steps:
            existing = list(step.get("depends_on") or [])
            for dep_id in dep_ids:
                if dep_id not in existing:
                    existing.append(dep_id)
            step["depends_on"] = existing


def _coerce_branch(raw: Any) -> AgentBranch:
    """Accept ``AgentBranch`` or an equivalent dict from an injected planner."""
    if isinstance(raw, AgentBranch):
        return raw
    data = dict(raw or {})
    steps = [_coerce_step(s) for s in (data.get("steps") or [])]
    return AgentBranch(
        agent=str(data.get("agent") or data.get("name") or ""),
        role=str(data.get("role") or ""),
        tool=str(data.get("tool") or ""),
        steps=steps,
        depends_on=[str(d) for d in (data.get("depends_on") or [])],
    )


def _coerce_step(raw: Any) -> Dict[str, Any]:
    data = dict(raw or {})
    return {
        "step_id": str(data.get("step_id") or ""),
        "title": str(data.get("title") or ""),
        "tool": str(data.get("tool") or ""),
        "params": dict(data.get("params") or {}),
        "depends_on": [str(d) for d in (data.get("depends_on") or [])],
    }


def _validate(branches: List[AgentBranch]) -> None:
    """Reject a plan the runner would refuse anyway, with a clearer message."""
    seen_agents: set = set()
    seen_steps: set = set()
    for branch in branches:
        if not branch.agent:
            raise ValueError("every agent branch needs a name")
        if branch.agent in seen_agents:
            raise ValueError(f"duplicate agent name {branch.agent!r}")
        seen_agents.add(branch.agent)
        for step in branch.steps:
            step_id = str(step.get("step_id") or "")
            if not step_id:
                raise ValueError(f"branch {branch.agent!r} has a step with no id")
            if step_id in seen_steps:
                raise ValueError(f"duplicate step id {step_id!r}")
            seen_steps.add(step_id)


def decompose(goal: str, context: Optional[Mapping[str, Any]] = None, *,
              planner: Optional[Planner] = None) -> List[AgentBranch]:
    """Turn a goal into specialised agent branches plus one integrator.

    Deterministic by default: independent branches (``project``/``files``/
    ``research``, keyword-selected) each carry no dependency, and a final
    ``verify`` branch depends on all of them. An injected ``planner`` replaces
    the deterministic selection but is normalised and dependency-wired the same
    way, so the caller can swap in a model without changing the runner.

    The returned steps are exactly what ``MissionRunner.run_parallel`` consumes;
    this function never runs, gates or verifies anything.
    """
    context = dict(context or {})

    if planner is not None:
        branches = [_coerce_branch(b) for b in planner(goal, context)]
    else:
        names = _select_agents(goal, context)
        independent = []
        for name in names:
            spec = _BRANCHES[name]
            raw_steps = spec["build"](context)
            independent.append(AgentBranch(
                agent=name,
                role=spec["role"],
                tool=str(raw_steps[0].get("tool") or "") if raw_steps else "",
                steps=_make_steps(name, raw_steps),
                depends_on=[],
            ))
        branches = independent + [_build_integrator(independent)]

    _validate(branches)
    _wire_dependencies(branches)
    return branches


# ---------------------------------------------------------------------------
# Merging branch outcomes
# ---------------------------------------------------------------------------
def _step_id(step: Any) -> str:
    return str(getattr(step, "step_id", "") or
               (step.get("step_id") if isinstance(step, Mapping) else "") or "")


def _step_view(step: Any) -> Dict[str, Any]:
    if isinstance(step, Mapping):
        return {
            "step_id": _step_id(step),
            "tool": str(step.get("tool") or ""),
            "status": str(step.get("status") or ""),
            "detail": str(step.get("detail") or ""),
        }
    return {
        "step_id": _step_id(step),
        "tool": str(getattr(step, "tool", "") or ""),
        "status": str(getattr(step, "status", "") or ""),
        "detail": str(getattr(step, "detail", "") or ""),
    }


def _derive_status(steps: Sequence[Mapping[str, Any]]) -> str:
    """A branch's status from its steps. Never says ``done`` unless it is.

    ``failed`` outranks everything (a branch that lost a step is not complete,
    whatever its siblings did); ``running`` is reported while work is in flight;
    ``done`` requires that *every* step finished ``done`` -- a skipped or still
    pending step keeps the branch out of ``done`` on purpose.
    """
    statuses = [str((s or {}).get("status") or "") for s in steps]
    if not statuses:
        return "not_run"
    if any(s == "failed" for s in statuses):
        return "failed"
    if any(s == "running" for s in statuses):
        return "running"
    if all(s == "done" for s in statuses):
        return "done"
    return "incomplete"


def collect_results(mission: "Mission",
                    branches: Optional[Sequence[AgentBranch]] = None) -> Dict[str, Dict[str, Any]]:
    """Group a finished mission's steps by agent branch, for ``merge``.

    Pure read of a ``Mission``. When ``branches`` is supplied every expected
    branch is present (an unrun one with no steps), so ``merge`` can name what
    did not happen rather than silently omitting it. Without ``branches`` the
    grouping is inferred from the ``step_id`` prefix.
    """
    steps = list(getattr(mission, "steps", []) or [])
    results: Dict[str, Dict[str, Any]] = {}

    if branches:
        for branch in branches:
            wanted = set(branch.step_ids())
            matched = [_step_view(s) for s in steps if _step_id(s) in wanted]
            results[branch.agent] = {
                "agent": branch.agent,
                "role": branch.role,
                "tool": branch.tool,
                "steps": matched,
            }
        return results

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for step in steps:
        sid = _step_id(step)
        agent = sid.split(_SEP, 1)[0] if _SEP in sid else sid
        grouped.setdefault(agent, []).append(_step_view(step))
    for agent, views in grouped.items():
        results[agent] = {"agent": agent, "role": "", "tool": "", "steps": views}
    return results


def merge(results: Mapping[str, Any]) -> Dict[str, Any]:
    """Combine branch outcomes into one artifact, honestly.

    ``results`` maps an agent name to a mapping with ``role``, ``tool``, and
    either per-step records (``steps``) or a pre-computed ``status``. When steps
    are present the status is *derived from them* -- a claimed ``done`` cannot
    mask a failed or missing step, so an incomplete branch is never reported as
    complete. The return value carries a per-branch status list (so every branch
    is accounted for), the names of incomplete branches, a one-word verdict and a
    human-readable ``summary``.
    """
    branches: List[Dict[str, Any]] = []
    for agent, raw in (results or {}).items():
        raw = dict(raw or {})
        steps = [_step_view(s) for s in (raw.get("steps") or [])]
        if steps:
            status = _derive_status(steps)
        else:
            status = str(raw.get("status") or "not_run")
        complete = status == "done"
        detail = str(raw.get("detail") or "").strip()
        if not detail:
            detail = "; ".join(s["detail"] for s in steps if s.get("detail"))
        branches.append({
            "agent": str(agent),
            "role": str(raw.get("role") or ""),
            "tool": str(raw.get("tool") or ""),
            "status": status,
            "complete": complete,
            "detail": detail,
            "steps": steps,
        })

    incomplete = [b["agent"] for b in branches if not b["complete"]]
    if not branches:
        verdict = "empty"
        complete_all = False
        summary = "No agent branches were produced."
    else:
        complete_all = not incomplete
        verdict = "complete" if complete_all else "incomplete"
        done_count = len(branches) - len(incomplete)
        lines = [
            f"{len(branches)} agent branches: {done_count} complete, "
            f"{len(incomplete)} incomplete."
        ]
        for branch in branches:
            label = branch["agent"] + (f" ({branch['tool']})" if branch["tool"] else "")
            line = f"  - {label}: {branch['status']}"
            if branch["detail"]:
                line += f" -- {branch['detail']}"
            lines.append(line)
        if incomplete:
            lines.append("Incomplete (not reported as done): " + ", ".join(incomplete))
        summary = "\n".join(lines)

    return {
        "complete": complete_all,
        "verdict": verdict,
        "branches": branches,
        "incomplete": incomplete,
        "summary": summary,
    }
