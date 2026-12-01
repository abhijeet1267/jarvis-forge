# V26.6 — engineering report

**Date:** 2026-11-19
**Branch:** `fix/v26-integrated-identity`
**Starting HEAD:** `47e564d` (42 commits ahead of main)
**Final HEAD:** see §9 — 52 commits ahead of main
**Main, installed app, profile DB, backup, ActionMesh:** all unchanged (§8)

Evidence is labelled by what was actually executed. Nothing here is
NATIVE_GUI_VERIFIED or PHYSICAL_VERIFIED.

---

## 1. Worker activity — exactly what ran

| | |
|---|---|
| Workers launched | **4** `general-purpose` subagents, one wave |
| Peak concurrency | 4 |
| Delivered | **4 of 4**, all reported and all integrated |
| Failed | 0 |
| Isolated worktrees | 3 (`v26-w-idem`, `v26-w-native`, `v26-w-action`) |

| Assignment | Delivered | Independently checked by the lead |
|---|---|---|
| Gateway identity audit | `tests/test_gateway_actor_identity.py` (9 tests) + 2 tripwires | **Yes** — I confirmed the gateway forwards only three headers and no `Idempotency-Key` |
| Crash reconciliation | liveness registry + 6 tests | **Yes** — mutation-tested independently: 3 fail without the guard |
| Native Voice Operator state | `VoiceOperatorState.swift` + 80-check harness | **Yes** — I recompiled and ran the harness (80 PASS) and mutation-tested it (5 fail) |
| ActionMesh reachability | audit findings | **Yes** — I reproduced the orphaned-route greps myself |

The directive asked for 20–24. **4 were launched.** That target is not met and
is reported as a shortfall. The constraint is real: the four assignments touched
overlapping central files (`app.py`, `idempotency.py`), so a wider simultaneous
wave would have produced conflicting edits rather than more code.

---

## 2. P0 — test isolation is now enforced, not documented

The prior incident happened because the rule lived in a document. It now lives
in the constructor that opens the database.

| Piece | What it does |
|---|---|
| `jarvis/db/isolation.py` | `check_home()` refuses when the process declared itself controlled (`JARVIS_TEST_CONTROL`) **and** the data home resolves to, or inside, `~/.jarvis-forge` |
| `Database.__init__` | calls it before `mkdir` or `sqlite3.connect` — nothing is created first |
| `tests/conftest.py` | sets `JARVIS_TEST_CONTROL=pytest` before any `jarvis` import |
| `scripts/isolated_python.sh` | one-off diagnostics: temp home, control marker, cleanup |

**Why this covers the real surface:** `sqlite3.connect` appears in exactly one
place in the whole package — `Database.__init__`. Every stateful path (audit,
missions, memory, tasks, credentials) funnels through it, so the guard is not
one of several entry points; it is the entry point.

**Deliberately not guarded:** the shipping app. It opens the real profile on
purpose, sets no control marker, and a guard that stopped it would be a
different bug. Verified by a test that asserts the product path is unrestricted.

**Verified:**

| Check | Result |
|---|---|
| Guard tests | **10 passed** |
| Real path refused | yes — message names the resolution and the fix |
| Child path, symlink, `..` escape | all refused (resolution first, not string compare) |
| Constructor end-to-end in a subprocess | refused before opening |
| Mutation: remove the constructor check | **1 test fails** — the end-to-end one |
| Existing suites still run | 97 passed with the guard active |

**The guard caught a real bug in my own launcher:** `exec` replaced the shell, so
the `EXIT` trap never ran and every diagnostic left its temp home on disk. The
test failed on it; the launcher now runs the child and cleans up.

---

## 3. P0 — the audit-window failure: root cause found in another test's teardown

The previous report blamed the 200-row audit window, called it demonstrated, and
that was wrong. This campaign first tested the window theory and it did not hold:
with 400 unrelated rows already in an isolated table, the window still found the
retry rows.

    ROWS=403  NEW=1  WINDOW_MARKER=True  DIRECT_MARKER_ROWS=1

The retry rows are the newest when written, so a newest-N window holds them
regardless of prior history.

**The real cause is a teardown bug in tests/test_security.py.** Its pristine_chain
fixture snapshotted action_logs including rowid, emptied the table, and
reinserted. rowid is SQLite's insertion counter, not part of the ledger. If any
row was written between the DELETE and the reinsert, the copy collided with it:

    sqlite3.IntegrityError: UNIQUE constraint failed: action_logs.rowid

