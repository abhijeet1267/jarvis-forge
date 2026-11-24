"""Report the state of a mission from the mission ledger, in plain words.

The defect this answers: "what is my mission status" reached ``unknown``.
``get_current_task`` reads the *job* table and ``explain_last_failure`` reads a
diagnosis of one finished failure; neither reads the mission store that the
Mission Control surface is built from. So a status question had no route to the
thing it was actually about.

This module is a thin, read-only adapter over :class:`MissionService`. It opens
nothing, changes nothing, and claims nothing it cannot read from the record:

* a mission whose conditions were never checked reports ``unknown`` -- never
  ``completed`` and never a made-up percentage;
* when more than one mission could be meant and the sentence names none, it
  asks which one instead of guessing;
* when there is no mission at all it says so plainly.

Selection order (declared, not emergent): an explicit mission id named in the
sentence, then a mission this session previously created (joined through the
audit ledger), then the single active mission for the profile, then the most
recent mission. It never substitutes one session's mission for another: when
the profile has several active missions and none belongs to this session, the
answer is a question.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ..core.models import RiskLevel, ToolSpec
from ..core.missions import MissionState
from .base import ToolContext, ok, fail

#: States in which a mission is still owed to the person who asked for it.
_ACTIVE = (
    MissionState.DRAFT, MissionState.PLANNED, MissionState.AWAITING_APPROVAL,
    MissionState.RUNNING, MissionState.VERIFYING, MissionState.PAUSED,
    MissionState.BLOCKED, MissionState.RECOVERING,
)

#: A status sentence itself creates a ledger stub on the inline command path.
#: Those stubs must never be reported as "your mission" -- they are the question,
#: not the work. Both a request phrased as a status question and a plan whose step
#: is this very tool are excluded from selection.
_STATUS_REQUEST = re.compile(
    r"\b(?:mission|task|job)\b[^?.!]*\b(?:status|state|progress)\b|"
    r"\b(?:status|state|progress)\b[^?.!]*\b(?:mission|task|job)\b|"
    r"\bis\s+(?:my|the)\s+(?:task|mission|job)\s+(?:finished|done|complete|completed|over)\b|"
    r"\bwhat\s+happened\s+to\s+my\s+last\s+(?:mission|task|job)\b|"
    r"\bwhat\s+is\s+running\s+(?:right\s+)?now\b",
    re.I,
)

#: The confirmation id a parked step records, e.g. "confirmation CONF-ab12...".
_PARKED_CONFIRM = re.compile(r"confirmation\s+([A-Za-z0-9-]+)")


def _as_dict(mission: Any) -> Dict[str, Any]:
    to_dict = getattr(mission, "to_dict", None)
    if callable(to_dict):
        try:
            return dict(to_dict())
        except Exception:
            return {}
    return mission if isinstance(mission, dict) else {}


def _is_status_self(mission: Any) -> bool:
    """Whether this mission is the status question's own ledger stub."""
    row = _as_dict(mission)
    if _STATUS_REQUEST.search(str(row.get("request") or "")):
        return True
    for step in row.get("steps") or []:
        if isinstance(step, dict) and step.get("tool") == "get_mission_status":
            return True
    return False


def _label(mission: Any) -> str:
    row = _as_dict(mission)
    request = str(row.get("request") or "").strip() or "(no request recorded)"
    return f"{row.get('mission_id') or '?'} -- {request!r} ({row.get('state') or '?'})"


def _session_mission(core: Any, session_id: str) -> Optional[Any]:
    """The newest mission this session's own ledger rows name, or None.

    The mission table carries no session column, so the join is the audit
    ledger: the diverted-command path records ``mission_id`` in ``detail``
    alongside the session that raised it. Only ids that still resolve in the
    store are returned, and only from rows of *this* session.
    """
    if not session_id:
        return None
    try:
        rows = core.db.query(
            "SELECT detail FROM action_logs WHERE session_id = ? "
            "ORDER BY created_at DESC LIMIT 200", (session_id,))
    except Exception:
        return None
    for row in rows:
        try:
            detail = json.loads(row["detail"] or "{}")
        except (TypeError, ValueError):
            continue
        mission_id = str((detail or {}).get("mission_id") or "").strip()
        if not mission_id:
            continue
        mission = core.missions.get(mission_id)
        if mission is not None and not _is_status_self(mission):
            return mission
    return None


