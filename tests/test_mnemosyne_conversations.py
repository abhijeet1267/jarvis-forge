"""Conversation management over the two stores the service already merges.

A conversation in Vantage lives in one of two places, and often in both:
``messages`` (written by the ``/command`` pipeline, keyed by ``session_id``) and
``ai_chats``/``ai_messages`` (written by the ``/ai/chats`` routes). This file
pins the management operations added on top of :class:`ConversationService`:
rename, pin, archive, project, delete at two depths, search, export, and the
extended listing.

Each test runs on its own ``Database`` file under ``tmp_path`` -- not the shared
test singleton -- so the reopened-database assertions ("a pin survives a
restart") are real and one test cannot leak into the next.
"""

from __future__ import annotations

import json

import pytest

from jarvis.core.conversation import (
    DELETE_ALL,
    DELETE_RECORD_ONLY,
    ConversationService,
    _iso_to_epoch,
)
from jarvis.db.database import Database


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "mnemosyne.db"


@pytest.fixture()
def service(db_path):
    return ConversationService(Database(path=db_path))


def _seed_pipeline(service, session_id: str, question: str, answer: str) -> None:
    """A conversation the way ``/command`` writes one."""
    service.append("user", question, session_id=session_id)
    service.append("assistant", answer, session_id=session_id)


def _seed_chat(service, conversation_id: str, question: str, answer: str,
               title: str = "") -> None:
    """A conversation the way the chat surface writes one."""
    service.append_exchange(question, answer, conversation_id=conversation_id)
    if title:
        service.rename(conversation_id, title)


def _listed(service, conversation_id: str, **kwargs):
    return next((c for c in service.list_conversations(**kwargs)
                 if c["id"] == conversation_id), None)


# ---------------------------------------------------------------------------
# rename
# ---------------------------------------------------------------------------
def test_rename_sets_and_keeps_the_title(service):
    _seed_chat(service, "C1", "hello", "hi")
    assert service.rename("C1", "  Bluefin   setup chat ") is True
    assert _listed(service, "C1")["title"] == "Bluefin setup chat"


def test_rename_a_pipeline_only_conversation_works(service):
    """A pipeline session has no ai_chats row until a management op makes one."""
    _seed_pipeline(service, "S1", "what is on my calendar", "Nothing today.")
    assert service.rename("S1", "Calendar questions") is True
    entry = _listed(service, "S1")
    assert entry["title"] == "Calendar questions"
    assert entry["surface"] == "pipeline", "its turns are still the pipeline's"


def test_rename_refuses_a_blank_title_and_an_unknown_id(service):
    _seed_chat(service, "C1", "hello", "hi")
    before = service.db.query("SELECT title FROM ai_chats WHERE id = ?", ("C1",))
    assert service.rename("C1", "   ") is False
    assert service.rename("no-such-conversation", "x") is False
    after = service.db.query("SELECT title FROM ai_chats WHERE id = ?", ("C1",))
    assert after[0]["title"] == before[0]["title"], "a refused rename changed the title"


# ---------------------------------------------------------------------------
# pin / archive -- both survive a reopen
# ---------------------------------------------------------------------------
def test_pin_survives_a_reopen(db_path):
    service = ConversationService(Database(path=db_path))
    _seed_chat(service, "C1", "hello", "hi")
    assert service.set_pinned("C1", True) is True
    service.db.close()

    reopened = ConversationService(Database(path=db_path))
    entry = _listed(reopened, "C1")
    assert entry["pinned"] is True
    assert reopened.set_pinned("C1", False) is True
    assert _listed(reopened, "C1")["pinned"] is False


def test_archive_survives_a_reopen(db_path):
    service = ConversationService(Database(path=db_path))
    _seed_chat(service, "C1", "hello", "hi")
    assert service.set_archived("C1", True) is True
    service.db.close()

    reopened = ConversationService(Database(path=db_path))
    assert _listed(reopened, "C1") is None, "archived is hidden by default"
    entry = _listed(reopened, "C1", include_archived=True)
    assert entry["archived"] is True
    assert reopened.set_archived("C1", False) is True
    assert _listed(reopened, "C1")["archived"] is False


