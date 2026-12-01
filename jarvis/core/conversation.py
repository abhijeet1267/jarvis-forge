"""One conversation model, shared by every chat surface (R2.2).

Vantage has two ways for a person to talk to it, and until this module they
did not share anything:

* ``/command`` -- the full pipeline. The rules route the sentence, the planner
  decides what to do, the permission gate decides whether it may happen, and
  the tool layer does it. Its conversation is kept in the ``messages`` table,
  keyed by ``session_id``.
* ``/ai/chat/send`` -- a direct call to the configured provider. Its
  conversation is kept in ``ai_messages``, keyed by ``conversation_id``, and it
  never touches the planner, the gate or a tool.

Two stores, two schemas, two history loaders, two different answers to "what
did we just talk about". A follow-up that resolves in one surface does not
resolve in the other, and the second surface cannot act on anything at all.

This module is the one place a conversation is read and written. It does not
replace either store -- the ``messages`` table is the pipeline's ledger and
carries the intent, and ``ai_messages`` carries the provider metadata the
chat UI shows -- and it does not delete either surface. It is the *access*
layer: one interface, both histories, one definition of what a turn is.

The two histories are joined by ``session_id``, which is how a conversation
started on one surface is continued on the other. When a caller supplies a
``conversation_id`` that names a chat, and a ``session_id``, both are read and
the turns are merged newest-last, de-duplicated by content, so a person who
used the dashboard and then the app sees one conversation rather than two
half-conversations.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from ..logging_setup import get_logger

log = get_logger("core.conversation")

#: How many prior turns a follow-up may see. Bounded so a long conversation
#: never inflates the prompt toward the context window.
DEFAULT_HISTORY_LIMIT = 12

#: The roles a turn can have. ``error`` is the chat store's own marker for a
#: turn that failed, and it is deliberately not sent to a model: a failed
#: call is not something to say back to the model as if the person had said it.
_ROLES_SENDABLE = ("user", "assistant")

#: The two deletion modes. ``record`` removes the conversation itself -- its
#: listing, title, pin and project -- and leaves its stored turns alone;
#: ``all`` removes the turns as well. Which one the person confirmed is an API
#: question; by the time either reaches this module, the answer is final.
DELETE_RECORD_ONLY = "record"
DELETE_ALL = "all"

#: The chat store's DDL. ``get_db()`` creates these too, but a ``Database``
#: opened directly (tests, tooling) holds only the base schema, and this service
#: has to work against either.
_CHAT_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS ai_chats (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS ai_messages (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'error')),
        content TEXT NOT NULL,
        provider_meta TEXT DEFAULT '{}',
        timestamp TEXT NOT NULL,
        FOREIGN KEY (conversation_id) REFERENCES ai_chats(id)
    )""",
    """CREATE INDEX IF NOT EXISTS idx_ai_messages_conversation
       ON ai_messages(conversation_id, timestamp DESC)""",
)

#: Conversation metadata added after the original four ``ai_chats`` columns.
#: Every pre-existing row reads back as unpinned, unarchived, unassigned and
#: live, so a database created before these columns keeps working unchanged.
#: ``deleted_at`` is a tombstone rather than a hard delete because the chat
#: store's turns are FK children of the row and a record-only delete is
#: defined to keep them.
_CHAT_METADATA_COLUMNS = {
    "pinned": "INTEGER NOT NULL DEFAULT 0",
    "archived": "INTEGER NOT NULL DEFAULT 0",
    "project_id": "TEXT NOT NULL DEFAULT ''",
    "deleted_at": "TEXT",
}


