"""Phase 7 regression tests: lock/unlock physical-gate routing, short-form app launch,
clock-only calendar parsing, and fast O(L) edit-distance-1 equivalence."""

from __future__ import annotations

from jarvis.core.models import PolicyDecision
from jarvis.core.planner import RulePlanner
from jarvis.registry.devices import DeviceRegistry
from jarvis.registry.tools import ToolRegistry
from jarvis.security.policy import PermissionEngine
from jarvis.security.risk import RiskClassifier
from jarvis.tools import build_default_registry


def _planner() -> tuple[RulePlanner, ToolRegistry]:
    reg = build_default_registry()
    return RulePlanner(reg), reg


def test_lock_and_unlock_front_door_route_to_control_home_device_behind_physical_gate():
    planner, reg = _planner()
    policy = PermissionEngine(reg, DeviceRegistry())
    classifier = RiskClassifier()

    for phrase, expected_action in (
        ("lock the front door", "lock"),
        ("unlock the front door", "unlock"),
    ):
        plan = planner.parse(phrase)
        assert plan.actions, f"Expected routed action for {phrase!r}"
        action = plan.actions[0]
        assert action.tool == "control_home_device"
        assert action.params["action"] == expected_action
        assert "front door" in action.params["device"].lower()

        spec = reg.get("control_home_device")
        assert spec is not None
        dec, reason = classifier.decide(spec, action.params)
        assert dec == PolicyDecision.CONFIRM
        assert "physical" in reason.lower() or "security" in reason.lower() or "confirm" in reason.lower()
        res = policy.evaluate(action)
        assert res.decision == PolicyDecision.CONFIRM


def test_single_word_and_truncated_safari_route_to_open_application():
    planner, _reg = _planner()

    for phrase in ("safari", "safar"):
        plan = planner.parse(phrase)
        assert plan.actions, f"Expected open_application for {phrase!r}"
        assert plan.actions[0].tool == "open_application"
        assert plan.actions[0].params["app"] == "safari"


def test_clock_only_calendar_event_defaults_to_today():
    planner, _reg = _planner()
    plan = planner.parse("create a calendar event lunch with sam at 1pm")
    assert plan.actions, "Expected create_event action for clock-only calendar phrase"
    action = plan.actions[0]
    assert action.tool == "create_event"
    assert action.params["title"].lower() == "lunch with sam"
    assert "T13:00:00" in action.params["start"]


def test_fast_edit_distance_one_matches_dp_distance():
    pairs = [
        ("open", "opne"),
        ("safar", "safari"),
        ("safari", "safar"),
        ("safari", "safaro"),
        ("battery", "battry"),
        ("battery", "baterry"),
        ("hello", "world"),
        ("root", "robot"),
        ("status", "status"),
        ("a", "ab"),
        ("ab", "ba"),
        ("abcd", "abdc"),
        ("abcd", "acbd"),
        ("abcd", "dcba"),
    ]
    for a, b in pairs:
        assert RulePlanner._is_edit_distance_one(a, b) == (RulePlanner._edit_distance(a, b) == 1), (
            f"Mismatch for ({a!r}, {b!r})"
        )


def test_mission_completion_does_not_rebuild_tool_registry():
    from unittest.mock import patch
    from jarvis.core.missions import ConditionStatus, MissionService, MissionState
    from jarvis.db.database import get_db

    svc = MissionService(get_db())
    m = svc.create(
        "check time",
        outcome="report current time",
        conditions=[{"condition_id": "C1", "statement": "time reported"}],
        steps=[{"step_id": "S1", "title": "read time", "tool": "get_time"}],
    )
    svc.transition(m.mission_id, MissionState.PLANNED)
    svc.transition(m.mission_id, MissionState.RUNNING)
    svc.mark_step(m.mission_id, "S1", status="done")
    svc.record_condition(m.mission_id, "C1", status=ConditionStatus.VERIFIED, observation="ok")
    svc.transition(m.mission_id, MissionState.VERIFYING)

    with patch("jarvis.tools.build_default_registry", side_effect=AssertionError("should not rebuild")):
        done = svc.transition(m.mission_id, MissionState.COMPLETED)
    assert done.state == MissionState.COMPLETED.value