def test_pinned_conversations_lead_the_listing(service):
    _seed_chat(service, "OLD", "one", "two")
    _seed_chat(service, "NEW", "three", "four")
    assert service.set_pinned("OLD", True) is True
    ids = [c["id"] for c in service.list_conversations()]
    assert ids[0] == "OLD", "a pin has to buy a place, or it means nothing"


def test_pin_and_archive_are_refused_for_an_unknown_conversation(service):
    assert service.set_pinned("ghost", True) is False
    assert service.set_archived("ghost", True) is False


def test_pin_helpers_match_the_flag_setter(service):
    _seed_chat(service, "C1", "hello", "hi")
    assert service.pin("C1") is True
    assert _listed(service, "C1")["pinned"] is True
    assert service.unpin("C1") is True
    assert _listed(service, "C1")["pinned"] is False
    assert service.archive("C1") is True
    assert _listed(service, "C1") is None
    assert service.unarchive("C1") is True
    assert _listed(service, "C1")["archived"] is False


# ---------------------------------------------------------------------------
# project association
# ---------------------------------------------------------------------------
def test_set_project_associates_and_filters(service):
    _seed_chat(service, "C1", "bluefin", "atlas")
    _seed_pipeline(service, "S1", "marisol status", "green")
    assert service.set_project("C1", "PROJ-BLUEFIN") is True
    assert service.set_project("S1", "PROJ-MARISOL") is True

    bluefin = service.list_conversations(project_id="PROJ-BLUEFIN")
    assert [c["id"] for c in bluefin] == ["C1"]
    assert bluefin[0]["project_id"] == "PROJ-BLUEFIN"

    assert service.set_project("C1", "") is True, "detaching is allowed"
    assert _listed(service, "C1")["project_id"] == ""


# ---------------------------------------------------------------------------
# delete, both depths
# ---------------------------------------------------------------------------
def test_delete_all_removes_the_turns_from_both_stores(service):
    _seed_pipeline(service, "S1", "delete me", "deleting")
    _seed_chat(service, "C1", "delete me too", "deleting too")

    assert service.delete("S1", DELETE_ALL) is True
    assert service.delete("C1", DELETE_ALL) is True

    assert service.history(session_id="S1") == []
    assert service.history(conversation_id="C1") == []
    assert service.search("delete me") == []
    assert service.list_conversations(include_archived=True) == []
    assert service.conversation("S1") is None


def test_delete_record_keeps_the_messages_but_hides_the_conversation(service):
    _seed_pipeline(service, "S1", "keep my words", "and mine")
    assert service.delete("S1", DELETE_RECORD_ONLY) is True

    assert _listed(service, "S1", include_archived=True) is None
    assert service.conversation("S1") is None, "a deleted conversation does not open"
    assert service.history(session_id="S1") == []
    assert service.search("keep my words") == []

    # The turns are still in the store -- record-only is a record delete.
    rows = service.db.query(
        "SELECT content FROM messages WHERE session_id = ?", ("S1",))
    assert [r["content"] for r in rows] == ["keep my words", "and mine"]


def test_delete_all_removes_the_raw_rows_too(service):
    _seed_chat(service, "C1", "gone", "really")
    assert service.delete("C1", DELETE_ALL) is True
    assert service.db.query(
        "SELECT * FROM ai_messages WHERE conversation_id = ?", ("C1",)) == []
    assert service.db.query("SELECT * FROM ai_chats WHERE id = ?", ("C1",)) == []


