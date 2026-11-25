"""Durable-record semantics on the existing memory store (v28).

The store already had content, scope and confidence. What a memory centre needs
and what an honest answer about provenance needs is the rest: where a fact came
from, what kind of thing it is, whether it has been replaced, and whether the
person wants it kept in front of them.

Two decisions are load-bearing and are asserted directly:

* **source_type is the provenance, not confidence.** An inferred statement held
  with certainty and a stated one held with doubt are different records; a
  surface that conflates them presents a guess as a quote.
* **Supersession keeps history.** A correction is a new row that replaces an old
  one; both stay, and live recall serves only the current one. Forgetting is a
  different verb -- it deletes the row -- and the Phase 10 deletion property is
  preserved exactly (see tests/test_phase10_memory_deletion.py).

Rows inserted *before* these columns existed are exercised too: a database
migrated from v0.9 must read back as active, uncategorised, and never as
user-explicit.
"""

from __future__ import annotations

import json
import uuid

import pytest

from jarvis.db.database import get_db
from jarvis.memory.store import (
    CATEGORIES,
    SOURCE_ASSISTANT_INFERENCE,
    SOURCE_DERIVED_SUMMARY,
    SOURCE_DOCUMENT_SOURCE,
    SOURCE_OBSERVED_TOOL_RESULT,
    SOURCE_TYPES,
    SOURCE_USER_CORRECTION,
    SOURCE_USER_EXPLICIT,
    SOURCE_VERIFIED_MISSION_RESULT,
    STATUS_ACTIVE,
    STATUS_SUPERSEDED,
    MemoryStore,
)
from jarvis.core.models import MemoryScope


def _tag(prefix: str = "REC-") -> str:
    """A token unique to one test, so a shared test database cannot alias rows."""
    return f"{prefix}{uuid.uuid4().hex[:10].upper()}"


def _db_rows(memory_id: str):
    """Raw database truth, independent of the code under test."""
    return [dict(r) for r in get_db().query("SELECT * FROM memories WHERE id = ?", (memory_id,))]


# ---------------------------------------------------------------------------
# 1. remember() records every provenance the system can have
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "source_type,source",
    [
        (SOURCE_USER_EXPLICIT, "user"),
        (SOURCE_USER_CORRECTION, "user"),
        (SOURCE_OBSERVED_TOOL_RESULT, "tool"),
        (SOURCE_VERIFIED_MISSION_RESULT, "mission"),
        (SOURCE_DOCUMENT_SOURCE, "document"),
        (SOURCE_ASSISTANT_INFERENCE, "assistant"),
        (SOURCE_DERIVED_SUMMARY, "summary"),
    ],
)
def test_remember_round_trips_each_source_type(source_type: str, source: str) -> None:
    store = MemoryStore()
    token = _tag()
    item = store.remember(
        f"fact for {token}",
        scope=MemoryScope.LONG_TERM,
        source=source,
        source_type=source_type,
        index=False,
    )
    assert item.source_type == source_type

    raw = _db_rows(item.id)
    assert len(raw) == 1
    assert raw[0]["source_type"] == source_type, "the column, not just the returned object"

    # And it survives the read path, which is what every consumer sees.
    loaded = store.get(item.id)
    assert loaded is not None and loaded.source_type == source_type


def test_the_seven_required_source_types_exist() -> None:
    assert SOURCE_TYPES == {
        "USER_EXPLICIT",
        "USER_CORRECTION",
        "OBSERVED_TOOL_RESULT",
        "VERIFIED_MISSION_RESULT",
        "DOCUMENT_SOURCE",
        "ASSISTANT_INFERENCE",
        "DERIVED_SUMMARY",
    }


def test_category_status_and_linkage_persist() -> None:
    store = MemoryStore()
    token = _tag()
    item = store.remember(
        f"decision recorded for {token}",
        scope=MemoryScope.PROJECT,
        project_id="PRJ-aurora",
        category="project",
        source_type=SOURCE_DOCUMENT_SOURCE,
        source_message_id="MSG-abc123",
        conversation_id="CONV-xyz",
        summary="short summary of the decision",
        retention_policy="long_term",
        pinned=True,
        index=False,
    )
    loaded = store.get(item.id)
    assert loaded is not None
    assert loaded.category == "project"
    assert loaded.source_message_id == "MSG-abc123"
    assert loaded.conversation_id == "CONV-xyz"
    assert loaded.summary == "short summary of the decision"
    assert loaded.retention_policy == "long_term"
    assert loaded.pinned is True
    assert loaded.status == STATUS_ACTIVE
    assert loaded.category in CATEGORIES


