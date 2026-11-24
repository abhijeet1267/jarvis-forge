"""An approval that runs a step must also settle the mission it belongs to.

Measured 2026-11-24: a spoken "write a file called X with the content Y" parked
for approval; the operator approved through the real `/confirm` route; the file
was created and read back, and the reply said so. The mission, meanwhile, still
read `blocked` / "waiting for approval", its step `pending`, its condition
`pending`, with no evidence. The user was told it worked and the ledger said
nothing had been approved and nothing verified.

The gap was structural: the confirmation is minted by the command that parks the
step and answered in a *later* request. Only the confirmation record survives
that gap, and it did not carry the mission id -- so the approval path executed
the action, settled the job step, and had no way back to the mission.
"""

from __future__ import annotations

import asyncio

import pytest

@pytest.fixture()
def core(tmp_path, monkeypatch):
    # The rule planner resolves a bare filename against the file workspace, so
    # the workspace has to be the isolated tmp directory or the sentence is
    # refused before it ever reaches the approval path. `get_settings()` is an
    # lru_cache singleton, so the field is patched on that instance -- setting
    # the environment variable after the module imported would change nothing.
    from jarvis.config import get_settings
    from jarvis.core.orchestrator import JarvisCore

    monkeypatch.setattr(get_settings(), "file_workspace", str(tmp_path))
    return JarvisCore()

def _parked(core, tmp_path, name="note.txt"):
    from jarvis.core.models import CommandRequest

    response = asyncio.run(core.handle(CommandRequest(
        text=f"write a file called {name} with the content settled by the approval",
        source="dashboard", device_id="laptop_main", session_id="approval-settlement")))
    assert response.needs_confirmation, (
        f"the sentence was not parked for approval: {response.reply}")
    return response

def test_the_confirmation_records_the_mission_it_belongs_to(core, tmp_path):
    response = _parked(core, tmp_path)

    record = core.policy.get_confirmation(response.confirmation_id)
    assert record["mission_id"] == response.mission_id

def test_the_mission_is_blocked_while_it_waits(core, tmp_path):
    response = _parked(core, tmp_path)

    mission = core.missions.get(response.mission_id)
    assert mission.state == "blocked"
    assert [c.status for c in mission.conditions] == ["pending"]

def test_approving_settles_the_mission_as_verified(core, tmp_path):
    response = _parked(core, tmp_path)

    asyncio.run(core.resolve_confirmation(
        response.confirmation_id, True, "approval-settlement"))

    mission = core.missions.get(response.mission_id)
    assert mission.state == "completed", mission.reason
    assert mission.verdict() == "verified"
    assert [c.status for c in mission.conditions] == ["verified"]
    assert [s.status for s in mission.steps] == ["done"]
    assert (tmp_path / "note.txt").exists()

def test_the_verified_condition_cites_evidence_that_resolves(core, tmp_path):
    response = _parked(core, tmp_path)
    asyncio.run(core.resolve_confirmation(
        response.confirmation_id, True, "approval-settlement"))

    mission = core.missions.get(response.mission_id)
    evidence = mission.conditions[0].evidence
    assert evidence, "a verified condition with no evidence is a claim, not proof"

    known = {row.get("log_id") for row in core.audit.recent(limit=500)}
    assert set(evidence) <= known, "the receipt cites evidence the audit log cannot produce"

def test_denying_leaves_the_file_unwritten_and_the_mission_unverified(core, tmp_path):
    response = _parked(core, tmp_path)

    asyncio.run(core.resolve_confirmation(
        response.confirmation_id, False, "approval-settlement"))

    assert not (tmp_path / "note.txt").exists()
    mission = core.missions.get(response.mission_id)
    assert mission.verdict() != "verified"

# -- the approval must settle the step it was minted for -------------------

def _two_write_steps(core, tmp_path):
    """One mission, two steps, both `write_file` -- the shape that broke it."""
    from jarvis.core.missions import MissionState, MissionService

    service = core.missions
    mission = service.create(
        "write two notes",
        conditions=[],
        steps=[{"step_id": "S1", "title": "a", "tool": "write_file",
                "params": {"path": str(tmp_path / "a.txt"), "content": "A"}},
               {"step_id": "S2", "title": "b", "tool": "write_file",
                "params": {"path": str(tmp_path / "b.txt"), "content": "B"}}])
    service.transition(mission.mission_id, MissionState.PLANNED, actor="test")
    service.transition(mission.mission_id, MissionState.RUNNING, actor="test")
    service.mark_step(mission.mission_id, "S1", status="pending",
                      detail="awaiting approval", actor="test")
    service.mark_step(mission.mission_id, "S2", status="pending",
                      detail="awaiting approval", actor="test")
    return mission.mission_id

def test_an_approval_settles_the_named_step_not_the_first_match(core, tmp_path):
    """Measured 2026-11-24: an approval for S2 marked S1 done.

    Both steps run `write_file`, so a settlement that matched on the tool name
    picked whichever step came first and recorded work that never happened.
    """
    mission_id = _two_write_steps(core, tmp_path)

    core._settle_confirmed_mission(mission_id, "write_file", True, "wrote b.txt",
                                   mission_step="S2")

    statuses = {s.step_id: s.status for s in core.missions.get(mission_id).steps}
    assert statuses["S1"] == "pending", "the wrong step was settled"
    assert statuses["S2"] == "done"

def test_an_approval_that_names_no_step_settles_nothing(core, tmp_path):
    """An unnamed step is visible and fixable; a wrongly marked one is not."""
    mission_id = _two_write_steps(core, tmp_path)

    core._settle_confirmed_mission(mission_id, "write_file", True, "ran",
                                   mission_step="")

    statuses = {s.step_id: s.status for s in core.missions.get(mission_id).steps}
    assert statuses == {"S1": "pending", "S2": "pending"}

def test_the_confirmation_records_the_step_it_belongs_to(core, tmp_path):
    response = _parked(core, tmp_path)

    record = core.policy.get_confirmation(response.confirmation_id)
    assert record["mission_step"] == "S1"
