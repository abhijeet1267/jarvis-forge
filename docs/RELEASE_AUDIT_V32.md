# Release Audit — V32 Candidate (3b5e5ac)

Auditor: Claude Opus 5  
Date: 2026-11-29  
Branch: feat/v28  
Scope: READ-ONLY audit of the committed candidate at revision 3b5e5ac.

---

## 1. Artifact Identity

### Digest verification

| Artifact | Claimed sha256 | Recomputed sha256 | Match |
|---|---|---|---|
| `Vantage-0.2.0.dmg` | `1c1f2d08dfd3c9499c8cd8c52fce282cef4dceecfce1cb60d3eb5966d1a63124` | `1c1f2d08dfd3c9499c8cd8c52fce282cef4dceecfce1cb60d3eb5966d1a63124` | ✅ PASS |
| `Vantage-companion-0.2.0-release.apk` | `4b0beef6a9f7bd0fde59d62d4d66c1aac67c1ccf3543416ed057a8d3e6dae9d5` | `4b0beef6a9f7bd0fde59d62d4d66c1aac67c1ccf3543416ed057a8d3e6dae9d5` | ✅ PASS |

**Commands used:**
```
shasum -a 256 build/artifacts/release-candidate/Vantage-0.2.0.dmg
shasum -a 256 build/artifacts/release-candidate/Vantage-companion-0.2.0-release.apk
```

### Bundle stamp (MAC_PROVENANCE.txt inside artifact dir)

```
version=0.2.0
revision=3b5e5ac
working_tree=clean
```
✅ Stamp matches claim: `3b5e5ac` / `clean`.

### DMG mount + provenance check

Mounted with `hdiutil attach -nobrowse -readonly`. Provenance at
`/Volumes/Vantage/Vantage.app/Contents/Resources/BUILD_PROVENANCE.txt`:
```
version=0.2.0
revision=3b5e5ac
working_tree=clean
```
✅ Matches.

`codesign --verify --strict --verbose=2 /Volumes/Vantage/Vantage.app` → **valid on disk,
satisfies its Designated Requirement** (exit 0). ✅

DMG detached cleanly (`disk4 ejected`).

### Executable hash cross-check

| Bundle | sha256 of `Contents/MacOS/Vantage` |
|---|---|
| DMG-packed `/Volumes/Vantage/Vantage.app` | `7ad14f1bc9fc33c711f8ca95c3c27360afc917725ee88d24cdcbd9c67addb68c` |
| In-repo `./Vantage.app` (candidate, stamp 3b5e5ac/clean) | `7ad14f1bc9fc33c711f8ca95c3c27360afc917725ee88d24cdcbd9c67addb68c` |
| In-repo `macos/Vantage/Vantage.app` (stale dev build, stamp 6c84551/dirty) | `48ff6cda19cde50bf48b012eaa38232232ee4f4ddf4129a76fe45d7d6662708b` |

**Result:** DMG executable **matches** `./Vantage.app` (the candidate bundle). ✅  
The divergent binary at `macos/Vantage/Vantage.app` is a stale developer build from
revision 6c84551 with a dirty tree — not the shipped artifact. That divergence is
expected and poses no risk; the candidate was built from the root-level bundle.

---

## 2. Distance from 3b5e5ac to HEAD

```
git diff --stat 3b5e5ac HEAD
  docs/PROJECT_STATUS.md | 29 +++++++++++++++++++++++++++++
  1 file changed, 29 insertions(+)

git log --oneline 3b5e5ac..HEAD
  97f89d8 Record the V32 candidate at its verified identity

git status --short
  ?? android/0
  ?? docs/PROJECT_REPORT_2026-11-21.md
```

HEAD is **one commit ahead of 3b5e5ac**, docs-only
(`PROJECT_STATUS.md`, 29 lines added). No source changes since the candidate was cut.
The two untracked files (`android/0`, `docs/PROJECT_REPORT_2026-11-21.md`) are concurrent
work and are not part of this audit.

---

## 3. Migration Safety

### CREATE TABLE idempotency

