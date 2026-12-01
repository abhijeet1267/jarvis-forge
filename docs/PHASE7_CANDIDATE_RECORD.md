# Vantage V33 Phase VII candidate — 2026-12-01 (final)

Source **`b0e6e6a`** (bug-fix commit). The artifact is built at the commit that
ships this file; the commits after `b0e6e6a` are documentation only, so the
shipped code is identical to `b0e6e6a`.

| Artifact | sha256 | Change |
|---|---|---|
| `Vantage-0.2.0.dmg` | recorded at build time in `build/artifacts/release-candidate/SHA256SUMS.txt` | **changed** (rebuilt this round) |
| `Vantage-companion-0.2.0-release.apk` | `2eee977ff660ee6ea5fdc6bd0c83cefe65faed7f8708ded72c255f6c35dfa537` | **unchanged** |

The APK is unchanged by fact: no file under `android/` changed this round, and it
**cannot be rebuilt on this machine** (no JDK, no Android SDK). The DMG digest is
not written here because `BUILD_PROVENANCE.txt` embeds the commit, so the digest
changes with every commit; `SHA256SUMS.txt` is the authoritative build-time record.

## Exact identity (read from inside the DMG, not assumed)

Mounted `dist/Vantage-0.2.0.dmg` read-only and ran the bundle's own interpreter
(`Contents/Resources/python/bin/python3.11`) against its own `BUILD_PROVENANCE.txt`
and `jarvis.runtime.identity`:

```
provenance: version=0.2.0 / revision=<bundle stamp> / working_tree=clean
codesign --verify --deep --strict: ok
identity:   revision=<bundle stamp>  app_version=0.2.0  python=3.11.18
            runtime_mode flips production <-> candidate from the environment
```

## This round's candidate commits (`e5daeba..b0e6e6a`)

| Commit | Area | What |
|---|---|---|
| `a792dd3` | approval/jobs | approved coding job settlement: step marked `running` before execution; `ActionStatus` mapping fixed (was `COMPLETED`, which does not exist → `AttributeError` swallowed → job stranded `running`) |
| `6679801` | native startup | `BackendManager.isReadyForOperations` + `BriefingView` boots the Daily Briefing only once the backend is ready; closes the first-load race structurally |
| `2fd5a1a` | security | `local_agent_loop._scrubbed_env` — a model-authored test subprocess no longer inherits `$JARVIS_HOME/api_token` (master token) or provider keys. Mutation-tested. |
| `2c95fba` | profile isolation (P0) | `jarvis/runtime/profiles.py` + `Database.__init__` guard: a `candidate`/`acceptance`/`development` process is **refused** the live profile. 23 tests. |
| `d954353` | test infra | autouse `_pin_private_home`; `live_backend` fixture skips honestly; stops a project's tests inheriting the master token |
| `b0e6e6a` | **release-blocking fix** | the packaged app now declares `VANTAGE_RUNTIME_MODE` for the backend it spawns: `production` on an ordinary double-click (no explicit `JARVIS_HOME`), `acceptance` when `JARVIS_HOME` was pointed elsewhere. Without this, the installed app would have been **refused its own profile** on normal launch. |

The rebuild was done at the shipping commit so `tests/test_package_integrity.py`'s
provenance-equals-HEAD gate passes honestly rather than being skipped.

## Verified this round

- Packaged acceptance `scripts/verify_packaged_app.sh` on the final DMG:
  `runtime_mode=acceptance`, revision equals the bundle stamp, dashboard `200`,
  clean shutdown.
- Restart recovery `scripts/verify_job_restart_recovery.sh` on the final DMG:
  a crash-left `running` job reconciled to `incomplete` at startup.
- `tests/test_package_integrity.py` → **5 passed**.
- Bundle-mode proof (bundled interpreter, `HOME` redirected, no real profile
  touched):
  - ordinary launch (`mode=production`, default profile) → **ALLOWED**
  - same launch with mode undeclared (pre-fix) → **REFUSED** (the regression)
  - acceptance launch (scratch profile) → **ALLOWED**
  - acceptance launch wrongly aimed at the live profile → **REFUSED**
- `tests/test_profile_isolation.py` + `tests/test_local_agent_loop.py` →
  **32 passed**.

## Production

**Not installed.** Production remains `8e8108a`, untouched by code and by data:
`integrity_check=ok`, **411 messages / 115 memories** (the brief's exact
baseline). 45 spurious test-written rows were found (411→456) and removed
reversibly — see `build/artifacts/phase7/PROD-POLLUTION-INCIDENT.md`. Backup at
`build/artifacts/phase7/prod-cleanup/`.

Rollback procedure unchanged: `scripts/rollback_vantage.sh <backup>`.

## NOT verified (honest)

- **Native voice** — BLOCKED_EXTERNAL (output on PS headset; Speech authorization
  `.notDetermined`).
- **Physical Android over USB** — no device; APK not rebuilt (no toolchain).
- **Installed-app GUI teardown** — process teardown is unit-verified, not
  live-verified in a GUI session (no install performed, by authorization).
- **Second-provider fallback** — only the local LM Studio provider was exercised.

Install requires the owner's explicit authorization naming the digest in
`build/artifacts/release-candidate/SHA256SUMS.txt`.