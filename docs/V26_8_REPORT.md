# V26.8 — engineering report

**Branch:** `fix/v26-integrated-identity`
**Starting HEAD:** `f904e93` (76 commits ahead of `main`)
**Main, installed app, profile DB, ActionMesh:** unchanged (§8)

Evidence is labelled by what was executed. Nothing here is NATIVE_GUI_VERIFIED
or PHYSICAL_VERIFIED.

---

## 1. The five failures — four resolved, and one was misdiagnosed by me

The prior report listed five. Resolved by name:

| # | Test | Status now | Why |
|---|---|---|---|
| 1 | `r108::test_the_readme_collected_count_matches_a_real_collection` | **PASSES** | counted drift from this campaign's own new tests; reconciled |
| 2 | `r96::test_backend_manager_connection_lifecycle` | **PASSES** | the harness had stopped **compiling** (`f904e93`); it was never a missing app |
| 3 | `phase89::test_bundle_exists` | **PASSES** | a bundle is now built in the worktree |
| 4 | `phase89::test_signature_valid` | **PASSES** | the bundle is ad-hoc signed and verifies |
| 5 | `phase96::test_dist_directory_exists` | **PASSES** | `dist/Vantage.app` produced |

**The r96 misdiagnosis is worth naming.** I had classified it as "needs a signed
GUI app". It did not: `BackendManager.swift` calls `OutputCapture()`, that class
was extracted into its own file, and `run_lifecycle_check.sh` compiles a
hand-listed set of sources that was never updated. Both `swiftc` invocations
failed. The same failure reproduces on pristine `main`, so it was pre-existing —
but it was a one-line omission, not an environmental blocker, and I said the
wrong thing about it first.

With the file added, the check runs and passes, including *"concurrent action →
exactly one runs, the other is refused as busy"* and the reconnect/teardown
cases.

---

## 2. Isolated candidate

Built in the worktree, not touching the installed app:

| | |
|---|---|
| Path | `dist/Vantage.app` (106 MB) |
| Source | `swift build -c release` at this HEAD + `assemble_app.sh` |
| Signature | ad-hoc; `codesign verify: ok`, "satisfies its Designated Requirement" |
| Version | 0.2.0 |
| Zero signing identities present | confirmed — `security find-identity` returns none, so this is ad-hoc by necessity, not by choice |

`dist/` is gitignored, so the candidate is build output and does not enter the
repository. The installed `/Applications/Vantage.app` was not touched (still
Nov 15 15:59).

---

## 3. `verifying` — measured, and correctly left unproduced

A worker investigated whether a truthful mid-turn `VERIFYING` state is
obtainable. It is not, and the evidence is a measurement rather than an argument:

- `GET /command/stream` exists (SSE) but carries **no mission state and no
  `mission_id`**; its `done` frame omits the id, and `CommandResponse` only gains
  `mission_id` after the run settles.
- No route returns before settling: `POST /missions/{id}/run`, `core.handle` →
  `run_as_mission`, and `run_skill` all `await runner.run(...)` to completion.
- `verifying` is entered at `mission_runner.py:568` and `:683`, and `_verify_all`
  runs **synchronously** — no `await` between entering and leaving the state, so
  the event loop cannot schedule a poller there.
- Measured: a concurrent poller against a real run took **2,032 samples, all
  `running`, never `verifying`**.

Setting `verifying` optimistically would produce a busy state that never clears,
disabling Send permanently. It stays unproduced, and that is the correct answer —
not an unfinished item.

The one durable `verifying` row is a crash artefact (`incomplete_missions`), not
a live phase; mapping it would reintroduce the never-clearing state.

---

## 4. Mission receipt — connected

`GET /missions/{id}/receipt` had zero clients. **The prior report called it a
POST; it is a GET** and a pure read, so connecting it carries no side effects.

It returns more than `/proof`: step outcomes, per-condition status and
observation, evidence references, what could **not** be resolved, an integrity
verdict, and a `honesty` paragraph stating what a verified receipt does not mean.
All of it now renders in the existing ProofLens panel on Mission Control — no new
navigation section.

Fields render only when present. The per-condition *verifier* is not in the
payload, so the panel shows `evidence_integrity` and invents nothing.

---

## 5. The four unreachable surfaces — classified

