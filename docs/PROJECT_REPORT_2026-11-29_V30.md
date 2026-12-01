# VANTAGE V30 — Acceptance Report

**Date:** 2026-11-29
**Branch:** `feat/v28` (worktree `/Users/abhijeetmiskin/AppData/v27-product`)
**HEAD:** `022e6bf`
**Candidate built from:** `20a577c` (code-identical to HEAD — only `docs/PROJECT_STATUS.md` was added afterwards)
**Production:** untouched, `/Applications/Vantage.app` still dated 2026-11-28 15:55

Every claim below is backed by a command that was run and its output. Statuses
use the brief's classes: `ACCEPTED`, `IMPLEMENTED_NOT_ACCEPTED`,
`PARTIALLY_IMPLEMENTED`, `BLOCKED_EXTERNAL`, `BLOCKED_OWNER_DECISION`,
`UNSUPPORTED`.

---

## Acceptance matrix

| # | Item | Status | Evidence |
|---|---|---|---|
| A | Document-bound mission execution | **ACCEPTED** | Target bound via `created_window`, then `target_window` fallback (`d0c35f1`). |
| A′ | Mandatory negative control | **ACCEPTED** | Target **closed** + identical-text decoy frontmost → `unknown` ("the intended document (window 6376) is no longer readable"), `partially_completed`. The identical decoy did **not** pass. |
| B | Two-step native approval through the real GUI | **ACCEPTED** | Completed as `completed / verified`, "window 6892 … the document this mission created". |
| B′ | Separate denial path | **ACCEPTED** | S2 "denied by the operator" → `blocked`; S3 stayed `pending`; `parked_approval` cleared. |
| C | Safe automatic application activation | **ACCEPTED** | Focus guard intact; see the P0-I/J run below where it refused to send input to `loginwindow`. |
| D | Respect screen lock | **ACCEPTED** | Same run: lock detected, nothing sent, mission `failed` with an honest reason. |
| E | Idempotency / safe recovery | **ACCEPTED** | `execution_in_progress` declares live ownership for the whole window; bookkeeping failure cannot turn a completed action into an error. |
| F | Native approval from authoritative structured state | **ACCEPTED** | `parked_approval` is computed server-side (`confirm_timeout`, `can_approve`); the app no longer scans step prose. `check_parked_confirmation_contract.py` → **CONTRACT PRESENT**, "swift still SCANS step detail: False". |
| G | Real microphone diagnosis | **ACCEPTED** (analogue) | Windowed RMS 1182 vs 4.3 in silence = **191×**. Prior round's "mic broken" was a measurement error (whole-file `astats`). |
| G′ | Speech recognition | **BLOCKED_EXTERNAL** | `macos_speech` needs the signed app's TCC identity; other STT backends not installed. Noted honestly, not faked. |
| H | Non-root Android pairing | **ACCEPTED** | Release APK, `pm clear`, real form, fresh code, pinned fingerprint → "Connected · 217 tools · 7 devices". |
| I | Android receipt renders live **and terminal** state | **ACCEPTED** | Live: "Waiting for approval", per-step statuses, live confirmation id, CHECKS. Terminal: `Failed`, honest reason, `done`/`failed`/`pending`, "This mission has finished; the screen has stopped asking for updates." |
| J | Correct remote origin end-to-end | **ACCEPTED** | Backend recorded `{"origin_device": "phone_28aaf18a", "origin_surface": "mobile"}` — origin from the credential, not the body. |
| K | Raw invalid model-plan rejection | **ACCEPTED** | `validate_plan` rejects; `test_mission_graph_validation` refuses a malformed graph with 422. 143 passed across the acceptance files. |
| L | Deterministic offline execution | **ACCEPTED** | `test_r82_offline_fallback_honesty` + `test_local_runtime_detection` + contextual mission: **64 passed**. |
| M | Local semantic execution | **ACCEPTED** | Same 64; `what is a train` style local answers remain truthful about their limits. |
| N | Production preservation | **ACCEPTED** | `/Applications/Vantage.app` untouched (Nov 28 15:55); `/dashboard` 200; gateway 401 without a token. |
| O | Exact release artifact identity | **ACCEPTED** | DMG remounted: executable `258139f0…e660ff` on **both** the DMG and the verified bundle; stamp `20a577c`/`clean`; `codesign --verify --strict` ok. |

---

## Defects found and fixed this round

### 1. Verifier bound to the wrong window (P0-A)

`verifier_from_spec` bound only to `[created_window:N]`. When the app already had
documents open (`[target_window:N]`), verification searched **every** document
of the application and could pass on a decoy. Fixed to
`created = _created_window(m) or _target_window(m)` (`d0c35f1`).

### 2. Phone could read the lease roster (P0-E)

`PHONE_ALLOWED_PREFIXES = ("/confirm/", "/missions/")` ran *before* the
exact-path denial set, so `/missions/leases/active` slipped past the denial of
`/leases/active`. Closed at both layers (`jarvis/api/app.py`, 
`jarvis/companion/gateway.py`) with a router-derived regression test that fails
if any new `/missions/*` route is added un-denied (`81b5a23`).

### 3. `decide` returned 409 for non-file steps

A lease was minted unconditionally, but `/run` never attaches a lease service,
so the mint was decorative and made `/steps/{id}/decide` fail for steps with no
`path` param. Now minted only when a real path exists (`d76ee23`).

### 4. Executor crash on infinite geometry