Every table in `jarvis/db/database.py` SCHEMA is `CREATE TABLE IF NOT EXISTS`.
Every index is `CREATE INDEX IF NOT EXISTS`. Running `executescript(SCHEMA)` twice on an
existing database is a no-op for all existing tables and indexes. ✅ IDEMPOTENT.

### "No row" means capture DISABLED

The exact code in `jarvis/core/clipboard_history.py` lines 112–116:

```python
def enabled(self) -> bool:
    """Whether capture is on. Absent means OFF, never on."""
    rows = list(self.db.query(
        "SELECT value FROM clipboard_settings WHERE key = 'enabled'"))
    return bool(rows) and rows[0]["value"] == "1"
```

And the capture gate (line 146):

```python
if not self.enabled() or self.paused():
    return {"stored": False, "reason": "capture is off"}
```

The `clipboard_settings` table schema comment also makes this explicit (database.py line 76–77):

```sql
-- Capture is OFF unless this table says otherwise. Absence of the row is the
-- default state, so a migration that does nothing leaves it off.
```

**PASS — privacy default is OFF.** An empty table (zero rows, which is the
state of a fresh install or an upgraded profile that never touched clipboard settings)
causes `enabled()` to return `False` (`bool([])` is `False`). No row → capture is
disabled. ✅

### New tables vs existing tables

The only DDL operations against **pre-existing tables** in `_migrate()` are:

- `ALTER TABLE {table} ADD COLUMN {column} {definition}` — additive only, guarded by
  `if column not in existing`. Runs for `action_logs`, `devices`, `task_steps`,
  `memories`, `messages`, `permissions`, `scheduled_jobs`, `missions`, `design_assets`,
  `coding_proposals`. No pre-existing column is dropped or modified. ✅
- `UPDATE memories SET seq = ? WHERE id = ?` — backfills a newly-added `seq` column for
  rows whose value is still 0. Only touches the new column. ✅
- `UPDATE messages SET seq = ? WHERE message_id = ?` — same, for newly-added `messages.seq`. ✅

**No `DROP TABLE`, no `DROP COLUMN`, no `ALTER TABLE` that modifies an existing column,
no `UPDATE` that rewrites a column predating this migration.** ✅

### Migration repeatability — verified by execution

Test: fresh temp profile at `$TMPDIR/v32audit.*`, schema init run twice
(second init opens the same SQLite file via a fresh `Database()` instance).

```
INIT1_OK
TABLES(57): action_logs,ai_attachments,...,clipboard_items,clipboard_settings,...
INTEGRITY1: ok
INIT2_OK
TABLES_SAME: True
INTEGRITY2: ok
HAS device_messages True
HAS device_reports True
HAS device_drops True
HAS clipboard_items True
HAS clipboard_settings True
CLIP_ROWS: 0
```

All 57 tables present after both inits. Table list identical. `PRAGMA integrity_check`
returns `ok` both times. No error on second init. `clipboard_settings` row count = 0
(capture disabled by default). ✅

**JARVIS_HOME** was set to the temp dir; the real profile (`~/.jarvis-forge`) was
never opened. ✅

---

## 4. Production Isolation

`jarvis/config.py` line 18–19:

```python
def _default_home() -> Path:
    return Path(os.path.expanduser(os.environ.get("JARVIS_HOME", "~/.jarvis-forge")))
```

Default path: `~/.jarvis-forge` (expanded to the real home directory).  
Override mechanism: `JARVIS_HOME` environment variable — if set, its value is used
verbatim after `expanduser`. The `Settings` model (line 123) uses `default_factory=_default_home`,
and the env prefix is `JARVIS_` (line 74), meaning `JARVIS_HOME` in the environment
directly overrides the `home` field.

Additionally, `jarvis/db/isolation.py` enforces that any process declaring
`JARVIS_TEST_CONTROL` (the test-harness env var) cannot open `~/.jarvis-forge`, raising
`ProfileIsolationError` before any write occurs. The isolation check is in the
`Database.__init__` constructor and cannot be bypassed by callers. ✅

---

## 5. Rollback Script (`scripts/rollback_vantage.sh`)

### (a) Moves the bundle aside rather than overwriting