def test_unknown_vocabulary_is_rejected_not_silently_stored() -> None:
    store = MemoryStore()
    with pytest.raises(ValueError):
        store.remember("x", source_type="MADE_UP", index=False)
    with pytest.raises(ValueError):
        store.remember("x", category="nonsense", index=False)
    with pytest.raises(ValueError):
        store.remember("x", status="forgotten", index=False)


# ---------------------------------------------------------------------------
# 2. Defaults preserve every existing caller exactly
# ---------------------------------------------------------------------------

def test_existing_positional_and_keyword_callers_are_unchanged() -> None:
    store = MemoryStore()
    # Exactly the shapes other modules use today.
    plain = store.remember("plain fact", index=False)
    scoped = store.remember("scoped fact", scope=MemoryScope.LONG_TERM,
                            project_id="PRJ-existing", index=False)

    assert plain.scope is MemoryScope.SESSION
    assert plain.category == "" and plain.status == STATUS_ACTIVE
    assert plain.source_type == SOURCE_USER_EXPLICIT, "the default source is 'user'"
    assert scoped.scope is MemoryScope.LONG_TERM
    assert scoped.project_id == "PRJ-existing"


def test_a_non_user_source_is_never_recorded_as_user_explicit() -> None:
    """The inference guard, at the default. ``source='orchestrator'`` is not a quote."""
    store = MemoryStore()
    item = store.remember("User asked: x. Result: y", source="orchestrator", index=False)
    assert item.source_type == SOURCE_ASSISTANT_INFERENCE

    explicit = store.remember("I prefer tea over coffee", source="user", index=False)
    assert explicit.source_type == SOURCE_USER_EXPLICIT
    # Confidence cannot substitute: both may be fully confident and still differ.
    assert explicit.confidence == item.confidence == 1.0
    assert explicit.source_type != item.source_type


# ---------------------------------------------------------------------------
# 3. Supersession: both rows remain, only the current one is served
# ---------------------------------------------------------------------------

def test_supersede_keeps_both_rows_and_search_returns_only_the_current_one() -> None:
    store = MemoryStore()
    token = _tag("SUP-")
    old = store.remember(f"the {token} server is named alpha", scope=MemoryScope.LONG_TERM,
                         index=False)
    new = store.remember(f"the {token} server is named beta", scope=MemoryScope.LONG_TERM,
                         index=False)

    assert store.supersede(old.id, new.id) is True

    # Both rows physically exist, and history is walkable in both directions.
    raw_old = _db_rows(old.id)
    assert len(raw_old) == 1
    assert raw_old[0]["status"] == STATUS_SUPERSEDED
    raw_new = _db_rows(new.id)
    assert len(raw_new) == 1
    assert raw_new[0]["supersedes_id"] == old.id

    # Live search serves only the current record.
    hits = store.search(f"{token} server")
    assert [h.id for h in hits if token in h.content] == [new.id]
    assert store.get(old.id) is None, "a superseded record is not current"
    assert store.get(old.id, include_inactive=True) is not None
    assert old.id not in {m.id for m in store.all(limit=5000)}

    # A memory centre can still see it.
    listed = store.all(limit=5000, include_inactive=True)
    assert {old.id, new.id} <= {m.id for m in listed}


def test_supersede_refuses_absent_or_self_pairs() -> None:
    store = MemoryStore()
    item = store.remember("a fact", index=False)
    assert store.supersede("MEM-does-not-exist", item.id) is False
    assert store.supersede(item.id, "MEM-does-not-exist") is False
    assert store.supersede(item.id, item.id) is False
    assert store.get(item.id) is not None, "a refused supersession changes nothing"


