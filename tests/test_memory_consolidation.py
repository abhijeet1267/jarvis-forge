"""Incremental memory consolidation.

The Mnemosyne requirement was never implemented: `jarvis/memory/` had no
consolidation module at all, and the only mention of the word in the orchestrator
was a comment saying things "are not consolidated".

These tests pin the two properties that make consolidation safe to run at all —
it must be **incremental** (cost proportional to new rows, not store size) and it
must **not resurrect** a forgotten fact. A third pins the distinction it must
respect: "The deadline is Friday" and "the deadline is friday" are the same fact,
while "Alice reports to Bob" and "Bob reports to Alice" are opposite ones.
"""

from __future__ import annotations

import pytest

from jarvis.memory.consolidate import Consolidator, MEMORIES, CONVERSATIONS
from jarvis.memory.store import MemoryStore


@pytest.fixture()
def consolidator():
    return Consolidator(store=MemoryStore())


def _seed(store, content, **kw):
    return store.remember(content, scope="long_term", **kw)


def test_an_exact_duplicate_is_superseded_once(consolidator):
    store = consolidator.store
    _seed(store, "The launch window is Thursday.", project_id="p1", category="project")
    _seed(store, "the launch window is thursday", project_id="p1", category="project")

    report = consolidator.run(include_summaries=False)
    assert report["duplicates_superseded"] >= 1

    # Scoped to THIS test's content. A global count of superseded rows is not
    # evidence about this pair: other suites share the database and have their
    # own, which made a full-suite run report 2 == 1.
    superseded = consolidator.db.query(
        "SELECT COUNT(*) AS n FROM memories "
        "WHERE supersedes_id != '' AND content LIKE '%launch window%'")
    assert int(superseded[0]["n"]) == 1


def test_word_order_is_not_duplication(consolidator):
    """Opposite statements must not collapse into one record."""
    store = consolidator.store
    _seed(store, "Alice reports to Bob.", project_id="p2", category="project")
    _seed(store, "Bob reports to Alice.", project_id="p2", category="project")

    consolidator.run(include_summaries=False)

    rows = consolidator.db.query(
        "SELECT content FROM memories WHERE supersedes_id != '' "
        "AND (content LIKE '%Alice%' OR content LIKE '%Bob%')")
    assert not rows, (
        "word order carries meaning; a bag-of-words key would have merged these")


def test_a_second_pass_with_no_new_rows_does_nothing(consolidator):
    """Incrementality, which is what keeps a pass cheap on a large store."""
    _seed(consolidator.store, "The review moved to Monday.", project_id="p3")
    first = consolidator.run(include_summaries=False)
    assert first["memories_scanned"] >= 1

    second = consolidator.run(include_summaries=False)
    assert second["memories_scanned"] == 0, (
        "a pass must read only rows above the checkpoint, not the whole store")
    assert second["duplicates_superseded"] == 0


def test_a_forgotten_fact_is_not_resurrected(consolidator):
    """Forgetting must survive consolidation.

    Consolidation only reads rows that exist, so it has nothing to derive a
    forgotten fact from. This asserts that rather than assuming it.
    """
    store = consolidator.store
    record = _seed(store, "The staging password rotation is quarterly.", project_id="p4")
    consolidator.run(include_summaries=False)

    assert store.forget(record.id)
    consolidator.run(include_summaries=False)

    rows = consolidator.db.query(
        "SELECT COUNT(*) AS n FROM memories WHERE content LIKE '%rotation is quarterly%'")
    assert int(rows[0]["n"]) == 0, "a forgotten record came back"


def test_summaries_are_written_once_per_window(consolidator):
    """A summary is not regenerated when its source window has not changed."""
    db = consolidator.db
    for i in range(3):
        db.execute(
            "INSERT INTO messages (message_id, session_id, role, content, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (f"MSG-consol-{i}", "SESS-consol-1", "user" if i % 2 == 0 else "assistant",
             f"turn {i}", "2026-11-26T00:00:00"))

    first = consolidator.run()
    assert first["summaries_written"] >= 1

    second = consolidator.run()
    assert second["summaries_written"] == 0, (
        "an unchanged conversation must not be re-summarised")


def test_checkpoint_advances_with_what_was_read(consolidator):
    _seed(consolidator.store, "Checkpoint canary fact.", project_id="p5")
    consolidator.run(include_summaries=False)
    assert consolidator.checkpoint(MEMORIES) > 0


def test_consolidation_never_deletes_a_source_row(consolidator):
    """Duplicates are superseded, not removed: provenance must survive."""
    store = consolidator.store
    _seed(store, "Duplicate survivor test fact.", project_id="p6")
    _seed(store, "duplicate survivor test fact", project_id="p6")
    before = consolidator.db.query(
        "SELECT COUNT(*) AS n FROM memories WHERE content LIKE '%Duplicate survivor%' "
        "OR content LIKE '%duplicate survivor%'")[0]["n"]

    consolidator.run(include_summaries=False)

    after = consolidator.db.query(
        "SELECT COUNT(*) AS n FROM memories WHERE content LIKE '%Duplicate survivor%' "
        "OR content LIKE '%duplicate survivor%'")[0]["n"]
    assert int(after) >= int(before), "consolidation deleted rows it should only relate"