"""The execution-authority invariants every entry point shares.

Vantage reaches execution through several front doors -- chat (``/command``),
voice, missions (``/missions/{id}/run``), the generic confirmation hub
(``/confirm/{id}``), the coding tool, and the phone companion gateway. Phase III
asked for one authority model across all of them. This module does not restate
that claim; it pins the handful of properties the whole product depends on, and
it runs them against the real modules, not against strings in the source.

Each test asserts an invariant of the machinery that actually decides and runs an
action:

1. A confirmation id resolves once -- a second resolve returns the already-decided
   record and never re-executes.
2. An expired confirmation cannot be approved; nothing runs.
3. A revoked device's live session can no longer collect its queue.
4. A policy refusal produces no executed action -- the engine returns
   CONFIRM/BLOCK, and the planner declines a tool it cannot propose.
5. A verifier of an unknown kind yields UNKNOWN, never VERIFIED.

See ``docs/AUTHORITY_MAP.md`` for the entry-point -> gate -> execution map these
invariants are drawn from, and for where the paths diverge.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from jarvis.core.models import (
    DeviceSpec,
    Plan,
    PlannedAction,
    PolicyDecision,
)
from jarvis.core.mission_runner import MissionRunner, _verifier_from_spec
from jarvis.core.missions import ConditionStatus
from jarvis.core.planner import Intent, RulePlanner
from jarvis.tools import build_default_registry


@pytest.fixture()
def engine(core):
    """The session core's real permission engine."""
    return core.policy


def _pending_delete(core, path: Path, *, device: str = "laptop_main") -> str:
    """Create a real pending confirmation for deleting ``path``; return its id."""
    action = PlannedAction(step_id=1, tool="delete_file",
                           params={"path": str(path)}, device=device)
    verdict = core.policy.evaluate(action, session_id="authority-test")
    assert verdict.decision is PolicyDecision.CONFIRM, verdict.reason
    assert verdict.confirmation_id, "a CONFIRM verdict minted no confirmation id"
    return verdict.confirmation_id


# ---------------------------------------------------------------------------
# 1. A confirmation id resolves once
# ---------------------------------------------------------------------------

async def test_a_confirmation_resolves_only_once(core, engine, tmp_path):
    """The second resolve returns the already-decided record and runs nothing.

    This is the property that stops a single approval being spent twice -- the
    replay that Phase 9 was built to close.
    """
    victim = tmp_path / "once.txt"
    victim.write_text("PRECIOUS")

    cid = _pending_delete(core, victim)

    first = await core.resolve_confirmation(cid, True, session_id="laptop",
                                            approver_session="laptop")
    assert first.decision is PolicyDecision.EXECUTE, first.reply
    assert [a.tool for a in first.actions] == ["delete_file"]
    assert not victim.exists(), "the approved deletion did not run"

    # The record is now decided, not pending.
    assert core.policy.get_confirmation(cid)["state"] == "approved"

    # A second resolve of the *same* id must not execute again. The victim is
    # already gone, so we assert on the transport of the decision: BLOCK, no
    # actions, and the reply says it was already answered.
    second = await core.resolve_confirmation(cid, True, session_id="laptop",
                                             approver_session="laptop")
    assert second.decision is PolicyDecision.BLOCK
    assert second.actions == [], "a spent confirmation executed a second time"
    assert "already" in second.reply


async def test_the_engine_resolve_returns_the_decided_record_unchanged(core, engine, tmp_path):
    """``PolicyEngine.resolve`` itself is idempotent once a record is decided.

    The orchestrator relies on this: it refuses to run unless the engine actually
    moved the record to approved. Pin the engine-level contract directly so a
    regression there is caught even if the orchestrator grew a second path.
    """
    victim = tmp_path / "engine.txt"
    victim.write_text("KEEP")
    cid = _pending_delete(core, victim)

    decided = engine.resolve(cid, True, approver_session="laptop")
    assert decided["state"] == "approved"

    # Resolving again returns the same decided record; it does not flip back to
    # pending and it does not mint a new decision.
    again = engine.resolve(cid, False, approver_session="laptop")
    assert again["state"] == "approved", "a decided record was re-decided"
    assert engine.get_confirmation(cid)["state"] == "approved"