def test_supersession_history_does_not_fork() -> None:
    """One record has one successor; a second claim is refused, not appended.

    ``transparency()`` reports a single ``superseded_by``. Accepting a second
    successor would leave one of them invisible -- a correction that history
    silently drops.
    """
    store = MemoryStore()
    token = _tag("FORK-")
    old = store.remember(f"the {token} port is 8080", index=False)
    first = store.remember(f"the {token} port is 9090", index=False)
    second = store.remember(f"the {token} port is 7070", index=False)

    assert store.supersede(old.id, first.id) is True
    assert store.supersede(old.id, second.id) is False, "history would fork"
    assert store.transparency(old.id)["superseded_by"]["id"] == first.id
    # The same pair re-asserted is fine (a retried correction).
    assert store.supersede(old.id, first.id) is True


# ---------------------------------------------------------------------------
# 4. Correction wins over an older inference, and it says who said so
# ---------------------------------------------------------------------------

def test_correct_produces_a_user_correction_that_wins_over_an_inference() -> None:
    store = MemoryStore()
    token = _tag("COR-")
    inferred = store.remember(
        f"the {token} meeting is on tuesday",
        scope=MemoryScope.LONG_TERM,
        source="assistant",
        source_type=SOURCE_ASSISTANT_INFERENCE,
        confidence=0.99,
        index=False,
    )

    correction = store.correct(inferred.id, f"the {token} meeting is on thursday")
    assert correction is not None
    assert correction.id != inferred.id
    assert correction.source_type == SOURCE_USER_CORRECTION
    assert correction.supersedes_id == inferred.id

    # The correcting record is what recall serves...
    hits = store.search(f"{token} meeting")
    assert [h.id for h in hits if token in h.content] == [correction.id]
    assert hits[0].source_type == SOURCE_USER_CORRECTION

    # ...and the inference is preserved as superseded history, not edited away.
    old = store.get(inferred.id, include_inactive=True)
    assert old is not None
    assert old.status == STATUS_SUPERSEDED
    assert old.content == f"the {token} meeting is on tuesday", "the old wording is untouched"
    assert old.source_type == SOURCE_ASSISTANT_INFERENCE, "history keeps its honest provenance"


def test_correction_inherits_the_corrected_records_context() -> None:
    store = MemoryStore()
    token = _tag("INH-")
    original = store.remember(
        f"the {token} budget is 100",
        scope=MemoryScope.PROJECT,
        project_id="PRJ-inherit",
        category="project",
        tags=["budget"],
        importance=0.9,
        index=False,
    )
    correction = store.correct(original.id, f"the {token} budget is 250")
    assert correction is not None
    assert correction.scope is MemoryScope.PROJECT
    assert correction.project_id == "PRJ-inherit"
    assert correction.category == "project"
    assert correction.tags == ["budget"]
    assert correction.importance == pytest.approx(0.9)


def test_correcting_a_missing_record_answers_none() -> None:
    assert MemoryStore().correct("MEM-not-there", "anything") is None


# ---------------------------------------------------------------------------
# 5. Forget still deletes -- and provenance after deletion is a plain "no"
# ---------------------------------------------------------------------------

def test_forget_deletes_the_row_and_transparency_says_not_found() -> None:
    """Forgetting is deletion, not a status. There is no row left to describe.

    The Phase 10 property -- a deletion must not claim completeness while a
    retrievable copy remains -- is why this cannot be a soft delete: an
    ``include_inactive`` listing that still finds the row is the same defect
    with a status column. So the row is gone and transparency refuses to
    reconstruct a history for it.
    """
    store = MemoryStore()
    token = _tag("FORGET-")
    item = store.remember(f"forget me {token}", scope=MemoryScope.LONG_TERM, index=False)

    assert store.forget(item.id) is True
    assert store.get(item.id) is None
    assert _db_rows(item.id) == [], "the row is physically gone, not flagged"
    assert not any(token in m.content for m in store.search(token))

    report = store.transparency(item.id)
    assert report["found"] is False, "an absent record is reported as absent, never guessed"


# ---------------------------------------------------------------------------
# 6. Pinning survives a reopen
# ---------------------------------------------------------------------------

def test_pin_survives_reopen(tmp_path) -> None:
    """Pinned state is a column, not process memory: a new store and a brand-new
    database connection both read it back."""
    store = MemoryStore()
    token = _tag("PIN-")
    item = store.remember(f"keep this {token} handy", index=False)
    assert item.pinned is False

    assert store.pin(item.id, True) is True

    fresh = MemoryStore()  # a new store object...
    loaded = fresh.get(item.id)
    assert loaded is not None and loaded.pinned is True

    # ...and a connection opened from scratch on the same file (a reopen).
    from jarvis.db.database import Database

    forked = Database(get_db().path).query("SELECT pinned FROM memories WHERE id = ?", (item.id,))
    assert forked and forked[0]["pinned"] == 1

    assert MemoryStore().pin(item.id, False) is True
    again = MemoryStore().get(item.id)
    assert again is not None and again.pinned is False

    assert store.pin("MEM-not-there", True) is False