def _active(core: Any) -> List[Any]:
    """Missions this profile still owes an outcome, excluding status stubs."""
    try:
        rows = core.missions.incomplete_missions(limit=50)
    except Exception:
        return []
    return [m for m in rows if not _is_status_self(m)]


def _recent(core: Any, limit: int = 1) -> List[Any]:
    """The most recent real missions, excluding status-question stubs.

    The stub filter runs over a window *before* the limit is applied: a status
    question writes its own ledger stub as the newest row, so ``list(limit=1)``
    would return that stub and filtering it out would leave nothing.
    """
    try:
        rows = core.missions.list(limit=max(50, limit))
    except Exception:
        return []
    return [m for m in rows if not _is_status_self(m)][:limit]


def _pending_approval(core: Any, mission: Any) -> Tuple[str, str, str]:
    """(confirmation id, what it wants, whether it is still pending).

    The id is the one recorded on the parked *step* -- what a person was shown.
    The engine's own store decides whether it is still alive, so an expired id
    is never reported as something that can still be answered.
    """
    row = _as_dict(mission)
    for step in row.get("steps") or []:
        if not isinstance(step, dict):
            continue
        found = _PARKED_CONFIRM.search(str(step.get("detail") or ""))
        if not found:
            continue
        confirmation_id = found.group(1)
        wants = str(step.get("title") or step.get("tool") or "").strip()
        still_pending = ""
        policy = getattr(core, "policy", None)
        if policy is not None:
            try:
                record = policy.get_confirmation(confirmation_id)
            except Exception:
                record = None
            if record is not None:
                still_pending = str(record.get("state") or "")
        return confirmation_id, wants, still_pending
    return "", "", ""


def _step_line(step: Any) -> str:
    if not isinstance(step, dict):
        return ""
    detail = str(step.get("detail") or "").strip()
    # The stored detail is tagged "[outcome:<kind>] ..."; the tag is for the
    # record, not for the person, so it is stripped here.
    detail = re.sub(r"^\[outcome:[a-z_]+\]\s*", "", detail)
    line = f"{step.get('step_id') or '?'} {step.get('title') or step.get('tool') or ''}" \
           f": {step.get('status') or 'pending'}"
    return f"{line} ({detail})" if detail else line


def _render(core: Any, mission: Any) -> str:
    """The status report, assembled only from what the record says."""
    row = _as_dict(mission)
    mission_id = str(row.get("mission_id") or "")
    state = str(row.get("state") or "unknown")
    verdict = str(row.get("verdict") or "unknown")
    goal = str(row.get("outcome") or row.get("request") or "").strip()

    parts: List[str] = [f"Mission {mission_id}: {goal or '(no goal recorded)'}."]
    parts.append(f"It is {state}.")

    steps = [_step_line(s) for s in (row.get("steps") or [])]
    steps = [s for s in steps if s]
    if steps:
        parts.append("Steps: " + "; ".join(steps) + ".")

    # A verdict of "unknown" is not a success and is not dressed up as one. It is
    # only mentioned for a mission that actually ran; a draft has nothing to judge.
    if state not in (MissionState.DRAFT.value, MissionState.PLANNED.value):
        if verdict == "verified":
            parts.append("Every acceptance condition was independently verified.")
        elif verdict == "failed":
            parts.append("A verification check failed, so this did not succeed.")
        elif verdict == "partial":
            parts.append("Some acceptance conditions were verified and some were not, "
                         "so the outcome is only partial.")
        else:
            parts.append("No acceptance condition was independently checked, so I "
                         "cannot call it complete -- the outcome is unknown.")

    confirmation_id, wants, still = _pending_approval(core, mission)
    if state == MissionState.AWAITING_APPROVAL.value:
        if confirmation_id:
            alive = "" if still in ("pending", "") else f" It now reads {still}."
            parts.append(
                f"It is waiting for your approval on \"{wants or 'a step'}\" "
                f"(confirmation {confirmation_id}).{alive}")
        else:
            parts.append("It is waiting for an approval, but the record names no "
                         "confirmation id to answer.")

    reason = str(row.get("reason") or "").strip()
    if reason:
        parts.append(f"Recorded reason: {reason.rstrip('.')}.")

    failed = [s for s in (row.get("steps") or [])
              if isinstance(s, dict) and s.get("status") == "failed"]
    if failed and state in (MissionState.FAILED.value,
                            MissionState.PARTIALLY_COMPLETED.value,
                            MissionState.BLOCKED.value):
        first = failed[0]
        detail = re.sub(r"^\[outcome:[a-z_]+\]\s*", "", str(first.get("detail") or ""))
        if detail:
            parts.append(f"The failing step was {first.get('step_id')}: {detail.rstrip('.')}.")

    evidence = [str(e) for e in (row.get("evidence") or []) if str(e)]
    if evidence:
        parts.append(f"Evidence: {', '.join(evidence[:4])}"
                     + (" ..." if len(evidence) > 4 else "") + ".")
    parts.append(f"Receipt: /missions/{mission_id}/receipt.")
    return " ".join(parts)