# ---------------------------------------------------------------------------
# 2. An expired confirmation cannot be approved
# ---------------------------------------------------------------------------

async def test_an_expired_confirmation_cannot_be_approved(core, engine, tmp_path):
    """Past its window, an approval is refused and the action never runs."""
    victim = tmp_path / "expired.txt"
    victim.write_text("PRECIOUS")

    original_timeout = core.settings.confirm_timeout
    core.settings.confirm_timeout = 1
    try:
        cid = _pending_delete(core, victim)
        time.sleep(2.1)  # outlive the 1s window
        response = await core.resolve_confirmation(cid, True, session_id="laptop",
                                                   approver_session="laptop")
    finally:
        core.settings.confirm_timeout = original_timeout

    assert response.decision is PolicyDecision.BLOCK
    assert response.actions == [], "an expired approval executed an action"
    assert victim.exists(), "the target of an expired approval was touched"
    assert "expired" in response.reply
    assert engine.get_confirmation(cid)["state"] == "expired"


# ---------------------------------------------------------------------------
# 3. A revoked device's session cannot collect
# ---------------------------------------------------------------------------

def test_a_revoked_device_session_cannot_collect():
    """A live session bound to a device loses collection the moment it is revoked.

    Measurement note in ``gateway._device_is_still_trusted``: before the fix a
    revoked device kept acting for the rest of its 8-hour session, because only
    expiry was checked. The queue check is the same fact and must agree with it.
    """
    from jarvis.companion import gateway as gw
    from jarvis.registry.devices import get_device_registry

    device_id = "authority-probe-device"
    registry = get_device_registry()
    registry.register(DeviceSpec(device_id=device_id, type="phone",
                                 platform="android", auth_state="paired"))
    token = gw.create_session("phone", "10.0.0.7", device_id, can_act=True)
    try:
        # Control: a paired, entitled session may collect.
        assert gw.session_may_collect(token) is True

        registry.set_auth_state(device_id, "revoked", key_ref="")

        # The validation call the proxy actually makes first (`validated_binding`)
        # ends the session; after it, collection must be refused.
        assert gw.validated_binding(token) == ("", False)
        assert gw.session_may_collect(token) is False, (
            "a revoked device's session could still drain its queue")
    finally:
        gw.revoke_session(token)
        try:
            registry.db.execute("DELETE FROM devices WHERE device_id = ?", (device_id,))
        except Exception:  # noqa: BLE001 - best-effort cleanup of a probe row
            pass
        registry._cache.pop(device_id, None)  # noqa: SLF001 - test-only teardown


# ---------------------------------------------------------------------------
# 4. A policy refusal produces no executed action
# ---------------------------------------------------------------------------

def test_a_confirmed_only_action_is_never_auto_executed(core, tmp_path):
    """The engine returns CONFIRM (not EXECUTE) for a confirmation-gated tool."""
    target = tmp_path / "gated.txt"
    action = PlannedAction(step_id=1, tool="delete_file",
                           params={"path": str(target)}, device="laptop_main")
    verdict = core.policy.evaluate(action, session_id="authority-test")
    assert verdict.decision is PolicyDecision.CONFIRM
    # A CONFIRM is an ask, and an ask that carried no id could not be answered.
    assert verdict.confirmation_id
    assert target.exists() is False  # nothing has run yet


def test_an_unknown_tool_is_blocked_by_the_engine(core):
    """A tool the registry does not have is a BLOCK, never a silent pass."""
    action = PlannedAction(step_id=1, tool="tool_that_does_not_exist_zzz",
                           params={}, device="laptop_main")
    verdict = core.policy.evaluate(action, session_id="authority-test")
    assert verdict.decision is PolicyDecision.BLOCK
    assert "unknown tool" in verdict.reason
    assert verdict.confirmation_id is None


