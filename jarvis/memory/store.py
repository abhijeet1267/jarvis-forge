"""Memory store: short-term, long-term and project memory (section 30).

Retrieval is intentionally simple and dependency-free: a keyword/BM25-lite
scorer over SQLite rows, with an optional embedding column ready for a later
vector backend. This keeps the core runnable offline.

Durable-record semantics (v28) extend the same table, not a second one: every
row carries where it came from (``source_type``), what it is (``category``), and
its place in history (``status`` / ``supersedes_id``). A record is *superseded*
when a newer one replaces it -- both rows stay, and the newer one is the only
one live recall returns. A record is *forgotten* by deleting the row; see
:meth:`MemoryStore.forget`.
"""

from __future__ import annotations

import json
import math
import re
import weakref
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence

from datetime import datetime

from ..core.models import (
    MemoryItem,
    MemoryScope,
    MemoryType,
    PrivacyLevel,
    default_expiry_for_scope,
    utcnow,
)
from ..db.database import get_db
from ..logging_setup import get_logger

log = get_logger("memory.store")

_WORD = re.compile(r"[a-z0-9]+")

# Words that carry no retrieval signal. Without this, "what did I work on
# yesterday" scores a memory containing "what" as highly as one about work.
_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "i", "me", "my", "mine", "you", "your", "we", "our", "it", "its",
    "do", "does", "did", "done", "have", "has", "had", "will", "would",
    "can", "could", "should", "shall", "may", "might", "must",
    "to", "of", "in", "on", "at", "by", "for", "with", "about", "from",
    "and", "or", "but", "if", "then", "than", "as", "so", "that", "this",
    "what", "which", "who", "whom", "when", "where", "why", "how",
    "any", "all", "some", "no", "not", "yes", "just", "very", "also",
    "please", "jarvis", "ok", "okay", "well", "now", "get", "got",
}

# Crude suffix stripping. A real stemmer would be better, but this reliably
# unifies the forms that actually appear in spoken commands.
_SUFFIXES = ("ing", "ers", "er", "ies", "ied", "ed", "es", "s")

# -- durable-record vocabulary ---------------------------------------------
#
# Provenance is its own field because confidence cannot carry it: an inferred
# statement can be held with total certainty, and a user's passing remark can
# be held with low confidence. ``source_type`` is what lets a surface say "I
# inferred this" instead of presenting it as something the user said.
SOURCE_USER_EXPLICIT = "USER_EXPLICIT"
SOURCE_USER_CORRECTION = "USER_CORRECTION"
SOURCE_OBSERVED_TOOL_RESULT = "OBSERVED_TOOL_RESULT"
SOURCE_VERIFIED_MISSION_RESULT = "VERIFIED_MISSION_RESULT"
SOURCE_DOCUMENT_SOURCE = "DOCUMENT_SOURCE"
SOURCE_ASSISTANT_INFERENCE = "ASSISTANT_INFERENCE"
SOURCE_DERIVED_SUMMARY = "DERIVED_SUMMARY"

SOURCE_TYPES = frozenset({
    SOURCE_USER_EXPLICIT,
    SOURCE_USER_CORRECTION,
    SOURCE_OBSERVED_TOOL_RESULT,
    SOURCE_VERIFIED_MISSION_RESULT,
    SOURCE_DOCUMENT_SOURCE,
    SOURCE_ASSISTANT_INFERENCE,
    SOURCE_DERIVED_SUMMARY,
})

STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"
#: There is deliberately no ``forgotten`` status: forgetting deletes the row, so
#: there would be no row left to describe. See :meth:`MemoryStore.forget`.
STATUSES = frozenset({STATUS_ACTIVE, STATUS_SUPERSEDED})

CATEGORIES = frozenset({"personal", "project", "procedural", "episodic", "document", "mission"})

#: Columns this store adds to an existing ``memories`` table. ``importance`` is
#: already owned by ``jarvis/db/database.py``; every other durable-record field
#: is added here, guarded, in :meth:`MemoryStore._ensure_schema`.
_MEMORY_COLUMNS = {
    "category": "TEXT NOT NULL DEFAULT ''",
    "source_type": "TEXT NOT NULL DEFAULT ''",
    "source_message_id": "TEXT NOT NULL DEFAULT ''",
    "conversation_id": "TEXT NOT NULL DEFAULT ''",
    "summary": "TEXT NOT NULL DEFAULT ''",
    "supersedes_id": "TEXT NOT NULL DEFAULT ''",
    "status": "TEXT NOT NULL DEFAULT 'active'",
    "last_verified_at": "TEXT",
    "last_recalled_at": "TEXT",
    "pinned": "INTEGER NOT NULL DEFAULT 0",
    "retention_policy": "TEXT NOT NULL DEFAULT ''",
    #: The consolidation pass that consumed this row, or 0 for "not yet".
    #:
    #: A cursor alone cannot express progress once sequences have gaps. Measured
    #: with a permanently unused sequence: 2,000 memories past the gap were
    #: **never processed** — every pass re-read the same 500 rows above the held
    #: checkpoint and stopped, forever. A durable per-row marker lets each pass
    #: handle new rows regardless of what is missing below them, which is what
    #: makes tolerating a gap bounded instead of a permanent stall.
    "processed_seq": "INTEGER NOT NULL DEFAULT 0",
}

