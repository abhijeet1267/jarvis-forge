"""Incremental memory consolidation.

The Mnemosyne requirement this satisfies: organise retained knowledge over time
without slowing the application or rewriting what has already been processed.

What consolidation actually does — deliberately narrow:

* **Duplicate detection.** Two records saying the same thing (normalised text)
  collapse to one, keeping the older as the survivor and pointing the newer at
  it through ``supersedes``. Nothing is deleted; the superseded row keeps its
  provenance so "where did this come from" still answers.
* **Grouping, not merging.** Records that share a project and a category are
  recorded as related. They are *not* concatenated into a summary — a lossy
  blend of two facts is how "the deadline is Friday" and "the deadline moved to
  Monday" become one sentence that is wrong twice.
* **Summaries from real sources.** A conversation summary is a window over the
  turns that exist, with the conversation id retained. It is never invented from
  a model and never replaces the transcript.

What it deliberately does **not** do:

* it does not run at startup, and it does not run during a chat turn;
* it does not delete original conversations;
* it does not regenerate a summary whose source window has not changed;
* it does not touch a forgotten record — `forget` removes the row, and a
  consolidation pass only ever reads rows that exist, so a forgotten fact cannot
  be resurrected by deriving from it;
* it does not create a second database. Everything lives in the existing
  ``memories`` table plus one checkpoint table.

Incrementality: ``consolidation_state`` records the highest ``rowid`` processed
per collection. A pass reads only rows above that mark, so the cost of a pass is
proportional to *new* records rather than to the size of the store.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..logging_setup import get_logger

log = get_logger("memory.consolidate")

#: Collection names, also the checkpoint keys.
MEMORIES = "memories"
CONVERSATIONS = "conversations"

#: The counter key for `memories.seq`. A third row in the same table, but it is a
#: *counter*, not a checkpoint: it is only ever raised, and it is what makes a new
#: memory's sequence value unique even after the row that used the previous one was
#: deleted. `rowid` cannot do that — see `next_seq`.
SEQ_COUNTER = "memories_seq"

#: The same counter for `messages.seq`, the conversation-summary cursor.
MESSAGES_SEQ = "messages_seq"

#: Methods that will not be regenerated once done.
_WORD = re.compile(r"[a-z0-9]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalise(text: str) -> str:
    """A comparison key for duplicate detection.

    Lowercased words, order preserved. Punctuation and spacing are dropped
    because "the deadline is Friday." and "the deadline is friday" are the same
    fact; word order is kept because "Alice reports to Bob" and "Bob reports to
    Alice" are not.
    """
    return " ".join(_WORD.findall(str(text or "").lower()))


@dataclass
class ConsolidationReport:
    """What one pass did, in counts a caller can verify."""

    memories_scanned: int = 0
    duplicates_superseded: int = 0
    related_linked: int = 0
    conversations_scanned: int = 0
    summaries_written: int = 0
    skipped: int = 0
    errors: List[str] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "memories_scanned": self.memories_scanned,
            "duplicates_superseded": self.duplicates_superseded,
            "related_linked": self.related_linked,
            "conversations_scanned": self.conversations_scanned,
            "summaries_written": self.summaries_written,
            "skipped": self.skipped,
            "errors": self.errors,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class Consolidator:
    """One incremental pass over new memory and conversation rows."""

    def __init__(self, db: Any = None, store: Any = None) -> None:
        if store is not None:
            self.store = store
            self.db = store.db
        elif db is not None:
            # `MemoryStore()` reads the process singleton; it takes no database
            # argument. Passing one raised TypeError and the whole consolidator
            # failed to construct.
            self.db = db
            from .store import MemoryStore
            self.store = MemoryStore()
        else:
            from ..db.database import get_db
            from .store import MemoryStore
            self.db = get_db()
            self.store = MemoryStore()
        self._ensure_schema()

    # -- schema ------------------------------------------------------------

    def _ensure_schema(self) -> None:
        """One checkpoint table. No second store, no new fact table."""
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS consolidation_state (
                collection TEXT PRIMARY KEY,
                last_rowid INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
        """)
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                first_rowid INTEGER NOT NULL,
                last_rowid INTEGER NOT NULL,
                turns INTEGER NOT NULL,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

    # -- checkpoints -------------------------------------------------------

    def checkpoint(self, collection: str) -> int:
        rows = self.db.query(
            "SELECT last_rowid FROM consolidation_state WHERE collection = ?",
            (collection,))
        if not rows:
            return 0
        try:
            return int(rows[0]["last_rowid"] or 0)
        except (KeyError, IndexError, TypeError, ValueError):
            return 0

    def _set_checkpoint(self, collection: str, rowid: int) -> None:
        self.db.execute(
            "INSERT INTO consolidation_state (collection, last_rowid, updated_at) "
            "VALUES (?, ?, ?) ON CONFLICT(collection) DO UPDATE SET "
            "last_rowid = excluded.last_rowid, updated_at = excluded.updated_at",
            (collection, int(rowid), _now()))

    def _assign_missing_seq(self, table: str, counter: str, id_column: str) -> None:
        """Give every row at `seq = 0` a real sequence value, in insertion order.

        Rows arrive at 0 from writers that predate the column or bypass it. A
        pass that ignored them would leave them permanently below the checkpoint
        — silently unprocessed forever. Idempotent: after one pass there is
        nothing at 0 to find.
        """
        try:
            pending = self.db.query(
                f"SELECT {id_column} AS row_id FROM {table} "
                "WHERE seq = 0 OR seq IS NULL ORDER BY rowid")
        except Exception:
            return
        for row in pending:
            try:
                self.db.execute(
                    f"UPDATE {table} SET seq = ? WHERE {id_column} = ?",
                    (self.next_seq(counter), row["row_id"]))
            except Exception as exc:
                log.info("could not assign seq",
                         extra_fields={"table": table, "error": str(exc)[:120]})
                return

    def next_seq(self, key: str = SEQ_COUNTER) -> int:
        """The next value of the never-reused memory sequence.

        `memories.rowid` cannot serve as the consolidation cursor: SQLite reuses a
        freed rowid, so save → consolidate → forget → save gives the new memory a
        rowid at or below the recorded checkpoint and the pass skips it. Measured
        against this class before the change: the second pass scanned 0 rows with
        an unprocessed memory in the table.

        The counter lives in `consolidation_state` under its own key and is only
        ever raised, so a value handed out here is never handed out again even
        after the row using it is deleted.

        **Allocation and read are one locked statement.** An earlier version
        incremented and then *read the value back* in a separate call, and with 30
        threads inserting concurrently that produced duplicate values in 3 of 8
        trials: two threads could each increment and then both read the same
        winning value. `cursor()` holds the connection lock for the whole block,
        and ``UPDATE ... RETURNING`` returns the row this statement just wrote, so
        there is no window between the two.
        """
        with self.db.cursor() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO consolidation_state "
                "(collection, last_rowid, updated_at) VALUES (?, 0, ?)", (key, _now()))
            cur.execute(
                "UPDATE consolidation_state SET last_rowid = last_rowid + 1, "
                "updated_at = ? WHERE collection = ? RETURNING last_rowid",
                (_now(), key))
            row = cur.fetchone()
        try:
            return int(row[0])
        except (IndexError, TypeError, ValueError):
            return 0

    # -- memories ----------------------------------------------------------

    def _mark_processed(self, table: str, id_column: str, ids: List[str]) -> None:
        """Record that these rows have been handled. Idempotent.

        Written after the work for the batch, so a crash mid-batch re-processes
        rather than skips. Re-processing is safe: supersede is idempotent and the
        relationship merge de-duplicates.
        """
        if not ids:
            return
        try:
            with self.db.cursor() as cur:
                cur.executemany(
                    f"UPDATE {table} SET processed_seq = 1 WHERE {id_column} = ?",
                    [(i,) for i in ids])
        except Exception as exc:
            log.info("could not mark processed",
                     extra_fields={"table": table, "error": str(exc)[:120]})

    def _advance_frontier(self, collection: str, start: int,
                          scanned: List[int]) -> int:
        """The furthest sequence value the cursor may safely advance to.

        A sequence is allocated *before* its row is inserted, so two writers can
        interleave: A takes 2, B takes 3 and commits first, a pass runs, then A
        commits. Advancing the cursor to 3 on the strength of having seen B would
        skip A permanently — proven, not theorised: with the naive version the pass
        advanced to 4, A committed at 2, and the next pass scanned 0 rows while A's
        memory sat in the table.

        Gaps are therefore tolerated but never jumped. The cursor advances only to
        the last value of the leading contiguous run; the first missing value stops
        it. A value that is genuinely never used costs one extra re-scan of the
        rows above the gap each pass, which is cheaper than a lost memory and is
        bounded by how far the allocator can run ahead of its writers.

        `scanned` is the ascending list of sequence values this pass actually saw.
        """
        if not scanned:
            return start
        frontier = start
        for value in scanned:
            if value == frontier + 1:
                frontier = value
                continue
            if value <= frontier:
                continue
            break          # a gap: everything from here on waits for the gap
        return frontier

    def consolidate_memories(self, report: ConsolidationReport, limit: int = 500) -> None:
        """Collapse exact duplicates among memory rows not yet processed.

        **Progress is tracked per row, not by a cursor.** A cursor alone cannot
        express progress once sequences have gaps: measured with one permanently
        unused sequence, 2,000 memories past the gap were *never processed* —
        every pass re-read the same 500 rows above the held checkpoint and
        stopped. `processed_seq` records that a row has been handled, so a gap
        below it neither blocks newer rows nor causes them to be re-read forever.

        The cursor is still maintained, because it is what the rest of the system
        means by "how far consolidation has seen", and it advances strictly across
        the contiguous run so a late-committing row is never skipped.
        """
        start = self.checkpoint(MEMORIES)
        # Rows written before the column existed, or by a writer that bypassed
        # `MemoryStore.remember`, start at 0 and would sit below every marker.
        # Assigning them here makes this correct for every writer.
        self._assign_missing_seq("memories", SEQ_COUNTER, "id")
        rows = self.db.query(
            "SELECT seq, * FROM memories WHERE processed_seq = 0 ORDER BY seq LIMIT ?",
            (limit,))
        if not rows:
            return

        seen: Dict[str, str] = {}
        # Existing rows are needed to recognise a *new* duplicate of an *old*
        # record, but only their id/text — not a full load of every row.
        for row in self.db.query(
                "SELECT id, content FROM memories ORDER BY seq LIMIT 5000"):
            key = _normalise(row["content"])
            if key:
                seen.setdefault(key, row["id"])

        scanned_seqs: List[int] = []
        handled: List[str] = []
        for row in rows:
            scanned_seqs.append(int(row["seq"] or 0))
            report.memories_scanned += 1
            handled.append(str(row["id"]))
            text = str(row["content"] or "")
            key = _normalise(text)
            if not key:
                report.skipped += 1
                continue
            existing = seen.get(key)
            if existing and existing != row["id"]:
                # Keep the survivor, record the relationship. Nothing is deleted:
                # a superseded row can still answer "where did this come from".
                try:
                    self.store.supersede(existing, row["id"])
                    report.duplicates_superseded += 1
                except Exception as exc:
                    report.errors.append(f"supersede {row['id']}: {exc}")
            else:
                seen[key] = row["id"]

        self._mark_processed("memories", "id", handled)
        self._set_checkpoint(MEMORIES,
                             self._advance_frontier(MEMORIES, start, scanned_seqs))

    def link_related(self, report: ConsolidationReport, limit: int = 200) -> None:
        """Record relatedness between new records sharing a project and category.

        Grouping only — no text is merged. Two facts about the same project are
        related; blending their sentences would make a claim neither of them
        made.
        """
        start = self.checkpoint(MEMORIES)
        if not start:
            return
        # A window of recent project rows, independent of the cursor, so a gap in
        # sequences cannot stop relatedness being recorded for newer work. The
        # window is what keeps this bounded; it is a "recent" pass by design.
        rows = self.db.query(
            "SELECT id, project_id, category FROM memories "
            "WHERE project_id != '' AND project_id IS NOT NULL "
            "ORDER BY seq DESC LIMIT ?", (limit,))
        groups: Dict[tuple, List[str]] = {}
        for row in rows:
            key = (str(row["project_id"] or ""), str(row["category"] or ""))
            if key[0]:
                groups.setdefault(key, []).append(str(row["id"]))
        for _, ids in groups.items():
            if len(ids) < 2:
                continue
            for memory_id in ids:
                try:
                    record = self.store.get(memory_id)
                    if record is None:
                        continue
                    current = dict(getattr(record, "relationships", {}) or {})
                    related = current.get("related", [])
                    additions = [i for i in ids if i != memory_id and i not in related]
                    if not additions:
                        continue
                    current["related"] = related + additions
                    self.db.execute("UPDATE memories SET relationships = ? WHERE id = ?",
                                    (json.dumps(current), memory_id))
                    report.related_linked += len(additions)
                except Exception as exc:
                    report.errors.append(f"relate {memory_id}: {exc}")

    # -- conversations -----------------------------------------------------

    def summarise_conversations(self, report: ConsolidationReport,
                                limit: int = 50) -> None:
        """Write a summary per conversation whose turns changed since last time.

        Idempotent by construction: ``conversation_summaries.last_rowid`` records
        how far the previous summary read, so a conversation with no new turns is
        skipped rather than re-summarised.
        """
        start = self.checkpoint(CONVERSATIONS)
        # A row with `seq = 0` was written by something that does not go through
        # `ConversationService.append` — a migration, a test fixture, or a future
        # writer. Assigning one here keeps the cursor honest for every writer
        # instead of only the ones that remember to set it. Without this such a
        # row is permanently below the checkpoint and never summarised, which is
        # the same class of silent skip this cursor exists to remove.
        self._assign_missing_seq("messages", MESSAGES_SEQ, "message_id")
        # Per-row progress, for the same reason as memories: a gap in sequences
        # must not stop new turns being summarised. Measured harm before this was
        # 2,000 records past a gap that no pass ever reached.
        rows = self.db.query(
            "SELECT seq, session_id AS conversation_id, role, content, message_id "
            "FROM messages WHERE processed_seq = 0 ORDER BY seq LIMIT ?", (limit * 20,))
        if not rows:
            return

        by_conversation: Dict[str, List[Any]] = {}
        scanned_seqs: List[int] = []
        handled: List[str] = []
        for row in rows:
            scanned_seqs.append(int(row["seq"] or 0))
            handled.append(str(row["message_id"]))
            by_conversation.setdefault(str(row["conversation_id"] or ""), []).append(row)

        for conversation_id, turns in by_conversation.items():
            if not conversation_id:
                continue
            report.conversations_scanned += 1
            first_rowid = int(turns[0]["seq"] or 0)
            last_rowid = int(turns[-1]["seq"] or 0)
            existing = self.db.query(
                "SELECT last_rowid FROM conversation_summaries WHERE conversation_id = ?",
                (conversation_id,))
            if existing and int(existing[0]["last_rowid"] or 0) >= last_rowid:
                report.skipped += 1
                continue
            # The summary is a window over real turns. Speaker-labelled and
            # truncated per turn so one enormous answer does not dominate.
            lines = []
            for turn in turns:
                speaker = "You" if str(turn["role"]) == "user" else "Vantage"
                text = " ".join(str(turn["content"] or "").split())
                if text:
                    lines.append(f"- {speaker}: {text[:200]}")
            if not lines:
                report.skipped += 1
                continue
            summary = "\n".join(lines)
            try:
                self.db.execute(
                    "INSERT INTO conversation_summaries "
                    "(conversation_id, first_rowid, last_rowid, turns, summary, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(conversation_id) DO UPDATE SET "
                    "first_rowid = excluded.first_rowid, last_rowid = excluded.last_rowid, "
                    "turns = turns + excluded.turns, summary = excluded.summary, "
                    "created_at = excluded.created_at",
                    (conversation_id, first_rowid, last_rowid, len(lines), summary, _now()))
                report.summaries_written += 1
            except Exception as exc:
                report.errors.append(f"summary {conversation_id}: {exc}")

        self._mark_processed("messages", "message_id", handled)
        self._set_checkpoint(CONVERSATIONS,
                             self._advance_frontier(CONVERSATIONS, start, scanned_seqs))

    # -- the pass ----------------------------------------------------------

    def run(self, limit: int = 500, include_summaries: bool = True) -> Dict[str, Any]:
        """One incremental pass. Never raises for a single bad row."""
        report = ConsolidationReport(started_at=_now())
        try:
            self.consolidate_memories(report, limit=limit)
            self.link_related(report)
            if include_summaries:
                self.summarise_conversations(report)
        except Exception as exc:
            report.errors.append(str(exc)[:200])
            log.info("consolidation pass failed", extra_fields={"error": str(exc)[:160]})
        report.finished_at = _now()
        return report.as_dict()
