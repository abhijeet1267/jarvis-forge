# V32.2 Release Audit

## Digest verification

Both digests match the SHA256SUMS.txt reference:
- `Vantage-0.2.0.dmg` → `f37819008bea71cc0961c4097adbf1c78b28d588f8c46e584429ea2f8197304e` ✓
- `Vantage-companion-0.2.0-release.apk` → `4b0beef6a9f7bd0fde59d62d4d66c1aac67c1ccf3543416ed057a8d3e6dae9d5` ✓

## DMG vs bundle hash comparison

DMG packed executable hash: `cffcddda812694feeadbce51f0be49fdd753ca919278e7eb6091d8efff37eb97`
Packaged bundle executable hash: `cffcddda812694feeadbce51f0be49fdd753ca919278e7eb6091d8efff37eb97`
→ **Match**: the DMG executable and the app bundle executable are byte-identical.

## Stale-bundle finding

`macos/Vantage/Vantage.app/Contents/MacOS/Vantage` hash: `48ff6cda19cde50bf48b012eaa38232232ee4f4ddf4129a76fe45d7d6662708b`
This differs from the DMG hash `cffcddda812694feeadbce51f0be49fdd753ca919278e7eb6091d8efff37eb97` and carries provenance `revision=6c84551 working_tree=dirty`.

→ **CONFIRMED STALE**: the macOS bundle is a leftover dev build (6c84551/dirty) that must not be included in packaging. A previous auditor identified it as stale; it remains true.

## Migration safety

- **Schema init is idempotent**: `SCHEMA` uses only `CREATE TABLE IF NOT EXISTS` and `_migrate()` adds columns via `ALTER TABLE ADD COLUMN` guarded by `PRAGMA table_info` existence checks. No `ALTER/DROP` against pre-existing tables is performed without verification.
- **Clipboard defaults OFF**: In `jarvis/core/clipboard_history.py:116`, `enabled()` returns `bool(rows) and rows[0]["value"] == "1"` — absence of the row is `False`, meaning capture is off by default. Verified on a fresh isolated `JARVIS_HOME` temp dir: two invocations both report `enabled()` = `False`, `clipboard_settings` table has no row, and `capture_if_changed` returns `{"stored": False, "reason": "capture is off"}`. Both runs pass `PRAGMA integrity_check` ok and all required tables exist.
- **Repeatability**: Running `.venv/bin/python -c "from jarvis.db.database import get_db; get_db()"` twice in a row over the same copy produces identical results: integrity ok, all tables present, clipboard defaults off.

## Production isolation

`jarvis/config.py:34`: default home is `Path(os.environ.get("JARVIS_HOME") or Path.home() / ".jarvis-forge").expanduser()`. Environment `JARVIS_HOME` overrides it, fully expanded.

## Rollback safety

`scripts/rollback_vantage.sh`:
- Moves the current bundle aside rather than deleting it (line 85)
- Verifies the backup's codesign and bundle id before trusting it (line 39‑46)
- Refuses if ports 8765/8766 are held by an unrelated process (line 71‑77)

## Git state at audit start

- Tree at audit: detached HEAD at `cfa935a` (candidate)
- Tree before audit: `feat/v28`, `5f6b9ee` (committed)
- Working tree: clean tracked tree, plus untracked `android/0` and `docs/PROJECT_REPORT_2026-11-21.md`

## Summary

- Both digests: PASS
- DMG-vs-bundle hash: PASS
- Stale-bundle: CONFIRMED stale at `macos/Vantage/Vantage.app/Contents/MacOS/Vantage` (revision 6c84551/dirty, hash 48ff6cda...)
- Schema init idempotent: PASS
- Clipboard defaults OFF: PASS (quoted line `jarvis/core/clipboard_history.py:116`)
- Rollback script sound: PASS (moves aside, verifies, refuses port held)

Nothing blocks the release.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
