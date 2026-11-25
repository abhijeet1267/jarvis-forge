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
from jarvis.tools.base import ToolContext, ok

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
    """A context with no session id owns its page, and keeps reaching it.

    `browser_open` used to record `ctx.session_id or None`, so an ownerless
    context stored None while `_session_for` compared `""` against it --
    a session this context legitimately owned looked foreign, and four tests
    that open a page and then read it were refused. Both sides now use
    `_owner_key`, which gives an ownerless context its own token rather than a
    shared None.
    """
    controller = bc.BrowserController()
    monkeypatch.setattr(bt, "_controller", lambda: controller)

    ctx = ToolContext(device_id="laptop_main")  # session_id defaults to ""
    owner = bt._owner_key(ctx)
    controller._sessions["BROWSER-ccc"] = bc.BrowserSession(
        session_id="BROWSER-ccc", owner_session=owner)

    session, refusal = bt._session_for(ctx, "BROWSER-ccc")
    assert refusal is None, refusal.error if refusal else ""
    assert session == "BROWSER-ccc"

    # The automatic choice works too: it is scoped to this context's token.
    auto, auto_refusal = bt._session_for(ctx, "")
    assert auto_refusal is None
    assert auto == "BROWSER-ccc"


def test_two_ownerless_contexts_do_not_share_a_bucket(monkeypatch):
    """The latent leak: two empty-session contexts must not be one owner.

    Both used to normalise to None, so `_session_for` allowed one to name the
    other's page. Production does not reach the browser tools with an empty
    session id today, but `ctx.session_id == ""` is a valid state -- the field
    defaults to it, and `/ai/chat/send` builds one when given only a
    conversation id -- so the shared bucket was one forgotten id away from a
    cross-context read. Each context now gets its own token.
    """
    controller = bc.BrowserController()
    monkeypatch.setattr(bt, "_controller", lambda: controller)

    alice = ToolContext(device_id="laptop_main")   # session_id == ""
    bob = ToolContext(device_id="laptop_main")     # session_id == ""
    controller._sessions["BROWSER-alice"] = bc.BrowserSession(
        session_id="BROWSER-alice", owner_session=bt._owner_key(alice))

    # The token is distinct per context, not the same None.
    assert bt._owner_key(alice) != bt._owner_key(bob)
    # Minting it twice for a context is stable.
    assert bt._owner_key(alice) == bt._owner_key(alice)

    # Bob cannot name Alice's page...
    named, refusal = bt._session_for(bob, "BROWSER-alice")
    assert named is None and refusal is not None and not refusal.ok
    assert "BROWSER-alice" not in (refusal.error or ""), (
        "the refusal must not confirm the id exists")
    # ...and the automatic choice finds nothing of his own.
    auto, auto_refusal = bt._session_for(bob, "")
    assert auto is None and auto_refusal is not None

    # Alice still reaches her own page both ways.
    assert bt._session_for(alice, "BROWSER-alice")[0] == "BROWSER-alice"
    assert bt._session_for(alice, "")[0] == "BROWSER-alice"


def test_browser_open_records_the_owners_key_for_a_sessioned_context(monkeypatch):
    """A real session id is still the owner -- no token changes its identity.

    The per-context token is only for the empty case; a context that has a
    session id must keep owning pages under exactly that id, or the ownership
    record would stop matching everything else that names conversations.
    """
    ctx = _ctx("convA")
    assert bt._owner_key(ctx) == "convA"
    # No token is stashed on a context that does not need one.
    assert not hasattr(ctx, "_browser_owner")


class _FakeController:
    """The controller's shapes, without a browser.

    `browser_open` only needs `create_session`, `navigate` and `read_page`; the
    fake records what the open path stored so the test can assert on the owner
    actually persisted, not on a helper called in isolation.
    """

    def __init__(self):
        self._sessions = {}
        self.owners = []

    async def create_session(self, owner_session=None, surface=None, device=None,
                             headless=True):
        session = bc.BrowserSession(
            session_id=f"BROWSER-{len(self._sessions)}",
            owner_session=owner_session,
            device=device,
        )
        self._sessions[session.session_id] = session
        self.owners.append(owner_session)
        return session

    async def navigate(self, session_id, url):
        return ok("browser.navigate", f"Opened {url}", actual_url=url, title="Fake")

    async def read_page(self, session_id, max_chars=4000):
        return ok("browser.read_page", "read", text="Fake page", untrusted=True)

    def latest_session_for(self, owner_session):
        if not owner_session:
            return None
        owned = [s for s in self._sessions.values()
                 if getattr(s, "owner_session", None) == owner_session]
        return owned[-1].session_id if owned else None


@pytest.mark.skipif(not bc.PLAYWRIGHT_AVAILABLE,
                    reason="browser_open refuses before reaching the controller without playwright")
def test_browser_open_stores_a_distinct_owner_for_two_ownerless_contexts(monkeypatch):
    """The open path itself: two empty-session contexts store two different owners.

    This is the end-to-end proof, through `browser_open`, that the collision is
    closed -- not just that `_owner_key` differs. Alice opens a page; Bob's open
    records a different owner and his read cannot reach Alice's session.
    """
    import asyncio

    fake = _FakeController()
    monkeypatch.setattr(bt, "_controller", lambda: fake)

    alice = ToolContext(device_id="laptop_main")
    bob = ToolContext(device_id="laptop_main")
    assert alice.session_id == "" and bob.session_id == ""

    opened_a = asyncio.run(bt.browser_open(alice, url="https://example.com/a"))
    opened_b = asyncio.run(bt.browser_open(bob, url="https://example.com/b"))
    assert opened_a.ok and opened_b.ok, (opened_a.error, opened_b.error)

    owner_a = fake._sessions[opened_a.output["browser_session"]].owner_session
    owner_b = fake._sessions[opened_b.output["browser_session"]].owner_session
    assert owner_a and owner_b, "an ownerless open must still record an owner"
    assert owner_a != owner_b, "two ownerless contexts shared one owner"

    # Alice cannot read Bob's page, by id or automatically.
    stolen, refusal = bt._session_for(alice, opened_b.output["browser_session"])
    assert stolen is None and refusal is not None
    # And her automatic choice is her own page, not the most recent one overall.
    auto, auto_refusal = bt._session_for(alice, "")
    assert auto_refusal is None
    assert auto == opened_a.output["browser_session"]