# ---------------------------------------------------------------------------
# 7. Project scope is a boundary in search
# ---------------------------------------------------------------------------

def test_search_with_a_project_excludes_another_projects_memories() -> None:
    store = MemoryStore()
    token = _tag("PRJ-")
    store.remember(f"the {token} ranking algorithm is alpha",
                   scope=MemoryScope.PROJECT, project_id="PRJ-aurora", index=False)
    store.remember(f"the {token} ranking algorithm is beta",
                   scope=MemoryScope.PROJECT, project_id="PRJ-borealis", index=False)
    store.remember(f"the {token} preference is concise replies",
                   scope=MemoryScope.LONG_TERM, index=False)  # project-less

    aurora = store.search(f"{token} ranking algorithm", project_id="PRJ-aurora", limit=20)
    contents = [m.content for m in aurora]
    assert any("alpha" in c for c in contents)
    assert not any("beta" in c for c in contents), (
        "another project's record must not be served for this project")
    assert any("preference" in c for c in contents), (
        "a project-less personal memory still applies inside a project")

    # Without a project the boundary is not applied -- the caller did not ask
    # for one, and pretending it had one would be the same silent narrowing.
    # Every matching record comes back: both projects' and the personal one,
    # whose project_id is None. The personal row matches even though its words
    # differ from the query, because search is a token match rather than a
    # phrase match -- which is why None belongs in this set.
    unscoped = store.search(f"{token} ranking algorithm", limit=20)
    assert {m.project_id for m in unscoped if token in m.content} == {
        "PRJ-aurora", "PRJ-borealis", None}


# ---------------------------------------------------------------------------
# 8. Stats: the splits a memory centre filters by
# ---------------------------------------------------------------------------

def test_stats_counts_by_category_status_pins_and_projects() -> None:
    store = MemoryStore()
    token = _tag("STATS-")
    before = store.stats()

    a = store.remember(f"{token} personal", category="personal", index=False)
    b = store.remember(f"{token} project one", category="project", project_id="PRJ-s1", index=False)
    c = store.remember(f"{token} project one again", category="project", project_id="PRJ-s1",
                       index=False)
    d = store.remember(f"{token} mission", category="mission", project_id="PRJ-s2", index=False)
    store.pin(a.id, True)
    store.supersede(d.id, b.id)

    after = store.stats()
    # Live-row counts: the superseded record moved out of `total` into
    # `by_status`, so only three of the four new rows are live.
    assert after["total"] == before["total"] + 3

    # Live-row counts: the superseded record is not in the category split.
    assert after["by_category"]["personal"] == before["by_category"].get("personal", 0) + 1
    assert after["by_category"]["project"] == before["by_category"].get("project", 0) + 2
    # The only mission row is now superseded, so no live mission is counted --
    # an absent category is absent, not zero-padded.
    assert after["by_category"].get("mission", 0) == before["by_category"].get("mission", 0)

    assert after["pinned"] == before["pinned"] + 1
    # PRJ-s1 is new; PRJ-s2's only row is now superseded, so it is not live.
    assert after["projects"] == before["projects"] + 1
    assert after["by_project"]["PRJ-s1"] == before["by_project"].get("PRJ-s1", 0) + 2
    assert after["by_project"].get("PRJ-s2", 0) == before["by_project"].get("PRJ-s2", 0)

    assert after["by_status"][STATUS_ACTIVE] == before["by_status"].get(STATUS_ACTIVE, 0) + 3
    assert after["by_status"][STATUS_SUPERSEDED] == before["by_status"].get(STATUS_SUPERSEDED, 0) + 1
    # The v0.9 keys every existing caller reads are still there and agree.
    assert after["total"] == after["by_status"][STATUS_ACTIVE]


# ---------------------------------------------------------------------------
# 9. Transparency: enough for a UI to show provenance honestly
# ---------------------------------------------------------------------------