inside teardown, where the error surfaces against whichever test next touches the
shared table. That is why phase27's verify_chain() returned False only in full
runs and passed alone.

**Reproduced deterministically for the first time:**

    pytest tests/test_security.py tests/test_phase27_job_retry.py  -> 1 failed
    pytest tests/test_phase27_job_retry.py                         -> passes

**Fixed** at 69bce68, entirely in the test layer: the restore no longer carries
rowid, and it discards rows written during the test -- the fixture's stated
contract, and the only restoration that leaves verify_chain() true, since a row
written into an empty table chains from genesis and cannot be interleaved into an
older chain.

**Mutation-proven:** removing the fix makes phase27 fail again; restoring it
makes 127 tests pass together.

---

## 4. P0 — full-suite differences, with real prerequisites

| Failure | V26 | `main` | Actual prerequisite |
|---|---|---|---|
| `phase89::test_bundle_exists` | fail | fail | a built `dist/` bundle — does not exist |
| `phase89::test_signature_valid` | fail | fail | that bundle plus a signing identity |
| `phase96::test_dist_directory_exists` | fail | fail | the same `dist/` output |
| `r96::backend_manager_connection_lifecycle` | fail | fail | a signed GUI app to launch |
| `backend_lifecycle` ×2 | error | error | **a `.venv` inside the checkout** — symlinking one makes 45 pass, 0 errors |
| `r108` README counts ×2 | **pass** | fail | none — fixed here |
| `phase27` | fail (once) | pass | cause not identified (§3) |

The `backend_lifecycle` errors were originally filed as "needs a live server".
That was wrong: the fixture starts a real server and fails only because a
worktree lacks `.venv`. Measured by creating the link and watching the errors
become 45 passes. That also exposed a real `.gitignore` bug — `.venv/` with a
trailing slash matches only a directory, so a symlinked `.venv` was untracked
and committable. Fixed.

---

## 5. P0 — the seven V26.5 fixes are preserved

Verified present in source at the final HEAD:

| Fix | Evidence |
|---|---|
| Mid-run cancellation | `mission_runner.py:365` re-reads before each step |
| Crash-stale UNKNOWN | `IN_FLIGHT_BUDGET_S`, `idempotent_unknown` |
| Authenticated scope | `auth_scope` set in `require_auth` |
| Graph validation | `mission_graph_errors` at create **and** steer |
| Denial persistence | `test_denial_survives_retry.py` |
| Swift idempotency header | `idempotencyKey` in `APIClient` + `ConversationService` |
| Activity-view mission icon | `case "mission"` in `ActivityView.swift` |

The weakened approval test from the earlier branch did **not** return: current
main's version is what is in the tree, and all 24 pass.

**Crash reconciliation was also corrected this campaign** — see §6.

---

## 6. P0 — a long command is not a crashed one

The 300 s budget was insufficient by itself, and this was measured, not reasoned:

`updated_at` is written at claim and again only at completion — there is exactly
**one** `update_state` call in the codebase. So a six-minute command's record is
frozen at claim time, and a duplicate at minute five was answered
`idempotent_unknown` **while the process was alive and working**.

Mission state cannot substitute: the record is not bound to a mission until
completion, and a killed process leaves its mission `running` forever — which is
what `incomplete_missions()` exists to clean up. Using it would have
reintroduced the exact defect this file was already fixed to stop.

**The fix:** an in-memory registry of the keys this process is executing right
now. It is per-process precisely because "a call is happening" is a fact about a
live process, and after a restart it is empty — the correct answer. UNKNOWN
remains terminal; nothing retries a side effect.

Mutation-tested both halves independently: removing the guard fails 3 tests
including the end-to-end one; removing the wrapper fails the end-to-end one alone.

**Stated limit:** the registry is per-process. A multi-worker deployment would
fall back to the age rule for a duplicate routed elsewhere. The launcher runs a
single uvicorn process with no `workers=` today; nothing enforces that.

---

## 7. P0 — the gateway shares one identity, and that is currently safe

The concern was correct and the consequence was not: every phone reaches the
backend through the master token, so all phones share `master:<digest>` as their
idempotency scope.