def test_delete_refuses_an_unknown_mode_and_an_unknown_id(service):
    _seed_chat(service, "C1", "hello", "hi")
    with pytest.raises(ValueError):
        service.delete("C1", "whatever")
    assert _listed(service, "C1") is not None, "a refused delete changed something"
    assert service.delete("no-such-conversation", DELETE_ALL) is False


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------
def test_search_finds_a_phrase_and_excludes_non_matches(service):
    _seed_pipeline(service, "S1", "the bluefin deployment is blocked", "noted")
    _seed_chat(service, "C1", "marisol review is green", "confirmed")

    hits = service.search("bluefin")
    assert len(hits) == 1, hits
    hit = hits[0]
    assert hit["conversation_id"] == "S1"
    assert hit["role"] == "user"
    assert "bluefin" in hit["content"]
    assert "bluefin" in hit["snippet"]
    assert hit["created_at"]

    assert service.search("kraken") == []


def test_search_matches_both_stores(service):
    _seed_pipeline(service, "S1", "sharedword from the pipeline", "yes")
    _seed_chat(service, "C1", "sharedword from the chat", "yes")
    stores = {h["store"] for h in service.search("sharedword")}
    assert stores == {"pipeline", "chat"}


def test_search_treats_like_wildcards_literally(service):
    """A '%' in the needle is a character, not a wildcard."""
    _seed_chat(service, "C1", "we hit 100% of the target", "good")
    _seed_chat(service, "C2", "we hit 100x of the target", "odd")
    hits = service.search("100%")
    assert [h["conversation_id"] for h in hits] == ["C1"], hits


def test_search_respects_project_and_limit(service):
    for i in range(5):
        _seed_chat(service, f"C{i}", f"bluefin item {i}", "ack")
    service.set_project("C0", "PROJ-BLUEFIN")
    service.set_project("C1", "PROJ-BLUEFIN")

    hits = service.search("bluefin", project_id="PROJ-BLUEFIN")
    assert {h["conversation_id"] for h in hits} == {"C0", "C1"}
    assert len(service.search("bluefin", limit=2)) == 2


def test_search_does_not_return_a_deleted_conversations_messages(service):
    _seed_pipeline(service, "S1", "secret phrase", "ack")
    service.delete("S1", DELETE_RECORD_ONLY)
    assert service.search("secret phrase") == []


# ---------------------------------------------------------------------------
# list_conversations: counts, last activity, preview, backward compatibility
# ---------------------------------------------------------------------------
def test_listing_counts_pipeline_turns(service):
    _seed_pipeline(service, "S1", "one question", "one answer")
    entry = _listed(service, "S1")
    assert entry["message_count"] == 2
    assert entry["last_message_at"]
    assert entry["preview"] == "one answer"


def test_listing_counts_chat_turns(service):
    _seed_chat(service, "C1", "one question", "one answer")
    entry = _listed(service, "C1")
    assert entry["message_count"] == 2
    assert entry["last_message_at"]
    assert entry["preview"] == "one answer"


def test_append_with_both_ids_writes_both_stores_and_reads_back_once(service):
    """A turn written to both stores is one turn when the conversation is read."""
    service.append("user", "a dual-written turn", session_id="S1",
                   conversation_id="S1")
    # Raw: the turn is physically in both stores.
    in_messages = service.db.query(
        "SELECT content FROM messages WHERE session_id = ?", ("S1",))
    in_chat = service.db.query(
        "SELECT content FROM ai_messages WHERE conversation_id = ?", ("S1",))
    assert [r["content"] for r in in_messages] == ["a dual-written turn"]
    assert [r["content"] for r in in_chat] == ["a dual-written turn"]
    # Read back: one turn, not two.
    opened = service.conversation("S1")
    assert [m["content"] for m in opened["messages"]] == ["a dual-written turn"]


