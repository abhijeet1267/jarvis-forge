# V26.5 backlog inventory — measured, not assumed

**Date:** 2026-11-19
**Integration branch:** `fix/v26-integrated-identity`, worktree `/Users/abhijeetmiskin/AppData/v26-integrated`
**Base:** `feature/v26-voice-operator-actionmesh` @ `a7d4226` merged with `main` @ `22a1091`
**Protected:** main, `/Applications/Vantage.app`, `~/.jarvis-forge`, ActionMesh — untouched.

Classification follows the campaign's vocabulary: VERIFIED / IMPLEMENTED_UNVERIFIED /
PARTIALLY_IMPLEMENTED / BROKEN / MISSING / DUPLICATE / EXTERNALLY_BLOCKED / FUTURE_SCOPE.

---

## 0. The checkpoint the campaign assumed is stale — and one claim in the last report was wrong

The campaign says main is at `13aea83` with 15 modified files and V26 is at 26 commits.
Measured now:

| Fact | Campaign's assumption | Measured |
|---|---|---|
| `main` HEAD | `13aea83` | **`22a1091`** — one commit landed since |
| main working tree | 15 modified | 15 modified (unchanged, untouched) |
| V26 commits ahead of `13aea83` | 26 | **26** (correct) |
| V26 tree clean | yes | **yes** |

`main`'s new commit `22a1091` — *"Mission-owned confirmations cannot be spent through
the generic hub"* — fixes exactly the defect that `V26_4_REPORT.md` §7 attributed to
"a test-side fix that exists only, uncommitted, in the user's working tree."

**That explanation was wrong.** Measured:

```
main @ 22a1091, tests/test_mission_approval_refusals.py   -> 24 passed
V26 @ a7d4226, same file (pristine copy from main)        -> 5 failed, 19 passed
```

And the V26 branch **edited that test file** (`git diff main HEAD --
tests/test_mission_approval_refusals.py`, +4 −7) to add:

```python
if not confirmation_id:
    pytest.skip("the policy engine minted no confirmation for this action")
```

