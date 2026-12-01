"""Self-approval is refused by surface, not by matching session ids.

Measured 2026-11-30 while fixing the cross-process approval claim.

``PermissionEngine.resolve`` used to deny on a bare session-id comparison:

    if approver_session and requested_session == approver_session:  -> deny

Its own comment says the rule it is a "fallback" for is surface-aware -- "a
phone may not approve itself, a dashboard may" -- but the code did not look at
the surface at all. So it denied the ordinary confirmation lifecycle: a
dashboard request approved from the same dashboard session is the operator
answering their own prompt, which the orchestrator's comment states is
allowed ("Dashboard approving dashboard request - allowed for same-session").

That deny was invisible, because the second half of this defect hid it: the
orchestrator checked only ``pending`` and ``expired`` after ``resolve``, so a
record the engine had written ``denied`` fell through to ``agent.execute``.
Two bugs cancelled out -- the denial was recorded and then ignored.

The fix keeps the session-id requirement (a differing session is a different
actor, which the orchestrator's own surface rules then judge) but only DENIES
when one of the two surfaces is narrow. A matched session on a wide surface
proceeds. These tests pin the two halves of that rule, which is the part a
later change could silently widen; the orchestrator's execution side is covered
by the approval suites.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def core(tmp_path, monkeypatch):
    from jarvis.config import get_settings
    from jarvis.core.orchestrator import JarvisCore

    monkeypatch.setattr(get_settings(), "file_workspace", str(tmp_path))
    return JarvisCore


def _mint(c, session: str, surface: str) -> str:
    from jarvis.core.models import PlannedAction

    return c.policy._create_confirmation(
        c.tools.get("run_coding_agent"),
        PlannedAction(tool="run_coding_agent", params={"prompt": "x"},
                      device="laptop_main"),
        session, "REQ-x", surface,
    )


def test_a_dashboard_may_approve_its_own_request(core):
    """The operator answering their own prompt is the ordinary lifecycle."""
    c = core()
    cid = _mint(c, "dashboard-session", "dashboard")

    rec = c.policy.resolve(cid, True, approver_session="dashboard-session",
                           approver_surface="dashboard")
    assert rec["state"] == "approved", (
        f"the operator's own dashboard approval must not be denied: {rec}")
    assert rec.get("claimed") is True


def test_a_phone_may_not_approve_its_own_request(core):
    """The guard's real target still refuses -- and claims nothing."""
    c = core()
    cid = _mint(c, "phone-session", "phone")

    rec = c.policy.resolve(cid, True, approver_session="phone-session",
                           approver_surface="phone")
    assert rec["state"] == "denied", (
        f"a phone approving its own request must be denied: {rec}")
    assert rec.get("claimed") is False


def test_a_different_dashboard_session_may_approve(core):
    """Two operator sessions on the laptop are not a device approving itself."""
    c = core()
    cid = _mint(c, "dashboard-a", "dashboard")

    rec = c.policy.resolve(cid, True, approver_session="dashboard-b",
                           approver_surface="dashboard")
    assert rec["state"] == "approved", rec
    assert rec.get("claimed") is True