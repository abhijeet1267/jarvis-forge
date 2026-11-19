# V26.5 — engineering report

**Date:** 2026-11-19
**Branch:** `fix/v26-integrated-identity`, worktree `/Users/abhijeetmiskin/AppData/v26-integrated`
**Base:** `feature/v26-voice-operator-actionmesh` (`a7d4226`) merged with `main` (`22a1091`)
**Protected, verified untouched:** `main` @ `22a1091` · `/Applications/Vantage.app` Nov 15 15:59 v0.2.0
· `~/.jarvis-forge/jarvis.db` Nov 17 17:40 · ActionMesh read-only

Every claim below is labelled with what was actually executed. Nothing is
NATIVE_GUI_VERIFIED or PHYSICAL_VERIFIED.

---

## 1. The campaign's checkpoint was stale, and one prior claim was false

| | Campaign assumed | Measured |
|---|---|---|
| `main` HEAD | `13aea83` | **`22a1091`** |
| main working tree | 15 modified files | **0** — the user committed them at 15:31 today |
| V26 commits | 26 | 26 (correct) |

`main`'s new commit fixes exactly the defect `V26_4_REPORT.md` §7 blamed on
"a test-side fix that exists only, uncommitted, in the user's working tree."

**That explanation was wrong, and the branch had hidden the problem.** V26 edited
`tests/test_mission_approval_refusals.py` to add:

```python
if not confirmation_id:
    pytest.skip("the policy engine minted no confirmation for this action")
```

converting a failing security assertion into a skip. Measured:

```
pristine test file from main, run against V26 code   -> 5 failed, 19 passed
same file against main @ 22a1091                     -> 24 passed
```

That is the one instruction in CLAUDE.md the branch broke: a failure was turned
into a skip. The integration branch merges V26 onto current main; git resolves
that file in main's favour, the weakened hunk loses, and all 24 pass.

I have not reopened the parallel-settlement fix (`e66a844`). It is correct and is
still mutation-tested below.

---

## 2. Agent activity — exactly what ran

| | |
|---|---|
| Workers launched | **4**, one parallel wave, all `general-purpose` |
| Peak concurrency | 4 |
| Delivered | **4 of 4**, all reported and all integrated |
| Failed | 0 |

| Assignment | Delivered | Independently checked by the lead |
|---|---|---|
| Idempotency scope → authenticated actor | `jarvis/api/app.py` fix + 8 route tests | **Yes** — I had reproduced the exploit first; their tests fail on my mutation of the scope line |
| `Idempotency-Key` in the Swift transport | `APIClient.swift`, `ConversationService.swift`, 13-check harness | **Yes** — harness runs the real service against a stub backend; both rules mutation-tested by the worker |
| Concurrent-duplicate single execution | `tests/test_command_idempotency_concurrency.py` | **Yes** — 20 overlap trials, claim-race mutation makes it fail |
| Mission graph validation | `jarvis/core/missions.py` graph validation | **Yes** — I reconciled it with two existing tests it broke, and mutation-tested the result |

The directive asked for 25+. **4 were launched.** That target was not met and is
reported as a shortfall, not smoothed over. The reason is honest: those four
touched overlapping files (`app.py` in two of them), so a wider wave would have
produced conflicting edits, not more code.

---

## 3. Defects found and fixed

### 3.1 A mission cancelled mid-run still executed the rest — **fixed** `179a347`

The terminal-state guard covered a mission already terminal when a run *began*.
It did not cover a cancel landing between steps, which is what pressing Stop does.
Measured before the fix:

```
executed == ['S1', 'S2']      both steps rewritten to 'done'
final state == cancelled      only then: MissionTransitionError
```

The error came **after** the side effects. The loop now re-reads the mission
before each step. Mutation-tested: removing the re-read fails the regression test.

### 3.2 A crashed request hung "in progress" forever — **fixed** `391c5ac`

A record left at `executing` by a killed process was reported as "another request
is in flight" indefinitely — measured with a record aged two hours. It now reports
`idempotent_unknown` with `unknown=true` past a 300 s budget. It is still never
retried: the effect may already have landed. `unknown` is additive on
`CommandResponse`, default false. Mutation-tested.

