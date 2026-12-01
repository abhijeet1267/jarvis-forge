"""Migration acceptance: an old Vantage database upgrades without losing data.

The product ships a schema in ``jarvis/db/database.py`` that grows over time.
``CREATE TABLE IF NOT EXISTS`` never alters a table that already exists, so
columns added after a database was first created are applied by
``Database._migrate()`` with guarded ``ALTER TABLE ... ADD COLUMN`` and a small
backfill. This test proves that path against a **synthetic pre-upgrade
database** -- not a copy of the live profile:

* an old-schema SQLite file is built from the real ``SCHEMA`` with every
  ``_migrate``-added column removed, then seeded with representative rows using
  only the old columns;
* the logical content of those rows (a canonical hash of the tracked columns,
  not merely row counts) is snapshotted before the upgrade;
* the REAL ``Database(path)`` is opened on it, which runs the real ``_migrate``;
* the new columns exist, the original logical content is byte-for-byte equal,
  and the new columns hold sensible documented defaults;
* a second open is a no-op (idempotent: identical schema, identical content);
* a file copy taken *before* the upgrade still opens independently and shows
  the old rows and the old column set (the backup / rollback path).

Everything is confined to ``tmp_path``. The isolation guard in
``jarvis/db/isolation.py`` additionally refuses the live ``~/.jarvis-forge``
profile from a pytest-controlled process, so this test cannot touch it.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from jarvis.db.database import SCHEMA, Database

# ---------------------------------------------------------------------------
# The columns `_migrate()` ADDs to a database that predates them.
#
# Kept explicit on purpose: if someone adds a new ALTER to `_migrate`, the
# derived-set assertion below fails, which is the reminder that this acceptance
# test must learn about the new column too.
# ---------------------------------------------------------------------------
EXPECTED_ALTER_ADDED: dict[str, set[str]] = {
    "action_logs": {"prev_hash", "record_hash"},
    "devices": {"fingerprint", "auth_state", "paired_at", "last_seen", "key_ref"},
    "task_steps": {"confirmation_id", "params", "device"},
    "memories": {"memory_type", "importance", "expires_at", "relationships", "seq"},
    "messages": {"seq", "processed_seq"},
    "permissions": {"source"},
    "scheduled_jobs": {
        "owner",
        "action",
        "params",
        "max_risk",
        "run_count",
        "failure_count",
        "last_error",
        "last_result",
        "requires_confirmation",
    },
    "missions": {"plan_revision", "intent"},
    "design_assets": {"mission_id"},
    "coding_proposals": {"requester_scope", "requester_surface"},
}

#: Old-schema column lists used for both the seed INSERTs and the logical
#: snapshot. These are exactly the base ``CREATE TABLE`` columns minus the
#: ``_migrate``-added ones above.
OLD_COLUMNS: dict[str, list[str]] = {
    "conversations": ["conversation_id", "session_id", "title", "created_at"],
    "messages": ["message_id", "session_id", "role", "content", "intent", "created_at"],
    "memories": [
        "id", "content", "source", "scope", "privacy_level", "project_id",
        "confidence", "tags", "embedding", "created_at", "updated_at",
    ],
    "devices": [
        "device_id", "type", "owner", "platform", "trust_level", "capabilities",
        "online", "metadata", "updated_at",
    ],
    "tasks": ["job_id", "goal", "status", "requires_confirmation", "created_at", "updated_at"],
    "task_steps": ["step_id", "job_id", "name", "status", "detail", "seq"],
    "vantage_tasks": [
        "task_ref", "title", "detail", "status", "priority", "due_at", "start_at",
        "estimate_minutes", "depends_on", "source", "project", "done_at", "evidence",
        "created_at", "updated_at",
    ],
    "action_logs": [
        "log_id", "request_id", "session_id", "user_id", "device", "intent", "tool",
        "target", "risk", "confirmation", "result", "detail", "duration_ms", "created_at",
    ],
    "design_assets": [
        "asset_id", "title", "kind", "format", "filename", "created_by",
        "project_id", "summary", "added_at",
    ],
    "permissions": [
        "permission_id", "subject", "tool", "device", "granted", "granted_at", "revoked_at",
    ],
    "scheduled_jobs": [
        "schedule_id", "name", "rrule", "prompt", "status", "last_run", "next_run", "created_at",
    ],
    "missions": [
        "mission_id", "request", "outcome", "state", "scope", "conditions", "steps",
        "created_at", "updated_at", "evidence", "reason", "recovery_attempts",
        "version", "last_actor",
    ],
    "coding_proposals": [
        "proposal_id", "workspace_id", "target_path", "old_text", "new_text", "diff_text",
        "proposal_digest", "expected_source_hash", "requester", "session_id", "status",
        "created_at", "expires_at", "decision", "decided_at", "decided_by",
        "approved_digest", "applied_at", "result_hash", "backup_path", "note",
    ],
}

#: One representative row per table. Values are deliberately distinctive so a
#: truncation, a column shift, or a silent drop changes the hash.
OLD_ROWS: dict[str, tuple[tuple, ...]] = {
    "conversations": (
        ("c-1", "sess-old-1", "Old chat", "2026-01-01T00:00:00"),
    ),
    "messages": (
        ("m-1", "sess-old-1", "user", "hello from the old schema", "greet", "2026-01-01T00:00:00"),
        ("m-2", "sess-old-1", "assistant", "an old reply", "", "2026-01-01T00:00:05"),
        ("m-3", "sess-old-2", "system", "third message", "", "2026-01-01T00:00:10"),
    ),
    "memories": (
        ("mem-1", "pre-upgrade memory one", "user", "session", "internal", "proj-1",
         0.9, '["alpha","beta"]', "vec-1", "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
        ("mem-2", "pre-upgrade memory two", "assistant", "global", "public", None,
         0.4, "[]", None, "2026-01-03T00:00:00", "2026-01-03T00:00:00"),
    ),
    "devices": (
        ("dev-1", "mac", "user", "macos", "high", '["screen"]', 1,
         '{"hostname":"old-mac"}', "2026-01-01T00:00:00"),
    ),
    "tasks": (
        ("job-1", "old workflow goal", "done", "[]", "2026-01-01T00:00:00", "2026-01-01T01:00:00"),
    ),
    "task_steps": (
        ("step-1", "job-1", "read_file", "done", "read the report", 0),
    ),
    "vantage_tasks": (
        ("vt-1", "Finish AMR report", "due friday", "open", "high", "2026-01-05T17:00",
         None, 90, "[]", "user", "proj-1", None, "", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
    ),
    "action_logs": (
        ("log-1", "req-1", "sess-old-1", "user", "dev-1", "greet", "read_file",
         "notes.txt", "low", 0, "ok", '{"path":"notes.txt"}', 12, "2026-01-01T00:00:00"),
        ("log-2", "req-2", "sess-old-2", "user", "dev-1", "run", "shell",
         "ls", "medium", 1, "ok", '{"cmd":"ls"}', 34, "2026-01-01T00:01:00"),
    ),
    "design_assets": (
        ("asset-1", "Old diagram", "diagram", "svg", "old.svg", "local", "proj-1",
         "an old summary", "2026-01-01T00:00:00"),
    ),
    "permissions": (
        ("perm-1", "user", "read_file", "dev-1", 1, "2026-01-01T00:00:00", None),
        ("perm-2", "user", "shell", "dev-1", 0, "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
    ),
    "scheduled_jobs": (
        ("sched-1", "Morning digest", "FREQ=DAILY", "summarize mail", "active",
         None, "2026-01-02T08:00:00", "2026-01-01T00:00:00"),
    ),
    "missions": (
        ("mis-1", "do the old thing", "done", "completed", '{"scope":"x"}', "[]", "[]",
         "2026-01-01T00:00:00", "2026-01-01T02:00:00", "[]", "", 0, 3, "user"),
    ),
    "coding_proposals": (
        ("prop-1", "ws-1", "src/app.py", "old line", "new line", "-old\n+new\n",
         "digest-1", "hash-1", "user", "sess-old-1", "applied", "2026-01-01T00:00:00",
         "", "approved", "2026-01-01T00:10:00", "user", "digest-1",
         "2026-01-01T00:11:00", "res-1", "/tmp/backup", "an old proposal"),
    ),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _all_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows]


def _logical_hash(conn: sqlite3.Connection) -> str:
    """A hash of the tracked rows, restricted to the OLD columns.

    Selecting ``*`` would fail on a pre-migration database (the columns are
    absent) and would also fold in the new columns, which are expected to gain
    defaults. The comparison must be about the *logical* content that must not
    change: same ids, text, and timestamps.
    """
    payload = {}
    for table, columns in OLD_COLUMNS.items():
        present = [c for c in columns if c in set(_columns(conn, table))]
        sql = f"SELECT {', '.join(present)} FROM {table} ORDER BY {present[0]}"
        rows = [list(r) for r in conn.execute(sql).fetchall()]
        payload[table] = rows
    blob = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _snapshot_schema(conn: sqlite3.Connection) -> dict[str, list[str]]:
    return {table: sorted(_columns(conn, table)) for table in _all_tables(conn)}


def _build_old_database(path: Path) -> None:
    """Create a genuinely old database: real SCHEMA minus every migrated column.

    The base DDL is executed from the module's own ``SCHEMA`` so it cannot drift
    from production. Each column ``_migrate`` adds is then dropped, reproducing a
    file written by a build that predates those ALTERs. (SQLite >= 3.35 supports
    ``DROP COLUMN``; the project's runtime is well past that.)
    """
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        for table, columns in EXPECTED_ALTER_ADDED.items():
            existing = set(_columns(conn, table))
            for column in columns:
                if column in existing:
                    conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        for table, rows in OLD_ROWS.items():
            placeholders = ", ".join("?" for _ in OLD_COLUMNS[table])
            conn.executemany(
                f"INSERT INTO {table} ({', '.join(OLD_COLUMNS[table])}) VALUES ({placeholders})",
                rows,
            )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_alter_added_columns_are_what_migrate_actually_adds(tmp_path):
    """The explicit list must correspond to real columns ``_migrate`` handles.

    Two facts together pin the list without reaching into ``_migrate``'s local
    dict:

    1. Every column ``_migrate`` adds to a fresh SCHEMA-built DB (i.e. a column
       not in the base DDL) is in ``EXPECTED_ALTER_ADDED``. This catches a new
       migrate-only column we forgot to list.
    2. Every column in ``EXPECTED_ALTER_ADDED`` is either created by the base
       ``SCHEMA`` (so a pre-upgrade DB needs the simulated DROP) or genuinely
       added by ``_migrate`` -- never neither (a stale entry) nor both-absent.
    """
    bare = tmp_path / "bare.db"
    conn = sqlite3.connect(str(bare))
    try:
        conn.executescript(SCHEMA)
        bare_columns = {t: set(_columns(conn, t)) for t in _all_tables(conn)}
    finally:
        conn.close()

    full = Database(path=tmp_path / "full.db")
    try:
        # Columns that exist only after _migrate (not in the base DDL).
        migrate_only: dict[str, set[str]] = {}
        for table in _all_tables(full._conn):
            added = set(_columns(full._conn, table)) - bare_columns.get(table, set())
            if added:
                migrate_only[table] = added
        final_columns = {t: set(_columns(full._conn, t)) for t in _all_tables(full._conn)}
    finally:
        full.close()

    # (1) Nothing migrate-only is unlisted.
    for table, columns in migrate_only.items():
        assert columns <= EXPECTED_ALTER_ADDED.get(table, set()), (table, columns)

    # (2) Every listed column is real: in the base schema, or added by migrate.
    for table, columns in EXPECTED_ALTER_ADDED.items():
        for column in columns:
            in_base = column in bare_columns.get(table, set())
            added_by_migrate = column in migrate_only.get(table, set())
            assert in_base or added_by_migrate, (table, column)
            assert column in final_columns[table], (table, column)

    # And the six tables whose migrated columns are NOT in the base DDL are the
    # ones a pre-upgrade file truly lacks -- proving the simulation in
    # ``_build_old_database`` is meaningful, not a no-op.
    assert set(migrate_only) == {"devices", "memories", "messages",
                                 "scheduled_jobs", "missions", "coding_proposals"}


def test_old_database_migrates_preserving_logical_content(tmp_path):
    db_path = tmp_path / "old.db"
    _build_old_database(db_path)

    # Before: the file has no migrated columns and none of them leaked into the
    # seed. The hash is taken from disk, independent of the Database class.
    conn = sqlite3.connect(str(db_path))
    try:
        for table, columns in EXPECTED_ALTER_ADDED.items():
            assert columns.isdisjoint(_columns(conn, table)), table
        before_hash = _logical_hash(conn)
        before_counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                         for t in OLD_COLUMNS}
    finally:
        conn.close()

    # Open with the REAL class -- this is the upgrade under test.
    db = Database(path=db_path)
    try:
        # New columns exist on every table that gains them.
        for table, expected in EXPECTED_ALTER_ADDED.items():
            present = set(_columns(db._conn, table))
            assert expected <= present, (table, expected - present)

        # The original logical content is byte-for-byte preserved.
        after_hash = _logical_hash(db._conn)
        assert after_hash == before_hash

        # No row was dropped or duplicated by the ALTERs/backfill.
        after_counts = {
            t: db.query(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"] for t in OLD_COLUMNS
        }
        assert after_counts == before_counts

        # Spot-check the exact old values survived (not just the aggregate hash).
        msg = db.query("SELECT message_id, content, created_at FROM messages "
                       "ORDER BY message_id")
        assert [(r["message_id"], r["content"], r["created_at"]) for r in msg] == [
            ("m-1", "hello from the old schema", "2026-01-01T00:00:00"),
            ("m-2", "an old reply", "2026-01-01T00:00:05"),
            ("m-3", "third message", "2026-01-01T00:00:10"),
        ]
        mem = db.query("SELECT id, content, project_id, embedding FROM memories "
                       "ORDER BY id")
        assert (mem[0]["content"], mem[0]["project_id"], mem[0]["embedding"]) == (
            "pre-upgrade memory one", "proj-1", "vec-1")
        vt = db.query("SELECT title, due_at, estimate_minutes FROM vantage_tasks")
        assert (vt[0]["title"], vt[0]["due_at"], vt[0]["estimate_minutes"]) == (
            "Finish AMR report", "2026-01-05T17:00", 90)

        # Sensible documented defaults on the new columns.
        dev = db.query("SELECT * FROM devices WHERE device_id='dev-1'")[0]
        assert dev["fingerprint"] == ""
        assert dev["auth_state"] == "unpaired"
        assert dev["paired_at"] is None
        assert dev["last_seen"] is None
        assert dev["key_ref"] == ""

        log = db.query("SELECT * FROM action_logs WHERE log_id='log-1'")[0]
        assert log["prev_hash"] == ""
        assert log["record_hash"] == ""

        asset = db.query("SELECT * FROM design_assets WHERE asset_id='asset-1'")[0]
        assert asset["mission_id"] == ""

        step = db.query("SELECT * FROM task_steps WHERE step_id='step-1'")[0]
        assert step["confirmation_id"] == ""
        assert step["params"] == "{}"
        assert step["device"] == ""

        job = db.query("SELECT * FROM scheduled_jobs WHERE schedule_id='sched-1'")[0]
        assert (job["owner"], job["action"], job["params"], job["max_risk"],
                job["run_count"], job["failure_count"], job["last_error"],
                job["last_result"], job["requires_confirmation"]) == (
                    "user", "", "{}", 1, 0, 0, "", "", 0)

        mission = db.query("SELECT * FROM missions WHERE mission_id='mis-1'")[0]
        assert mission["plan_revision"] == 0
        assert mission["intent"] == ""

        proposal = db.query("SELECT * FROM coding_proposals WHERE proposal_id='prop-1'")[0]
        assert proposal["requester_scope"] == ""
        assert proposal["requester_surface"] == ""

        perm = db.query("SELECT * FROM permissions WHERE permission_id='perm-1'")[0]
        assert perm["source"] == "user"

        # memories/messages `seq` are backfilled (>=1, in rowid order) while
        # `processed_seq` -- the durable "already summarised" marker -- stays 0.
        mem_seqs = [r["seq"] for r in db.query("SELECT seq FROM memories ORDER BY rowid")]
        assert mem_seqs == [1, 2]
        msg_seq_rows = db.query("SELECT seq, processed_seq FROM messages ORDER BY rowid")
        assert [r["seq"] for r in msg_seq_rows] == [1, 2, 3]
        assert all(r["processed_seq"] == 0 for r in msg_seq_rows)

        # The migration itself is what produced the columns; the file still has
        # the old logical content.
        assert _logical_hash(db._conn) == before_hash
    finally:
        db.close()


def test_migration_is_idempotent(tmp_path):
    db_path = tmp_path / "old.db"
    _build_old_database(db_path)

    first = Database(path=db_path)
    try:
        schema_after_first = _snapshot_schema(first._conn)
        hash_after_first = _logical_hash(first._conn)
    finally:
        first.close()

    # Reopening runs init_schema + _migrate again on an already-current file.
    second = Database(path=db_path)
    try:
        assert _snapshot_schema(second._conn) == schema_after_first
        assert _logical_hash(second._conn) == hash_after_first

        # And calling _migrate directly a third time changes nothing either:
        # every column already exists, so no ALTER runs; the seq backfill
        # finds no rows at the default 0.
        second._migrate()
        second._conn.commit()
        assert _snapshot_schema(second._conn) == schema_after_first
        assert _logical_hash(second._conn) == hash_after_first
    finally:
        second.close()


def test_pre_migration_backup_still_opens_with_old_data(tmp_path):
    """Rollback: a copy taken before the upgrade is still a working old DB."""
    live = tmp_path / "live.db"
    backup = tmp_path / "live.pre-migration.db"
    _build_old_database(live)
    shutil.copy2(live, backup)

    conn = sqlite3.connect(str(backup))
    try:
        old_hash = _logical_hash(conn)
    finally:
        conn.close()

    # Upgrade the live file.
    db = Database(path=live)
    try:
        new_hash = _logical_hash(db._conn)
        assert new_hash == old_hash
    finally:
        db.close()

    # The untouched copy still opens on its own, still has the OLD columns and
    # exactly the old rows -- an operator can roll back to it.
    conn = sqlite3.connect(str(backup))
    try:
        for table, columns in EXPECTED_ALTER_ADDED.items():
            assert columns.isdisjoint(_columns(conn, table)), table
        assert _logical_hash(conn) == old_hash
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 3
        assert conn.execute("SELECT content FROM messages WHERE message_id='m-1'"
                            ).fetchone()[0] == "hello from the old schema"
    finally:
        conn.close()

    # Restore path: put the backup back and open it through the real class. It
    # upgrades cleanly and preserves the old content, so "restore then migrate"
    # is a real recovery route.
    restored = tmp_path / "restored.db"
    shutil.copy2(backup, restored)
    db = Database(path=restored)
    try:
        assert _logical_hash(db._conn) == old_hash
        assert db.query("SELECT auth_state FROM devices WHERE device_id='dev-1'"
                        )[0]["auth_state"] == "unpaired"
    finally:
        db.close()


def test_naive_recreate_would_lose_rows_and_fail_this_test(tmp_path):
    """Mutation harness: the assertion would catch a destructive migration.

    ``_migrate`` is additive, so a data-loss bug is unlikely -- but a future
    "fix" could replace it with DROP + recreate. Simulating that on a throwaway
    copy shows the logical-content hash the tests assert on actually changes
    when rows are lost, i.e. the assertions above are load-bearing and not
    vacuously true.
    """
    pristine = tmp_path / "pristine.db"
    _build_old_database(pristine)

    conn = sqlite3.connect(str(pristine))
    try:
        before_hash = _logical_hash(conn)
        # A naive "recreate" migration: drop the table and let SCHEMA rebuild
        # it empty. This is exactly the behavior `_migrate` must NOT have.
        conn.execute("DROP TABLE messages")
        conn.executescript(SCHEMA)
        conn.commit()
        after_hash = _logical_hash(conn)
        assert after_hash != before_hash
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
    finally:
        conn.close()