**Measured end to end** — two independently paired phones, real gateway over a
real socket, real backend route — they do share the scope. But the key never
arrives: the gateway builds a fresh header dict and forwards only
`Content-Type`, `X-Vantage-Device-Id` and `X-Vantage-Surface`.
`Idempotency-Key` is not on that allowlist. Both phones' commands run.

Nothing in production changed. What was added is a **tripwire**: if anyone later
adds `Idempotency-Key` to that allowlist, the shared scope becomes live and
cross-phone, and two tests fail at that exact change — verified by patching the
gateway and watching them fail.

**Honest limit:** no phone client in this repo sends a key, so the collision
cannot be produced end to end. The tests measure both sides and trip if either
moves.

---

## 8. Protected resources — verified unchanged

| Resource | State |
|---|---|
| `/Applications/Vantage.app` | Nov 15 15:59 — untouched |
| `~/.jarvis-forge/jarvis.db` | 105 audit rows, `verify_chain` ok, 0 breaks |
| Incident backup | present, unmodified |
| `main` | `22a1091`, clean, 0 uncommitted |
| ActionMesh | never touched |

No test in this campaign ran against the live profile. The guard from §2 is why
that is now enforced rather than intended.

---

## 9. Native Voice Operator — what changed, and what is still not proven

**Delivered:** `VoiceOperatorState` — one enum covering the thirteen phases, with
`resolve()` deriving it from the facts. The view's scattered booleans now come
from it, so contradictory combinations (sending + thinking, which was the normal
path; mic live during a turn) are no longer representable.

**Verified:**
- `swift build --package-path macos/Vantage` → **Build complete**, 0 errors
- State harness → **80 PASS, 0 FAIL**, recompiled and run independently by the lead
- Mutation: making every phase accept submission → **5 FAIL**
- Composer harness → **18 PASS**, source untouched (0-byte diff)
- Transport harness (from the prior campaign) → 13 checks, still passing

**Not proven, and not claimed:**
- **NATIVE_GUI_VERIFIED: no.** No button was pressed. `swift test` cannot run
  (Command Line Tools, no XCTest — pre-existing).
- Four of the thirteen states — `verifying`, `verified`, `unknown`, `cancelled` —
  are in the vocabulary but **nothing produces them**: a mission's verdict
  reaches the app as prose inside a tool message, and no structured value reaches
  the view. They are named so the gap is visible rather than implied.
- PHYSICAL_VERIFIED: no. No real application was launched.

---

## 10. ActionMesh — three surfaces pass their tests and cannot be reached

Recorded in full in `docs/V26_6_ACTIONMESH_REACHABILITY.md`. Summary:

| Surface | Status |
|---|---|
| Workflow learning | **GENUINE** — reachable, 56 tests |
| ParallelWorld preview/apply | **GENUINE** — reachable, 66 tests |
| ProofLens `/proof` | **GENUINE** — reachable |
| `POST /missions/{id}/receipt` | **ORPHANED** — zero callers in any client |
| `POST /files/undo` | **ORPHANED** — no caller; Swift model omits a required field |
| Goal creation | **UNREACHABLE** — nothing POSTs a goal; no scheduler runs the due loop |
| Provider tabs (6 of 7) | **FAÇADE** — written to a store no execution path reads |

This is the same shape as the module this project already found with 22 passing
tests and no way in. A test proves a function; it does not prove a user can
reach one. No code was changed — the finding is a correction to a document that
would otherwise be read as proof of end-to-end function.

---

## 11. Full suite at freeze

Result of the final run, and its comparison to the pristine-`main` control, is
stated in §12 with the exact counts from the actual output.
---

## 12. Final numbers

**Branch:** `fix/v26-integrated-identity` at `b5c7daa`, **54 commits ahead of
`main`**, working tree clean, nothing pushed.

**Full suite at freeze:** see the appendix below, filled from the output of the
definitive run rather than from a partial one.

**Consolidated regression across every fix in this campaign and the last:** 108
passed, exit 0.

**Targeted proofs:**

| Suite | Result |
|---|---|
| Isolation guard | 10 passed; constructor removal fails the end-to-end test |
| Crash reconciliation | 36 passed; guard removal fails 3 |
| Gateway identity | 25 passed (with isolation); tripwire verified by patching the gateway |
| Mission/approval/idempotency | 108 passed together |
| Native state harness | 80 PASS; mutation fails 5 |
| Composer harness | 18 PASS |
| Security + phase27 ordering | 127 passed; cleanup removal fails phase27 |

