"""A companion's receipt is a receipt, not the machine's internal record.

The phone needs to answer "did my mission finish, and did it verify?". It does
not need the authorization scope, the plan revision, the recovery bookkeeping,
or the arguments each tool was called with -- those carry paths, values and
device ids. The projection is an allow-list on purpose: a field added to
``Mission.to_dict`` later must reach a handset only once someone decides it
should, rather than by default.
"""

from __future__ import annotations

from jarvis.api.missions_routes import _companion_dump, _dump
from jarvis.core.missions import Mission, MissionStep, SuccessCondition


def _mission() -> Mission:
    return Mission(
        mission_id="MIS-x",
        request="write a note into TextEdit",
        outcome="a note exists",
        scope={"origin_device": "phone_9a4b6994", "origin_surface": "mobile"},
        steps=[MissionStep(step_id="S1", title="write", tool="desktop_set_element_value",
                           params={"value": "secret", "path": "/private/x"}, detail="ok")],
        conditions=[SuccessCondition(condition_id="C1",
                                     statement="the note holds the text")],
        intent={"capabilities": ["desktop_set_element_value"]},
    )


def test_a_companion_receipt_carries_the_verdict():
    receipt = _companion_dump(_mission())

    for key in ("mission_id", "state", "verdict", "steps", "conditions", "reason"):
        assert key in receipt, key
    assert receipt["mission_id"] == "MIS-x"
    assert receipt["steps"][0]["step_id"] == "S1"


def test_a_companion_receipt_does_not_carry_the_internal_record():
    receipt = _companion_dump(_mission())

    for leaked in ("intent", "plan_revision", "recovery_attempts", "graph_errors",
                   "version"):
        assert leaked not in receipt, leaked
    # Tool arguments are the sharpest case: a path or a value the mission was
    # called with is disclosure a receipt never required.
    assert "params" not in receipt["steps"][0]


def test_the_operator_still_gets_the_whole_record():
    """Minimisation applies to the companion, not to the machine's own console."""
    full = _dump(_mission())

    assert "intent" in full
    assert "plan_revision" in full
    assert "params" in full["steps"][0]


def test_a_condition_is_projected_without_its_verifier_internals():
    receipt = _companion_dump(_mission())

    assert set(receipt["conditions"][0]) <= {
        "condition_id", "statement", "status", "observation"}