"""One conversation cannot act on another conversation's browser.

The controller's `latest_session_for` scoped the *automatic* choice correctly and
said so in a comment: "another conversation's browser is not this one's to read".
But a session id the caller *named* was used as given, so a conversation that knew
another's id could read its page, click in it, or close it.

The five browser tools each resolved their session with the same three lines.
They now share `_session_for`, which verifies an explicit id against the caller.
"""

from __future__ import annotations

import pytest

from jarvis.tools import browser_controller as bc
from jarvis.tools import browser_tools as bt
from jarvis.tools.base import ToolContext

@pytest.fixture()
def two_conversations(monkeypatch):
    controller = bc.BrowserController()
    controller._sessions["BROWSER-aaa"] = bc.BrowserSession(
        session_id="BROWSER-aaa", owner_session="convA")
    controller._sessions["BROWSER-bbb"] = bc.BrowserSession(
        session_id="BROWSER-bbb", owner_session="convB")
    monkeypatch.setattr(bt, "_controller", lambda: controller)
    return controller

def _ctx(session_id):
    ctx = ToolContext(device_id="laptop_main")
    ctx.session_id = session_id
    return ctx

def test_a_conversation_cannot_name_another_conversations_session(two_conversations):
    session, refusal = bt._session_for(_ctx("convA"), "BROWSER-bbb")

    assert session is None
    assert refusal is not None and not refusal.ok
    # The refusal must not confirm the id exists.
    assert "BROWSER-bbb" not in (refusal.error or "")

def test_a_conversation_may_name_its_own_session(two_conversations):
    session, refusal = bt._session_for(_ctx("convA"), "BROWSER-aaa")

    assert refusal is None
    assert session == "BROWSER-aaa"

def test_the_automatic_choice_stays_within_the_conversation(two_conversations):
    session, refusal = bt._session_for(_ctx("convB"), "")

    assert refusal is None
    assert session == "BROWSER-bbb"

def test_a_conversation_with_no_page_is_told_to_open_one(two_conversations):
    session, refusal = bt._session_for(_ctx("convC"), "")

    assert session is None
    assert "open" in (refusal.error or "").lower()

def test_an_unknown_session_id_is_not_distinguished_from_a_foreign_one(two_conversations):
    """Saying "that is not yours" would confirm the id exists."""
    foreign = bt._session_for(_ctx("convA"), "BROWSER-bbb")[1]
    unknown = bt._session_for(_ctx("convA"), "BROWSER-nope")[1]

    assert (foreign.error or "") == (unknown.error or "")

def test_an_ownerless_context_still_reaches_its_own_page(monkeypatch):
    """`browser_open` records `ctx.session_id or None`.

    An ownerless context therefore stores None rather than "". Comparing the raw
    values made a session this context legitimately owned look foreign, and four
    tests that open a page and then read it were refused until the comparison
    normalised both sides the same way.
    """
    controller = bc.BrowserController()
    controller._sessions["BROWSER-ccc"] = bc.BrowserSession(
        session_id="BROWSER-ccc", owner_session=None)
    monkeypatch.setattr(bt, "_controller", lambda: controller)

    ctx = ToolContext(device_id="laptop_main")  # session_id defaults to ""
    session, refusal = bt._session_for(ctx, "BROWSER-ccc")

    assert refusal is None, refusal.error if refusal else ""
    assert session == "BROWSER-ccc"