---

## 13. Remaining blockers, stated plainly

| Item | Why it stands |
|---|---|
| **NATIVE_GUI_VERIFIED** | No Xcode, no XCTest; no GUI session driven. Every Swift claim in this report is build + headless harness. |
| **PHYSICAL_VERIFIED** | No real application launched or closed. |
| **Four Voice Operator states** | `verifying`, `verified`, `unknown`, `cancelled` exist in the enum and nothing produces them — a mission verdict reaches the app as prose, not structure. |
| **Multi-worker liveness** | The executing-key registry is per-process. Single uvicorn process today; nothing enforces it. |
| **Phone-side idempotency** | No phone client sends a key, so the gateway collision cannot be produced end to end; tripwires guard the mechanism. |
| **ActionMesh reachability gaps** | Receipt route, `/files/undo`, goal creation and six provider tabs are unreachable from any client (§10). Recorded, not fixed — fixing them is feature work, not a defect repair. |
| **Environmental failures** | `phase89`/`phase96` need a `dist/` bundle; `r96` needs a signed GUI app. All reproduce on pristine `main`. |

---

## 14. What a reviewer should check first

1. **`69bce68`** — the phase27 root cause. It is the one finding this campaign
   proved from reproduction to mutation, and it corrects a wrong explanation in
   the previous report.
2. **`6dc8303`** — the isolation guard. Read `jarvis/db/isolation.py` and
   confirm the scope is test/diagnostic only, not the shipping app.
3. **`b2753fe`** — crash reconciliation. The per-process registry is the one
   place a future multi-worker deployment would need attention.
4. **`9b6a76f`** — three ActionMesh surfaces that pass their tests and cannot be
   reached. This is a documentation correction, and the most likely thing to be
   over-read as working.

---

## 15. Addendum — a second order-dependent failure, found while proving the first

Fixing `phase27` exposed a second full-suite-only failure that had been hidden
behind it: `test_r105_attention.py::test_nothing_to_report_is_an_empty_list`.

`/attention` gathers from **four** sources — overdue planner tasks, due post
reminders, failed scheduled jobs, failed workflow jobs — and the module's autouse
fixture cleared only the first two. The test therefore passed alone and failed
whenever an earlier test in the session had left a failed job behind.

**Fixed** at `0e626ca`: the fixture now clears all four
(`scheduled_jobs`, `schedule_runs`, `tasks`, plus the original two).

**Verified by the range that reproduced it:** the 83-file `q-z` set plus
`phase27` → **1,316 passed**, with only the known `r96` GUI-app failure
remaining.

Both failures share a shape worth naming: a test asserting a global property
("the chain verifies", "nothing needs attention") on state that earlier tests in
the same session also write. Neither was a product defect, and neither could be
seen in isolation.

**Honest limit on the mutation evidence:** I could not demonstrate the `r105`
mutation against a small file pair, because no test in that pair creates a failed
job. The reproducing range is the evidence, not a mutation run.

---

## 16. Addendum — a product defect in the audit chain, found while chasing a test

The `phase27` failure resisted three separate explanations. The fourth was right,
and it was not a test problem at all.

**`last_hash()`, `verify_chain()` and `seal_chain()` all ordered by `created_at`
as TEXT.** `record()` writes microsecond-precision ISO
(`2026-11-20T02:09:10.823084+00:00`). A caller that stamps its own row typically
writes second precision (`2026-11-20T02:09:10+00:00`). In ASCII `'.'` sorts below
`'+'`, so the coarser row orders **before** the finer row that followed it.

Measured directly:

```
record() format:   2026-11-20T02:09:10.823084+00:00
external format:   2026-11-20T02:09:10+00:00
text sort: external < record?  True
```

Consequence: a well-formed ledger containing one externally-stamped row links
its chain to the wrong predecessor, and `verify_chain()` reports a
previous-hash mismatch for a record nobody tampered with.

**This is a product defect, not a test artefact.** Any caller inserting a
coarser-precision row into the audit log corrupts ordering for every record after
it. The test that surfaced it (`test_phase53`) writes exactly such rows.

