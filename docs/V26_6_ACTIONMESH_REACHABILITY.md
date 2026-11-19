# ActionMesh overlap — reachability audit (V26.6)

**Date:** 2026-11-19
**Method:** read every claimed surface in source; run its tests; then ask the
question the prior audit did not: *can a user actually reach it?*

The prior classification ("all five epics are DUPLICATE — already present") is
directionally right and **overstates three of them**. Test counts below are from
this campaign's runs, not quoted from earlier reports.

## The five epics

| Epic | Exists | Wired | Tests | Reachable by a user | Verdict |
|---|---|---|---|---|---|
| Workflow learning | `intelligence_routes.py:181` → `core/recorder.py:585` | yes, auth-required; `derive()` does real work | `test_recorder.py` **56 passed** | **yes** — `AutomationStudioView` records, drafts, saves and runs | **GENUINE** |
| Goal Contracts | `core/goalguard.py` (565 L) | routes exist; real file-backed store | `test_goalguard.py` **23 passed** | **partial** — the app lists goals and ticks, but **nothing creates one** | **CORE GENUINE, UNREACHABLE HALF** |
| ParallelWorld preview | `files_routes.py:21` → `core/parallelworld.py` (583 L) | yes; hash re-check, symlink refusal, journal | `test_parallelworld.py` **29** + `test_missions_api.py` **37** | preview/apply **yes**; **`/files/undo` has no caller** | **PREVIEW/APPLY GENUINE; UNDO ORPHANED** |
| ProofLens / receipts | `missions_routes.py:337` (`/receipt`), `:607` (`/proof`) → `core/proofgraph.py` | yes | `test_proofgraph.py` **9**, core-level only | `/proof` **yes**; **`/receipt` has no caller anywhere** | **PROOF GENUINE; RECEIPT ORPHANED** |
| Provider routing | `gateway/provider_categories.py:36` (`CATEGORIES`, 7 tabs) | routes + Keychain + real checks | `test_provider_categories.py` **31** | **only the `text` tab feeds anything** | **TEXT GENUINE; SIX TABS ARE A FAÇADE** |

## The three orphaned surfaces — verified by grep, not by reading a route

1. **`POST /missions/{id}/receipt`** — zero callers across `macos/`, `dashboard/`,
   `android/`, `installers/`. The route is defined and never invoked. Verified:
   `grep -rn "receipt" --include=*.swift --include=*.js --include=*.html
   --include=*.kt macos/ dashboard/ android/` returns nothing.
2. **`POST /files/undo`** — no client calls it, and `FileApplyResult`
   (`APIModels.swift:2031`) omits the `journal` field the route requires, so the
   client could not supply its mandatory input even if it tried. The reachable
   "undo" in the app is a different mechanism (`undo_routes.py`).
3. **Goal creation** — `GoalGuardView.swift:147,160` GETs the list and POSTs
   `/tick`; nothing POSTs a goal, and **nothing schedules
   `run_due_observations`**. The screen reviews monitoring that cannot be turned
   on. Verified: `grep -rn "intelligence/goals" macos/Vantage/Sources/` shows only
   the list and the tick.

This is the same failure mode this project has been burned by before: a module
with passing tests that no user can reach. A passing test proves a function; it
does not prove a user can get to it.

## Epic 5, precisely

`set_category` never writes routing assignments — `provider_categories.py`
contains no reference to `routing`, `set_assignment` or `ai_selection`. Media
routing (`gateway/routing.py`) reads `ai_selection.json`, and `routing.route` has
exactly one production caller: its own test endpoint. No tool, agent, voice path
or mission step invokes it. Voice TTS/STT and vision read `Settings`, not the
category store. Image generation has no tool or route at all.

So a saved Image/Speech/Vision/Video/Documents config is exercised only by its
own **Test** button. The screen is real; the routing it configures is not
connected to anything.

## HTTP-level coverage

Of the five epics, **only ParallelWorld preview/apply has route-level tests**.
No TestClient test hits `/intelligence/recordings/*`, `/intelligence/goals*`,
`/missions/{id}/proof`, `/missions/{id}/receipt`, `/ai/provider-categories*` or
`/files/undo`. The routes are thin wrappers over well-tested cores, so this is a
coverage gap rather than a known break — but "the route works" is inferred, not
proven.

## Is anything genuinely missing?

**No epic-level capability is absent.** The two gaps an earlier audit named are
now implemented, wired and tested: contextual entity resolution
(`voice/entities.py`, `voice/resolve.py`, behind the flag) and mission-failure
diagnosis (`core/mission_diagnosis.py`, registered as `explain_last_failure`).
Combined: **63 passed**.

The defects here are wiring and reachability, not absent capability. Building a
sixth engine would add to the problem, not fix it.

## What this changes

- `docs/ACTIONMESH_OVERLAP_AUDIT.md` should not be read as proof of end-to-end
  functionality for the GoalGuard, receipt or provider-tab rows.
- The honest status for those three is **IMPLEMENTED_UNREACHABLE**, not
  VERIFIED.