def test_the_planner_declines_a_tool_it_cannot_propose():
    """A planner route naming a tool that is not registered produces no action.

    The plan carries a ``capability_missing`` reply and an empty action list --
    so nothing reaches the permission engine, nothing is executed, and the
    refusal is visible rather than a silent drop.
    """
    planner = RulePlanner(build_default_registry())
    plan: Plan = planner._to_plan("frobnicate the widget",
                                  Intent("probe", tool="absent_tool_zzz"))
    assert plan.actions == [], "the planner proposed an unregistered tool"
    assert plan.reply_kind == "capability_missing"
    assert "absent_tool_zzz" in (plan.direct_reply or "")


# ---------------------------------------------------------------------------
# 5. An unknown verifier kind yields UNKNOWN, never VERIFIED
# ---------------------------------------------------------------------------

def _build_mission_with_verifier(service, spec_dict):
    """Create and run a mission whose single condition carries ``spec_dict``."""
    mission = service.create(
        "authority test request",
        conditions=[{"statement": "something happened", "verifier": spec_dict}],
        steps=[{"title": "do it", "tool": "read_file"}],
    )
    return mission


async def test_an_unknown_verifier_kind_is_unknown_not_verified():
    """A condition naming a kind no observer implements stays UNKNOWN.

    ``_verifier_from_spec`` returns None for anything it does not recognise, and
    the runner records UNKNOWN for a condition with no verifier -- "nobody
    looked", which is not a pass and must never become VERIFIED.
    """
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    service = MissionService(get_db())
    mission = _build_mission_with_verifier(service, {"kind": "no_such_observer_kind"})

    def work(step, m):
        class _Ok:
            ok = True
            message = "ran"
        return _Ok()

    def allow(step, m):
        return {"allowed": True, "reason": "test gate"}

    runner = MissionRunner(service, execute_step=work, permission=allow)
    done = await runner.run(mission.mission_id)  # no verifiers supplied

    condition = done.conditions[0]
    assert condition.status == ConditionStatus.UNKNOWN.value, condition.status
    assert condition.status != ConditionStatus.VERIFIED.value
    assert done.verdict() != "verified"


def test_verifier_from_spec_rejects_unknown_and_malformed_specs():
    """The resolver refuses every spec it cannot map to a real observer."""
    assert _verifier_from_spec('{"kind": "made_up"}', "C1") is None
    assert _verifier_from_spec("not json at all", "C1") is None
    assert _verifier_from_spec("", "C1") is None
    assert _verifier_from_spec("[1, 2, 3]", "C1") is None

class TestTheCodingRouteIsGatedLikeEveryOtherFrontDoor:
    """Found by the authority audit, fixed, and pinned here.

    `/coding/tasks` called `run_coding_agent` directly with no policy.evaluate
    and no confirmation, while the tool declares requires_confirmation=True and
    the route's own docstring claimed "Confirmation-gated". The same EXTERNAL
    capability was confirmed from /command and ungated from this route.
    """

    def test_starting_a_coding_task_requires_confirmation(self):
        import importlib, os
        from fastapi.testclient import TestClient

        api = importlib.import_module("jarvis.api.app")
        client = TestClient(api.app, base_url="http://127.0.0.1")
        # Use the token the APP is configured with, not a hardcoded path: the
        # test suite may run against an isolated JARVIS_HOME, and reading
        # ~/.jarvis-forge would then present a token the app does not accept.
        tok = str(getattr(api.get_core().settings, "api_token", "") or "")
        if not tok:
            import pytest
            pytest.skip("the app has no configured api token")

        response = client.post("/coding/tasks",
                               json={"goal": "add a docstring", "path": "/tmp"},
                               headers={"X-JARVIS-Token": tok})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body.get("needs_confirmation") is True, (
            "the coding route started an agent without asking for confirmation")
        assert body.get("confirmation_id"), "no confirmation id was issued"