def test_a_conversation_on_both_surfaces_counts_the_sum(service):
    """The count a person sees is every turn, not whichever store is bigger."""
    # Two pipeline-only turns.
    _seed_pipeline(service, "S1", "asked on the app", "answered on the app")
    # Two turns that went to *both* stores (the caller supplied both ids), so
    # each lives in `messages` and in `ai_messages`.
    service.append("user", "then asked in the dashboard", conversation_id="S1",
                   session_id="S1")
    service.append("assistant", "and answered here", conversation_id="S1",
                   session_id="S1")

    entry = _listed(service, "S1")
    # 2 pipeline-only + 2 written to both stores: 4 rows in `messages` and
    # 2 in `ai_messages`. The listing counts every stored turn per store --
    # the same convention `test_a_conversation_written_by_both_surfaces_is_one_entry`
    # in test_r22_shared_conversation.py already pins -- so 6, not 4.
    assert entry["message_count"] == 6, entry
    assert entry["surface"] == "both"
    assert entry["preview"] == "and answered here"

    # The conversation itself is not forked: the dual-written turns are read
    # back once, because they are one turn each.
    opened = service.conversation("S1")
    assert [m["content"] for m in opened["messages"]] == [
        "asked on the app", "answered on the app",
        "then asked in the dashboard", "and answered here",
    ]


def test_listing_last_activity_is_the_newest_turn_across_both_stores(service):
    """The stores record timestamps in different shapes; the later one wins."""
    service.append("user", "old pipeline turn", session_id="S1",
                   intent="", conversation_id="S1")
    # A chat turn with an explicitly later timestamp.
    service.db.execute(
        "INSERT INTO ai_messages (id, conversation_id, role, content, timestamp) "
        "VALUES (?, ?, ?, ?, ?)",
        ("MSG-late", "S1", "assistant", "the newest turn", "2999-01-01T00:00:00+00:00"),
    )
    entry = _listed(service, "S1")
    assert entry["last_message_at"].startswith("2999-")
    assert entry["preview"] == "the newest turn"


def test_listing_keeps_its_original_limit_only_call_shape(service):
    """Existing callers pass only `limit`; the additions are keyword-only-safe."""
    for i in range(3):
        _seed_chat(service, f"C{i}", f"question {i}", f"answer {i}")
    assert len(service.list_conversations(2)) == 2
    for entry in service.list_conversations(10):
        assert {"id", "title", "created_at", "updated_at", "message_count",
                "pinned", "archived", "project_id", "last_message_at",
                "preview", "surface"} <= set(entry)


def test_listing_query_filters_by_title_or_content(service):
    _seed_chat(service, "C1", "bluefin deployment", "ok", title="Deploys")
    _seed_chat(service, "C2", "unrelated", "ok", title="Groceries")
    ids = [c["id"] for c in service.list_conversations(query="bluefin")]
    assert ids == ["C1"]
    ids = [c["id"] for c in service.list_conversations(query="groceries")]
    assert ids == ["C2"]


# ---------------------------------------------------------------------------
# conversation() and export()
# ---------------------------------------------------------------------------
def test_conversation_returns_metadata_and_ordered_turns(service):
    _seed_pipeline(service, "S1", "first", "second")
    data = service.conversation("S1")
    assert data["id"] == "S1"
    assert [m["content"] for m in data["messages"]] == ["first", "second"]
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]


def test_conversation_before_cursor_pages_backwards(service):
    _seed_chat(service, "C1", "turn one", "reply one")
    service.db.execute(
        "UPDATE ai_messages SET timestamp = ? WHERE content = ?",
        ("2026-01-01T00:00:01+00:00", "turn one"),
    )
    service.db.execute(
        "UPDATE ai_messages SET timestamp = ? WHERE content = ?",
        ("2026-01-01T00:00:02+00:00", "reply one"),
    )
    page = service.conversation("C1", before="2026-01-01T00:00:02+00:00")
    assert [m["content"] for m in page["messages"]] == ["turn one"]


def test_conversation_of_an_unknown_id_is_none(service):
    assert service.conversation("nope") is None


def test_export_is_json_serialisable_with_every_turn(service):
    _seed_pipeline(service, "S1", "what is my battery", "It is at 74 percent.")
    doc = service.export("S1")
    round_trip = json.loads(json.dumps(doc))
    assert round_trip["id"] == "S1"
    assert round_trip["title"] == "what is my battery"
    assert [m["content"] for m in round_trip["messages"]] == [
        "what is my battery", "It is at 74 percent."]
    assert round_trip["message_count"] == 2