def test_transparency_walks_the_history_in_both_directions() -> None:
    store = MemoryStore()
    token = _tag("TRANS-")
    first = store.remember(
        f"the {token} deploy target is staging",
        source="assistant",
        source_type=SOURCE_ASSISTANT_INFERENCE,
        source_message_id="MSG-first",
        conversation_id="CONV-prov",
        index=False,
    )
    second = store.correct(first.id, f"the {token} deploy target is production")
    third = store.correct(second.id, f"the {token} deploy target is production-eu")

    middle = store.transparency(second.id)
    assert middle["found"] is True
    assert middle["record"]["id"] == second.id
    assert middle["source"]["source_type"] == SOURCE_USER_CORRECTION
    assert middle["source"]["conversation_id"] == "CONV-prov", "inherited from the lineage"
    assert middle["supersedes"]["id"] == first.id
    assert middle["superseded_by"]["id"] == third.id

    oldest = store.transparency(first.id)
    assert oldest["supersedes"] is None
    assert oldest["superseded_by"]["id"] == second.id
    assert oldest["source"]["source_type"] == SOURCE_ASSISTANT_INFERENCE
    assert oldest["source"]["source_message_id"] == "MSG-first"

    newest = store.transparency(third.id)
    assert newest["supersedes"]["id"] == second.id
    assert newest["superseded_by"] is None


def test_transparency_record_is_json_serialisable() -> None:
    """The panel is fed over an API, so the payload must dump cleanly."""
    store = MemoryStore()
    item = store.remember("a serialisable fact", category="episodic", index=False)
    payload = store.transparency(item.id)
    json.dumps(payload)  # raises TypeError if anything non-JSON slipped in


# ---------------------------------------------------------------------------
# 10. A row from before these columns existed still loads
# ---------------------------------------------------------------------------

def test_a_legacy_row_still_loads_via_get_and_all() -> None:
    """A database created before v28 has no durable-record columns at all.

    The row is inserted through the *v0.9 shape only* -- what the old INSERT
    wrote -- and must read back as active, uncategorised, unpinned, and
    ASSISTANT_INFERENCE. It must never read back as USER_EXPLICIT: nobody
    recorded that the user said it.
    """
    token = _tag("LEGACY-")
    legacy_id = f"MEM-legacy-{uuid.uuid4().hex[:8]}"
    get_db().execute(
        """
        INSERT INTO memories (id, content, source, scope, privacy_level, project_id,
                              confidence, tags, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
        """,
        (legacy_id, f"a legacy fact {token}", "orchestrator", "long_term", "internal",
         None, 1.0, "[]"),
    )
    # Simulate the pre-migration shape: the columns would not exist yet, and a
    # v0.9 row's values are whatever the column defaults say.
    get_db().execute(
        "UPDATE memories SET status = 'active', category = '', pinned = 0, "
        "source_type = '' WHERE id = ?",
        (legacy_id,),
    )

    store = MemoryStore()
    loaded = store.get(legacy_id)
    assert loaded is not None
    assert loaded.content == f"a legacy fact {token}"
    assert loaded.status == STATUS_ACTIVE
    assert loaded.category == ""
    assert loaded.pinned is False
    assert loaded.source_type == SOURCE_ASSISTANT_INFERENCE, (
        "a row with no recorded provenance must not be presented as user-explicit")
    assert loaded.supersedes_id == "" and loaded.summary == ""
    assert loaded.last_verified_at is None and loaded.last_recalled_at is None

    listed = {m.id: m for m in store.all(limit=5000)}
    assert legacy_id in listed
    assert listed[legacy_id].source_type == SOURCE_ASSISTANT_INFERENCE

    # And it participates in normal recall.
    assert any(token in m.content for m in store.search(token))


def test_durable_columns_exist_after_construction() -> None:
    """The guarded ALTERs ran: every required column is in the live table."""
    MemoryStore()  # constructing the store is what assures the schema
    columns = {r["name"] for r in get_db().query("PRAGMA table_info(memories)")}
    required = {
        "category", "importance", "source_type", "source_message_id",
        "conversation_id", "summary", "supersedes_id", "status",
        "last_verified_at", "last_recalled_at", "pinned", "retention_policy",
    }
    assert required <= columns, f"missing: {sorted(required - columns)}"