That converts a failure into a skip — the exact move CLAUDE.md forbids ("never convert
a failure into a skip by weakening the test"). The test it weakened is the one asserting
a mission-owned confirmation cannot be resolved through the generic hub. **The V26 branch
carries a live security regression that main fixed, and hid it behind a skip.**

**Resolution:** the integration branch merges V26 onto current main. Git auto-resolves
`tests/test_mission_approval_refusals.py` in main's favour (the weakened hunk loses), and
all 24 pass on the merged tree. Verified, not assumed:

```
/tmp/mc (merge of V26 into main): tests/test_mission_approval_refusals.py -> 24 passed
/tmp/mc: 19 V26+mission suites -> 282 passed
```

---

## 1. P0 — Durable idempotency

| Item | Status | Evidence |
|---|---|---|
| `IdempotencyStore` core (SQLite, scoped, atomic claim) | **VERIFIED** | `tests/test_idempotency_core.py`; `INSERT … ON CONFLICT DO NOTHING` arbitrated by the PK, not a check-then-insert window |
| `/command` honours `Idempotency-Key` | **VERIFIED** | `tests/test_command_idempotency_route.py`, `tests/test_command_idempotency.py` |
| → **scope is derived from a client-controlled header** | **BROKEN — fixed this campaign** | `scope = str(device_id or "laptop_main")` where `device_id` is `X-Vantage-Device-Id`, forwarded verbatim by the gateway from the client (`gateway.py:371-372`). Reproduced: a caller spoofing that header gets `409 conflict` on a victim's key, or `intent=idempotent_replay` reading the victim's record. |
| → **no client sends the header** | **MISSING — fixed this campaign** | `grep -rn "Idempotency-Key" macos/ dashboard/` → no matches. The protection is opt-in and nobody opted in, so the Voice Operator gains nothing from it today. |
| Crash recovery / unknown-outcome reconciliation | **PARTIALLY_IMPLEMENTED** | `STATES` includes `unknown`; `update_state` exists. No test drives a real backend restart mid-command. |

## 2. P0 — Mission graph integrity

| Item | Status | Evidence |
|---|---|---|
| `run_parallel()` empty-ready-set guard | **VERIFIED — do not reopen** | `e66a844`; mutation-tested; 7 tests in `test_mission_outcome_consistency.py` |
| Sequential `run()` stranded-step settlement | **VERIFIED** | same suite |
| Cancelled mission no longer executes | **VERIFIED** | `a6769c1`; mutation-tested |
| Creation-time graph validation (missing dep, self-dep, cycle, dup id) | **MISSING → added this campaign** | see `tests/test_mission_graph_validation.py` |
| `run_parallel()` exposed over HTTP | **correctly NOT exposed** | no route references it; only `run()` is reachable from `/missions/{id}/run` |

## 3. P0 — Mission settlement and verification

| Item | Status | Evidence |
|---|---|---|
| Process identity exact-match (no substring) | **VERIFIED** | `_names_match`, `observe_process(exact=True)` default; 19 tests; mutation-tested (5 fail on old code) |
| Bounded grace window for async quit | **VERIFIED** | `observe_process(..., absent=True, grace=3.0)`; only ends on observed absence |
| Goal condition satisfied while a required step never ran | **VERIFIED** | the `run_parallel` guard covers this; 7 tests |
| Approval-reviewed settlement matrix (denied/unknown/cancelled) | **VERIFIED** | `test_mission_outcome_consistency.py` (466 lines) |
| Historical audit records never rewritten | **VERIFIED** | states are append-only by construction; no repair path added |

## 4. P0 — `/command` routing and feature flags

| Item | Status | Evidence |
|---|---|---|
| `JARVIS_COMMAND_MISSION_MODE` default | **OFF** | `jarvis/config.py:350` `command_mission_mode: bool = False` |
| `JARVIS_VOICE_OPERATOR_V2_ENABLED` default | **OFF** | `jarvis/config.py:340` `voice_operator_v2_enabled: bool = False` |
| Mission mode diverts only world-changing plans | **VERIFIED** | `fa62d37`; `_plan_changes_the_world` gate; read-only regression fixed |
| Mission mode keeps the phone self-approval guard | **VERIFIED** | `4bb3ab8`; `requested_surface` passed through |
| Caller audit (18 callers) | **DOCUMENTED** | `docs/V26_4_COMMAND_CALLERS.md` |
| Flag scoped per credential surface | **FUTURE_SCOPE** | process-wide; a design decision, not a bug |

## 5. P0 — Voice Operator transport (Proof 4)

| Item | Status | Evidence |
|---|---|---|
| Composer send rules | **VERIFIED** | `VoiceOperatorComposer.swift`, 18 assertions, both guards mutation-tested |
| SwiftUI surface exists, renders | **VERIFIED (render only)** | `VoiceOperatorV2View.swift`; 5 offscreen frames, non-blank checked |
| `swift build` clean | **VERIFIED** | build complete, 0 errors |
| **Actual button press → backend** | **NOT VERIFIED** | needs a GUI session with Accessibility; not claimed |
| `swift test` | **EXTERNALLY_BLOCKED** | no XCTest/Xcode; fails identically on pristine `13aea83`; pre-existing |
| Multi-turn reference resolution | **VERIFIED** | `jarvis/voice/resolve.py`, `entities.py`; pronoun only from a *verified* mission |
| Advisor: `Idempotency-Key` on the Swift transport | **MISSING → fixed this campaign** | so a double-Send cannot run twice end-to-end, not only server-side |

## 6. P1 — ActionMesh-derived features

| Epic | Status | Why |
|---|---|---|
| Failure diagnosis ("why didn't it work") | **VERIFIED** | `explain_last_failure` registered, planner-routed; was dead code before V26 |
| Workflow learning / Automation Studio | **DUPLICATE — already present** | `POST /recordings/draft` |
| Goal Contracts / GoalGuard | **DUPLICATE — already present** | `jarvis/core/goalguard.py` |
| ParallelWorld / ShadowMission preview | **DUPLICATE — already present** | `/files/preview`, `/apply`, `/undo`; `ShadowMissionView.swift` |
| ProofLens / task receipts | **DUPLICATE — already present** | `/{mission_id}/receipt`, `/{mission_id}/proof` |
| Provider routing | **DUPLICATE — already present** | `gateway/provider_categories.py` |
| Live speech (push-to-talk, STT, TTS) | **EXTERNALLY_BLOCKED** | needs microphone + Accessibility in an unlocked GUI session |

Building any DUPLICATE row would create the second engine the campaign forbids.
The correct action is the one taken in V26: reject the duplicate, close the real gap.

## 7. Security regression suite

| Case | Status |
|---|---|
| Self-approval attempt (phone) | VERIFIED (fixed `4bb3ab8`) |
| Forged confirmation id | VERIFIED (refused without rotating the valid one) |
| Denial persists across recovery | VERIFIED (`c2ddb7d`) |
| Cancelled mission refuses to resume | VERIFIED |
| Undeclared parameter | VERIFIED (engine BLOCKs) |
| Eight named adversarial phrases | VERIFIED (`test_v26_security_contract.py`) |
| **Cross-actor idempotency scope spoofing** | **BROKEN — fixed this campaign** |
| Revoked permission mid-mission / stale window under voice | **NOT TESTED** — routes V26 did not touch |

## 8. Test-level honesty

The campaign's instruction "do not convert a failure into a skip" is the one this
branch violated. Beyond the approval test above, checked:

- `tests/test_mission_outcome_consistency.py` previously carried two strict xfails; both
  were converted to assertions when `e66a844` fixed the guard. `grep xfail` → 0.
- The 1 skip in the 282-test run is a genuine prerequisite skip, not a weakened assertion.

**Standing rule for the rest of this campaign:** any diff that adds `pytest.skip`,
`xfail`, or narrows an assertion in an existing security test is rejected on sight.