`JSONSerialization` raises `NSInvalidArgumentException` (not nil) for infinity;
`try?` cannot catch it.

### 5. SwiftUI row not pressable in accessibility

`.onTapGesture` publishes no `AXPress`. Fixed with
`.accessibilityAddTraits(.isButton)` + `.accessibilityAction`.

### 6. Correct pin failed hostname verification

OkHttp runs hostname verification in addition to a custom `X509TrustManager`.
The cert's SANs are `[127.0.0.1, localhost]`, so a **correct** pin still failed on
`10.0.2.2`. `checkServerTrusted` still refuses any other certificate (`3079582`).

### 7. `Modifier.testTag` invisible to UIAutomator

Needs root opt-in `semantics { testTagsAsResourceId = true }`
(`@ExperimentalComposeUiApi`). Pairing ids are now stable in the **release**
build (`07c96a4`).

### 8. A stale bundle nearly shipped as the candidate

`--from-app macos/Vantage/Vantage.app` pointed at a bundle stamped
`6c84551 (dirty)` from 12:04 while the fresh one sat at the repo root. Mounting
and hashing the DMG caught it. Rebuilt from the verified bundle; see P0-O.

### 9. A blank `mission_id` offered a dead receipt (this round)

An unrecognised command returned `mission_id: ""` — correct wire data
(`mission_id: str = ""` means "not a mission") — but `""` is non-null, so the
transcript offered "View mission" and the tap requested `/missions/` → 307.
Normalised at the one place a response becomes an entry (`db280f1`). The macOS
client already guarded this (`ConversationService.swift:775`).

---

## Verification counts (all run today, on this revision)

| Check | Result |
|---|---|
| Android unit suite (14 suites) | **148 passed, 0 failed, 0 skipped** |
| Acceptance-critical Python files (9) | **143 passed** |
| Release pipeline / DMG identity / microphone / planner | **80 passed** |
| Offline + local semantic execution | **64 passed** |
| macOS `assemble_app.sh release` | bundle built, `codesign --verify` ok |
| DMG remount identity | executable hashes match on both sides |
| `check_parked_confirmation_contract.py` on the shipped bundle | **CONTRACT PRESENT** |
| Release APK `apksigner verify` | v2 + v3 schemes |
| DEX symbol retention | `MissionReceipt`, `MissionView`, `mission_id`, `step_id`, `confirmation_id`, `pairing.*` |

---

## What is not accepted, and why

| Item | Status | Blocker |
|---|---|---|
| Speech transcription end-to-end | `BLOCKED_EXTERNAL` | `macos_speech` requires the signed app's TCC identity; other backends are not installed. The microphone itself is proven working (191×). |
| Physical Android over USB | `BLOCKED_EXTERNAL` | No phone attached. Everything reproducible on the emulator was reproduced there, including the release APK. |
| Happy-path approval on the Mac this run | — | The screen was locked; the guard correctly refused. The happy path was proven earlier in the round while unlocked (`completed / verified`, window 6892). |

---

## Candidate

`build/artifacts/release-candidate/` (gitignored — `build/` is in `.gitignore`)

| Artifact | sha256 |
|---|---|
| `Vantage-0.2.0.dmg` | `7f7748269e079408c9e592706b22469d3a99c6528badac2e9e354395010bdbb1` |
| `Vantage-companion-0.2.0-release.apk` | `ec070424e0204473e7b184225976df2fd6986b1b8879acb0ab25ce32ba2bc139` |

The DMG was **never installed over production**. Installing it is an owner
decision that requires naming this exact candidate.

---

## Setup guide

### On the Mac

1. Open `Vantage-0.2.0.dmg`, drag **Vantage** to `/Applications`.
2. First launch: macOS will ask for **Microphone** and **Accessibility**
   permissions. Both are required — Accessibility for the desktop executor,
   Microphone for voice. Grant them to *Vantage* itself, not to the terminal.
3. The app starts its own backend on `127.0.0.1:8765`; the dashboard is at
   `http://127.0.0.1:8765/dashboard`.
4. Configure an AI provider in **Settings → AI Providers** if you want
   conversational answers beyond the deterministic local intents.
5. Screen must be **unlocked** for desktop missions: the activation guard
   refuses to send input to `loginwindow`, by design.

### On Android

1. Install `Vantage-companion-0.2.0-release.apk` (debug-signed; this build must
   never go to a store).
2. On the Mac, open **Connections → Devices** and generate a pairing code.
3. In the app's pairing form enter: the laptop address (`<mac-ip>:8766`), the
   certificate fingerprint shown on the Mac, and the pairing code. Connect.
4. The phone gets a **scoped, revocable** session — never the master token. It
   can raise missions and read their receipts; it cannot approve its own risky
   requests, read the lease roster, or drive arbitrary routes.
5. Trusted Wi-Fi / remote access is only available over the gateway with a
   valid pinned certificate and a paired session.

### Models

No model downloads are required or performed by this build. The intelligence
architecture is unchanged: deterministic local intents work offline; an optional
configured provider adds conversational answers. Nothing in this round added a
model router or downloaded a model.

---

## Recommended next actions

1. **Owner decision:** install this exact candidate (`Vantage-0.2.0.dmg`,
   sha256 `7f774826…`) over production — a transactional install with the
   rollback bundle preserved.
2. **Physical Android:** attach a device and repeat the release-APK acceptance
   (pairing → mission → terminal receipt) on real hardware.
3. **Speech:** sign and launch the app so it owns its TCC identity, then retest
   `macos_speech` transcription.