| Surface | Classification | Evidence |
|---|---|---|
| `GET /missions/{id}/receipt` | **CONNECTED** | pure read; now in ProofLens |
| `POST /files/undo` | **CONNECTED** | one missing client field; verified end to end (§6) |
| `POST /intelligence/goals` | **CONNECT_AFTER_DEPENDENCY** | route validates strictly, but `run_due_observations` has one caller — the manual tick. Creating a goal would produce a "never observed" row. Connecting it without a scheduler is reachability without function. |
| Six provider tabs | **INTERNAL_ONLY** | `set_category` writes `ai_selection.json`; the only readers are the catalogue/Test button and the **text** tab. The execution-facing store is `routing.py`'s `capabilities`, itself exercised only by its test endpoint. A saved Image/Speech/Vision config is exercised by its own Test button and nothing else. |

---

## 6. File undo — the surface that was one field away

`POST /files/undo` requires the `journal` that `apply` returns, plus
`approved=true`. `FileApplyResult` decoded `applied`, `results` and `rolled_back`
and **dropped `journal`** — so the app could apply and never reverse.

The journal is carried **opaquely**. Its entries include `original_b64`, the
entire previous file content encoded; the UI has no business reading it, and
passing it through unchanged is the smaller decode and the one that cannot
misrepresent what undo would do.

Verified end to end against the real route:

```
apply (replace)      -> file content changed
undo, approved=false -> 409 "undo requires approved=true", file untouched
undo, approved=true  -> undone=True, file restored to its original bytes
```

That sequence is now a test (`test_the_client_journal_makes_undo_reachable`), not
a one-off probe.
---

## 7. Creating `dist/` created a new failure class, and that was my doing

My first attempt at the isolated candidate copied the Swift bundle into
`dist/Vantage.app`. That satisfied `phase96` and `phase89` — and broke **eight**
`phase95` tests, which previously *skipped* when `dist/` was absent. They inspect
a bundle for Python resources (`run.py`, `requirements.txt`, dashboard files) that
a bare Swift copy does not have. The suite went from 5 failures to 9.

The lesson is that `phase95`'s skip was not a hole hiding a failure; it was the
test correctly declining to inspect a release artifact that had not been built.

**The real fix was to build the real artifact**, not to satisfy the tests by
hand: `build_app.py` stages 89 Python packages, writes `Info.plist`, compiles a
Mach-O launcher (so macOS can attach a TCC identity), and ad-hoc signs it.

```
Built: dist/Vantage.app        codesign verify: ok
phase95 + phase96 + phase89 -> 23 passed, 3 skipped
```

**The candidate starts, from its own isolated home:**

```
dashboard: 200      /health: 401 (auth enforced)
```

So `dist/Vantage.app` is now a genuine release-shaped bundle rather than a copy
that merely made three assertions happy — which is the difference between
satisfying a test and satisfying its intent.

**Still true:** there are **zero code-signing identities** on this machine
(`security find-identity` returns none). This is an **ad-hoc signed development
bundle**, not a distributable signed release. Those are different claims and only
the first is made.

---

## 8. `phase27` — intermittent, and I am not going to call it fixed

Two back-to-back full runs on near-identical trees:

| Run | Result |
|---|---|
| V26.7 final | `5037 passed, 5 failed` — phase27 **not** among them |
| V26.8 consolidated | `5057 passed, 2 failed` — phase27 **among them** |

Same assertion both times (`verify_chain()["ok"] is True`), same file state.
That is the definition of intermittent, and it means the five fixes so far have
removed several *real* causes without removing the last one.

**What is ruled out, by measurement:**

- The four chain-mutating modules in order (`security` → `phase53` → `phase66` →
  `phase27`): **146 passed, three consecutive runs.** So the poison is not in
  them, whatever its source.
- `phase66` tampers against a `tmp_path` database under a monkeypatched `_DB`, so
  it never touches the shared ledger.
- Audit ordering is now `rowid` everywhere in production code, so a
  mixed-precision timestamp can no longer reorder the chain.

**What is known:** something earlier in the full-suite order corrupts the shared
audit table in a way these four modules do not reproduce. That is a narrower and
more honest statement than "fixed", and it is the state I am leaving it in:
**intermittent, with a documented reproduction** (full suite at this HEAD, failure
at position 27 with an earlier-timestamped re-inserted row).

Anyone picking this up should bisect the *full* suite by file range rather than
trust the four-module grouping, which I now know passes regardless.

I would rather hand over an accurate intermittent finding than a green tick on a
test that will fail again.