#: What counts as a live row. The empty/NULL arms exist for a database whose
#: column was added by a different writer with no default; the schema default
#: is 'active', so in practice this is a status equality.
_ACTIVE_SQL = "(status IS NULL OR status = '' OR status = 'active')"


def _default_source_type(source: Optional[str]) -> str:
    """Provenance for a caller that did not state one.

    Only the user's own "remember this" path (``source='user'``) is recorded as
    user-explicit. Everything else defaults to ASSISTANT_INFERENCE: understating
    provenance is safe; claiming the user said something they did not is not.
    A caller that knows better passes ``source_type`` explicitly.
    """
    return SOURCE_USER_EXPLICIT if (source or "user") == "user" else SOURCE_ASSISTANT_INFERENCE


def _norm_source_type(value: str) -> str:
    token = (value or "").strip().upper()
    if token not in SOURCE_TYPES:
        raise ValueError(f"unknown source_type {value!r}; use one of: {', '.join(sorted(SOURCE_TYPES))}")
    return token


def _norm_category(value: str) -> str:
    token = (value or "").strip().lower()
    # Empty means "not categorised" -- every row that predates this column.
    if token and token not in CATEGORIES:
        raise ValueError(f"unknown category {value!r}; use one of: {', '.join(sorted(CATEGORIES))}")
    return token


def _norm_status(value: str) -> str:
    token = (value or STATUS_ACTIVE).strip().lower()
    if token not in STATUSES:
        raise ValueError(
            f"unknown status {value!r}; use one of: {', '.join(sorted(STATUSES))} "
            "(a forgotten memory is deleted by forget(), not marked)"
        )
    return token


def _stem(word: str) -> str:
    """Very light suffix stripping, guarded against mangling short words."""
    if len(word) <= 4:
        return word
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            base = word[: -len(suffix)]
            # "studies" -> "studi" reads badly; prefer "study" style endings.
            if suffix in ("ies", "ied"):
                base += "y"
            return base
    return word


def _tokens(text: str, *, keep_stopwords: bool = False) -> List[str]:
    """Tokenise for retrieval: lowercase, drop stopwords, light stemming."""
    words = _WORD.findall(text.lower())
    if keep_stopwords:
        return words
    return [_stem(w) for w in words if w not in _STOPWORDS and len(w) > 1]


def normalise(text: str) -> str:
    """Collapse case and whitespace so stored copies can be compared verbatim."""
    return " ".join((text or "").casefold().split())