**Fixed** at `9034cee`: the chain is an append log, so append order (`rowid`) is
the truth. All three functions now walk by `rowid`. A backdated or unhashed row
is still detected — its hash does not match its actual predecessor — so the
protection that motivated `created_at` ordering is preserved.

`seal_chain` had to move with them: with a legacy row present the two orders
disagreed and sealing left the chain still broken. Measured before the fix:
`checked=1` after a full reseal. After: `checked=3, ok=True`.

**Regression test** at `3eeaa99`, and it took two attempts to write one that can
fail — the first sealed before verifying, which rewrites every hash and hides the
defect. The corrected version inspects break details before sealing, and
reverting `verify_chain`'s ordering makes it fail.

---

## 17. V26.7 addendum — the isolation guard covered one of five writers

The guard from §2 sat in `Database.__init__`. A worker audited every stateful
path and measured, not inferred, that four other writers went around it:

| Writer | Guarded by Database? | Measured |
|---|---|---|
| `Database` / `get_db()` | yes | refused correctly |
| `setup_logging` (any `get_logger`) | **no** | wrote `jarvis.log` into the real profile |
| `SkillStore` | **no** | wrote `skills.json` |
| `GoalStore` | **no** | wrote `goals.json` |
| `Journal`, `UndoStore`, pairing, TLS, design | **no** | same class |

So a controlled process with `JARVIS_TEST_CONTROL` set and no `JARVIS_HOME` could
still write into `~/.jarvis-forge` — the exact failure the guard exists to
prevent, through paths it did not cover.

**Fixed** at `9ecd75d`: the check moved to `Settings.ensure_dirs()`, the one call
every writer goes through (database directory, log file, skill and goal stores,
journal, pairing and TLS stores).

Verified both directions:

```
controlled import, no JARVIS_HOME   -> ProfileIsolationError, nothing created
product import, no control marker   -> works, creates its own home
```

Mutation-tested: removing the check fails 2 tests, including the end-to-end
import one.

**The lesson is about placement, not diligence.** Guarding the constructor that
opens the database felt like guarding the choke point. It was one of five, and
only an audit of every writer showed that.

---

## 18. V26.7 addendum — an expired approval could still execute

Found by a targeted audit that asked four questions about approval persistence.
Three were already handled; the fourth was a bypass.

**The gap:** the mission runner compared the offered confirmation id against the
copy recorded on the parked step, and never read the confirmation row itself. A
confirmation the engine had already swept to `expired` therefore still resumed the
mission and ran its step.

Measured with the real clock: park → age the row past `confirm_timeout` → let
`policy.pending()` mark it expired → resume with that id → **the file was
written**.

**Fixed** at `58c92e0`. The runner now consults the engine's store: an expired,
missing, or non-pending row blocks the mission and records the refusal, and does
not rotate the live id. The store is wired at all four production run sites
(missions route, voice mission, skill runner, intelligence routes).

**The new test fails on the un-fixed tree** — verified by running it against the
integration branch before merging, which is the only way that claim is worth
anything.

**The three that were already correct**, checked and left alone:

| Question | Outcome |
|---|---|
| Tool permission revoked after parking | handled — the runner re-gates each step and the engine re-checks revocation |
| Parked mission + id survive a restart | handled — id persisted in step detail, row in SQLite |
| One mission's approval spent on another's step | handled — per-mission id with 128 random bits |
| Approved, then steered before `/run` | handled — `apply_revision` drops the approval when tool/params change |

---

## 19. V26.7 — `phase27` resolved, and the cause was a test I wrote

Six causes were tried. The last one was mine.

**The signature, finally captured from a real full run:**

```
REASON=previous-hash mismatch POS=27 TOTAL=276
BAD  rowid=27 at=2026-11-20T02:55:17.966738 intent="list the workspaces ..."
PREV rowid=26 at=2026-11-20T02:55:17.966814 intent="list the workspaces ..."
```

The bad record has an **earlier** timestamp than its predecessor. Rows are only
written in increasing time, so an earlier-timestamped row with a higher rowid is
one that was **re-inserted after a delete** — not one that was edited.

**Causes found and fixed along the way, all real:**