Lines 83–88:
```bash
echo "=== 5. Move the current bundle aside (never delete it) ==="
if [ -d "$APP" ]; then
    ASIDE="/Applications/Vantage.app.replaced-$(date -u +%Y%m%dT%H%M%SZ)"
    mv "$APP" "$ASIDE"
    echo "  moved to: $ASIDE"
fi
```
✅ Uses `mv` to a timestamped aside path; original is preserved, never deleted.

### (b) Verifies the backup before trusting it

Lines 38–46:
```bash
echo "=== 2. Verify the rollback backup before trusting it ==="
codesign --verify --strict "$BACKUP" || die "backup signature is invalid: $BACKUP"
BK_STAMP="$(cat "$BACKUP/Contents/Resources/BUILD_PROVENANCE.txt" ... )"
BK_SHA="$(shasum -a 256 "$BACKUP/Contents/MacOS/Vantage" | awk '{print $1}')"
BK_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' ...)"
[ "$BK_ID" = "com.jarvisforge.vantage" ] || die "backup is not the Vantage app (id: $BK_ID)"
```
Plus post-restore cross-check at lines 96–98:
```bash
codesign --verify --strict "$APP" || die "restored bundle fails signature verification"
NEW_SHA="$(shasum -a 256 "$APP/Contents/MacOS/Vantage" | awk '{print $1}')"
[ "$NEW_SHA" = "$BK_SHA" ] || die "restored executable differs from the backup"
```
✅ Signature verified before install; bundle ID asserted; executable hash matched after restore.

### (c) Refuses if a port is still held

Lines 66–81:
```bash
echo "=== 4. Verify owned services stopped (ports 8765 / 8766) ==="
for port in 8765 8766; do
    if lsof -nP -iTCP:"$port" -sTCP:LISTEN > /dev/null 2>&1; then
        OWNER="$(lsof -nP -iTCP:"$port" -sTCP:LISTEN | awk 'NR==2 {print $1" pid "$2}')"
        case "$OWNER" in
            *Vantage*|*python*) echo "  stopping it"; lsof -tnP -iTCP:"$port" -sTCP:LISTEN | xargs -r kill -TERM ;;
            *) die "port $port is held by an unrelated process; refusing to continue" ;;
        esac
        sleep 2
        lsof -nP -iTCP:"$port" -sTCP:LISTEN > /dev/null 2>&1 && \
            die "port $port is still held; refusing to swap bundles under a live backend"
    fi
done
```
✅ If the port is held by an unrelated process, `die` is called immediately. If held
by Vantage/python, it attempts a graceful TERM and then re-checks — `die` if still held.
Bundle swap never proceeds under a live backend.

---

## Summary

| Check | Result |
|---|---|
| DMG sha256 matches claim | ✅ PASS |
| APK sha256 matches claim | ✅ PASS |
| Bundle stamp = 3b5e5ac / clean | ✅ PASS |
| codesign --verify --strict | ✅ PASS |
| DMG executable matches candidate bundle | ✅ PASS |
| HEAD distance from 3b5e5ac | 1 commit, docs-only |
| All CREATE TABLE uses IF NOT EXISTS | ✅ PASS |
| "No row" in clipboard_settings → capture OFF | ✅ PASS |
| No DROP/ALTER of pre-existing columns | ✅ PASS |
| Migration repeatability (double init) | ✅ PASS — no error, no dupe, integrity ok |
| Required tables present post-init | ✅ PASS (all 5 checked) |
| JARVIS_HOME overrides default | ✅ PASS |
| Default path is ~/.jarvis-forge | ✅ PASS |
| Rollback: moves aside, not overwrites | ✅ PASS |
| Rollback: verifies backup before trusting | ✅ PASS |
| Rollback: refuses if port still held | ✅ PASS |

### Release-blocking risks

**None identified.** The candidate is clean on every audited dimension.

One advisory note (not blocking): `macos/Vantage/Vantage.app` carries a stale dev
build from revision 6c84551/dirty. This is not in the release pipeline, but it could
confuse a future auditor who finds it without reading the provenance stamp. Consider
removing or gitignoring built `.app` bundles from the SPM source tree.