class ConversationService:
    """Reads and writes the conversation turns behind every chat surface."""

    def __init__(self, db: Any, history_limit: int = DEFAULT_HISTORY_LIMIT) -> None:
        self.db = db
        self.history_limit = history_limit
        self._schema_ready = False

    def _ensure_schema(self) -> None:
        """Make the adds this module needs exist, once per service instance.

        Guarded by ``PRAGMA table_info``, the same pattern ``Database._migrate``
        uses: ``ALTER TABLE ADD COLUMN`` is idempotent only with the guard, and
        the guard also covers a table with no such column ever having existed.
        Never drops or rebuilds -- a legacy database's rows are the point.
        """
        if self._schema_ready:
            return
        for statement in _CHAT_SCHEMA:
            try:
                self.db.execute(statement)
            except Exception as exc:
                log.info("could not ensure chat schema",
                         extra_fields={"error": str(exc)[:120]})
                return
        for column, definition in _CHAT_METADATA_COLUMNS.items():
            try:
                existing = {
                    row["name"]
                    for row in self.db.query("PRAGMA table_info(ai_chats)")
                }
            except Exception as exc:
                log.info("could not read chat schema",
                         extra_fields={"error": str(exc)[:120]})
                return
            if column in existing:
                continue
            try:
                # The column name is from this module's own constant, never
                # caller input; SQLite does not accept a parameter here.
                self.db.execute(
                    f"ALTER TABLE ai_chats ADD COLUMN {column} {definition}"
                )
                log.info("schema migrated",
                         extra_fields={"table": "ai_chats", "column": column})
            except Exception as exc:
                log.info("could not add chat column",
                         extra_fields={"column": column,
                                       "error": str(exc)[:120]})
                return
        self._schema_ready = True

    # -- reading ------------------------------------------------------------

    def history(
        self,
        session_id: str = "",
        conversation_id: str = "",
        current_text: str = "",
        limit: Optional[int] = None,
    ) -> List[Dict[str, str]]:
        """The conversation's prior turns, oldest first.

        ``current_text`` is dropped from the result: it is the turn being sent
        now, and a client that persists before sending would otherwise feed the
        same sentence to the model twice.

        Both identifiers are honoured, and the turns are merged. A surface that
        has only one of them still gets a history; a surface that has both gets
        the whole conversation.
        """
        self._ensure_schema()
        limit = limit or self.history_limit
        turns: List[Dict[str, str]] = []

        for cid in (session_id, conversation_id):
            if cid and self._is_tombstoned(cid):
                return []

        if session_id:
            turns.extend(self._session_turns(session_id, limit))
        if conversation_id:
            turns.extend(self._chat_turns(conversation_id, limit))

        if not turns:
            return []

        # Newest first for the cut, then back to oldest first for the model.
        turns.sort(key=lambda t: t.get("_seq", 0.0), reverse=True)
        kept = turns[:limit]
        kept.reverse()

        # A turn that appears in both stores is the same turn. Keeping the
        # first occurrence (the session ledger is authoritative) stops the
        # model seeing the same sentence twice.
        seen = set()
        out: List[Dict[str, str]] = []
        for turn in kept:
            role = str(turn.get("role") or "")
            content = str(turn.get("content") or "")
            if role not in _ROLES_SENDABLE or not content.strip():
                continue
            key = (role, content.strip())
            if key in seen:
                continue
            seen.add(key)
            out.append({"role": role, "content": content})

        if current_text and out:
            last = out[-1]
            if last["role"] == "user" and last["content"].strip() == current_text.strip():
                out.pop()
        return out

    def _session_turns(self, session_id: str, limit: int) -> List[Dict[str, str]]:
        """The pipeline's own turns, from the ``messages`` table."""
        try:
            # `rowid` is selected explicitly: a sqlite3.Row is read by column
            # name, and the implicit rowid has no name to read.
            rows = self.db.query(
                """SELECT rowid AS seq, role, content FROM messages
                   WHERE session_id = ? AND role IN ('user', 'assistant')
                   ORDER BY rowid DESC LIMIT ?""",
                (session_id, limit),
            )
        except Exception as exc:
            log.info("could not load session history",
                     extra_fields={"error": str(exc)[:120]})
            return []
        return [
            {"role": str(r["role"]), "content": str(r["content"] or ""),
             "_seq": float(r["seq"] or 0.0)}
            for r in rows
        ]

    def _chat_turns(self, conversation_id: str, limit: int) -> List[Dict[str, str]]:
        """The chat surface's turns, from the ``ai_messages`` table.

        The two stores order their turns differently -- the pipeline's by
        ``rowid`` (an integer), the chat store's by an ISO-8601 timestamp (a
        string) -- so each is reduced to the same sortable form before they are
        merged. Mixing the two forms directly is what a float cast on the
        timestamp did: it raised, and the whole history read failed.
        """
        try:
            rows = self.db.query(
                """SELECT role, content, timestamp FROM ai_messages
                   WHERE conversation_id = ? AND role IN ('user', 'assistant')
                   ORDER BY timestamp DESC LIMIT ?""",
                (conversation_id, limit),
            )
        except Exception as exc:
            log.info("could not load chat history",
                     extra_fields={"error": str(exc)[:120]})
            return []
        return [
            {"role": str(r["role"]), "content": str(r["content"] or ""),
             "_seq": _iso_to_epoch(str(r["timestamp"] or ""))}
            for r in rows
        ]

    # -- writing ------------------------------------------------------------

    def append(
        self,
        role: str,
        content: str,
        session_id: str = "",
        conversation_id: str = "",
        intent: str = "",
    ) -> None:
        """Record one turn in whichever store the caller's surface uses.

        A turn written with both identifiers goes to both, so a conversation
        that crosses surfaces is one conversation rather than two fragments.
        A failure to write is logged, never raised: losing a turn is bad, but
        losing the answer to the person who asked is worse.
        """
        if role not in ("user", "assistant", "error"):
            return
        content = str(content or "")
        if not content.strip():
            return

        self._ensure_schema()

        if session_id:
            try:
                # `seq` is the summariser's cursor; see Consolidator.next_seq.
                # `rowid` is reused after a conversation is deleted, so a turn
                # recorded after that could sit below the checkpoint and never be
                # summarised. Best effort like the insert itself — a turn must not
                # be lost because the counter could not be read.
                try:
                    from ..memory.consolidate import Consolidator, MESSAGES_SEQ

                    seq = Consolidator(db=self.db).next_seq(MESSAGES_SEQ)
                except Exception:
                    seq = 0
                self.db.execute(
                    "INSERT INTO messages (message_id, session_id, role, content, intent, seq) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (_new_message_id(), session_id, role, content, intent, seq),
                )
            except Exception as exc:
                log.info("could not record session turn",
                         extra_fields={"error": str(exc)[:120]})

        if conversation_id:
            try:
                # `ai_messages.conversation_id` is a foreign key onto `ai_chats`,
                # so the chat row has to exist before a turn can be attached to
                # it. A caller that supplies only a conversation id (the chat
                # surface) is asking for a conversation, and the missing row is
                # what makes it one.
                self._ensure_chat(conversation_id)
                self.db.execute(
                    "INSERT INTO ai_messages (id, conversation_id, role, content, "
                    "provider_meta, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                    (_new_message_id(), conversation_id, role, content, "{}",
                     _now_iso()),
                )
            except Exception as exc:
                log.info("could not record chat turn",
                         extra_fields={"error": str(exc)[:120]})

    def _ensure_chat(self, conversation_id: str, title: str = "Conversation") -> None:
        """Make sure the chat row a turn will hang off exists.

        `INSERT OR IGNORE` keeps an existing title: the first name a
        conversation gets is the one a person recognises it by.
        """
        try:
            self.db.execute(
                "INSERT OR IGNORE INTO ai_chats (id, title, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (conversation_id, title or "Conversation", _now_iso(), _now_iso()),
            )
        except Exception as exc:
            log.info("could not create chat row",
                     extra_fields={"error": str(exc)[:120]})

    def register_session(self, session_id: str, opening_text: str = "") -> None:
        """Make a pipeline session listable as a conversation.

        The pipeline writes its turns to `messages`, which nothing lists. This
        creates the `ai_chats` row that gives the session an identity a listing
        route can return -- the id is the session id, so reading the
        conversation back joins the pipeline's own turns.

        A failing write is logged, never raised: a conversation that cannot be
        listed is still a conversation that worked.
        """
        session_id = str(session_id or "").strip()
        if not session_id:
            return
        title = " ".join(str(opening_text or "").split())[:60] or "Conversation"
        self._ensure_chat(session_id, title=title)
        try:
            self.db.execute(
                "UPDATE ai_chats SET updated_at = ? WHERE id = ?",
                (_now_iso(), session_id),
            )
        except Exception as exc:
            log.info("could not touch chat row",
                     extra_fields={"error": str(exc)[:120]})

    def append_exchange(
        self,
        user_text: str,
        assistant_text: str,
        session_id: str = "",
        conversation_id: str = "",
        intent: str = "",
    ) -> None:
        """Record a completed turn: what the person said, and what was said back."""
        self.append("user", user_text, session_id=session_id,
                    conversation_id=conversation_id, intent=intent)
        self.append("assistant", assistant_text, session_id=session_id,
                    conversation_id=conversation_id, intent=intent)

    # -- listing ------------------------------------------------------------

    def list_conversations(
        self,
        limit: int = 50,
        include_archived: bool = False,
        project_id: Optional[str] = None,
        query: str = "",
    ) -> List[Dict[str, Any]]:
        """Every conversation, newest first, whichever surface wrote it.

        ``GET /ai/chats`` used to list only ``ai_chats`` -- the dashboard's own
        store -- so a conversation held in the macOS app (which speaks
        ``/command`` and writes ``messages`` keyed by ``session_id``) existed on
        the server and was unreachable from any listing. "The id was never lost,
        only unlistable" was true for the dashboard; for the app the id was
        never created at all.

        A pipeline session now appears as a conversation with its session id as
        the chat id, so opening it from the dashboard reads the same turns. The
        two sets are merged on that id: a session that also has an ``ai_chats``
        row (because it was continued from the chat surface) yields one entry,
        not two.

        The three keyword arguments are additive; the original ``limit``-only
        call keeps its meaning. Archived conversations are hidden by default --
        archiving has to remove a conversation from the everyday list or it is
        not archiving. A tombstoned row (``delete(mode='record')``) is never
        listed as a conversation but its pipeline turns still are, because a
        record-only delete does not touch them; if the person meant to remove
        the turns, that is what ``mode='all'`` was for.
        """
        self._ensure_schema()
        limit = max(1, min(int(limit or 50), 200))
        project_id = str(project_id or "").strip()
        needle = str(query or "").strip()
        rows: Dict[str, Dict[str, Any]] = {}

        try:
            for row in self.db.query(
                """SELECT c.id, c.title, c.created_at, c.updated_at,
                          c.pinned, c.archived, c.project_id, c.deleted_at,
                          (SELECT COUNT(*) FROM ai_messages m
                            WHERE m.conversation_id = c.id) AS chat_count,
                          (SELECT m.content FROM ai_messages m
                            WHERE m.conversation_id = c.id
                            ORDER BY m.timestamp DESC, m.rowid DESC LIMIT 1)
                            AS chat_preview,
                          (SELECT m.timestamp FROM ai_messages m
                            WHERE m.conversation_id = c.id
                            ORDER BY m.timestamp DESC, m.rowid DESC LIMIT 1)
                            AS chat_last_at
                   FROM ai_chats c
                   ORDER BY c.pinned DESC, c.updated_at DESC LIMIT ?""",
                (limit * 4,),
            ):
                item = dict(row)
                if item.get("deleted_at"):
                    # The row is a tombstone: the conversation was deleted.
                    # Its `ai_messages` were removed with it; any `messages`
                    # rows it also had are listed below under the same id.
                    continue
                rows[str(item["id"])] = {
                    "id": str(item["id"]),
                    "title": str(item.get("title") or "Conversation"),
                    "created_at": str(item.get("created_at") or ""),
                    "updated_at": str(item.get("updated_at") or ""),
                    "message_count": int(item.get("chat_count") or 0),
                    "pinned": bool(item.get("pinned")),
                    "archived": bool(item.get("archived")),
                    "project_id": str(item.get("project_id") or ""),
                    "last_message_at": str(item.get("chat_last_at") or ""),
                    "preview": _preview(item.get("chat_preview")),
                    # Whether the chat surface actually wrote a turn here.
                    # A pipeline session also has an `ai_chats` row (that row
                    # is what makes it listable), so its presence alone cannot
                    # tell the two apart -- only its turns can.
                    "surface": "chat" if int(item.get("chat_count") or 0) else "pipeline",
                }
        except Exception as exc:
            log.info("could not list chat conversations",
                     extra_fields={"error": str(exc)[:120]})

        try:
            for row in self.db.query(
                """SELECT session_id, COUNT(*) AS message_count,
                          MIN(created_at) AS created_at, MAX(created_at) AS updated_at,
                          (SELECT p.content FROM messages p
                            WHERE p.session_id = messages.session_id
                              AND p.role = 'user'
                            ORDER BY p.rowid ASC LIMIT 1) AS first_user_content,
                          (SELECT p.content FROM messages p
                            WHERE p.session_id = messages.session_id
                            ORDER BY p.rowid DESC LIMIT 1) AS last_content
                   FROM messages
                   WHERE session_id IS NOT NULL AND session_id != ''
                     AND role IN ('user', 'assistant')
                   GROUP BY session_id
                   ORDER BY updated_at DESC LIMIT ?""",
                (limit * 4,),
            ):
                sid = str(row["session_id"])
                if self._is_tombstoned(sid):
                    # A record-only delete keeps the pipeline's turns in the
                    # store but removes the conversation from every surface.
                    continue
                session_count = int(row["message_count"] or 0)
                last_at = str(row["updated_at"] or "")
                existing = rows.get(sid)
                if existing is not None and existing["surface"] == "chat":
                    # The chat surface genuinely wrote this conversation; its
                    # rows are in `ai_messages`, the pipeline's in `messages`,
                    # and a person counts both.
                    existing["message_count"] = existing["message_count"] + session_count
                    existing["surface"] = "both"
                    existing["last_message_at"] = _latest_iso(
                        existing.get("last_message_at") or "", last_at)
                    continue
                if existing is not None:
                    # The row exists only because registering the session made
                    # it listable; the turns are the pipeline's.
                    existing["message_count"] = session_count
                    if not existing.get("title") or existing["title"] == "Conversation":
                        existing["title"] = _title_from_text(row["first_user_content"])
                    existing["surface"] = "pipeline"
                    existing["last_message_at"] = last_at
                    existing["preview"] = _preview(row["last_content"])
                    continue
                rows[sid] = {
                    "id": sid,
                    "title": _title_from_text(row["first_user_content"]),
                    "created_at": str(row["created_at"] or ""),
                    "updated_at": str(row["updated_at"] or ""),
                    "message_count": session_count,
                    "pinned": False,
                    "archived": False,
                    "project_id": "",
                    "last_message_at": last_at,
                    "preview": _preview(row["last_content"]),
                    "surface": "pipeline",
                }
        except Exception as exc:
            log.info("could not list pipeline conversations",
                     extra_fields={"error": str(exc)[:120]})

        merged = list(rows.values())
        if not include_archived:
            merged = [c for c in merged if not c.get("archived")]
        if project_id:
            merged = [c for c in merged if c.get("project_id") == project_id]
        if needle:
            wanted = needle.casefold()
            matched = set()
            for c in merged:
                if (wanted in str(c.get("title") or "").casefold()
                        or wanted in str(c.get("preview") or "").casefold()):
                    matched.add(c["id"])
            # A conversation whose title and preview miss may still contain
            # the phrase in an older turn; the search index is the authority.
            matched.update(hit["conversation_id"]
                           for hit in self.search(needle, limit=limit * 4,
                                                  project_id=project_id))
            merged = [c for c in merged if c["id"] in matched]

        pinned = [c for c in merged if c.get("pinned")]
        unpinned = [c for c in merged if not c.get("pinned")]
        # Compared as instants: the two stores write different timestamp
        # shapes, and a string sort would rank "2026-11-25 10:00" against
        # "2026-11-25T09:00Z" by character class rather than by time.
        for group in (pinned, unpinned):
            group.sort(
                key=lambda c: (_iso_to_epoch(c.get("last_message_at") or ""),
                               _iso_to_epoch(c.get("updated_at") or "")),
                reverse=True,
            )
        return (pinned + unpinned)[:limit]

    # -- managing -----------------------------------------------------------

    def conversation(
        self,
        conversation_id: str,
        limit: int = 50,
        before: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """One conversation's metadata and its turns, oldest first.

        ``before`` is an exclusive timestamp cursor: only turns older than it
        are returned, and the newest ``limit`` of those survive -- so a reader
        pages backwards by passing the oldest timestamp it already holds. The
        two stores order their timestamps differently, so the cursor is
        compared as an instant, not as a string.

        A conversation whose record was deleted is gone: ``None`` is the
        truthful answer even though a record-only delete keeps the messages.
        """
        self._ensure_schema()
        cid = str(conversation_id or "").strip()
        if not cid:
            return None
        meta = self._conversation_meta(cid)
        if meta is None:
            return None
        turns = self._all_turns(cid)
        if before:
            cutoff = _iso_to_epoch(str(before))
            turns = [t for t in turns if _iso_to_epoch(t["created_at"]) < cutoff]
        limit = max(1, min(int(limit or 50), 200))
        meta["messages"] = turns[-limit:]
        return meta

    def rename(self, conversation_id: str, title: str) -> bool:
        """Give a conversation the name the person chose.

        A pipeline-only conversation has no ``ai_chats`` row of its own; the
        rename creates it, which is also what makes the title outlive the
        derived one. A blank title is refused rather than stored -- a nameless
        row renders as "Conversation" on every surface, which is what renaming
        was meant to fix.
        """
        self._ensure_schema()
        cid = str(conversation_id or "").strip()
        clean = " ".join(str(title or "").split())
        if not cid or not clean:
            return False
        if not self._ensure_live_record(cid):
            return False
        try:
            self.db.execute(
                "UPDATE ai_chats SET title = ?, updated_at = ? WHERE id = ?",
                (clean[:200], _now_iso(), cid),
            )
        except Exception as exc:
            log.info("could not rename conversation",
                     extra_fields={"error": str(exc)[:120]})
            return False
        return True

    def set_pinned(self, conversation_id: str, pinned: bool) -> bool:
        """Pin or unpin a conversation (a pin keeps it at the top of a listing)."""
        return self._set_flag(conversation_id, "pinned", pinned)

    def pin(self, conversation_id: str) -> bool:
        return self.set_pinned(conversation_id, True)

    def unpin(self, conversation_id: str) -> bool:
        return self.set_pinned(conversation_id, False)

    def set_archived(self, conversation_id: str, archived: bool) -> bool:
        """Archive or unarchive a conversation.

        Archiving is not deleting: the record and every turn stay, and
        ``list_conversations(include_archived=False)`` -- the default -- simply
        stops returning it. ``unarchive`` reverses it exactly.
        """
        return self._set_flag(conversation_id, "archived", archived)

    def archive(self, conversation_id: str) -> bool:
        return self.set_archived(conversation_id, True)

    def unarchive(self, conversation_id: str) -> bool:
        return self.set_archived(conversation_id, False)

    def set_project(self, conversation_id: str, project_id: str) -> bool:
        """Attach a conversation to a project, or detach it with an empty id.

        The id is stored, not validated against ``projects``: a conversation
        may be filed before the project row is created, and refusing that
        would lose the association the person just made.
        """
        self._ensure_schema()
        cid = str(conversation_id or "").strip()
        pid = str(project_id or "").strip()
        if not cid:
            return False
        if not self._ensure_live_record(cid):
            return False
        try:
            self.db.execute(
                "UPDATE ai_chats SET project_id = ?, updated_at = ? WHERE id = ?",
                (pid, _now_iso(), cid),
            )
        except Exception as exc:
            log.info("could not set conversation project",
                     extra_fields={"error": str(exc)[:120]})
            return False
        return True

    def delete(self, conversation_id: str, mode: str = DELETE_ALL) -> bool:
        """Delete a conversation, in one of two depths.

        ``mode='all'`` removes every trace: the chat store's turns, the chat
        row, and the pipeline's turns under the same id. ``mode='record'``
        removes the conversation itself and keeps its messages -- the turns
        survive, but the conversation stops being listable, readable or
        searchable through this service.

        The chat store's turns are foreign-key children of the chat row, so a
        record delete that keeps them cannot drop the row; the row is
        tombstoned with ``deleted_at`` instead, and every read path treats it
        as absent. An unknown mode raises rather than guessing which depth the
        caller meant.
        """
        self._ensure_schema()
        cid = str(conversation_id or "").strip()
        if not cid:
            return False
        mode = str(mode or "").strip().lower()
        if mode not in (DELETE_RECORD_ONLY, DELETE_ALL):
            raise ValueError(
                f"unknown delete mode {mode!r}; expected {DELETE_RECORD_ONLY!r} "
                f"or {DELETE_ALL!r}"
            )
        if not self._conversation_exists(cid):
            return False
        try:
            if mode == DELETE_ALL:
                # `ai_attachments.message_id` is an FK child of `ai_messages`;
                # with foreign keys enforced, deleting the message first would
                # fail for a conversation that ever held an attachment.
                try:
                    self.db.execute(
                        "DELETE FROM ai_attachments WHERE message_id IN "
                        "(SELECT id FROM ai_messages WHERE conversation_id = ?)",
                        (cid,),
                    )
                except Exception as exc:
                    log.info("could not delete chat attachments",
                             extra_fields={"error": str(exc)[:120]})
                self.db.execute(
                    "DELETE FROM ai_messages WHERE conversation_id = ?", (cid,))
                self.db.execute("DELETE FROM ai_chats WHERE id = ?", (cid,))
                self.db.execute(
                    "DELETE FROM messages WHERE session_id = ?", (cid,))
            else:
                self._tombstone(cid)
        except Exception as exc:
            log.info("could not delete conversation",
                     extra_fields={"error": str(exc)[:120]})
            return False
        return True

    def search(
        self,
        q: str,
        limit: int = 50,
        project_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Full-text-ish search across both stores' turns, newest match first.

        SQLite's ``LIKE`` is the index that exists here; a leading-wildcard
        pattern cannot use a B-tree anyway, so the cost is bounded by LIMIT
        and the ORDER BY is by time. ``%``, ``_`` and ``\\`` in the needle are
        escaped so a literal percent sign matches itself.
        """
        self._ensure_schema()
        needle = str(q or "").strip()
        if not needle:
            return []
        limit = max(1, min(int(limit or 50), 200))
        pid = str(project_id or "").strip()

        # A question is not a substring. The pattern used to be the whole query
        # wrapped in %, so "brazed plate exchanger orifice" matched nothing even
        # when a turn contained "brazed plate exchanger ... orifice" -- only a
        # contiguous copy of the entire input could ever match. Measured: that
        # query returned 0 hits against a stored turn that plainly contains
        # every one of its words.
        #
        # Term matching is for *questions*. A query whose specificity lives in
        # its punctuation -- "100%", "v2.1", "file.txt" -- must match exactly,
        # because splitting it destroys the very thing being searched for:
        # "100%" and "100x" both reduce to the token "100", so term matching
        # would answer a question about a percentage with a turn about a
        # multiplier. Those queries keep the original exact-substring path.
        if _has_specific_characters(needle):
            terms: List[str] = []
        else:
            terms = _search_terms(needle)
        if not terms:
            return _exact_search(self.db, needle, limit=limit, project_id=pid)

        def _run(join: str, terms_for_clause: List[str],
                 min_score: int = 1) -> List[Any]:
            """One query with the terms joined by ``join``.

            ``min_score`` is the number of terms a row must actually match. It
            exists because the looser OR pass had no floor at all: "zzz
            completely unrelated words zzz" matched a canned reply containing
            the single word "words", so an unrelated question retrieved five
            conversations and fed them to the model as "relevant context".
            Measured 2026-11-26 against the real store.
            """
            clause = "".join(
                (f" {join} " if i else "") + "content LIKE ? ESCAPE '\\'"
                for i in range(len(terms_for_clause)))
            score_parts = ["(CASE WHEN content LIKE ? ESCAPE '\\' THEN 100 ELSE 0 END)"]
            score_args: List[Any] = [_like_pattern(needle)]
            for term in terms_for_clause:
                score_parts.append(
                    "(CASE WHEN content LIKE ? ESCAPE '\\' THEN 1 ELSE 0 END)")
                score_args.append(_like_pattern(term))
            score_sql = " + ".join(score_parts)
            clause_args = [_like_pattern(t) for t in terms_for_clause]

            statement = f"""
                SELECT * FROM (
                    SELECT 'chat' AS store, id AS message_id,
                           conversation_id, role, content, timestamp AS created_at,
                           ({score_sql}) AS score
                    FROM ai_messages
                    WHERE role IN ('user', 'assistant') AND ({clause})
                    UNION ALL
                    SELECT 'pipeline' AS store, message_id,
                           session_id AS conversation_id, role, content,
                           created_at,
                           ({score_sql}) AS score
                    FROM messages
                    WHERE role IN ('user', 'assistant') AND ({clause})
                ) AS hits
                WHERE score >= ? AND NOT EXISTS (
                    SELECT 1 FROM ai_chats c
                    WHERE c.id = hits.conversation_id AND c.deleted_at IS NOT NULL
                )
            """
            args: List[Any] = (list(score_args) + clause_args
                               + list(score_args) + clause_args + [min_score])
            if pid:
                statement += """
                  AND EXISTS (
                    SELECT 1 FROM ai_chats c2
                    WHERE c2.id = hits.conversation_id AND c2.project_id = ?
                  )
                """
                args.append(pid)
            statement += (" ORDER BY score DESC, datetime(created_at) DESC,"
                          " created_at DESC LIMIT ?")
            args.append(limit)
            try:
                return self.db.query(statement, tuple(args))
            except Exception as exc:
                log.info("could not search conversations",
                         extra_fields={"error": str(exc)[:120]})
                return []

        # Strict first, then looser. A sidebar search for "legacy answer" must
        # not also return the turn that shares only "legacy" -- it shows the
        # same conversation twice for a phrase it does not contain. But a
        # natural-language question rarely has all its words in one turn, so
        # requiring every term would recover nothing either. All-terms-then-any
        # answers both: precise when precision is available, useful when it is
        # not, and never claims the looser result was an exact match.
        rows = _run("AND", terms)
        if not rows and len(terms) > 1:
            # Loose pass: any term matches, ranked by how many did. The floor is
            # deliberately 1, not a fraction of the question.
            #
            # I first tried requiring half the terms, to stop an unrelated query
            # matching a single common word. It broke a case that matters more:
            # "what sampling rate and exchanger did I specify for the thermal
            # rig" shares exactly ONE term ("exchanger") with the turn that holds
            # the answer, and that turn is the whole point of transcript
            # retrieval. No count-based threshold can separate one salient term
            # from one common one, so the filtering belongs where the evidence is
            # decisive — see `_fetch_messages`, which drops a hit that shares no
            # distinctive term with the question.
            rows = _run("OR", terms)
        if not rows:
            return self._rows_to_hits([], needle)
        return self._rows_to_hits(rows, needle)

    @staticmethod
    def _rows_to_hits(rows: List[Any], needle: str) -> List[Dict[str, Any]]:
        """The public hit shape, built in one place."""
        return [
            {
                "conversation_id": str(r["conversation_id"]),
                "role": str(r["role"]),
                "content": str(r["content"] or ""),
                "created_at": str(r["created_at"] or ""),
                "message_id": str(r["message_id"] or ""),
                "store": str(r["store"]),
                "snippet": _snippet(str(r["content"] or ""), needle),
            }
            for r in rows
        ]

    def export(self, conversation_id: str, format: str = "json") -> Optional[Dict[str, Any]]:
        """The conversation and every turn as a dict, suitable for JSON.

        ``format='json'`` (the default) is the plain document;
        ``format='markdown'`` adds a rendered ``markdown`` string beside it, so
        a caller can serve the same data either way without a second read.
        """
        self._ensure_schema()
        cid = str(conversation_id or "").strip()
        if not cid:
            return None
        shape = str(format or "json").strip().lower()
        if shape in ("md",):
            shape = "markdown"
        if shape not in ("json", "markdown", "text"):
            raise ValueError(
                f"unknown export format {format!r}; expected 'json', 'markdown' or 'text'"
            )
        meta = self._conversation_meta(cid)
        if meta is None:
            return None
        turns = self._all_turns(cid)
        meta = dict(meta)
        meta["format"] = shape
        meta["messages"] = [
            {"role": t["role"], "content": t["content"], "created_at": t["created_at"]}
            for t in turns
        ]
        if shape == "markdown":
            lines = [f"# {meta['title']}", ""]
            for turn in meta["messages"]:
                who = "User" if turn["role"] == "user" else "Assistant"
                lines.append(f"**{who}:** {turn['content']}")
                lines.append("")
            meta["markdown"] = "\n".join(lines).rstrip() + "\n"
        elif shape == "text":
            lines = [str(meta["title"]), ""]
            for turn in meta["messages"]:
                who = "User" if turn["role"] == "user" else "Assistant"
                lines.append(f"{who}: {turn['content']}")
            meta["text"] = "\n".join(lines) + "\n"
        return meta

    # -- internals ----------------------------------------------------------

    def _set_flag(self, conversation_id: str, column: str, value: bool) -> bool:
        self._ensure_schema()
        cid = str(conversation_id or "").strip()
        if not cid or not self._ensure_live_record(cid):
            return False
        try:
            # `column` is one of this class's own literals, never caller input.
            self.db.execute(
                f"UPDATE ai_chats SET {column} = ?, updated_at = ? WHERE id = ?",
                (1 if value else 0, _now_iso(), cid),
            )
        except Exception as exc:
            log.info("could not set conversation flag",
                     extra_fields={"column": column,
                                   "error": str(exc)[:120]})
            return False
        return True

    def _chat_row(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        try:
            rows = self.db.query(
                """SELECT id, title, created_at, updated_at, pinned, archived,
                          project_id, deleted_at
                   FROM ai_chats WHERE id = ?""",
                (conversation_id,),
            )
        except Exception:
            return None
        return dict(rows[0]) if rows else None

    def _pipeline_aggregate(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        """Counts and first/last content for a conversation's pipeline turns."""
        try:
            rows = self.db.query(
                """SELECT COUNT(*) AS n,
                          MIN(created_at) AS created_at,
                          MAX(created_at) AS updated_at,
                          (SELECT p.content FROM messages p
                            WHERE p.session_id = ? AND p.role = 'user'
                            ORDER BY p.rowid ASC LIMIT 1) AS first_user_content,
                          (SELECT p.content FROM messages p
                            WHERE p.session_id = ?
                            ORDER BY p.rowid DESC LIMIT 1) AS last_content,
                          (SELECT p.created_at FROM messages p
                            WHERE p.session_id = ?
                            ORDER BY p.rowid DESC LIMIT 1) AS last_at
                   FROM messages
                   WHERE session_id = ? AND role IN ('user', 'assistant')""",
                (conversation_id, conversation_id, conversation_id,
                 conversation_id),
            )
        except Exception:
            return None
        if not rows:
            return None
        row = dict(rows[0])
        count = int(row.get("n") or 0)
        if count <= 0:
            return None
        return {
            "count": count,
            "created_at": str(row.get("created_at") or ""),
            "updated_at": str(row.get("updated_at") or ""),
            "last_at": str(row.get("last_at") or ""),
            "first_user_content": row.get("first_user_content"),
            "last_content": row.get("last_content"),
        }

    def _is_tombstoned(self, conversation_id: str) -> bool:
        row = self._chat_row(conversation_id)
        return bool(row and row.get("deleted_at"))

    def _conversation_exists(self, conversation_id: str) -> bool:
        if self._chat_row(conversation_id) is not None:
            return True
        if self._pipeline_aggregate(conversation_id) is not None:
            return True
        try:
            rows = self.db.query(
                "SELECT 1 FROM ai_messages WHERE conversation_id = ? LIMIT 1",
                (conversation_id,),
            )
        except Exception:
            return False
        return bool(rows)

    def _ensure_live_record(self, conversation_id: str) -> bool:
        """True when a non-tombstoned chat row exists, creating one if needed.

        A pipeline-only conversation is recognised by its turns; this writes
        the row that lets a title, pin, archive flag or project outlive the
        derived title. A tombstoned row is deleted, not resurrected.
        """
        row = self._chat_row(conversation_id)
        if row is not None:
            return not bool(row.get("deleted_at"))
        agg = self._pipeline_aggregate(conversation_id)
        if agg is None:
            return False
        try:
            self.db.execute(
                """INSERT OR IGNORE INTO ai_chats
                   (id, title, created_at, updated_at)
                   VALUES (?, ?, ?, ?)""",
                (conversation_id,
                 _title_from_text(agg["first_user_content"]),
                 agg["created_at"] or _now_iso(),
                 agg["updated_at"] or _now_iso()),
            )
        except Exception as exc:
            log.info("could not create chat row for conversation",
                     extra_fields={"error": str(exc)[:120]})
            return False
        return True

    def _tombstone(self, conversation_id: str) -> None:
        now = _now_iso()
        row = self._chat_row(conversation_id)
        if row is not None:
            self.db.execute(
                "UPDATE ai_chats SET deleted_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            return
        agg = self._pipeline_aggregate(conversation_id)
        first = agg["created_at"] if agg else now
        last = agg["updated_at"] if agg else now
        title = _title_from_text(agg["first_user_content"]) if agg else "Conversation"
        self.db.execute(
            """INSERT OR IGNORE INTO ai_chats
               (id, title, created_at, updated_at, deleted_at)
               VALUES (?, ?, ?, ?, ?)""",
            (conversation_id, title, first or now, last or now, now),
        )

    def _conversation_meta(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        """One conversation's listing-shaped metadata, or None when absent."""
        row = self._chat_row(conversation_id)
        if row is not None and row.get("deleted_at"):
            return None
        agg = self._pipeline_aggregate(conversation_id)
        if row is None and agg is None:
            return None
        chat_count = 0
        chat_last_at = ""
        chat_preview = ""
        if row is not None:
            try:
                counts = self.db.query(
                    """SELECT COUNT(*) AS n,
                              MAX(timestamp) AS last_at,
                              (SELECT m.content FROM ai_messages m
                                WHERE m.conversation_id = ?
                                ORDER BY m.timestamp DESC, m.rowid DESC LIMIT 1)
                                AS last_content
                       FROM ai_messages WHERE conversation_id = ?""",
                    (conversation_id, conversation_id),
                )
                info = dict(counts[0]) if counts else {}
            except Exception:
                info = {}
            chat_count = int(info.get("n") or 0)
            chat_last_at = str(info.get("last_at") or "")
            chat_preview = str(info.get("last_content") or "")

        base = row or {}
        pipeline_count = int(agg["count"]) if agg else 0
        message_count = chat_count + pipeline_count
        if chat_count and pipeline_count:
            surface = "both"
        elif chat_count:
            surface = "chat"
        else:
            surface = "pipeline"

        # The later of the two stores' last turns decides "last activity";
        # comparing the strings would rank "2026-11-25 10:00" against
        # "2026-11-25T09:00Z" by character class, not by time.
        last_at = chat_last_at
        preview = chat_preview
        if agg and _iso_to_epoch(agg["last_at"]) > _iso_to_epoch(chat_last_at):
            last_at = agg["last_at"]
            preview = str(agg["last_content"] or "")

        title = str(base.get("title") or "Conversation")
        if (not base.get("title") or title == "Conversation") and agg:
            title = _title_from_text(agg["first_user_content"])

        return {
            "id": conversation_id,
            "title": title,
            "created_at": str(base.get("created_at")
                              or (agg["created_at"] if agg else "")),
            "updated_at": str(base.get("updated_at")
                              or (agg["updated_at"] if agg else "")),
            "message_count": message_count,
            "pinned": bool(base.get("pinned")),
            "archived": bool(base.get("archived")),
            "project_id": str(base.get("project_id") or ""),
            "last_message_at": last_at,
            "preview": _preview(preview),
            "surface": surface,
        }

    def _all_turns(self, conversation_id: str) -> List[Dict[str, str]]:
        """Every stored turn for one conversation, oldest first.

        The two stores record the same turn when it was written with both
        identifiers; such a pair carries the same role and content within
        moments of itself, and is collapsed. A phrase genuinely repeated later
        in the conversation is a separate turn and is kept.
        """
        turns: List[Dict[str, str]] = []
        try:
            for r in self.db.query(
                """SELECT message_id AS id, role, content, created_at
                   FROM messages
                   WHERE session_id = ? AND role IN ('user', 'assistant')
                   ORDER BY rowid ASC""",
                (conversation_id,),
            ):
                turns.append({
                    "id": str(r["id"] or ""),
                    "role": str(r["role"]),
                    "content": str(r["content"] or ""),
                    "created_at": str(r["created_at"] or ""),
                    "store": "pipeline",
                })
        except Exception as exc:
            log.info("could not read pipeline turns",
                     extra_fields={"error": str(exc)[:120]})
        try:
            for r in self.db.query(
                """SELECT id, role, content, timestamp AS created_at
                   FROM ai_messages
                   WHERE conversation_id = ? AND role IN ('user', 'assistant')
                   ORDER BY timestamp ASC, rowid ASC""",
                (conversation_id,),
            ):
                turns.append({
                    "id": str(r["id"] or ""),
                    "role": str(r["role"]),
                    "content": str(r["content"] or ""),
                    "created_at": str(r["created_at"] or ""),
                    "store": "chat",
                })
        except Exception as exc:
            log.info("could not read chat turns",
                     extra_fields={"error": str(exc)[:120]})

        turns.sort(key=lambda t: _iso_to_epoch(t["created_at"]))
        out: List[Dict[str, str]] = []
        # Keyed by role+content, valued by the instant last seen. The two
        # copies of a dual-written turn can be separated by the turns written
        # in between (`messages.created_at` is second-precision, the chat
        # store's is not), so "same as the previous element" is too narrow;
        # "same, and within a few seconds" is the same turn.
        last_seen: Dict[tuple, float] = {}
        for turn in turns:
            key = (turn["role"], turn["content"].strip())
            epoch = _iso_to_epoch(turn["created_at"])
            prev = last_seen.get(key)
            if prev is not None and abs(prev - epoch) <= 5.0:
                continue
            last_seen[key] = epoch
            out.append(turn)
        return out


def _title_from_text(value: Any) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return "Conversation"
    return text[:60] + ("…" if len(text) > 60 else "")


def _preview(value: Any, width: int = 80) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= width:
        return text
    return text[:width] + "…"


def _snippet(content: str, needle: str, radius: int = 40) -> str:
    """A window around the first match, with ellipses at the cut ends."""
    text = " ".join(content.split())
    at = text.casefold().find(needle.casefold())
    if at < 0:
        return _preview(text)
    start = max(0, at - radius)
    end = min(len(text), at + len(needle) + radius)
    out = text[start:end]
    if start > 0:
        out = "…" + out
    if end < len(text):
        out = out + "…"
    return out


def _has_specific_characters(needle: str) -> bool:
    """Whether this query's meaning lives in punctuation rather than words.

    "100%" and "v2.1" and "notes.txt" are all specific because of what is *not*
    a letter: dropping it collapses the query onto a common token. Those must
    match exactly. An ordinary question has nothing but letters, spaces and
    question marks, and is better served by matching its terms.
    """
    return bool(re.search(r"[%._/\-+=@#$&*()\[\]{}:;\"'<>|\\~`^]", needle))


def _exact_search(db: Any, needle: str, *, limit: int,
                  project_id: str) -> List[Dict[str, Any]]:
    """Turns containing ``needle`` as a literal substring.

    The behaviour search had before term matching existed, kept for the queries
    where it is the right answer -- see ``_has_specific_characters``. ``%``,
    ``_`` and ``\\`` are escaped so a literal percent sign matches itself
    rather than acting as a wildcard.
    """
    pattern = _like_pattern(needle)
    sql = """
        SELECT * FROM (
            SELECT 'chat' AS store, id AS message_id,
                   conversation_id, role, content, timestamp AS created_at
            FROM ai_messages
            WHERE role IN ('user', 'assistant')
              AND content LIKE ? ESCAPE '\\'
            UNION ALL
            SELECT 'pipeline' AS store, message_id,
                   session_id AS conversation_id, role, content,
                   created_at
            FROM messages
            WHERE role IN ('user', 'assistant')
              AND content LIKE ? ESCAPE '\\'
        ) AS hits
        WHERE NOT EXISTS (
            SELECT 1 FROM ai_chats c
            WHERE c.id = hits.conversation_id AND c.deleted_at IS NOT NULL
        )
    """
    params: List[Any] = [pattern, pattern]
    if project_id:
        sql += """
          AND EXISTS (
            SELECT 1 FROM ai_chats c2
            WHERE c2.id = hits.conversation_id AND c2.project_id = ?
          )
        """
        params.append(project_id)
    sql += " ORDER BY datetime(created_at) DESC, created_at DESC LIMIT ?"
    params.append(limit)
    try:
        rows = db.query(sql, tuple(params))
    except Exception as exc:
        log.info("could not search conversations",
                 extra_fields={"error": str(exc)[:120]})
        return []
    return [
        {
            "conversation_id": str(r["conversation_id"]),
            "role": str(r["role"]),
            "content": str(r["content"] or ""),
            "created_at": str(r["created_at"] or ""),
            "message_id": str(r["message_id"] or ""),
            "store": str(r["store"]),
            "snippet": _snippet(str(r["content"] or ""), needle),
        }
        for r in rows
    ]


def _like_pattern(needle: str) -> str:
    escaped = (needle.replace("\\", "\\\\")
                     .replace("%", "\\%")
                     .replace("_", "\\_"))
    return f"%{escaped}%"

#: Words that carry no retrieval signal. Matching them would make every turn a
#: hit for every question -- "what did I tell you about X" would match any turn
#: containing "you" and "about", which is most of them.
_STOPWORDS = frozenset("""
a an the and or but if then than that this these those there here
i me my we our you your he she it they them their
is are was were be been being am do does did done doing
what which who whom when where why how
to of in on at by for with from about into over under
can could should would will shall may might must
tell told say said give gave get got have has had
please just very really some any all more most much many
""".split())

def _search_terms(needle: str, minimum: int = 3) -> List[str]:
    """The words in ``needle`` worth matching on, longest first.

    A retrieval query is a question, not a substring, so the terms are what the
    person actually asked about. Longer words first is a cheap proxy for
    specificity: "exchanger" is a better key than "rig", and the LIMIT applies
    to scored rows rather than to terms, so the order only affects which terms
    survive a very long question.
    """
    found = re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]{%d,}" % max(1, minimum - 1), needle)
    seen: List[str] = []
    for word in found:
        lowered = word.lower()
        if lowered in _STOPWORDS or lowered in seen:
            continue
        seen.append(lowered)
    seen.sort(key=len, reverse=True)
    return seen[:8]


def _latest_iso(a: str, b: str) -> str:
    return a if _iso_to_epoch(a) >= _iso_to_epoch(b) else b


def _new_message_id() -> str:
    from .models import new_id
    return new_id("MSG")


def _iso_to_epoch(value: str) -> float:
    """An ISO-8601 timestamp as a sortable number.

    The two stores record their turns in different shapes, and the merged
    history has to order them against each other. Both stores write UTC:
    ``messages.created_at`` is SQLite's ``datetime('now')`` (naive but UTC),
    ``ai_messages.timestamp`` is an offset-aware Python timestamp. A naive
    value is therefore read as UTC -- ``datetime.timestamp()`` would otherwise
    read it as local time, and on a machine east of UTC every pipeline turn
    would sort hours before the chat turn it happened after.

    An unparseable timestamp sorts first rather than raising -- a turn with a
    bad timestamp is still a turn, and losing the whole history over one of
    them is the worse outcome.
    """
    if not value:
        return 0.0
    try:
        from datetime import datetime, timezone
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except Exception:
        return 0.0


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


__all__ = [
    "ConversationService",
    "DEFAULT_HISTORY_LIMIT",
    "DELETE_ALL",
    "DELETE_RECORD_ONLY",
]