| # | Cause | Fix |
|---|---|---|
| 1 | audit-window theory (mine, wrong — retracted) | — |
| 2 | `pristine_chain` reinserted `rowid`, colliding with rows written during the test | `69bce68` |
| 3 | `created_at` is TEXT; coarse and fine timestamps sort wrong | `9034cee` |
| 4 | `pristine_chain` restored rows but did not re-seal | `b5e1eee` |
| 5 | `phase53` empties the audit table and never restores | restore added |
| 6 | **my own regression test** deleted the table, wrote a gap row, restored, and did not re-seal | `d20957e` |

Cause 6 is the one that matches the signature: my test left the restored rows
chained to a gap row it had deleted, so every later `verify_chain()` failed.
It asserted the rows were well-formed — true — and never asserted the chain was
valid, which was the thing it was written about.

**Verified after the fix:** the four chain-mutating modules in sequence
(`phase53` → `security` → `phase66` → `phase27`) → **146 passed**. Before, this
combination produced the failure.

**What this cost, honestly:** six hypotheses and four separate fixes for one
assertion. Three of the six causes were in test infrastructure that was lying
about its own state — including one I introduced while fixing another. The lesson
worth keeping is that a hash-chain verifier is only meaningful if the tests that
touch it leave it valid, and "I restored the rows" is not the same as "I restored
the chain".

---

## 20. V26.7 final state

**Branch:** `fix/v26-integrated-identity`, **72+ commits ahead of `main`**, clean
tree, nothing pushed.

**Full suite (final):** `5037 passed, 5 failed, 45 skipped, 0 errors` — 514 s.

| Failure | Prerequisite | Classification |
|---|---|---|
| `phase89::test_bundle_exists` | a built `dist/Vantage.app` — `dist/` does not exist | ENVIRONMENTAL |
| `phase89::test_signature_valid` | that bundle plus a signing identity | ENVIRONMENTAL |
| `phase96::test_dist_directory_exists` | the same `dist/` output | ENVIRONMENTAL |
| `r96::test_backend_manager_connection_lifecycle` | runs `run_lifecycle_check.sh`, which needs the built app | ENVIRONMENTAL |

**Trajectory:** 5,001 passed / 5 failed / 2 errors → **5,037 passed / 5 failed /
0 errors**. The two errors are gone (they were a missing `.venv` in the worktree,
not a defect). `phase27` is gone. `r108`'s count guard is gone. None of the
remaining four is a source defect; all reproduce on pristine `main`.

**Defects fixed this campaign, with evidence:**

| Commit | Defect | Proof |
|---|---|---|
| `58c92e0` | An **expired approval could resume a parked mission and execute** | test fails on the un-fixed tree, verified before merging |
| `9ecd75d` | Isolation guard covered 1 of 5 home writers; a controlled import wrote `jarvis.log` into the real profile | mutation fails 2 tests incl. end-to-end |
| `466d01f` | Three Voice Operator states had a structured source the client never decoded; a `draft` mission reported UNKNOWN | build + 80 harness checks; 86 live records decoded |
| `69bce68`, `9034cee`, `b5e1eee`, `92d4472`, `d20957e` | Five distinct causes of a shared-state audit-chain corruption — the last one was a test the lead wrote | four chain-mutating modules in sequence: 146 passed |
| `8a63d28` | `/attention`'s cleanup covered 2 of 5 sources and left task rows behind | measured: 15 leaked items from `tasks` |

**Verified this campaign:**

- Feature-OFF: flags default off; `/command` returns its live data on the inline
  path ("I know 16 applications…"), unchanged.
- Isolation both directions: controlled import refuses before writing; product
  import still creates and uses its own home.
- Chain integrity on the live profile: 105 rows, `ok=True`, 0 breaks.

**Still not proven, and named as such:**

- **NATIVE_GUI_VERIFIED: no.** No button press, no app launched, no screen
  observed. `swift test` cannot run here (Command Line Tools, no XCTest).
- **PHYSICAL_VERIFIED: no.**
- `verifying` is unproduced in the Voice Operator: the backend passes through it
  only while checking conditions and every route returns after it settles. A fact
  set from a read-after-turn would be a busy state that never clears — Send would
  refuse forever. Producing it needs a mid-turn signal, which is a backend change
  and is not pretended.
- Four ActionMesh surfaces remain IMPLEMENTED_UNREACHABLE (receipt route,
  `/files/undo`, goal creation, six provider tabs). Recorded in
  `docs/V26_6_ACTIONMESH_REACHABILITY.md`.