def like_pattern(text: str) -> str:
    """A ``LIKE`` pattern matching ``text`` literally, wildcards escaped.

    Public because ``forget`` needs the same matching outside this table. SQLite
    ``LIKE`` is case-insensitive for ASCII, which is enough for copy detection;
    it is not a substitute for :func:`normalise` when the result is a claim.
    """
    escaped = (text or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class MemoryRecord(MemoryItem):
    """A :class:`MemoryItem` plus its durable-record fields.

    A subclass rather than new fields on ``MemoryItem`` so that model
    construction elsewhere is untouched; consumers that read these attributes
    with ``getattr`` (``jarvis/memory/context.py`` does) pick them up, and code
    that only knows ``MemoryItem`` keeps working unchanged.
    """

    #: personal | project | procedural | episodic | document | mission; "" when
    #: the record predates categories or none was supplied.
    category: str = ""
    #: One of the ``SOURCE_*`` constants. Never empty for a stored row.
    source_type: str = SOURCE_ASSISTANT_INFERENCE
    source_message_id: str = ""
    conversation_id: str = ""
    summary: str = ""
    #: The record this one replaces, when it replaced one.
    supersedes_id: str = ""
    status: str = STATUS_ACTIVE
    last_verified_at: Optional[datetime] = None
    last_recalled_at: Optional[datetime] = None
    pinned: bool = False
    retention_policy: str = ""
    #: Consolidation cursor, assigned on insert by `Consolidator.next_seq()`.
    #: Never reused, unlike `rowid`.
    seq: int = 0


class MemoryStore:
    """CRUD + relevance search over memory items."""

    #: Which database objects have already had the durable-record columns
    #: assured, keyed by id(): re-checking on every MemoryStore() construction
    #: would issue a PRAGMA per store per call site. Keyed weakly so a replaced
    #: singleton or a closed database cannot leave a stale "already done".
    _schema_ready: "weakref.WeakKeyDictionary[Any, bool]" = weakref.WeakKeyDictionary()

    def __init__(self) -> None:
        self.db = get_db()
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        """Add the durable-record columns to an existing ``memories`` table.

        The base schema in ``jarvis/db/database.py`` is not this module's to
        edit, so the additive ALTERs live here and follow the same guarded
        pattern (``PRAGMA table_info`` then ``ALTER TABLE ... ADD COLUMN``) --
        idempotent, no DROP, and a pre-v28 row reads back as active with no
        category, which is exactly what it is.
        """
        try:
            if MemoryStore._schema_ready.get(self.db):
                return
        except TypeError:  # unhashable stand-in database in a test double
            pass
        try:
            existing = {
                row["name"]
                for row in self.db.query("PRAGMA table_info(memories)")
            }
        except Exception as exc:
            log.info("memory schema check skipped", extra_fields={"error": str(exc)[:160]})
            return
        if not existing:
            # No memories table: the base schema has not run yet, and the next
            # construction will find it. CREATE TABLE never needs these here.
            return
        added = False
        for column, definition in _MEMORY_COLUMNS.items():
            if column not in existing:
                try:
                    self.db.execute(f"ALTER TABLE memories ADD COLUMN {column} {definition}")
                except Exception as exc:
                    log.info(
                        "memory column not added",
                        extra_fields={"column": column, "error": str(exc)[:160]},
                    )
                    continue
                added = True
                log.info("schema migrated", extra_fields={"table": "memories", "column": column})
        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_memories_supersedes ON memories(supersedes_id)",
            "CREATE INDEX IF NOT EXISTS idx_memories_expires ON memories(expires_at) WHERE expires_at IS NOT NULL AND expires_at != ''",
        ):
            try:
                self.db.execute(idx_sql)
            except Exception as exc:
                log.info("memory index skipped", extra_fields={"error": str(exc)[:120]})
        try:
            MemoryStore._schema_ready[self.db] = True
        except TypeError:
            pass
        if added:
            # Pre-v28 rows carry no provenance. They were written by callers
            # that meant "this is a fact" -- the same default remember() uses --
            # so ASSISTANT_INFERENCE is the honest floor, never USER_EXPLICIT.
            self.db.execute(
                "UPDATE memories SET source_type = ? WHERE source_type IS NULL OR source_type = ''",
                (SOURCE_ASSISTANT_INFERENCE,),
            )

    # -- write ---------------------------------------------------------------
    def remember(
        self,
        content: str,
        *,
        scope: MemoryScope = MemoryScope.SESSION,
        source: str = "user",
        project_id: Optional[str] = None,
        privacy: PrivacyLevel = PrivacyLevel.INTERNAL,
        confidence: float = 1.0,
        tags: Optional[List[str]] = None,
        memory_type: Optional[MemoryType] = None,
        importance: float = 0.5,
        expires_at: Optional[datetime] = None,
        relationships: Optional[Dict[str, List[str]]] = None,
        index: bool = True,
        # -- durable-record fields (all optional; defaults keep v0.9 behaviour)
        category: str = "",
        source_type: Optional[str] = None,
        source_message_id: str = "",
        conversation_id: str = "",
        summary: str = "",
        supersedes_id: str = "",
        status: str = STATUS_ACTIVE,
        last_verified_at: Optional[datetime] = None,
        last_recalled_at: Optional[datetime] = None,
        pinned: bool = False,
        retention_policy: str = "",
        apply_default_ttl: bool = False,
    ) -> MemoryRecord:
        """Store a fact. ``private``/``secret`` items are never auto-shared.

        v0.9 adds a type, importance, optional expiry and relationships. The
        vector is computed on write so retrieval never has to backfill lazily;
        pass ``index=False`` to skip it.

        v28 adds provenance (``source_type``), classification (``category``),
        linkage (``source_message_id``/``conversation_id``/``supersedes_id``)
        and lifecycle (``status``, ``pinned``, ``retention_policy``). When
        ``source_type`` is not given it is derived from ``source``: ``"user"``
        is USER_EXPLICIT and anything else is ASSISTANT_INFERENCE -- a caller
        must state provenance to claim more than "I inferred this".
        """
        resolved_source_type = (
            _norm_source_type(source_type) if source_type is not None
            else _default_source_type(source)
        )
        resolved_status = _norm_status(status)
        resolved_expires_at = (
            expires_at
            if expires_at is not None
            else (default_expiry_for_scope(scope) if apply_default_ttl else None)
        )
        item = MemoryRecord(
            content=content,
            scope=scope,
            source=source,
            project_id=project_id,
            privacy_level=privacy,
            confidence=confidence,
            tags=tags or [],
            memory_type=memory_type or MemoryType.GENERAL,
            importance=max(0.0, min(1.0, float(importance))),
            expires_at=resolved_expires_at,
            relationships=relationships or {},
            category=_norm_category(category),
            source_type=resolved_source_type,
            source_message_id=source_message_id or "",
            conversation_id=conversation_id or "",
            summary=summary or "",
            supersedes_id=supersedes_id or "",
            status=resolved_status,
            last_verified_at=last_verified_at,
            last_recalled_at=last_recalled_at,
            pinned=bool(pinned),
            retention_policy=retention_policy or "",
        )
        # The consolidation cursor. `rowid` is reused by SQLite after a delete, so
        # it cannot order "new since last pass" once a memory has been forgotten;
        # this counter is only ever raised. Best effort like the index below — a
        # memory must not be lost because the counter could not be read.
        try:
            from .consolidate import Consolidator

            item.seq = Consolidator(store=self).next_seq()
        except Exception as exc:  # pragma: no cover - defensive
            log.info("memory seq not assigned", extra_fields={"error": str(exc)[:120]})

        self.db.execute(
            """
            INSERT INTO memories
                (id, content, source, scope, privacy_level, project_id,
                 confidence, tags, created_at, updated_at, memory_type,
                 importance, expires_at, relationships,
                 category, source_type, source_message_id, conversation_id,
                 summary, supersedes_id, status, last_verified_at,
                 last_recalled_at, pinned, retention_policy, seq)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.id,
                item.content,
                item.source,
                item.scope.value,
                item.privacy_level.value,
                item.project_id,
                item.confidence,
                json.dumps(item.tags),
                item.created_at.isoformat(),
                item.updated_at.isoformat(),
                item.memory_type.value,
                item.importance,
                item.expires_at.isoformat() if item.expires_at else None,
                json.dumps(item.relationships),
                item.category,
                item.source_type,
                item.source_message_id,
                item.conversation_id,
                item.summary,
                item.supersedes_id,
                item.status,
                item.last_verified_at.isoformat() if item.last_verified_at else None,
                item.last_recalled_at.isoformat() if item.last_recalled_at else None,
                1 if item.pinned else 0,
                item.retention_policy,
                getattr(item, "seq", 0) or 0,
            ),
        )
        if index:
            # Best effort: a failure here must not lose the memory itself.
            try:
                from .vector_store import VectorIndex

                VectorIndex().index_item(item.id, item.content)
            except Exception as exc:
                log.info("could not index memory", extra_fields={"error": str(exc)})

        log.info(
            "memory stored",
            extra_fields={
                "id": item.id,
                "scope": item.scope.value,
                "type": item.memory_type.value,
                "project": project_id,
                "source_type": item.source_type,
            },
        )
        return item

    def supersede(self, old_id: str, new_id: str) -> bool:
        """Record that ``new_id`` replaces ``old_id``; both rows remain.

        ``old_id`` becomes ``status='superseded'`` (no longer returned by live
        recall) and ``new_id`` records ``supersedes_id=old_id`` so the history
        is walkable in both directions. Returns ``False`` -- changing nothing --
        when either id is absent, when they are the same id, or when the old
        record already has a *different* successor (history does not fork).
        Re-running the same pair is a no-op update and answers ``True``.
        """
        if not old_id or not new_id or old_id == new_id:
            return False
        old = self.get(old_id, include_inactive=True)
        if old is None:
            return False
        successor = self.get(new_id, include_inactive=True)
        if successor is None:
            return False
        if old.status == STATUS_SUPERSEDED:
            # A second successor claiming the same record would fork the history:
            # transparency() reports one superseded_by, so the other would be
            # silently invisible. Only the same pair may be re-asserted.
            existing = self.db.query(
                "SELECT id FROM memories WHERE supersedes_id = ?", (old_id,)
            )
            if existing and existing[0]["id"] != new_id:
                return False
        now = utcnow().isoformat()
        with self.db.cursor() as cur:
            cur.execute(
                "UPDATE memories SET status = ?, updated_at = ? "
                "WHERE id = ? AND " + _ACTIVE_SQL,
                (STATUS_SUPERSEDED, now, old_id),
            )
            cur.execute(
                "UPDATE memories SET supersedes_id = ?, updated_at = ? WHERE id = ?",
                (old_id, now, new_id),
            )
        return True

    def correct(
        self,
        memory_id: str,
        content: str,
        *,
        scope: Optional[MemoryScope] = None,
        project_id: Optional[str] = None,
        privacy: Optional[PrivacyLevel] = None,
        confidence: float = 1.0,
        tags: Optional[List[str]] = None,
        memory_type: Optional[MemoryType] = None,
        importance: Optional[float] = None,
        category: str = "",
        source_message_id: str = "",
        conversation_id: str = "",
        summary: str = "",
        retention_policy: str = "",
        index: bool = True,
    ) -> Optional[MemoryRecord]:
        """Store a USER_CORRECTION that supersedes ``memory_id``.

        The correction is a new row; the old one stays with
        ``status='superseded'``. History is never rewritten in place, so "what
        did I believe before, and who told me otherwise" has an answer. Fields
        not supplied are inherited from the row being corrected, because a
        correction changes the fact, not its scope or project. Returns ``None``
        when ``memory_id`` does not exist or cannot be superseded.
        """
        old = self.get(memory_id, include_inactive=True)
        if old is None:
            return None
        item = self.remember(
            content,
            scope=scope if scope is not None else old.scope,
            source="user",
            project_id=project_id if project_id is not None else old.project_id,
            privacy=privacy if privacy is not None else old.privacy_level,
            confidence=confidence,
            tags=tags if tags is not None else list(old.tags),
            memory_type=memory_type if memory_type is not None else old.memory_type,
            importance=importance if importance is not None else old.importance,
            category=category or old.category,
            source_type=SOURCE_USER_CORRECTION,
            source_message_id=source_message_id,
            conversation_id=conversation_id or old.conversation_id,
            summary=summary,
            supersedes_id=memory_id,
            retention_policy=retention_policy or old.retention_policy,
            index=index,
        )
        if not self.supersede(memory_id, item.id):
            # The correction row exists either way; it must not point at a row
            # it did not actually replace.
            log.info(
                "correction could not supersede",
                extra_fields={"old_id": memory_id, "new_id": item.id},
            )
        return item

    def touch_recalled(self, memory_ids: List[str], *, when: Any = None) -> int:
        """Record that these memories were actually given to a model.

        Called at the context-dispatch boundary -- ``jarvis/memory/context.py``
        decides inclusion -- and never from a search. A search result is a
        *candidate*; marking every candidate as recalled would make the field
        mean "this matched a query once", which is not what a person reading
        "last used" expects.

        Batched into one statement because a turn can include a dozen memories
        and a per-row write would put a dozen transactions on the reply path.
        Returns how many rows the update matched. A failure is the caller's to
        swallow: losing a timestamp must never lose a conversation.
        """
        ids = [str(m) for m in (memory_ids or []) if m]
        if not ids:
            return 0
        stamp = when or utcnow().isoformat()
        placeholders = ",".join("?" for _ in ids)
        with self.db.cursor() as cur:
            cur.execute(
                f"UPDATE memories SET last_recalled_at = ? "
                f"WHERE id IN ({placeholders})",
                (stamp, *ids),
            )
            return int(cur.rowcount or 0)

    def pin(self, memory_id: str, pinned: bool = True) -> bool:
        """Pin or unpin a record. Returns whether a row was updated."""
        with self.db.cursor() as cur:
            cur.execute(
                "UPDATE memories SET pinned = ?, updated_at = ? WHERE id = ?",
                (1 if pinned else 0, utcnow().isoformat(), memory_id),
            )
            return bool(cur.rowcount)

    def forget(self, memory_id: str) -> bool:
        """Delete a memory item (user-requested data deletion).

        Returns whether a row actually matched. This used to answer ``True``
        unconditionally, so a caller could not tell "forgotten" from "there was
        never anything with that id" -- and a user-facing "forget" could report a
        deletion it had not performed. Note that deleting *this row* is not the
        same as forgetting *the fact*; see :meth:`quoting`.

        The in-process embedding cache is evicted too: the row going is not enough
        when the sentence itself stays resident in this process.
        """
        from .embeddings import forget_text_everywhere

        item = self.get(memory_id)
        with self.db.cursor() as cur:
            cur.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            removed = bool(cur.rowcount)
        if removed and item is not None:
            forget_text_everywhere(item.content)
        return removed

    def prune_expired(self, *, now: Optional[datetime] = None) -> int:
        """Delete expired, non-pinned active memories in batched SQLite transactions."""
        from .embeddings import forget_text_everywhere

        cutoff = now or utcnow()
        rows = self.db.query(
            "SELECT id, content, expires_at, pinned FROM memories "
            "WHERE expires_at IS NOT NULL AND expires_at != '' AND " + _ACTIVE_SQL
        )
        expired_ids: List[str] = []
        expired_contents: List[str] = []
        for row in rows:
            if bool(_column(row, "pinned", 0) or 0):
                continue
            exp = _optional_dt(row["expires_at"])
            if exp is None:
                continue
            if exp.tzinfo is None and cutoff.tzinfo is not None:
                exp = exp.replace(tzinfo=cutoff.tzinfo)
            if exp <= cutoff:
                expired_ids.append(row["id"])
                content = row["content"]
                if content:
                    expired_contents.append(content)
        if not expired_ids:
            return 0

        removed = 0
        chunk_size = 500
        with self.db.cursor() as cur:
            for start in range(0, len(expired_ids), chunk_size):
                chunk = expired_ids[start : start + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                cur.execute(
                    f"DELETE FROM memories WHERE id IN ({placeholders})",
                    tuple(chunk),
                )
                removed += int(cur.rowcount or 0)
        for content in expired_contents:
            forget_text_everywhere(content)
        return removed

    def quoting(
        self,
        text: str,
        *,
        exclude_id: str = "",
        limit: int = 200,
        min_length: int = 12,
    ) -> List[MemoryItem]:
        """Live memories that still reproduce ``text``, in whole or in part.

        One remembered fact is not necessarily one row: ``JarvisCore`` writes a
        session-scoped echo of every executed command that quotes both the user's
        wording and the tool's reply, so the same sentence lives in two rows of
        this table. Any caller that reports a fact as forgotten therefore has to
        check whether this table still serves it, which is what this is for.

        Two shapes count as a copy, because the duplication runs both ways:

        * a row that contains ``text`` -- the echo of the command that stored it;
        * a row contained *inside* ``text`` -- deleting that echo must not read as
          complete forgetting while the shorter original is still stored. The
          ``min_length`` floor keeps an unrelated short row from matching.

        Matching is deliberately narrow -- verbatim containment, ignoring case and
        runs of whitespace -- so a paraphrase is *not* counted as a copy. Treat an
        empty result as "no row reproduces this text", never as proof that nothing
        else survives: rows in other tables (the transcript, the audit trail, the
        project graph) are outside this method.

        Only live rows count. A superseded row is history by design -- it is kept
        so "what was believed before" is answerable -- so it cannot make a
        deletion report itself incomplete; ``forget()`` deletes the row, which is
        what actually ends a memory's retrievability.
        """
        probe = normalise(text)
        if not probe:
            return []
        rows = self.db.query(
            "SELECT * FROM memories WHERE id != ? AND " + _ACTIVE_SQL
            + " ORDER BY created_at DESC LIMIT 1000",
            (exclude_id,),
        )
        copies: List[MemoryItem] = []
        for row in rows:
            stored = normalise(row["content"])
            if not stored:
                continue
            if probe in stored or (len(stored) >= min_length and stored in probe):
                copies.append(self._row_to_item(row))
            if len(copies) >= limit:
                break
        return copies

    # -- read ----------------------------------------------------------------
    def get(self, memory_id: str, include_inactive: bool = False) -> Optional[MemoryRecord]:
        """One record by id, or ``None``.

        A superseded record is history: by default it is not returned, the same
        way recall does not see it. ``include_inactive=True`` is for provenance
        surfaces (a memory centre, :meth:`transparency`). A forgotten record has
        no row to return at all.
        """
        sql = "SELECT * FROM memories WHERE id = ?"
        if not include_inactive:
            sql += " AND " + _ACTIVE_SQL
        rows = self.db.query(sql, (memory_id,))
        return self._row_to_item(rows[0]) if rows else None

    def all(
        self,
        scope: Optional[MemoryScope] = None,
        project_id: Optional[str] = None,
        limit: int = 200,
        include_inactive: bool = False,
        categories: Optional[Sequence[str]] = None,
        offset: int = 0,
        text: str = "",
    ) -> List[MemoryRecord]:
        """Stored memories, newest first, optionally narrowed.

        ``categories``, ``offset`` and ``text`` exist so a category tab or a search
        box can page through a large store on the server. Filtering in the client
        meant every screen loaded the whole table and then hid most of it: at the
        old default of 50, a category could report "nothing here" while its rows
        sat past the cut, and a store with thousands of memories was never
        browsable at all.
        """
        sql = "SELECT * FROM memories WHERE 1=1"
        params: List[Any] = []
        if not include_inactive:
            sql += " AND " + _ACTIVE_SQL
        if scope:
            sql += " AND scope = ?"
            params.append(scope.value)
        if project_id:
            sql += " AND project_id = ?"
            params.append(project_id)
        if categories is not None:
            # An explicitly empty list means "no category qualifies" — returning
            # everything would answer a narrower question than was asked.
            wanted = [_norm_category(c) if c else "" for c in categories]
            if not wanted:
                return []
            sql += f" AND category IN ({','.join('?' for _ in wanted)})"
            params.extend(wanted)
        if text.strip():
            sql += " AND content LIKE ?"
            params.append(f"%{text.strip()}%")
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])
        return [self._row_to_item(r) for r in self.db.query(sql, tuple(params))]

    def count(
        self,
        scope: Optional[MemoryScope] = None,
        project_id: Optional[str] = None,
        include_inactive: bool = False,
        categories: Optional[Sequence[str]] = None,
        text: str = "",
    ) -> int:
        """How many rows the same filters as :meth:`all` would return in total.

        Separate from `all` because a paged list needs the *total* to say "showing
        50 of 900". `stats()` gives per-category totals for an overview, but not
        for an arbitrary filter.
        """
        sql = "SELECT COUNT(*) AS n FROM memories WHERE 1=1"
        params: List[Any] = []
        if not include_inactive:
            sql += " AND " + _ACTIVE_SQL
        if scope:
            sql += " AND scope = ?"
            params.append(scope.value)
        if project_id:
            sql += " AND project_id = ?"
            params.append(project_id)
        if categories is not None:
            wanted = [_norm_category(c) if c else "" for c in categories]
            if not wanted:
                return 0
            sql += f" AND category IN ({','.join('?' for _ in wanted)})"
            params.extend(wanted)
        if text.strip():
            sql += " AND content LIKE ?"
            params.append(f"%{text.strip()}%")
        try:
            rows = self.db.query(sql, tuple(params))
            return int(rows[0]["n"] or 0)
        except Exception:
            return 0

    def in_window(
        self,
        since: str,
        until: str,
        limit: int = 200,
        include_inactive: bool = False,
    ) -> List[MemoryRecord]:
        """Memories recorded between two ISO dates, inclusive.

        A separate exact range query rather than a filtered top-k, because filtering
        *after* ranking would answer "what did I do yesterday" with a confident
        nothing whenever yesterday's entry ranked 6th today.

        "" for ``until`` means "same day as ``since``": that is how the caller
        (``search_memory``) has always used it, and an empty upper bound used to
        turn the window into "everything after ``since``" -- a different question.
        """
        # created_at is stored in UTC; "yesterday" is a word in the user's own
        # day. Comparing the raw UTC date would ask about the wrong day for
        # anyone east of Greenwich before ~08:00 or west of it after ~16:00 --
        # measured, not theorised: this test suite crossed midnight mid-phase and
        # the window silently shifted by a day. Convert before comparing.
        sql = "SELECT * FROM memories WHERE date(created_at, 'localtime') >= ?"
        params: List[Any] = [since]
        if not include_inactive:
            sql += " AND " + _ACTIVE_SQL
        upper = until or since
        if upper:
            sql += " AND date(created_at, 'localtime') <= ?"
            params.append(upper)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        return [self._row_to_item(r) for r in self.db.query(sql, tuple(params))]

    def search(
        self,
        query: str,
        limit: int = 5,
        *,
        project_id: Optional[str] = None,
        include_inactive: bool = False,
    ) -> List[MemoryRecord]:
        """Rank memories against a query using a BM25-style scorer.

        Improvements over plain token overlap:

        * stopwords are dropped, so "what did I work on" is judged on "work"
        * light stemming unifies "running"/"run" and "tests"/"test"
        * rare terms are weighted higher than common ones (inverse document
          frequency), so a distinctive word dominates a generic one
        * recency nudges newer memories ahead of older ones

        Only live (active) records are ranked. With ``project_id`` given, the
        result is that project's records plus project-less ones -- a personal
        preference still applies inside a project, but another project's
        decisions are a boundary, not a ranking hint -- and a memory pinned for
        a project ranks ahead of an equally relevant unpinned one.
        """
        query_terms = Counter(_tokens(query))
        if not query_terms:
            return []

        sql = "SELECT * FROM memories WHERE 1=1"
        params: List[Any] = []
        if not include_inactive:
            sql += " AND " + _ACTIVE_SQL
        if project_id:
            sql += " AND (project_id = ? OR project_id IS NULL OR project_id = '')"
            params.append(project_id)
        sql += " ORDER BY created_at DESC LIMIT 1000"
        rows = self.db.query(sql, tuple(params))
        if not rows:
            return []

        now = utcnow()
        q_set = frozenset(query_terms)
        total_docs = 0
        total_len = 0
        doc_freq: Dict[str, int] = {t: 0 for t in q_set}
        candidates: List[tuple[Any, int, Dict[str, int]]] = []
        for row in rows:
            if not include_inactive and not bool(_column(row, "pinned", 0) or 0):
                raw_exp = _column(row, "expires_at", None)
                if raw_exp:
                    exp = _optional_dt(raw_exp)
                    if exp is not None:
                        if exp.tzinfo is None and now.tzinfo is not None:
                            exp = exp.replace(tzinfo=now.tzinfo)
                        if exp <= now:
                            continue
            toks = _tokens(row["content"])
            if not toks:
                continue
            doc_len = len(toks)
            total_docs += 1
            total_len += doc_len
            match_counts: Optional[Dict[str, int]] = None
            for tok in toks:
                if tok in q_set:
                    if match_counts is None:
                        match_counts = {tok: 1}
                    else:
                        match_counts[tok] = match_counts.get(tok, 0) + 1
            if match_counts is not None:
                for term in match_counts:
                    doc_freq[term] += 1
                candidates.append((row, doc_len, match_counts))
        if not candidates:
            return []

        avg_length = total_len / total_docs
        k1, b = 1.5, 0.75
        idf_by_term = {
            term: math.log(1 + (total_docs - df + 0.5) / (df + 0.5))
            for term, df in doc_freq.items()
            if df > 0
        }

        scored: List[tuple[float, Any]] = []
        for row, doc_len, match_counts in candidates:
            length = doc_len or 1
            score = 0.0
            for term, tf in match_counts.items():
                q_count = query_terms[term]
                denominator = tf + k1 * (1 - b + b * length / avg_length)
                score += idf_by_term[term] * (tf * (k1 + 1) / denominator) * q_count

            if score <= 0:
                continue

            # Confidence, scope, pin and recency directly from row columns so
            # Pydantic MemoryRecord construction runs only for the top-k winners.
            conf = row["confidence"]
            score *= 1.0 if conf is None else float(conf)
            if row["scope"] in (MemoryScope.LONG_TERM.value, MemoryScope.PROJECT.value):
                score *= 1.15
            if bool(_column(row, "pinned", 0) or 0):
                score *= 1.1

            created = _parse_dt(row["created_at"])
            if created is not None:
                if created.tzinfo is None:
                    created = created.replace(tzinfo=now.tzinfo)
                age_days = max(0.0, (now - created).total_seconds() / 86400.0)
                score *= 1.0 / (1.0 + age_days / 90.0)

            scored.append((score, row))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [self._row_to_item(row) for _score, row in scored[:limit]]

    def stats(self) -> Dict[str, Any]:
        """Counts for a memory centre: totals, and the splits a UI filters by.

        ``total``/scope keys are unchanged from v0.9 (callers sum ``total``);
        the v28 additions are ``by_category``, ``by_status``, ``pinned``,
        ``projects`` (distinct project ids) and ``by_project``. Every count is
        over live rows only, so the numbers agree with what recall serves.
        """
        rows = self.db.query(
            "SELECT scope, COUNT(*) AS n FROM memories WHERE " + _ACTIVE_SQL + " GROUP BY scope"
        )
        out: Dict[str, Any] = {r["scope"]: r["n"] for r in rows}
        out["total"] = sum(out.values())

        by_category: Dict[str, int] = {}
        for r in self.db.query(
            "SELECT category, COUNT(*) AS n FROM memories WHERE " + _ACTIVE_SQL
            + " GROUP BY category"
        ):
            by_category[r["category"] or ""] = r["n"]
        out["by_category"] = by_category

        by_status: Dict[str, int] = {}
        for r in self.db.query(
            "SELECT COALESCE(NULLIF(status, ''), 'active') AS s, COUNT(*) AS n "
            "FROM memories GROUP BY s"
        ):
            by_status[r["s"]] = r["n"]
        out["by_status"] = by_status

        by_project: Dict[str, int] = {}
        for r in self.db.query(
            "SELECT COALESCE(project_id, '') AS p, COUNT(*) AS n FROM memories WHERE "
            + _ACTIVE_SQL + " GROUP BY p"
        ):
            by_project[r["p"]] = r["n"]
        out["by_project"] = by_project
        out["projects"] = len([p for p in by_project if p])

        pinned_rows = self.db.query(
            "SELECT COUNT(*) AS n FROM memories WHERE pinned = 1 AND " + _ACTIVE_SQL
        )
        out["pinned"] = pinned_rows[0]["n"] if pinned_rows else 0
        return out

    def transparency(self, memory_id: str) -> Dict[str, Any]:
        """Everything a provenance panel needs to show one record honestly.

        Returns ``found``, the record, where it came from (``source``,
        ``source_type``, ``source_message_id``, ``conversation_id``), what it
        superseded (``supersedes``) and what superseded it (``superseded_by``).

        A missing record answers ``{"found": False}`` and nothing else. A
        forgotten memory has no row; reconstructing a plausible history for it
        would be inventing one, and the UI is told "not linked" rather than a
        guess. Superseded records are looked up here regardless of status --
        that is the whole point of keeping them.
        """
        rows = self.db.query("SELECT * FROM memories WHERE id = ?", (memory_id,))
        if not rows:
            return {"found": False, "memory_id": memory_id}
        record = self._row_to_item(rows[0])

        predecessor: Optional[MemoryRecord] = None
        if record.supersedes_id:
            predecessor = self.get(record.supersedes_id, include_inactive=True)

        successor_rows = self.db.query(
            "SELECT * FROM memories WHERE supersedes_id = ? ORDER BY created_at ASC LIMIT 1",
            (memory_id,),
        )
        successor = self._row_to_item(successor_rows[0]) if successor_rows else None

        return {
            "found": True,
            "memory_id": record.id,
            "record": record.model_dump(mode="json"),
            "source": {
                "source": record.source,
                "source_type": record.source_type,
                "source_message_id": record.source_message_id,
                "conversation_id": record.conversation_id,
            },
            "supersedes": predecessor.model_dump(mode="json") if predecessor else None,
            "superseded_by": successor.model_dump(mode="json") if successor else None,
            "status": record.status,
            "pinned": record.pinned,
        }

    # -- helpers -------------------------------------------------------------
    @staticmethod
    def _row_to_item(row: Any) -> MemoryRecord:
        try:
            status = _norm_status(_column(row, "status", STATUS_ACTIVE) or STATUS_ACTIVE)
        except ValueError:
            status = STATUS_ACTIVE
        return MemoryRecord(
            id=row["id"],
            content=row["content"],
            source=row["source"] or "user",
            scope=MemoryScope(row["scope"]),
            privacy_level=PrivacyLevel(row["privacy_level"] or "internal"),
            project_id=row["project_id"],
            confidence=row["confidence"] if row["confidence"] is not None else 1.0,
            tags=json.loads(row["tags"] or "[]"),
            created_at=_parse_dt(row["created_at"]),
            updated_at=_parse_dt(row["updated_at"]),
            memory_type=_memory_type(row),
            importance=_column(row, "importance", 0.5) or 0.5,
            expires_at=_parse_dt(_column(row, "expires_at", None)) if _column(row, "expires_at", None) else None,
            relationships=json.loads(_column(row, "relationships", "{}") or "{}"),
            category=_column(row, "category", "") or "",
            source_type=_column(row, "source_type", "") or SOURCE_ASSISTANT_INFERENCE,
            source_message_id=_column(row, "source_message_id", "") or "",
            conversation_id=_column(row, "conversation_id", "") or "",
            summary=_column(row, "summary", "") or "",
            supersedes_id=_column(row, "supersedes_id", "") or "",
            status=status,
            last_verified_at=_optional_dt(_column(row, "last_verified_at", None)),
            last_recalled_at=_optional_dt(_column(row, "last_recalled_at", None)),
            pinned=bool(_column(row, "pinned", 0) or 0),
            retention_policy=_column(row, "retention_policy", "") or "",
        )


def _column(row: Any, name: str, default: Any = None) -> Any:
    """Read a column that may not exist yet (pre-migration rows)."""
    try:
        return row[name]
    except (IndexError, KeyError):
        return default


def _memory_type(row: Any) -> MemoryType:
    raw = _column(row, "memory_type", "general") or "general"
    try:
        return MemoryType(raw)
    except ValueError:
        return MemoryType.GENERAL


def _parse_dt(value: Optional[str]):
    if not value:
        return utcnow()
    try:
        from datetime import datetime

        return datetime.fromisoformat(value)
    except ValueError:
        return utcnow()


def _optional_dt(value: Optional[str]):
    """Parse a timestamp that may legitimately be absent (``None`` stays None)."""
    if not value:
        return None
    try:
        from datetime import datetime

        return datetime.fromisoformat(value)
    except ValueError:
        return None
