"""Mission Control's Run submits the confirmation the mission is waiting on.

Reproduced live on MIS-79a0da159e25: S2 was approved through
`/missions/{id}/steps/S2/decide`, which rewrote its detail to "approved by the
operator; confirmation CONF-4de9..." and left it pending. Both of the step's own
paths then worked, but the mission-level Run could not settle a *second* parked
step, because the client found the confirmation by scanning step details for
`"confirmation "` and taking the first hit -- which is the earlier step's spent
id. The backend is the side that knows which step is parked, so it now reports
it and the app reads that instead.
"""

from __future__ import annotations

from jarvis.api.missions_routes import _parked_confirmation


class _Step:
    def __init__(self, step_id: str, status: str, detail: str) -> None:
        self.step_id = step_id
        self.status = status
        self.detail = detail


class _Mission:
    def __init__(self, steps) -> None:
        self.steps = steps


def test_the_parked_step_wins_over_an_earlier_spent_confirmation():
    mission = _Mission([
        _Step("S1", "done", "ok"),
        # Already approved and executed: its id stays in the detail for the
        # runner's own resume check, but it is spent.
        _Step("S2", "done", "[outcome: succeeded] approved by the operator; "
                            "confirmation CONF-aaaaaaaaaaaa"),
        _Step("S3", "pending", "awaiting approval: requires approval before it "
                               "may run; confirmation CONF-bbbbbbbbbbbb"),
    ])

    assert _parked_confirmation(mission) == "CONF-bbbbbbbbbbbb"


def test_an_approved_but_not_yet_run_step_is_the_parked_one():
    """The state after Allow and before Run: pending, with its own id."""
    mission = _Mission([
        _Step("S1", "done", "ok"),
        _Step("S2", "pending", "approved by the operator; confirmation CONF-cccc"),
    ])

    assert _parked_confirmation(mission) == "CONF-cccc"


def test_a_mission_with_nothing_parked_reports_nothing():
    mission = _Mission([
        _Step("S1", "done", "ok"),
        _Step("S2", "done", "approved by the operator; confirmation CONF-dddd"),
    ])

    assert _parked_confirmation(mission) == ""


def test_prose_about_requiring_confirmation_is_not_an_id():
    """The detail explains "requires confirmation" before it names one."""
    mission = _Mission([
        _Step("S2", "pending",
              "awaiting approval: requires approval before it may run "
              "(level 3 (destructive) action requires confirmation); a mission "
              "does not supply that approval; confirmation CONF-eeee"),
    ])

    assert _parked_confirmation(mission) == "CONF-eeee"