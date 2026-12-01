# V27 Acceptance Report

**Date:** 2026-11-21
**Branch:** `feat/v27-product` (worktree `/Users/abhijeetmiskin/AppData/v27-product`)
**Candidate:** `macos/Vantage/Vantage.app` — 107 MB, ad-hoc signed, `codesign --verify --strict` exit 0

Every claim below is tagged **GUI-VERIFIED** (observed in a captured window),
**RUNTIME-VERIFIED** (an actual process answered), or **NOT VERIFIED**.

## Installed build

**GUI-VERIFIED, after the user authorised the install.** The previous app was
backed up to `~/Vantage-backups/Vantage-20261121-112515.app` (18 MB), then the
staging-free candidate was installed to `/Applications/Vantage.app` (25 MB,
`codesign --verify --strict` → *valid on disk*, `satisfies its Designated
Requirement`; `com.jarvisforge.vantage` 0.2.0).

What was installed is the **`.app` bundle directly, not a DMG**. The user asked
for a DMG; producing a disk image was not done, and this report does not claim
it was.

The bundle carries **no staged backend** (`Contents/Resources/` is empty, no
`run.py`, no `python_path.txt`). That is deliberate: a bundle with a staged
`run.py` makes itself `source_root` and then disagrees with the checkout whose
backend is already listening. Staging-free, the app resolves the checkout,
probes `:8765`, finds `state: ours` and attaches.

Launched from `/Applications` (PID 59237), **GUI-VERIFIED** against the live
production backend:

| Check | Result |
|---|---|
| Backend pill / footer | **Running** · **Backend connected** |
| Home data | 200 tools · Provider: 9router · real attention item *"Workflow failed: verify /tasks detail contract"* · 5 Devices · 1/7 AI Providers |
| Spawned a backend? | **No** — `pgrep -P 59237` empty; it attached |
| Production backend | **PID 8809 unchanged**, still bound `127.0.0.1:8765` |
| `/health/identity` | `pid 8809`, `branch main`, `source_root /Users/abhijeetmiskin/AppData/Vantage`, `stale false` |
| `backend_lifecycle.py status` | `state: ours`, `pid 8809`, `safe_to_restart: true` |
| Real `~/.jarvis-forge/` | no `attention_acks.json` created there (isolation held) |

![Installed build against the live backend](screenshots/v27_installed_live.png)

**Not verified on the installed copy:** that a killed live backend can be
restarted from it. `safe_to_restart` is `true` and the recovery path was
GUI-VERIFIED on the working candidate, but the installed copy was deliberately
not exercised by killing PID 8809 — that is the user's live backend, and the
campaign forbids taking it down for a test. The installer is also unsigned for
distribution (ad-hoc), so Gatekeeper on another Mac would need an override.

## Environment protection

| Resource | State |
|---|---|
| `/Applications/Vantage.app` | replaced with the working candidate 2026-11-21, on the user's explicit *yes*; prior app preserved at `~/Vantage-backups/Vantage-20261121-112515.app` |
| Production backend `:8765` | PID **8809 unchanged** across every test |
| `~/.jarvis-forge/` | no `attention_acks.json` was ever created there |
| Canonical `main` | untouched; all work in `v27-product` |

The candidate was launched with `JARVIS_HOME`, `JARVIS_BACKEND_PORT`,
`JARVIS_LIFECYCLE_PORT` and `VANTAGE_SUPPORT_DIR` all pointed at disposable
paths. Its spawn path clears the inherited `JARVIS_GUARDIAN_PID`, so it cannot
arm a watchdog against a process it does not own.

## What the campaign found

The installed app the user runs is a **Nov 15 binary containing none of the v26
work**. The candidate visibly contains Voice Operator, Mission Control,
Approvals, Outcome Assurance, Desktop Operator, Attention Center, Workspaces,
Reality HUD and Control Tower. That gap, not a missing feature, is the reason
the product has felt incomplete.

## Scenario results

### A — Visible integration · **GUI-VERIFIED**

Home, with the candidate connected to its own bundled backend:

![Home](screenshots/v27_home.png)

- Backend pill **"Running"**, footer **"Backend connected"**
- **5 Devices**, **1/7 AI Providers**, 0 pending approvals, 0 active tasks
- Provider list renders (OpenAI, Google Gemini, Groq, 9Router)
- `/health/identity` reports `source_root` = the bundle's own Resources, so the
  "different folder" verdict correctly does not fire

Six Scenario-A screens exist and every one is wired in `ContentView`:

| Screen | Route | Endpoint probe |
|---|---|---|
| Voice Operator | `.voiceOperator` | `/voice/status` 200 · `/voice/transcribe` 405 (POST-only, correct) |
| Mission Control | `.missions` | `/missions?limit=50` 200 |
| Approvals | `.approvals` | `/confirmations` 200 |
| Outcome Assurance | `.assurance` | `/assurance` 200 |
| Desktop Operator | `.desktopOperator` | `/desktop` 200, honestly reports `permission_required` |
| Attention Center | `.attentionCenter` | `/attention` 200, `/attention/ack` 200, `/attention/unack` 200 |

Only Home and Voice Operator were **captured** on screen; the other four were
verified by reading their navigation wiring and probing their routes, not by
navigating to them. Navigating requires an Accessibility grant for the calling
process, which the campaign rules forbid changing.

### B — Contextual mission · **NOT VERIFIED.** No mission was created or run.

### C — Approval safety · **PARTIALLY VERIFIED.** `/attention/ack` rejects a
malformed key with **422** and its message; the ack/unack cycle does not mutate
the underlying source. A real approval was never raised and resolved.

### D — Failure recovery · **GUI-VERIFIED, and this is where the real defects were**

Killing the isolated backend surfaced **three separate bugs**, each fixed and
re-verified:

1. **No recovery affordance.** `lifecycleState` was read once at launch
   (`ContentView:86`), so after a crash `recoveryTitle` was stale and the footer
   said the backend had died while offering no way to restart it.
   → Re-read on every state change (`ContentView.swift`).

2. **Recovery used the wrong interpreter.** `BackendLifecycle.resolvePython`
   had no bundle candidate and fell through to `/usr/bin/python3`, which cannot
   import fastapi.
   → Honour the bundle's recorded `python_path.txt` (`BackendLifecycle.swift`).

3. **The lifecycle script could never start a bundled backend.**
   `spawn_command` hardcoded `<repo>/.venv/bin/python`, which a bundle does not
   have, so every start failed with *No such file or directory*.
   → `backend_interpreter()` / `backend_env()` in `scripts/backend_lifecycle.py`.

Full cycle after the fixes, **GUI-VERIFIED**: kill backend → *"The backend
exited (15)"* + **Start Backend** → press → new PID → **"Backend connected"**
and the button disappears (`screenshots/v27_recovered.png`).

### E — Identity lifecycle · **RUNTIME-VERIFIED.** `/health/identity` returns
`service`, `pid`, `source_root`, `branch`, `stale: false` matching the bundle.

### F — Attention workflow · **RUNTIME-VERIFIED.** 6/6 tests pass; validation,
ack and unack all behave correctly against the isolated backend.

### G — Native usability · **GUI-VERIFIED.** The Voice Operator screen states
honestly *"No AI provider — typed commands and tool actions still run"*, with a
disabled Send and silent replies. No AI provider is configured in the throwaway
profile, which is the accurate lesson.

### Cold-launch defect found and fixed

`.task { await loadAll() }` fired once while the backend was still starting, so
a cold launch permanently showed *"Could not read attention, devices, pending
approvals…"* next to a green **Running** pill. Nothing reloaded on recovery.
→ Reload when the connection becomes usable (`HomeView.swift`). Verified after
the fix: no banner, real figures.

## Tests run

| Command | Result |
|---|---|
| `pytest tests/test_attention_acks.py` | **6 passed** |
| `pytest tests/test_backend_lifecycle.py` | **45 passed** |
| `IntegrationHarness/run_lifecycle_check.sh` | **exit 0**, both phases passed |

## Not verified — stated plainly

- Scenarios **B** (contextual mission) and most of **C** (approval safety) were
  not exercised end to end.
- **Four of the six Scenario-A screens** were not opened on screen.
- No AI provider is configured, so **no conversation or mission actually ran**.
- The Android companion, packaging for another Mac, and CI were not exercised.
- `android/` remains untracked by git, as before.

## Worker count

**5 of 16** assigned workers actually executed. The remaining twelve
assignments were **not** run. This report does not claim otherwise.

## Changes in the worktree (uncommitted)

Modified: `.github/workflows/ci.yml`, `jarvis/api/app.py`,
`IntegrationHarness/run_lifecycle_check.sh`, `BackendLifecycle.swift`,
`BackendManager.swift`, `ContentView.swift`, `HomeView.swift`,
`assemble_app.sh`, `scripts/backend_lifecycle.py`
Added: `jarvis/core/attention_acks.py`, `AttentionCenterView.swift`,
`tests/test_attention_acks.py`