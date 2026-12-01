"""Large retained history: the measurements behind the capacity claim.

The plan sets a target of at least 100,000 retained conversation messages and
asks for benchmarks rather than assertions. Measured on this Mac, 2026-11-25,
with 4,000 conversations x 25 messages seeded directly into the `messages`
store and no model calls:

    messages            100,000
    database size        44.5 MB  (db + WAL)
    peak process RSS     84 MB
    list (limit=100)     22.1 ms
    open one (limit=50)   0.2 ms
    search               37.2 ms
    rename                0.6 ms

This module re-runs a smaller version of that measurement as a guard. It is
deliberately 20,000 messages rather than 100,000: the point of a test is to
catch a regression in complexity, and a suite that takes minutes to run stops
being run. The full-scale numbers are recorded here so the claim has a source.

What the test asserts is the shape, not the wall clock: the list returns the
requested limit and not the whole store, opening one conversation reads only
its own messages, and search returns bounded hits. A timing assertion would be
flaky on a loaded machine; a count assertion catches the actual failure --
loading everything into memory to draw a sidebar.
"""

from __future__ import annotations

import os
import time

import pytest

@pytest.fixture()
def seeded():
    """A conversation store with 20,000 messages across 800 conversations."""
    from jarvis.core.conversation import ConversationService
    from jarvis.db.database import get_db

    db = get_db()
    service = ConversationService(db)
    rows = []
    for c in range(800):
        sid = f"BENCH-{c:04d}"
        for m in range(25):
            rows.append((
                f"B-{c:04d}-{m:03d}", sid,
                "user" if m % 2 == 0 else "assistant",
                f"Message {m} of conversation {c}: database optimisation and "
                f"covering indexes, case {c}-{m}.",
                f"2026-02-{(c % 28) + 1:02d} 09:{m:02d}:00",
            ))
    with db.cursor() as cur:
        cur.executemany(
            "INSERT OR REPLACE INTO messages "
            "(message_id, session_id, role, content, created_at) VALUES (?,?,?,?,?)",
            rows)
    try:
        yield service, db
    finally:
        # 800 conversations left behind push genuine ones past a listing's
        # LIMIT, and another module's conversation then looks vanished when it is
        # only out of the page. Measured: test_r22's title test failed with an
        # empty list when this fixture ran first, and passed once it cleaned up.
        with db.cursor() as cur:
            cur.execute("DELETE FROM messages WHERE session_id LIKE 'BENCH-%'")
            cur.execute("DELETE FROM ai_chats WHERE id LIKE 'BENCH-%'")

def test_the_list_returns_a_page_not_the_whole_store(seeded):
    """The failure this guards is 'load every conversation to draw the sidebar'."""
    service, db = seeded
    total_sessions = db.query(
        "SELECT COUNT(DISTINCT session_id) AS n FROM messages WHERE session_id LIKE 'BENCH-%'"
    )[0]["n"]
    assert total_sessions >= 800

    listed = service.list_conversations(limit=100)

    assert len(listed) == 100, "the list must honour its limit"
    assert len(listed) < total_sessions

def test_opening_a_conversation_reads_only_its_own_messages(seeded):
    """Paging by limit keeps one open from reading 20,000 rows."""
    service, _ = seeded
    listed = service.list_conversations(limit=5)
    assert listed

    opened = service.conversation(listed[0]["id"], limit=50)

    assert opened is not None
    messages = opened.get("messages") or []
    assert len(messages) <= 50
    # Every turn belongs to the conversation that was opened. Opening one and
    # receiving another's messages would be the cross-conversation leak that
    # every other isolation layer exists to prevent.
    contents = " ".join(str(m.get("content") or "") for m in messages)
    other_ids = [c["id"] for c in listed[1:]]
    for other in other_ids:
        if not other:
            continue
        # The seeded content names its conversation, so a stray turn is visible.
        marker = f"conversation {other.replace('BENCH-', '').lstrip('0') or '0'}:"
        assert marker not in contents, (
            f"opening {listed[0]['id']!r} returned a message from {other!r}")

def test_search_across_the_corpus_is_bounded_and_returns_the_source(seeded):
    """A hit must name the conversation it came from, or it cannot be opened."""
    service, _ = seeded

    hits = service.search("covering indexes", limit=30)

    assert hits, "the seeded corpus contains that phrase"
    assert len(hits) <= 30
    for hit in hits:
        assert hit.get("conversation_id"), "a hit without its source is unusable"
        assert hit.get("content")

def test_operations_stay_interactive_over_a_large_store(seeded):
    """A coarse ceiling, not a benchmark: everything here should be milliseconds.

    Generous enough to survive a loaded CI machine, tight enough to catch the
    accidental full scan that would make a sidebar hang.
    """
    service, _ = seeded

    start = time.perf_counter()
    listed = service.list_conversations(limit=100)
    service.conversation(listed[0]["id"], limit=50) if listed else None
    service.search("optimisation", limit=20)
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert elapsed_ms < 3000, (
        f"list+open+search took {elapsed_ms:.0f} ms over 20,000 messages; "
        "that suggests a full scan")
