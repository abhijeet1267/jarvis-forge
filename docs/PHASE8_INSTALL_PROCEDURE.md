# Controlled installation procedure — Phase VIII candidate

**This is a prepared plan. It has NOT been executed.** Production installation
requires the owner's explicit authorization identifying the exact artifact
digest below. This document does not itself confer that authorization.

## The candidate

| Field | Value |
|---|---|
| Source revision | `4d165f43b746c71fe85e11e4ff05b76c6bd0490f` |
| Artifact | `dist/Vantage-0.2.0.dmg` |
| Full SHA-256 | `1783bd81372b0c27884c41b7fc33a9e766d04a7268b82ce9406fbc349553a473` |
| Manifest | `build/artifacts/release-candidate/RELEASE_MANIFEST.json` |
| Installed (current) | `8e8108a`, ad-hoc signed, `com.jarvisforge.vantage` |

Signature is **local/ad-hoc** (`Signature=adhoc`, no TeamIdentifier). It is
**not** Developer ID signed and **not** notarized. First launch on the same Mac
is unaffected; on another Mac Gatekeeper would require an explicit open. Do not
claim notarization.

## Preconditions (owner-gated)

1. Owner approves installing exactly the digest above.
2. Verify no active production missions that must not be interrupted:
   inspect `~/.jarvis-forge/jarvis.db` (read-only) for `running` task rows.
3. Owner authorizes stopping the running production backend/app for the swap.
4. A verified protected backup exists (the installer makes one automatically, but
   confirm disk space and capture its path).

## Steps

1. **Verify the artifact.**
   ```
   shasum -a 256 dist/Vantage-0.2.0.dmg    # must equal 1783bd81…a473
   codesign --verify --strict Vantage.app
   cat Vantage.app/Contents/Resources/BUILD_PROVENANCE.txt   # revision=4d165f4
   ```
2. **Inspect active production work** (read-only):
   ```
   sqlite3 -readonly ~/.jarvis-forge/jarvis.db \
     "select job_id,status from tasks where status in ('running','pending');"
   ```
   Confirm with the owner before interrupting anything `running`.
3. **Stop the production app** (quit Vantage; confirm its backend exits — the app
   teardown is quit-only, so quitting the app stops the backend+gateway).
4. **Install transactionally** (the script backs up first, stages, verifies, swaps):
   ```
   ./installers/macos/install_app.sh       # copies a timestamped /Applications backup first
   ```
5. **Launch through the validated identity.** Open the installed app normally.
   Its backend must declare `VANTAGE_RUNTIME_MODE=production` (the app sets this
   when no explicit `JARVIS_HOME`); confirm `/health/identity` reports
   `runtime_mode: production`, `revision: 4d165f4`, and `profile` = `~/.jarvis-forge`.
6. **Verify database integrity and migration** (read-only):
   ```
   sqlite3 -readonly ~/.jarvis-forge/jarvis.db "pragma integrity_check;"   # ok
   ```
   Migration is add-only; expected schema changes apply on first open. Confirm
   message/memory counts are preserved (411 / 115 baseline).
7. **Focused smoke acceptance**: Daily Briefing loads without manual refresh;
   a text request round-trips; the profile guard allows production (it is now
   production, so it must not refuse).

## Rollback

The installer writes `/Applications/Vantage.app.backup-<timestamp>`. To revert:
```
scripts/rollback_vantage.sh /Applications/Vantage.app.backup-<timestamp> --yes
```
The rollback script verifies the backup's signature and bundle identity before
restoring. A backup does not authorize deletion or restoration of data — only
the app bundle is swapped; the profile is untouched by install and rollback.

## What is NOT covered by this procedure

- The candidate is **not** a migration of production data. If the schema is
  incompatible with `8e8108a`, rolling back the *app* will not downgrade a newer
  database; document the required data procedure separately before install.
- This campaign did not exercise a production-schema migration (R19 PARTIAL).
- Voice/Android are independent of this install.
