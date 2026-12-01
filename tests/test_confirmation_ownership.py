"""A mission-owned confirmation is answered on the mission, not from a chat.

`GET /confirmations` returns every pending confirmation, including those a
mission step raised. `policy.resolve` refuses mission-owned ones by design, so a
client that offers a generic Approve button for them is offering something that
can never work.

The backend sends `requested_surface` for exactly this reason. These tests pin
that the distinction is available and that the refusal still holds -- the point
is not to make the generic route accept them, but to let a client route them.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.core.models import PlannedAction
from jarvis.core.orchestrator import JarvisCore

def _mint(core, *, surface: str, session: str):
    action = PlannedAction(tool="write_file",
                           params={"path": "/tmp/vantage-conf-probe.txt", "content": "x"},
                           device="laptop_main")
    verdict = core.policy.evaluate(action, session_id=session, requested_surface=surface)
    return verdict.confirmation_id

def test_a_mission_confirmation_is_listed_with_its_surface():
    """A client cannot route what it cannot identify."""
    core = JarvisCore()
    confirmation_id = _mint(core, surface="mission", session="mission:MIS-abc")

    pending = [c for c in core.policy.pending()
               if c["confirmation_id"] == confirmation_id]

    assert pending, "the mission confirmation should appear in the pending list"
    assert pending[0]["requested_surface"] == "mission"

def test_the_session_id_carries_the_mission_when_the_column_is_empty():
    """The live payload has an empty `mission_id`; the session prefix has the id."""
    core = JarvisCore()
    confirmation_id = _mint(core, surface="mission", session="mission:MIS-abc")

    record = core.policy.get_confirmation(confirmation_id)

    assert record["session_id"] == "mission:MIS-abc"
    assert record["session_id"].startswith("mission:")

def test_the_generic_route_still_refuses_a_mission_confirmation():
    """The refusal is correct; the app must route around it rather than bypass it."""
    core = JarvisCore()
    confirmation_id = _mint(core, surface="mission", session="mission:MIS-abc")

    response = asyncio.run(core.resolve_confirmation(confirmation_id, True, "chat"))

    assert "does not apply here" in (response.reply or ""), response.reply
    # And it did not run: the confirmation is still pending, not approved.
    assert core.policy.get_confirmation(confirmation_id)["state"] == "pending"

def test_a_pipeline_confirmation_carries_a_non_mission_surface():
    """The other half: a normal confirmation must not be misread as mission-owned."""
    core = JarvisCore()
    confirmation_id = _mint(core, surface="dashboard", session="dashboard")

    record = core.policy.get_confirmation(confirmation_id)

    assert record["requested_surface"] == "dashboard"
    assert not str(record["session_id"]).startswith("mission:")