async def get_mission_status(ctx: ToolContext, mission_id: str = "",
                             focus: str = "") -> Any:
    """What is the state of my mission? Answered from the mission ledger."""
    core = getattr(ctx, "core", None)
    if core is None or getattr(core, "missions", None) is None:
        return fail("get_mission_status",
                    "I cannot reach the mission ledger right now, so I will not "
                    "guess at your mission's state.", device=ctx.device_id)

    # 1) An explicit mission id in the sentence wins outright.
    explicit = str(mission_id or "").strip()
    if explicit:
        mission = core.missions.get(explicit)
        if mission is None:
            return ok("get_mission_status",
                      f"I have no record of a mission {explicit!r}.",
                      device=ctx.device_id, found=False, mission_id=explicit)
        if _is_status_self(mission):
            return ok("get_mission_status",
                      "That id names a status question, not a mission of yours.",
                      device=ctx.device_id, found=False, mission_id=explicit)
        return ok("get_mission_status", _render(core, mission),
                  device=ctx.device_id, found=True,
                  mission_id=explicit, state=str(_as_dict(mission).get("state") or ""),
                  verdict=str(_as_dict(mission).get("verdict") or "unknown"))

    # 2) A mission this session itself created, joined through the audit ledger.
    bound = _session_mission(core, ctx.session_id)
    if bound is not None:
        row = _as_dict(bound)
        return ok("get_mission_status", _render(core, bound),
                  device=ctx.device_id, found=True,
                  mission_id=str(row.get("mission_id") or ""),
                  state=str(row.get("state") or ""),
                  verdict=str(row.get("verdict") or "unknown"))

    active = _active(core)
    if str(focus) == "last":
        # "what happened to my last mission" asks about a mission that has
        # already ended, so a still-open one is not the answer. Report the newest
        # mission that ran to an outcome; fall back to the newest open mission,
        # plainly saying it has not ended yet, rather than inventing one.
        ended = [m for m in _recent(core, limit=10)
                 if str(_as_dict(m).get("state") or "") not in
                 {s.value for s in _ACTIVE}]
        if ended:
            row = _as_dict(ended[0])
            return ok("get_mission_status", _render(core, ended[0]),
                      device=ctx.device_id, found=True,
                      mission_id=str(row.get("mission_id") or ""),
                      state=str(row.get("state") or ""),
                      verdict=str(row.get("verdict") or "unknown"))
        if active:
            return _ask_which(core, ctx, active)
        return ok("get_mission_status",
                  "No mission has run to an outcome yet, so there is nothing "
                  "to tell you about what happened to your last one.",
                  device=ctx.device_id, found=False)

    if str(focus) == "running":
        if len(active) == 1:
            row = _as_dict(active[0])
            return ok("get_mission_status", _render(core, active[0]),
                      device=ctx.device_id, found=True,
                      mission_id=str(row.get("mission_id") or ""),
                      state=str(row.get("state") or ""),
                      verdict=str(row.get("verdict") or "unknown"))
        if len(active) > 1:
            return _ask_which(core, ctx, active)
        recent = _recent(core, limit=1)
        tail = ""
        if recent:
            row = _as_dict(recent[0])
            tail = (f" The most recent mission is {row.get('mission_id')} "
                    f"({row.get('state')}).")
        return ok("get_mission_status", f"Nothing is running right now.{tail}",
                  device=ctx.device_id, found=False, running=False)

    # 3) The single active mission for this profile.
    if len(active) == 1:
        row = _as_dict(active[0])
        return ok("get_mission_status", _render(core, active[0]),
                  device=ctx.device_id, found=True,
                  mission_id=str(row.get("mission_id") or ""),
                  state=str(row.get("state") or ""),
                  verdict=str(row.get("verdict") or "unknown"))
    if len(active) > 1:
        return _ask_which(core, ctx, active)

    # 4) The most recent mission, when nothing is still owed.
    recent = _recent(core, limit=1)
    if not recent:
        return ok("get_mission_status",
                  "You have no missions recorded, so there is nothing to report.",
                  device=ctx.device_id, found=False)
    row = _as_dict(recent[0])
    return ok("get_mission_status", _render(core, recent[0]),
              device=ctx.device_id, found=True,
              mission_id=str(row.get("mission_id") or ""),
              state=str(row.get("state") or ""),
              verdict=str(row.get("verdict") or "unknown"))


