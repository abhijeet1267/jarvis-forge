"""A finished mission's outcome is remembered, and only what was observed.

The gap: missions recorded their result in their own tables and wrote nothing
anywhere a later request could reach. "What did I do about the billing export"
had no answer beyond re-reading the mission list.

The honesty rule is the part worth pinning hardest. A mission whose steps ran
but whose conditions were never checked is remembered as exactly that. Writing
a confident summary of an unverified outcome is how a memory system starts
producing invented truth, and it is indistinguishable from a real fact once it
is stored.
"""

from __future__ import annotations

import uuid

import pytest

from jarvis.core.missions import Mission, MissionStep, SuccessCondition
from jarvis.memory.missions import (
    memory_for_mission,
    recall_mission_memory,
    remember_mission,
)

def _mission(state: str, conditions=None, request="write the export",
             scope=None) -> Mission:
    # A fresh id per mission: these tests share the session database, and the
    # idempotency rule is per mission -- a reused id would make the second test
    # a no-op and read as a product failure rather than the test's own artefact.
    return Mission(
        mission_id=f"MIS-{uuid.uuid4().hex[:12]}", request=request, outcome="",
        state=state, scope=scope or {},
        steps=[MissionStep(step_id="S1", title="write")],
        conditions=list(conditions or []))

def _condition(status: str, statement="the export exists", observation=""):
    return SuccessCondition("C1", statement, "", status, observation)

# -- what gets remembered --------------------------------------------------

def test_a_verified_mission_is_remembered_as_confirmed():
    memory = memory_for_mission(_mission("completed", [
        _condition("verified", observation="/tmp/export.csv (sha256:abc)")]))

    assert memory["verdict"] == "verified"
    assert memory["confidence"] == 1.0
    assert "Confirmed" in memory["content"]
    assert "/tmp/export.csv" in memory["content"]

def test_a_mission_that_verified_nothing_is_not_remembered_as_success():
    """The case that matters: the steps ran, nobody checked."""
    memory = memory_for_mission(_mission("partially_completed", [
        _condition("unknown", observation="")]))

    assert memory["verdict"] == "unverified"
    assert memory["confidence"] < 1.0
    assert "nothing was independently verified" in memory["content"]
    assert "Confirmed" not in memory["content"]

def test_a_failed_condition_is_remembered_as_not_achieved():
    memory = memory_for_mission(_mission("failed", [
        _condition("failed", observation="does not exist")]))

    assert memory["verdict"] == "failed"
    assert "NOT achieved" in memory["content"]

def test_a_partly_verified_mission_says_which_part():
    mission = _mission("partially_completed", [
        SuccessCondition("C1", "a.txt exists", "", "verified", "seen"),
        SuccessCondition("C2", "b.txt exists", "", "unknown", ""),
    ])

    memory = memory_for_mission(mission)

    assert memory["verdict"] == "partial"
    assert "a.txt exists" in memory["content"]
    assert "not checked" in memory["content"]
    assert "b.txt exists" in memory["content"]

def test_an_unfinished_mission_is_not_remembered():
    assert memory_for_mission(_mission("running")) is None
    assert memory_for_mission(_mission("awaiting_approval")) is None

def test_the_project_is_carried_into_the_memory():
    mission = _mission("completed", [_condition("verified")],
                       scope={"workspace_id": "WS-1", "project": "billing"})

    memory = memory_for_mission(mission)

    assert memory["project_id"] == "WS-1"
    assert "billing" in memory["content"]

# -- persistence and idempotency -------------------------------------------

def test_remembering_the_same_mission_twice_writes_once():
    mission = _mission("completed", [_condition("verified")])

    first = remember_mission(mission)
    second = remember_mission(mission)

    assert first, "the first write did not produce a memory id"
    assert second is None, "the same mission was remembered twice"
def test_the_memory_can_be_recalled_by_mission_id():
    mission = _mission("completed", [_condition("verified")])
    memory_id = remember_mission(mission)

    item = recall_mission_memory(mission.mission_id)

    assert item is not None
    assert item.id == memory_id
    assert f"mission:{mission.mission_id}" in item.tags
    assert "verdict:verified" in item.tags

def test_an_unverified_memory_stays_low_confidence_when_stored():
    mission = _mission("partially_completed", [_condition("unknown")])
    remember_mission(mission)

    item = recall_mission_memory(mission.mission_id)

    assert item.confidence < 1.0
    assert "verdict:unverified" in item.tags
