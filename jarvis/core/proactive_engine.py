"""Proactive intelligence synthesizer & hardware pairing readiness (Milestone M5).

Read-only proactive intelligence layer that inspects live OS telemetry, upcoming
calendar events, failed/overdue work items, and peripheral gateways (Home
Assistant, ROS 2 robotics bridge, Android companion TLS gateway) to surface
prioritized, actionable suggestions — never executing mutating actions on its
own.

Honesty invariants:
* Every peripheral reports one of four truthful states: ``configured_online``,
  ``configured_offline``, ``simulated``, or ``not_configured``.
* Never fabricates calendar events, device telemetry, or online status.
* Suggestions are strictly advisory until the owner approves/invokes them.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional


@dataclass(frozen=True)
class ProactiveSuggestion:
    """One prioritized, read-only proactive recommendation."""

    suggestion_id: str
    kind: str  # "meeting_prep" | "resource_pressure" | "attention_action" | "hardware_alert"
    priority: str  # "high" | "medium" | "low"
    title: str
    detail: str
    recommended_action: str = ""
    requires_approval: bool = False
    meta: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "suggestion_id": self.suggestion_id,
            "kind": self.kind,
            "priority": self.priority,
            "title": self.title,
            "detail": self.detail,
            "recommended_action": self.recommended_action,
            "requires_approval": self.requires_approval,
            "meta": dict(self.meta),
        }


_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}


def _classify_gateway_readiness(
    name: str,
    status: Dict[str, Any],
    *,
    setup_hint: str,
) -> Dict[str, Any]:
    """Map a gateway status dict into an honest readiness record."""
    online = bool(status.get("online"))
    simulated = bool(status.get("simulated"))
    mode = str(status.get("mode") or "").strip().lower()
    bridge_error = str(status.get("bridge_error") or "").strip()

    if simulated or mode in ("simulated", "mock", "demo"):
        state = "simulated"
        ready = False
        next_step = setup_hint
    elif online:
        state = "configured_online"
        ready = True
        next_step = "Ready for gated commands."
    elif bridge_error or mode in ("live", "http", "ros2", "mqtt", "home_assistant"):
        state = "configured_offline"
        ready = False
        next_step = f"Check bridge connectivity ({bridge_error or 'unreachable'})."
    else:
        state = "not_configured"
        ready = False
        next_step = setup_hint

    return {
        "subsystem": name,
        "state": state,
        "ready": ready,
        "mode": mode or "unconfigured",
        "online": online,
        "simulated": simulated,
        "bridge_error": bridge_error,
        "next_step": next_step,
    }


def hardware_pairing_readiness(
    *,
    home_status: Optional[Dict[str, Any]] = None,
    robot_status: Optional[Dict[str, Any]] = None,
    companion_status: Optional[Dict[str, Any]] = None,
    paired_devices: Optional[int] = None,
) -> Dict[str, Any]:
    """Unified, honest pairing & connection readiness for HA, ROS 2, and Android."""
    if home_status is None:
        try:
            from ..home.gateway import get_home_gateway

            home_status = get_home_gateway().status()
        except Exception as exc:
            home_status = {"online": False, "bridge_error": str(exc)[:160]}

    if robot_status is None:
        try:
            from ..robotics.gateway import get_robot_gateway

            robot_status = get_robot_gateway().status()
        except Exception as exc:
            robot_status = {"online": False, "bridge_error": str(exc)[:160]}

    if companion_status is None:
        try:
            from ..companion.server import get_companion_server
            from ..config import get_settings

            st = get_companion_server(get_settings()).status()
            companion_status = {
                "running": bool(st.running),
                "port": st.port,
                "detail": st.detail,
            }
        except Exception as exc:
            companion_status = {"running": False, "detail": str(exc)[:160]}

    home_rec = _classify_gateway_readiness(
        "home_assistant",
        home_status,
        setup_hint="Set Home Assistant URL and long-lived access token in Settings to exit simulated mode.",
    )
    home_rec["device_count"] = int(home_status.get("device_count") or 0)

    robot_rec = _classify_gateway_readiness(
        "ros2_robotics",
        robot_status,
        setup_hint="Configure a live ROS 2 / robot bridge endpoint to replace simulated mode.",
    )
    robot_rec["robot_count"] = int(robot_status.get("robot_count") or 0)
    robot_rec["faults"] = robot_status.get("faults") or 0

    comp_running = bool(companion_status.get("running"))
    paired_count = int(paired_devices or 0)
    if comp_running and paired_count > 0:
        comp_state = "configured_online"
        comp_next = f"{paired_count} paired companion device(s) ready over TLS."
    elif comp_running:
        comp_state = "configured_online"
        comp_next = "Companion TLS gateway is running; issue a pairing QR code via POST /companion/pairing-code."
    else:
        comp_state = "not_configured"
        comp_next = str(
            companion_status.get("detail")
            or "Enable LAN mode to start the TLS companion gateway on :8766."
        )

    android_rec = {
        "subsystem": "android_companion",
        "state": comp_state,
        "ready": comp_running and paired_count > 0,
        "running": comp_running,
        "port": companion_status.get("port"),
        "paired_devices": paired_count,
        "next_step": comp_next,
    }

    subsystems = [home_rec, robot_rec, android_rec]
    return {
        "timestamp": time.time(),
        "ready_count": sum(1 for s in subsystems if s["ready"]),
        "total_subsystems": len(subsystems),
        "subsystems": {s["subsystem"]: s for s in subsystems},
    }


def synthesize_proactive_brief(
    *,
    now: Optional[datetime] = None,
    pressure: Optional[Dict[str, Any]] = None,
    upcoming_events: Optional[List[Dict[str, Any]]] = None,
    attention_items: Optional[List[Dict[str, Any]]] = None,
    hardware_readiness: Optional[Dict[str, Any]] = None,
    lookahead_minutes: int = 30,
) -> Dict[str, Any]:
    """Generate a prioritized, strictly read-only proactive briefing."""
    current = now or datetime.now().astimezone()
    suggestions: List[ProactiveSuggestion] = []

    # 1. System thermal & memory pressure trigger.
    snap = pressure or {}
    thermal = str(snap.get("thermal_state") or "unknown").strip().lower()
    free_gb = snap.get("free_memory_gb")
    if thermal in ("serious", "critical"):
        suggestions.append(
            ProactiveSuggestion(
                suggestion_id="pressure_thermal",
                kind="resource_pressure",
                priority="high",
                title=f"Thermal state is {thermal}",
                detail="Heavy local models will step down to fast/cloud routes to prevent throttling.",
                recommended_action="Switch active routing to 9Router Claude API or unload large local models.",
                meta={"thermal_state": thermal, "free_memory_gb": free_gb},
            )
        )
    elif isinstance(free_gb, (int, float)) and free_gb < 6.0:
        suggestions.append(
            ProactiveSuggestion(
                suggestion_id="pressure_memory",
                kind="resource_pressure",
                priority="medium",
                title=f"Low unified memory headroom ({free_gb:.1f} GB free)",
                detail="Keep heavy local models unloaded or route through 9Router Claude API.",
                recommended_action="POST /ai/local-models/unload with all=true",
                meta={"free_memory_gb": free_gb},
            )
        )

    # 2. Upcoming calendar meeting prep trigger.
    horizon = current + timedelta(minutes=max(5, int(lookahead_minutes)))
    for idx, ev in enumerate(upcoming_events or ()):
        start_raw = ev.get("start")
        if not start_raw:
            continue
        try:
            start_dt = (
                start_raw
                if isinstance(start_raw, datetime)
                else datetime.fromisoformat(str(start_raw))
            )
            if start_dt.tzinfo is None:
                start_dt = start_dt.astimezone()
        except Exception:
            continue
        if current <= start_dt <= horizon:
            mins = max(1, int((start_dt - current).total_seconds() // 60))
            title = str(ev.get("title") or "Untitled meeting")
            suggestions.append(
                ProactiveSuggestion(
                    suggestion_id=f"meeting_prep_{idx + 1}",
                    kind="meeting_prep",
                    priority="high" if mins <= 10 else "medium",
                    title=f"Upcoming meeting in {mins} min: {title}",
                    detail="Assemble related emails, open planner tasks, and talking points.",
                    recommended_action=f"POST /meetings/prepare for {title!r}",
                    meta={"title": title, "minutes_until_start": mins},
                )
            )

    # 3. Unacknowledged attention items (failed jobs / overdue tasks).
    for idx, item in enumerate(attention_items or ()):
        if item.get("acknowledged"):
            continue
        kind = str(item.get("kind") or "attention")
        title = str(item.get("title") or "Item needs attention")
        suggestions.append(
            ProactiveSuggestion(
                suggestion_id=f"attention_{idx + 1}",
                kind="attention_action",
                priority="high" if "failed" in kind or "overdue" in kind else "medium",
                title=title,
                detail=str(item.get("detail") or ""),
                recommended_action=f"Inspect on {item.get('surface') or 'planner'} surface",
                meta={"attention_kind": kind, "ref": item.get("ref", "")},
            )
        )

    # 4. Hardware bridge faults / offline alerts.
    hw = hardware_readiness or {}
    for sub_name, sub in (hw.get("subsystems") or {}).items():
        if sub.get("state") == "configured_offline":
            suggestions.append(
                ProactiveSuggestion(
                    suggestion_id=f"hw_offline_{sub_name}",
                    kind="hardware_alert",
                    priority="high",
                    title=f"{sub_name} bridge is offline",
                    detail=str(sub.get("bridge_error") or sub.get("next_step") or ""),
                    recommended_action=str(sub.get("next_step") or ""),
                    meta={"subsystem": sub_name},
                )
            )

    suggestions.sort(key=lambda s: (_PRIORITY_RANK.get(s.priority, 9), s.suggestion_id))
    return {
        "timestamp": current.isoformat(),
        "count": len(suggestions),
        "high_priority_count": sum(1 for s in suggestions if s.priority == "high"),
        "suggestions": [s.as_dict() for s in suggestions],
        "advisory_only": True,
    }


__all__ = [
    "ProactiveSuggestion",
    "hardware_pairing_readiness",
    "synthesize_proactive_brief",
]