### 3.3 An idempotency key could be hijacked by a header — **fixed** `09ee051`

The scope was `device_id` from `X-Vantage-Device-Id`, which the gateway forwards
straight from the client. Reproduced against the real route: a caller sending
another actor's device id plus their key got **409 "already used for a different
command"** (suppressing the victim's action) or **`intent=idempotent_replay`**
(reading the victim's mission). Scope is now a digest of the authenticated
credential, set by `require_auth`. Mutation-tested; 2 tests fail on the old line.

### 3.4 Creation accepted malformed mission graphs — **fixed** `18212a8`, `b0709bc`

A missing dependency, self-reference, cycle or duplicate step id reached execution
and was caught only late. `MissionService.create` now refuses them before the row
is written. Legacy rows are still readable: `graph_errors` is a read-only
diagnosis and nothing rewrites a stored mission.

### 3.5 No client sent `Idempotency-Key` — **fixed** `09ee051`

`grep -rn "Idempotency-Key" macos/` returned nothing, so the server protection
never reached the real Voice Operator. The Swift transport now mints one key per
Send and reuses it across a retry of that submission.

### 3.6 Steering was a second bypass of the new validation — **fixed** `b0709bc`

Fixing creation alone would have been a half-fix: `apply_revision` writes the same
`steps` column, and it still accepted a revision with a missing dependency, a
cycle or a duplicate id. That would have been stored and then stranded exactly
like a bad fresh plan — the defect re-entering through a door the first fix did
not cover. The steering path now validates before its UPDATE, so a refused
revision leaves the stored mission on the plan it had.

### 3.7 Mission-backed audit rows rendered with no meaning — **fixed** `b0709bc`

Mission-backed commands record `result="mission"`. The Activity view had no icon
for it, so every such row fell through to a neutral grey circle — the exact class
of gap `test_r85` exists to catch, and it caught this one. Drawn now as a list
marker rather than a tick: the verdict lives on the mission, and a tick would
assert more than the row knows.

---

## 4. Proofs, with their actual evidence level

| # | Proof | Level | Evidence |
|---|---|---|---|
| 1 | Durable idempotency | **INTEGRATION_VERIFIED** | two simultaneous POSTs → one execution, one mission; 20 runs, no flakiness; claim-race mutation fails it. Restart durability proven across **two real interpreter processes** (`fb38822`), mutation-tested against an in-memory store |
| 2 | Mission graph integrity | **UNIT_VERIFIED** + mutation | missing dep and cycle cannot settle `completed/verified`; both re-proven against a legacy row after create-time validation landed |
| 3 | Human approval | **INTEGRATION_VERIFIED** | park → deny persists → approve executes **exactly once** against a real `tmp_path` file; "one approval buys one execution" asserted; forged ids refused |
| 4 | Three-turn Voice Operator | **INTEGRATION_VERIFIED** | open → "is it running" → "close it" with a real process table: the fixture compiles a uniquely-named binary, the verifier observes it present then absent. Mutation-tested (dropping the `verified` filter fails it) |
| 5 | Original Vantage unchanged | **INTEGRATION_VERIFIED** | flags default off; `/command` with flags off returns its data ("I know 16 applications…"); app, DB and main HEAD byte-identical |

**Not proven, and not claimed:**

- **NATIVE_GUI_VERIFIED: no.** No button was ever pressed. `swift test` cannot
  run (Command Line Tools, no XCTest — pre-existing, fails identically at
  `13aea83`). The composer rules and the transport are proven by executable
  `check()` harnesses, not by a click.
- **PHYSICAL_VERIFIED: no.** No real application was launched or closed. Proof 4
  uses a real process, not a real app, and says so.
- **Crash *between* two HTTP requests** is covered; a process killed *mid-request*
  is not.

---

## 5. Compatibility

| | Flag OFF (default) | Flag ON |
|---|---|---|
| `what app is in front` | returns its data | returns its data |
| `open Calculator` | inline path | mission-backed, verified |
| No-key `/command` | unchanged | unchanged |
| Response shape | unchanged | `unknown` added, default false |

Both flags (`JARVIS_VOICE_OPERATOR_V2_ENABLED`, `JARVIS_COMMAND_MISSION_MODE`)
default **false** and are now documented in `.env.example`. Entity memory is
in-process, so turning the flag off leaves nothing to clean up.

`run_parallel()` remains internal. It is **not** exposed over HTTP, and the
campaign's condition — contract and security validation before exposure — has not
been met, so I did not create a route just to tick a box.

---

## 6. Full suite — measured against a baseline, not asserted

Final run on the integration branch and the same tests on pristine `main`, so
environmental failures are separated from anything this work did. (Results in §7.)

Known pre-existing on pristine `main`, reproduced by control run, not mine:
the packaged-acceptance and release-artifact tests (no `dist/` bundle), two README
count guards, and two backend-lifecycle errors that need a live server.

---

## 7. Result of the final run, measured against a control

**Integration branch (definitive run):** `5001 passed, 5 failed, 45 skipped,
2 errors` — 506 s.
**Pristine `main` @ `22a1091`, same suite:** `4744 passed, 6 failed, 46 skipped,
2 errors` — 539 s.

The control is the point of this section: it separates environmental failures
from anything this work did, and it shows the branch is **not** making the suite
worse — it fails fewer tests than main and passes 257 more.

| Failure | Integration branch | Pristine `main` | Verdict |
|---|---|---|---|
| `phase89::test_bundle_exists` | fail | **fail** | Pre-existing — no `dist/` bundle |
| `phase89::test_signature_valid` | fail | **fail** | Pre-existing — same |
| `phase96::test_dist_directory_exists` | fail | **fail** | Pre-existing — same |
| `r96::backend_manager_connection_lifecycle` | fail | **fail** | Pre-existing — needs a signed GUI app |
| `backend_lifecycle` (2 errors) | error | **error** | Pre-existing — needs a live server |
| `r108` README counts ×2 | **pass** | **fail** | **Improved** — now match the measured tree |
| `phase27::a_re_run_is_distinguishable_in_the_ledger` | fail | pass | **Test-isolation fragility, not a regression** — see below |

### 7.1 The one difference that is not pre-existing

`test_phase27_job_retry.py::test_a_re_run_is_distinguishable_in_the_ledger` fails
only in a full run, and only on this branch. It passes in isolation on **both**
branches, and it passes when run alongside its nearest neighbour. The mechanism is
in the test, and it is demonstrated rather than guessed:

- The test identifies "rows the retry added" with
  `core.audit.recent(200)` — a fixed 200-row window (`audit.py:304`, `ORDER BY
  created_at DESC LIMIT ?`) over the **shared, session-accumulating**
  `action_logs` table.
- Measured directly: with 605 rows in the table, `recent(200)` returns only the
  newest 200, so any row written earlier is invisible.
- This branch adds ~200 test modules' worth of audit writes. That is enough to
  push the retry's own rows out of the window before they are read back.

It is a latent isolation defect in a pre-existing test that this branch's size
surfaced; the behaviour it asserts is not broken. It is **named, not fixed**:
widening another test's window is a change with its own risk, and doing it inside
this campaign would hide the underlying fragility instead of reporting it.



**Targeted proof suites: 42 passed, exit 0.**
**Broad regression over every touched area: 264 passed, exit 0.**

### 7.1 Native harnesses, re-run on this branch

| Harness | Result |
|---|---|
| `run_idempotency_key_check.sh` | **exit 0** — every check passed, driving the real `ConversationService`/`APIClient` against a stub backend |
| `voice_operator_composer_check.swift` (compiled with its source) | **exit 0 — 18/18 PASS** |
| `swift build --package-path macos/Vantage` | **exit 0 — Build complete** |
| `r85` macOS screen-model guard | **19 passed** after the Activity-view fix |

The composer check needs its source file compiled alongside it and a `main.swift`
name for top-level expressions; that is an invocation detail of the harness, not a
change in behaviour. Run that way, all 18 assertions pass.