def _ask_which(core: Any, ctx: ToolContext, candidates: List[Any]) -> Any:
    """Several missions are plausible and none is this session's: ask, never guess."""
    listed = "; ".join(_label(m) for m in candidates[:4])
    more = "" if len(candidates) <= 4 else f" (and {len(candidates) - 4} more)"
    return ok("get_mission_status",
              f"More than one mission is open, and I will not guess which you mean: "
              f"{listed}{more}. Which mission id should I report?",
              device=ctx.device_id, found=False, needs_selection=True,
              candidates=[_as_dict(m).get("mission_id") for m in candidates[:4]])


async def cancel_mission(ctx: ToolContext, mission_id: str = "") -> Any:
    """Cancel a mission through the ledger's own transition table.

    The HTTP route has done this since missions existed, but a tool did not, so
    "stop the mission" had no registered capability to reach and fell through to
    the general-knowledge answer. With no ``mission_id`` it cancels the single
    mission that is actually active, and refuses when that is ambiguous rather
    than guessing which one the person meant.
    """
    core = getattr(ctx, "core", None)
    service = getattr(core, "missions", None) if core is not None else None
    if service is None:
        return fail("cancel_mission",
                    "I cannot reach the mission ledger, so I will not claim I "
                    "stopped anything.", device=ctx.device_id)

    target = (mission_id or "").strip()
    if not target:
        # "The mission" means the one this conversation just opened, which is
        # usually still in draft — a mission on the board is not "running" in the
        # worker sense, and excluding draft made this answer "nothing is running"
        # about a mission the person was looking at.
        active = []
        for row in service.list(limit=50) or []:
            state = str(getattr(row, "state", "") or "")
            if state in ("draft", "planned", "running", "awaiting_approval",
                         "verifying", "partially_completed"):
                active.append(row)
        if not active:
            return fail("cancel_mission",
                        "Nothing is running, so there is no mission to stop.",
                        device=ctx.device_id)
        if len(active) > 1:
            names = ", ".join(str(getattr(m, "mission_id", "?")) for m in active[:4])
            return fail("cancel_mission",
                        f"{len(active)} missions are active ({names}); say which "
                        "one to stop.", device=ctx.device_id)
        target = str(getattr(active[0], "mission_id", ""))

    try:
        mission = service.transition(target, MissionState.CANCELLED, actor="user",
                                     reason="cancelled by voice request")
    except Exception as exc:  # noqa: BLE001 - a refusal is a real answer
        return fail("cancel_mission", f"Could not cancel {target}: {exc}",
                    device=ctx.device_id)

    return ok("cancel_mission",
              f"Cancelled mission {target}; it is now "
              f"{getattr(mission, 'state', 'cancelled')}.",
              device=ctx.device_id, mission_id=target,
              state=getattr(mission, "state", "cancelled"))


SPECS = [
    (
        ToolSpec(
            name="cancel_mission",
            description=(
                "Cancel the active mission (or a named one) through the mission "
                "ledger's own transition table. Refuses when several are active "
                "and none was named."
            ),
            agent="laptop",
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            reversible=False,
            allowed_devices=["laptop_main"],
            parameters={"mission_id": "string"},
            required_parameters=[],
            tags=["vantage", "mission", "cancel"],
        ),
        cancel_mission,
    ),
    (
        ToolSpec(
            name="get_mission_status",
            description=(
                "Report a mission's goal, state, per-step status, any pending "
                "approval, the verification verdict, the failure reason and its "
                "receipt, reading only the mission ledger. Asks which mission "
                "when several are plausible and says plainly when there is none."
            ),
            agent="laptop",
            risk=RiskLevel.READ,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"mission_id": "string", "focus": "string"},
            required_parameters=[],
            tags=["vantage", "read", "self", "mission", "status"],
        ),
        get_mission_status,
    ),
]