def test_export_markdown_renders_both_speakers(service):
    _seed_chat(service, "C1", "hello", "hi")
    doc = service.export("C1", format="markdown")
    assert doc["format"] == "markdown"
    assert "**User:** hello" in doc["markdown"]
    assert "**Assistant:** hi" in doc["markdown"]


def test_export_of_an_unknown_id_is_none_and_bad_format_raises(service):
    _seed_chat(service, "C1", "hello", "hi")
    assert service.export("nope") is None
    with pytest.raises(ValueError):
        service.export("C1", format="pdf")


# ---------------------------------------------------------------------------
# legacy data: a database created before the new columns existed
# ---------------------------------------------------------------------------
def test_a_legacy_conversation_still_lists_opens_and_searches(tmp_path):
    """The migration adds columns; it must not disturb rows that predate them."""
    import sqlite3

    path = tmp_path / "legacy.db"
    # The pre-migration shape, built by hand: four ai_chats columns, no flags.
    raw = sqlite3.connect(str(path))
    raw.executescript(
        """
        CREATE TABLE ai_chats (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE ai_messages (
            id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'error')),
            content TEXT NOT NULL,
            provider_meta TEXT DEFAULT '{}',
            timestamp TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES ai_chats(id)
        );
        INSERT INTO ai_chats VALUES
            ('LEGACY', 'Old conversation', '2025-01-01T00:00:00+00:00',
             '2025-01-01T00:00:02+00:00');
        INSERT INTO ai_messages VALUES
            ('L1', 'LEGACY', 'user', 'a legacy question', '{}',
             '2025-01-01T00:00:01+00:00');
        INSERT INTO ai_messages VALUES
            ('L2', 'LEGACY', 'assistant', 'a legacy answer', '{}',
             '2025-01-01T00:00:02+00:00');
        """
    )
    raw.commit()
    raw.close()

    service = ConversationService(Database(path=path))
    entry = _listed(service, "LEGACY")
    assert entry is not None, "the legacy conversation vanished"
    assert entry["title"] == "Old conversation"
    assert entry["message_count"] == 2
    assert entry["pinned"] is False and entry["archived"] is False
    assert entry["preview"] == "a legacy answer"

    opened = service.conversation("LEGACY")
    assert [m["content"] for m in opened["messages"]] == [
        "a legacy question", "a legacy answer"]

    hits = service.search("legacy answer")
    assert [h["conversation_id"] for h in hits] == ["LEGACY"]

    # And the newly added columns work on the migrated row.
    assert service.set_pinned("LEGACY", True) is True
    assert _listed(service, "LEGACY")["pinned"] is True


def test_migration_is_idempotent_across_service_instances(db_path):
    service = ConversationService(Database(path=db_path))
    _seed_chat(service, "C1", "hello", "hi")
    service.set_pinned("C1", True)
    service.db.close()

    reopened = Database(path=db_path)
    columns = {r["name"] for r in reopened.query("PRAGMA table_info(ai_chats)")}
    assert {"pinned", "archived", "project_id", "deleted_at"} <= columns
    # Constructing a second service must not try (and fail) to re-add them.
    second = ConversationService(reopened)
    assert _listed(second, "C1")["pinned"] is True


# ---------------------------------------------------------------------------
# timestamp shapes
# ---------------------------------------------------------------------------
def test_naive_timestamps_are_read_as_utc_not_local_time():
    """The two stores write different shapes; a naive one is SQLite's UTC."""
    assert _iso_to_epoch("2026-01-01 00:00:00") == _iso_to_epoch(
        "2026-01-01T00:00:00+00:00")
    assert _iso_to_epoch("") == 0.0
    assert _iso_to_epoch("not a timestamp") == 0.0
