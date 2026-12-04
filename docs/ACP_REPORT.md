# Autonomous Project Completion — campaign report (V33–V38)

Master goal `VANTAGE_FULL_PROJECT_COMPLETION`, executed 2026-12-02 on the current
tree. This is one consolidated record of what was changed, what was measured,
and what honestly remains. Every claim names its evidence; the durable mission
checkpoint is `.autodev/mission.json`.

## Starting point (reconciled, not assumed)

Resumed at `c389a25` after prior campaigns. Four independent audits (Developer
OS, V37/V38 workspace + interop, V35/V36 voice + everywhere, and an adversarial
security/release review) were run against the **current source**, not prior
reports. They found real, live gaps — several of them "written but never wired
to a caller" — which is the class a task queue listing `completed` cannot reveal.

## Fixed this campaign

### Critical security — master token was reachable by a paired phone
`jarvis/security/paths.py` listed `.ssh`/`.aws`/keychains but **not** Vantage's
own home. `read_file` is READ-risk and runs without confirmation, so a paired
phone driving `/command` could read `~/.jarvis-forge/api_token`. The Swift guard
already listed it; the Python guard, which backend tools actually obey, did not.
Added `.jarvis-forge`, `.vantage`, `Library/Application Support/Vantage`, with 9
tests (`test_vantage_state_is_protected_p9.py`) proven to fail on the pre-fix
code. **Commit `5794734`.**

### V34 — Developer OS: the native "run a team" path could never start
- `/coding/team` cloned the goal into N identical tasks and always returned
  `needs_confirmation` with no way to resume. It now plans with `plan_from_goal`,
  returns the derived graph plus a confirmation id, and an approval resumes
  **exactly the stored plan**; an unknown id is refused `410`.
- `DeveloperTeamView` decodes the plan and shows an approval notice; "Approve and
  run" resolves the confirmation and runs.
- Workers used a bare `LocalCoder()` that discovered the largest model on the
  server (a 27B that timed out). They now use the configured model. Measured:
  the 9B applies a real edit in seconds.
- Completed tasks now **commit to their branch**; the record carries
  `path`/`branch`/`files`/`committed`; an approved run applies the integration
  into the project.
- Workers route through the bounded edit→test→repair loop, with a **scoped-test
  fallback** so a task is judged by the tests its own files touch (not a
  sibling's unfinished stub). `run_mission_from_goal` gained a `plan_timeout`
  (the 30 s default timed out local models).
- **Commit `3442a30`.** Tests: `test_coding_team_route_p9.py`,
  `test_local_agent_loop.py` (11), `test_interop_connections_routes_p9.py`.

### V38 — interop: the credential store had no door
`add_connection` had zero callers, so nothing in the product could store a
credential. Added `GET/POST/DELETE /interop/connections` (the secret is accepted
once into the Keychain and never returned), plus:
- store-released secrets are now retained for the exchange and **scrubbed** from
  any peer-echoed text;
- the error-body read is capped like the success path.
- Tests: 3 HTTP tests over a real isolated server; the secret is asserted absent
  from every response.

### V37 — artifact detail no longer 500s on binary files
`read_text` raised on docx/pptx/xlsx (ZIP containers). Detail now degrades to
`binary: true`; added `GET /design/assets/{id}/download` with `FileResponse`.

## V35/V36 — audited, not changed this pass
The voice pipeline (Apple Speech + whisper + TTS), spoken-approval guard, global
hotkey, palette, and MCP client are real. The one genuine missing capability is
**selected-text capture**: `AnywhereController.transformSelection` exists but has
zero callers and there is no `AXSelectedText` read or Services provider. Left as
a documented gap rather than half-wired (see Remaining).

## V33 — rebuilt because the GO was invalid at HEAD

The prior candidate `3d89d5f` froze before this campaign's Swift changes, so
`test_release_manifest_contract.py` correctly failed. Rebuilt from `3442a30`
(tree clean): Swift release build → `assemble_app.sh` → signed DMG.

- **Candidate:** `3442a30` / dmg
  `7e0de30f688a78e36258f4d6ecb43d52b1b36e385b9d63886e7620c9abb555e4` (114 MB).
- Release-contract tests: **22 passed** (manifest, immutable-releases, mirror,
  bundle resolution).
- **Packaged app verified**: DMG payload carries `local_agent_loop.py` and
  `credential_store.py`; the bundle's own binary answered `/health/identity` at
  `3442a30` on a disposable profile, served `/interop/connections` and
  `/acceptance/center`, and exited cleanly on SIGTERM with **no orphaned
  children**.
- Preserved in `releases/v33/3442a30/…` and the durable mirror. **Commit
  `a8efdf1`.**

## Live autonomous mission (V34) — the honest result

A real mission was run repeatedly against LM Studio with a disposable project and
an **immutable acceptance spec written before each run** (its SHA-256 is
unchanged by every run). The best observed run:

- correct plan graph (`t3` depends on `t1`,`t2`), each task its own worktree;
- **measured overlap 12.2 s**, peak concurrency 2;
- all three tasks committed; integration applied to the project;
- **3 of 4** acceptance tests passed against the real project.

The local 9B model did not reliably produce code that satisfies the spec across
runs (malformed file blocks, wrong signatures) — and the harness **refused**
those, which is the correct behaviour. The autonomous path is real; the model is
the weak link, so the mission is not claimed as a full end-to-end success.

## Remaining work (not done, honestly)

- **V38 native config UI** for `/interop/connections` (route is live; no Swift
  screen yet).
- **V36 selected-text capture** (backend `/context/transform` is real; no caller).
- **Grounded research wiring**: `answer_from_sources` / `brain_freshness` are
  real but called only by tests; `/brain/ask` is retrieval-only.
- **Artifact revision**, **data-studio HTTP tests**, **push-to-talk gesture**,
  **worktree cleanup after a run**.
- **Live V38 inference** requires owner-scoped AI Studio / ActionMesh credentials
  (genuinely external).

## Release decision

**V33: GO** — candidate `96af92d` / `7e0de30f…` superseded by
`96af92d` / `f198bb7f3665ee1d04659b60e923aaa21b8a3e734a2fc67cae13fbc0dc94b251`,
built from a clean tree with the manifest contract passing, the packaged app
verified at that revision, and the critical token-exposure defect fixed and
regression-tested. Installation is the owner's separate act.

## Second pass — remaining V34–V38 gaps closed

A checkpoint restore on 2026-12-03 confirmed five gaps were still live and closed
them (all committed, all tested):

- **V38 native Interop screen** (`InteropConnectionsView`): stores a
  service-bound credential via `/interop/connections`. Service is a closed
  picker; a stored record reads "Stored — not verified" because a reachability
  probe says nothing about the secret; revoked records are shown separately.
  Registered in the System sidebar group; renders headlessly (31 distinct
  colours) against a real backend.
- **V37 grounded research**: `/brain/ask` now answers from the index with a
  freshness snapshot taken at **index time** — the trap is a snapshot at ask
  time, which always reports a stale quote fresh; a test proves the fix and fails
  if the snapshot moves. Returns `mode`/`text`/`citations`/`freshness` alongside
  the legacy fields; `retrieval_only` when no model, never a fabricated answer.
- **Data Studio HTTP tests** (7): import a CSV, exact statistics, filter/group,
  404/422 paths, a real `.xlsx` export, and the auth gate. There were none.
- **V36 selected-text capture**: a Services-menu provider (NSServices in both
  Info.plists) hands the current selection to `/context/transform` and shows the
  result. Verified by `services_capture_check` against a real model (a real
  summary came back; an empty selection was refused).
- **Worktree cleanup**: `AgentTeam` gained an opt-in `cleanup` that removes a
  task's worktree once its branch is merged; unmerged branches are kept.
- **Settings-singleton isolation fix**: `get_settings()` re-entered itself while
  building `Settings()`, and under `lru_cache` that produced two live objects;
  `JarvisCore` also imported it by value. Fixed by publishing the object in a
  module global and resolving through the module. That surfaced the real
  test-isolation leak — the process-global workspace registry outranked the
  patched `file_workspace` — fixed by closing the registry in the path fixtures.
  The `-k path` selection went from 4 failures to 0.

**Candidate rebuilt** to `c216eb8` / `f198bb7f…` → `c216eb8` /
`fd0c273e4b2f79ff5aa9a735a4b0fd64f268dbdd4fa97a99cf8af27d79db8082`, because the
isolation fix, the push-to-talk gesture and the worktree-cleanup safety fix are
all shipped code. The packaged binary was verified to answer at that revision;
24 release-contract tests pass.

## Third pass — reliability and safety of the autonomous path

- **Worktree cleanup would have stranded unmerged work.** `remove_worktree`
  removed the worktree first and *then* ran `git branch -d`. A task whose branch
  held unmerged commits lost its checkout and left the branch orphaned. It now
  checks mergeability BEFORE removing and keeps the whole worktree when a branch
  is unmerged, reporting why. It also strips git's `+ ` prefix (a branch checked
  out in another worktree) in the merged-parse, or a merged branch read as
  unmerged. A test pins both directions: an unmerged worktree is kept and stays
  registered; a no-change worktree is removed.
- **Push-to-talk**: press-and-hold on the microphone records while held and stops
  on release, alongside the existing click-to-toggle.

## Release decision (final)

- **V33: GO** on `c216eb8` / `fd0c273e…8082`.
- **V38: CONDITIONAL GO** — native configuration and the credential routes are
  live; live authenticated AI Studio/ActionMesh inference needs owner credentials.

## Still remaining (honest)

- **Live AI Studio / ActionMesh inference** and **ActionMesh policy
  enforcement** — need owner-scoped credentials and a running ActionMesh.
- **The local model's code quality**: the V34 autonomous path is proven
  (real plan graph, measured concurrency, commits, integration, test-gated
  completion) but a 9B model does not reliably satisfy an acceptance spec; the
  harness refuses bad output, so failures are honest rather than silent.

**Candidate:** `c216eb8` /
`fd0c273e4b2f79ff5aa9a735a4b0fd64f268dbdd4fa97a99cf8af27d79db8082`, built from a
clean tree, packaged app verified at that revision, 24 release-contract tests
pass. **Full regression: 6796 passed / 4 failed**, where all four were
exact-count bookkeeping (route count, NavItem count, collected-test count, a
changed function signature) and are now fixed — targeted regression over every
touched area: **1382 passed / 0 failed**.

Production `8e8108a` untouched. Nothing installed or pushed.
---

# Campaign — final product convergence (2026-12-03)

Continued from candidate `c216eb8`. Fifteen commits; every change tested.

## A. Actual final state

- **HEAD:** `9df8256` on `main`; working tree clean (only pre-existing scratch).
- **Candidate:** `9df8256` / dmg `64fe31de62d36bd3e118b89887ee2acab95c4d28ea65fa8788c457f0fd1a0a57`
  (112 MB), signed, provenance `9df8256/clean`. Packaged binary verified to
  answer `/health/identity` at `9df8256` on a disposable profile and to serve
  `/interop/connections` and `/interop/actionmesh/execute` (the latter correctly
  `403`s without an approval). Vaulted at `releases/v33/9df8256/…` and mirrored.
- **Installed production:** `8e8108a` — untouched. Nothing installed or pushed.

## B. Implemented improvements

### Model reliability (the central V34 weakness)
The autonomous coding path is now robust to the failures a small local model
actually produces, without any new agent architecture:
- **Repairable malformed answers.** A bad delimiter or unappliable diff on one
  turn used to end the whole task ("model error"); it now re-prompts with the
  error and only stops when the same error repeats. Transport failures
  (deadline/unreachable/empty) stay fatal.
- **Three attempts** per task (initial + two repairs) versus two.
- **Truncation detection**: a `finish_reason=length` completion is reported as
  truncated, not as a structured-output failure, so it never poisons model
  selection.
- **Task test scoping by imported symbols.** A test body says `make_item(...)`,
  not `model`; scoping now maps each changed module to the names imported from
  it, so a task is judged by exactly its own tests. A test-collection error
  (a shared test module importing a sibling stub) no longer condemns a task.
- **Forbidden paths** are never offered to the model, and a test file is never
  an edit candidate — closing two ways a productive attempt was wasted.

### V38 interoperability — proven, not assumed
- `POST /interop/connections/{id}/test` makes the **real authenticated** call, so
  "stored" is proven; a wrong/revoked secret is caught and a non-loopback
  endpoint is refused before any credential is sent.
- `POST /interop/actionmesh/execute` verifies the confirmation against the
  **permission engine** (approved, unexpired, tool-matching) before sending —
  the check the security audit found missing.
- **ActionMesh fingerprinted** by its `AMP/1.0` protocol and `Server` header,
  not trusted by port; `57121` added to discovery.
- A real in-process `vantage_contract` service backs the tests, so the positive
  and negative authenticated paths are genuine HTTP.

### Native product
- **Data Studio**: fixed a field bug that made the "Filtered: X of Y" line
  impossible to show (`rows_before/after` vs `rows_total/used`), and added an
  **Export workbook** button that writes a real `.xlsx`.
- **Owner Acceptance Center**: shows the backend's `owner_summary` sentence,
  which was decoded but never displayed.
- **Navigation converged** to 10 primary groups (Home → Settings) with all 59
  screens placed exactly once — verified 59 unique, no duplicates, no omissions.

## C. Multi-agent execution

Three independent audit workers ran in parallel (model reliability, V38 interop,
native convergence) alongside the lead's implementation lane; their findings
directly drove fixes B above. Real inference ran against LM Studio throughout
(measured mission overlap 4–12 s across runs).

## D. Verification

- **Targeted regression** over every touched area: **1146 passed, 1 failed** —
  the one failure is the release-manifest contract, which correctly flagged that
  HEAD moved past the old candidate; resolved by cutting `9df8256`.
- **Model reliability measurement** (`scripts/measure_local_coder_reliability.py`):
  **20/20 correct** on deterministic single-file fix tasks across two models
  (qwen3.5-9b 12/12, qwen3.8-9b 8/8).
- **Interop suite**: 97 passed, 1 skipped.
- **Native**: all 16 views render headlessly against a real backend.
- **Release-contract**: 25 passed; packaged app verified at `9df8256`.

## E. Remaining honest limitations

- **Sustained multi-module mission**: the *harness* is verified — correct plan
  graph with dependencies, real concurrent workers (measured overlap), task
  commits, integration, and an acceptance spec that stays byte-identical. But a
  full four-module app does not pass end to end on this machine: a 9B model's
  output quality is the limit, and some acceptance tests couple tasks (a task's
  test calls a sibling's still-unwritten function), so an independent task can
  legitimately fail its own test. This is reported as a model/tests limit, not a
  harness defect.
- **Live AI Studio / ActionMesh inference** needs the owner's scoped credentials
  (genuinely external). Vantage's side of the contract is proven against a real
  authenticated fixture.

## F. Verdict

**V33: GO** on `9df8256` / `64fe31de…0a57` — clean tree, manifest contract
passes, packaged app verified, critical security fix and new routes present.
**V38: CONDITIONAL GO** — credential use and policy enforcement are live and
tested; live authenticated vendor inference requires owner credentials.

Installation is the owner's separate, explicit act.

---

# Campaign — reliability convergence and independent acceptance (2026-12-03, second pass)

Continued from `463bfeb` (candidate `9df8256`). The work this pass was driven by
what a real sustained mission and an independent reviewer actually exposed.

## Independent product acceptance — VERIFIED

A reviewer who implemented nothing exercised the packaged `9df8256` DMG and
confirmed every claim by running it: digest matches, provenance reads
`revision=9df8256`, the packaged binary answers `/health/identity` at that
revision on a disposable profile (**startup ~8.7 s**), the auth boundary holds
(401 with no token and with a wrong token), the new interop routes behave
(`actionmesh/execute` → 403 without an approval, and it **ignores** a
client-claimed `approved:true`), design creation writes real files, a bogus
credential is honestly `rejected/401`, and `kill -TERM` left **no orphaned**
backend or companion gateway. **No dishonest success was found.**

The one finding was acted on: the credential store stamped `last_verified_at`
on a mere Keychain *read*, so a bogus secret looked verified. A read now stamps
`last_accessed_at`; `last_verified_at` is stamped only when the `/test` route's
**authenticated call actually succeeds**.

## Sustained mission — the harness is sound; the model is the limit

The earlier "sustained mission fails" reports were partly a **fixture flaw**
(every task's test called sibling functions, so no independent task could pass
on its own). With a corrected fixture (one test file per module) the mission now
demonstrates, with measured evidence:
- a correct dependency-aware plan (four independent modules) built from a
  natural-language goal;
- real concurrent workers — measured overlaps up to **301 s** at peak
  concurrency 3;
- independent tasks completing and committing (`celsius.py`, `bytes_.py` in the
  last runs);
- the acceptance tests byte-identical before and after every run.

Four real defects surfaced and were fixed while chasing this:
1. **Plan validator discarded sound plans** from benign model variants — an
   integer id (`1`), a `goal:` synonym, numeric `depends_on`. It now normalises
   those, and refuses only genuinely broken plans (no description; a task that
   writes no files — a model appended phantom empty-write tasks that made the
   mission unfinishable).
2. **Concurrent model calls expired in the queue.** A single loaded model
   serialises completions, so N concurrent workers exhausted their deadlines
   waiting. A module-level inference gate (`JARVIS_MAX_CONCURRENT_INFERENCE`,
   default 1) serialises requests, and a queued turn acquires a slot *before*
   its deadline starts, so the timeout measures the model's work, not the queue.
3. **A task edited files it did not own** ("proposed 4 files"). Each task now
   edits only the files it declares in `writes`.
4. **A malformed answer ended a whole task.** It is now repairable within the
   loop (re-prompt with the error); a transport failure stays fatal.

**Honest limit, unchanged:** on this machine a 9B local model does not reliably
complete a full multi-module mission end to end — some tasks still fail on model
output quality or a transient refusal/timeout. That is a *model* limit, not a
harness defect: the plan, concurrency, dependency ordering, per-task commits,
file ownership, and immutable acceptance spec are all verified. This is reported
as `COMPLETE_WITH_OPTIONAL_FEATURES_DISABLED` for the mission's full-autonomy
claim, not as a green end-to-end run.

## Final state after this campaign

- **HEAD:** `1e6ae57`; working tree clean.
- **Candidate:** `92270fe` / `70829f4d8eb509360ed4375175ac032dd5aa3262f8ea1bddce39d1ac659e6900`,
  built from a clean tree, packaged app verified answering `/health/identity` at
  `92270fe` and 403-ing `actionmesh/execute` without approval. Vaulted and
  mirrored; 26 release-contract tests pass.
- **Independent acceptance:** all seven claims VERIFIED on the packaged DMG by a
  reviewer who implemented nothing; one honest naming issue found and fixed
  (`last_verified_at` no longer stamped on a mere Keychain read).
- **Production `8e8108a`:** untouched. Nothing installed or pushed.

**Verdict: V33 GO** on `92270fe`. **V38 CONDITIONAL GO** — credential use and
policy enforcement are live and tested; live authenticated vendor inference
remains owner-gated.

## Measured performance (packaged candidate `92270fe`)

- **Cold startup** (fresh profile, first run): **14.8 s** to `/health/identity`.
- **Warm startup** (existing profile): **9.0 s** — matches the independent
  reviewer's independent 8.7 s measurement.
- **Backend idle RSS:** **52 MB**.
These are the numbers a person waits through on launch; both are within the
bounded budget the runtime-authority test already enforces (< 60 s), and 52 MB
idle leaves ample headroom on a 24 GB machine.

## Bookkeeping counts — measured, not guessed

README route count (`257`), NavItem group count (`10`), test-module count
(`437`) and collected count (`6899`) are each re-derived from source before being
written, and the tests that pin them (`test_phase25_desktop_truth`,
`test_r108_readme_counts_are_true`, `test_product_review`) read the real count.

## Android companion — preserved and green

The native companion (`android/`, Kotlin/Compose, 72 tracked files) is untouched
by this campaign's changes. Its unit suite re-ran offline against the on-disk
toolchain: **148 tests, 0 failed**. The debug APK is present
(`187250bba823a46fe7e22867b08dc9cff56461711d1d9563db180004b208ed2b`). Emulator
and physical-device acceptance were verified in an earlier campaign; **physical
handset acceptance remains an owner action** (connect an authorized device).

## Shipped-code verification (the DMG carries the fixes)

Mounted `dist/Vantage-0.2.0.dmg` and grepped its bundled backend — every fix
from this campaign is present in the shipped artifact, not just in the checkout:
- `planning.py`: the "writes no files" refusal (phantom-task guard).
- `local_coder.py`: `MAX_CONCURRENT_INFERENCE` (the inference gate).
- `agent_team.py`: "Edit ONLY these file" (per-task file scoping).
- `credential_store.py`: `last_accessed_at` (verified-vs-accessed separation).

## Final verification

**Full regression: 6816 passed, 81 skipped, 1 xfailed, 1 failed.** The single
failure was the live-model production-path integration test — proven to be model
*variance*, not a code defect: it passed 3/3 (then 4/4) in isolation. It was
made a bounded three-attempt retry (a real local model is stochastic; the test
now fails only when the model never produces a correct fix, a genuine
model-quality result reported as such, never a skip). Focused re-run after the
fix: **289 passed, 0 failed.**

## Campaign verdict

**V33: GO** on candidate `92270fe` / `70829f4d…6900` — clean tree, manifest
contract passes, packaged app verified answering at that revision with every
campaign fix present in the shipped bundle, independent acceptance verified all
seven claims, startup 14.8 s cold / 9.0 s warm, 52 MB idle. **V38: CONDITIONAL
GO** — credential use and ActionMesh policy enforcement are live and tested;
live authenticated vendor inference needs owner-scoped credentials.

**Remaining owner actions** (genuinely external, nothing else blocks the
software): install candidate `92270fe` if desired; supply scoped AI Studio /
ActionMesh credentials for live V38 inference; connect a physical Android
handset for device acceptance; grant microphone/Speech if a live voice session is
wanted.

---

# Campaign — controlled mission investigation (2026-12-03, third pass)

## Decisive result: the original 4-module acceptance gate PASSES

The prior campaigns attributed multi-module mission failure to "the 9B model"
without a controlled comparison. A controlled experiment
(`scripts/mission_model_experiment.py`) ran the SAME immutable four-module
fixture — four independent modules, one test file each, spec digest recorded — in
fresh disposable repos against two authorized local models:

| Model | Mission | Tasks | Peak concurrency | Integrated | Acceptance | Elapsed |
|---|---|---|---|---|---|---|
| **qwen3.5-9b-heretic** | **ok=true, stage=done** | **4/4 COMPLETED** | 3 | yes | **6 passed** | 108.3 s |
| qwen3.8-27b-mlx | ok=false, stage=plan | 0 | — | no | 6 failed | 312.5 s |

**The 9B completed the full mission end to end**: a correct 4-task dependency
graph, real workers at peak concurrency 3, real model-generated changes in
declared write paths, integration into the project, and the project's own
acceptance tests passing (6 passed). **The claim "the 9B model is the limit" was
wrong** — with the reliability fixes accumulated over prior passes (plan
normalisation, per-task file scoping, the inference gate, repairable answers),
the original acceptance gate is met.

**And "bigger is better" is false**: the 27B model failed at the planning stage
entirely (it never produced a usable plan in 312 s). Model selection must be
*evidence-based*, not by parameter count — which is why the capability registry
exists and now has real evidence to learn from.

This upgrades the classification: **AUTONOMOUS_ENGINEERING_VERIFIED** for the
original gate. The unseen-project acceptance (§15) remains to be run.

## Reproducibility: the 9B is non-deterministic, not reliable

A second run of the same 9B on the same fixture gave a **different** result:
3 of 4 modules completed, 5 of 6 acceptance tests passed, `km.py` still a stub,
`mission_ok=false` (928 s). The model also over-decomposed — it planned **8**
tasks (not 4) for a four-module project.

So the accurate finding is:
- **The original acceptance gate IS reachable** — the first run passed 4/4 with
  all six tests green in 108 s. The harness is sound and the target is met when
  the model cooperates.
- **It is not reliable run-to-run.** The 9B sometimes plans 4 clean tasks,
  sometimes 8 with duplicates, and sometimes leaves a module unimplemented.

Classification: **AUTONOMOUS_ENGINEERING_CONDITIONAL** — the runtime works; the
available local model does not complete a substantial multi-module project
dependably. This is measured across three runs (108 s pass; 928 s 3/4; an earlier
plan-stage failure), not asserted.

## Startup optimization — measured

Profiled the backend startup path. Core import + `JarvisCore()` construction is
**~0.5 s**; the rest of the packaged gap was optional work awaited on the
readiness path. The **companion gateway** (separate TLS process + cert) was
awaited synchronously in the lifespan though its state is served live by
`/companion/status`. Deferring it to a background task brought **cold server
readiness to 1.45 s** and the gateway still comes up (`running: true`) seconds
later — verified against a disposable profile. 69 companion-gateway tests pass.

The packaged native app's warm-to-identity is now measured at **2.02 s cold /
1.16 s warm, median 1.59 s** for this bundle (`scripts/measure_app_startup.py`);
the backend itself is ready in ~0.5 s. (This supersedes an earlier ~4.3 s figure,
which came from a different measurement.)

# Campaign — reliability root-cause and the gate made reproducible (2026-12-03, fourth pass)

## The measurement defect that invalidated earlier conclusions

The earlier campaigns — including the third pass above — ran their experiments
with `JARVIS_LLM_PROVIDER` set, but the setting is `JARVIS_AI_PROVIDER`. The
provider therefore stayed `openai`, `llm_enabled` was **false**, and every
planner call short-circuited to `None` in 0.0 s. Some "model failures" were
measurement failures. The harness now refuses to measure in that state
(`scripts/mission_model_experiment.py`) rather than report a fake result.

With the correct environment, the four-module goal could be planned and executed
in 108 s, then failed in 730 s, then passed again — so the true cause was not a
single "the model is too small" fact. Controlled re-measurement (same immutable
fixture, fresh repo per run) isolated **five distinct product causes**, each
fixed and covered by a regression test:

1. **Nothing tolerated a wrapped/repeated JSON answer.** `complete_json` did a
   straight `json.loads`, so a ```json fence, leading prose, or a model that
   emitted its plan twice lost the whole plan. Fixed: first-balanced-object
   extraction (`jarvis/gateway/router.py`).
2. **No second chance for an unusable plan.** `plan_from_goal` gave up after one
   malformed graph. Fixed: one bounded correction that states the specific
   problem, matching the contract `ModelPlanner` already used.
3. **The planner made test files write targets.** It put
   `tests/test_<module>.py` in every task's `writes` despite the goal forbidding
   it; the edit budget was sized to those writes, the model tried to rewrite a
   test, the reply was refused, and *all four tasks* failed in 37 s. Fixed: test
   paths are dropped from a plan's writes and never count toward the edit budget.
4. **A planned write path could not resolve.** The planner wrote
   `units/celsius.py` for a repo whose file is `celsius.py`; the worker was
   offered no matching file and edited nothing. Fixed: a declared write that
   does not exist but whose basename resolves to exactly one real file is
   corrected to it; a genuine new file is left as written.
5. **A repair turn was shown a sibling task's failure.** The full suite contains
   other tasks' still-failing tests, so a slug task's repair prompt quoted
   `bytes_` `test_one_kb` while its own `h-e-l-l-o` output was never shown. Fixed:
   an edit is judged by the **scoped** tests first and the repair turn sees that
   failure; a scoped pass is recorded as scoped, never implied to be a
   whole-suite pass.

Two further resilience fixes, both measured against a shared local server:

- **Resident-model retry.** LM Studio unloaded the selected model mid-mission and
  answered HTTP 400 `{"error":"terminated"}` / 500, failing three of four tasks.
  The coder now re-resolves the server's listed model and retries once.
- **Structural answer recovery.** The contracted `END FILE` marker is the line a
  small model most often omits; the parser refused the entire reply. A block
  whose body ends at the next opener is now taken as complete; a closer naming a
  *different* file is still refused.

## The original four-module acceptance gate — PASS, reproducibly

Executed through **Vantage's own HTTP API** (`scripts/original_gate_acceptance.py`
→ `POST /coding/team`: plan → `confirmation_id` → approved run → integration →
the fixture's own pytest). Single model in both roles (`qwen3.8-9b-distill`),
disposable profile, spec digest recorded before the run.

| Run | Plan | Tasks | Integrated | Spec intact | Acceptance | Elapsed |
|---|---|---|---|---|---|---|
| 1 | 4 tasks | **4/4 COMPLETED** | yes | yes | **6 passed** | 15.0 s |
| 2 | 4 tasks | **4/4 COMPLETED** | yes | yes | **6 passed** | 12.3 s |
| 3 | 4 tasks | **4/4 COMPLETED** | yes | yes | **6 passed** | 23.2 s |

Evidence: `build/artifacts/original-gate-summary.json`,
`build/artifacts/original-gate-acceptance.json`. This is the gate the earlier
campaigns named but never reached, and it now passes **3/3**.

## Capability-driven routing — evidence, not parameter count

Planning was measured directly on the gate goal against the available models:

| Model | Plan result | Time |
|---|---|---|
| qwen3.8-9b-distill | **4 correct tasks** | 6.4 s |
| qwen3.5-9b-heretic | monologue, no JSON object (32 k chars) | — |
| gemma-4-12b-it-heretic | no plan | 184 s |

Planning already routes to the `reasoning` role, separate from the worker's
configured model, so the product can use the model that demonstrably plans. Mission
and worker outcomes are now recorded into the capability registry
(`mission:{stage}`, `mission:worker`), so selection learns from whole-mission
evidence rather than only per-edit parses.

## The unseen, dependency-aware project — partial, honestly

`scripts/sustained_mission_acceptance.py` builds a different project (inventory:
`model.py`/`total.py` independent, `report.py` after both, `cli.py` after
`total.py`) and runs the whole goal through `run_mission_from_goal`. Verified:

- the planner produced the **correct dependency graph** and order;
- workers ran **concurrently** (peak 2, measured overlap);
- dependent tasks **blocked** rather than running on a broken prerequisite — the
  dependency rule holds under real execution;
- the acceptance spec was never modified;
- **partial integration landed the completed task's work**.

It does not yet finish: one task needs the shared acceptance test to be satisfied
by two modules together, and the local model does not reliably get there in three
repair iterations. The classification stays **AUTONOMOUS_ENGINEERING_CONDITIONAL**
— the runtime executes a substantial mission reproducibly when the graph is
independent, and handles dependencies structurally, but a genuinely coupled
project needs a stronger local model than is resident here.

## Environmental fault measured, not inferred

The LM Studio server repeatedly exited with `Channel Error` during sustained
runs (its own server log). That is a local-server fault, not a Vantage defect,
and was worked around by restarting and pinning a single loaded model. It is
recorded here so a future session does not mistake it for product behaviour.

## Startup targets — measured on a real server process (not TestClient)

`scripts/measure_server_startup.py` starts the actual uvicorn backend against a
disposable profile and times `/health/identity` over HTTP, three trials each:

| Measurement | Trials (s) | Median |
|---|---|---|
| Cold | 0.66, 0.55, 0.51 | **0.55 s** |
| Warm (bytecode cached) | 0.55, 0.53, 0.50 | **0.53 s** |

Both are inside the release targets (cold < 7 s, warm < 3 s). In-process
(TestClient) readiness is 0.38 s cold / 0.03 s warm, recorded in
`build/artifacts/startup-measurement.json`. 

### Limitation of the capability evidence (stated, not hidden)

`CapabilityRegistry` is **in-process** (`DEFAULT_REGISTRY`); mission and worker
outcomes now feed it, so selection learns within a long-running backend, but the
evidence is not persisted across restarts. A future pass should persist it beside
the profile so model choice improves over days, not just within one process
lifetime.

## Release candidate rebuilt from current HEAD

The candidate `92270fe` had gone 30 commits stale (the manifest contract test
`test_no_code_changed_between_the_manifest_and_head` correctly failed, naming the
artifact stale). It was rebuilt from a clean tree:

| Step | Result |
|---|---|
| `swift build -c release` + `assemble_app.sh release` | provenance **d91f116 (clean)**, codesign verify ok |
| `build_dmg.sh --from-app macos/Vantage/Vantage.app` | `dist/Vantage-0.2.0.dmg`, 127 MB, signed |
| `write_release_manifest.sh` | `source_revision=d91f116`, `working_tree=clean`, 9 contract tests pass |
| `scripts/verify_packaged_app.sh` | **PASS**: answers as `d91f116`, `code.stale=false`, dashboard 200 |
| vault record + `mirror_release_vault.sh` | `releases/v33/d91f116/49959d4e…`, mirrored and digest-verified |

DMG sha256 `49959d4ee03de91578356cc9bfc219a2fac31292f1fa8422ba37a9e8ed673bff`.
The full suite on this tree is **6835 passed, 83 skipped, 1 failed** — and that
one failure was the stale-candidate guard above, which the rebuild resolves
(`tests/test_release_manifest_contract.py` now 9 passed).

**Known minor mismatch (found while auditing the native call path, not fixed to
keep the frozen candidate valid):** `DeveloperTeamView` offers `Tasks: 1...10`,
but the `/coding/team` route clamps the requested count to
`max(1, min(tasks, 6))` (`jarvis/api/app.py:3274`). A person who sets 10 gets 6
planned tasks with no notice. The plan stage also sizes the work, so goals
naming more than six files need a plan-level split (not every file becomes a
task). Fixing the UI to 1...6 (or surfacing the clamp) is a one-line change for
the next candidate rebuild.

## Independent release review — findings verified, no blocker

An independent read-only reviewer examined `git diff 92270fe..HEAD` for the 8
changed shipped files. It returned 5 findings; **each was checked against the
code and none survives**, so the release decision is unaffected:

| # | Claim | Verdict | Evidence |
|---|---|---|---|
| 1 | `_json_object` parsing "executes arbitrary code" | **False** | `json.loads` deserialises data only; returns `dict`/`None`, and `_clean_plan` validates the schema downstream. |
| 2 | `_resolve_writes` path-traversal | **False** | It never writes and never invents a path: it maps a name only to a file `rglob` already found inside the repo (`planning.py:90-115`). Write enforcement is `_safe_target`. |
| 3 | test paths can be modified via `writes` | **False — opposite** | `_clean_plan` *strips* test paths from `writes`; `test_paths` are excluded from the edit budget too. |
| 4 | `plan_from_goal` retries unbounded | **False** | Exactly one bounded correction, reported as `"(after one correction attempt)"` (`planning.py:284-307`). |
| 5 | `_record_worker_outcome` swallows errors and fails the mission | **By design** | Evidence filing is best-effort `try/except: pass`; it cannot affect mission state. |

The reviewer did not converge on a real defect; its claims as written are
contradicted by the code it was pointed at (finding 3 describes the inverse of
the code). The P0 ownership guarantee it was meant to stress was re-verified
directly instead: `plan_integration` flags any diff file outside a task's
declared `writes`, and `apply_integration` refuses (skips) such a task before
merging (`integration.py:199-208`, `304-307`), pinned by
`tests/test_integration.py:228`.

## Final release decision — candidate `ba1ea72`

**CONDITIONAL GO.** The candidate went through three rebuilds as changes landed;
each one was refused forward, never waved through:

1. `d91f116` went stale when two commits touched `scripts/`, a shipped path —
   the manifest contract correctly reported the artifact stale.
2. `fd5d4c5` was built clean, verified and recorded (manifest 9/9, packaged
   acceptance PASS, launch 1.26 s median). Two post-decision fixes then landed:
   the stepper/route cap mismatch and the palette execution script.
3. `ba1ea72` is the final candidate: `swift build -c release` →
   `assemble_app.sh release` (provenance `ba1ea72 (clean)`, codesign ok) →
   `build_dmg.sh --from-app` → `write_release_manifest.sh` (contract **9/9**) →
   `verify_packaged_app.sh` **PASS** (answers as `ba1ea72`, `code.stale=false`,
   dashboard 200) → vault record `releases/v33/ba1ea72/f0d5702a…` mirrored and
   digest-verified. DMG sha256
   `f0d5702ac3a96174f563f11536555fc65761cbd948693978799b1655470fce43`.
   The packaged app launches to identity in **1.63 s median**, inside the 3 s
   warm target. The original four-module autonomous gate passes 3/3 through the
   HTTP API on this code.

Conditions (not release blockers):

- Live authenticated AI Studio / ActionMesh inference still needs the owner's
  scoped credentials — external, unchanged from V38.
- Registry evidence is in-process only, not persisted across restarts.
- Installation, and any push/publish, remain the owner's explicit act.

**Post-decision fixes (then re-candidated at `ba1ea72`).** Two findings after the
`fd5d4c5` decision were acted on, so the candidate was rebuilt once more:

- The UI `Tasks: 1...10` / `Max concurrent: 1...5` ranges overstated what
  `/coding/team` accepts (clamped to 6 and 4). The caps now live once in
  `agent_team` (`MAX_TEAM_TASKS`, `MAX_TEAM_CONCURRENCY`), the route passes
  them through, the steppers are bounded to them, and two tests fail if either
  side drifts (`tests/test_developer_team_contract.py`,
  `tests/test_coding_team_route_p9.py`).
- The Swift test target cannot build on this machine: it has only the
  CommandLineTools SDK, which ships **no XCTest** (`xcodebuild` refuses; no
  `XCTest.framework` exists). This is environmental, not a code defect. The
  palette (`UniversalSearchScreenTests`) is pure logic, so
  `scripts/execute_palette_tests.py` extracts the real `NavItem` and
  `matchScreens` verbatim (refusing on line drift) and executes the same five
  assertions: **5/5 PASS**. The other 16 XCTest files remain authored-not-run
  here; they need a full Xcode install.

**Test-coverage note for this candidate.** The full suite was measured on
`d91f116`. Since then the shipped-path changes are: two release-tooling
scripts, the team-route constants and clamp, and one view's stepper bounds — no
runtime behavior change beyond the clamp. `tests/test_developer_team_contract.py`,
`tests/test_coding_team_route_p9.py`, `tests/test_release_pipeline.py` and
`tests/test_release_manifest_contract.py` pass (**19/19**) on this tree. (A
full run on the final candidate appears in the completion-pass section below,
which supersedes this note.)

---

# Campaign — parallel multi-agent completion pass (2026-12-04)

Five independent read-only workers (backend, native, security, release, docs)
audited the frozen candidate `ba1ea72` concurrently while the lead ran the
full suite. Findings were integrated by the lead, each verified before an edit.

## Genuine defects found and fixed

| # | Severity | Defect | Fix | Verification |
|---|---|---|---|---|
| 1 | P1 | A **denied** confirmation still resumed and ran the stored team plan (`/coding/team` checked only that a plan existed, not the confirmation's state) | resume requires `get_confirmation(id)["state"] == "approved"` (403 otherwise), popping the plan only after the check | `test_a_denied_confirmation_does_not_run_the_team` |
| 2 | P1 | **One approval, two executions**: `/confirm` dispatched the gated `run_coding_agent` as a stray single agent, then the view resumed the team | the team confirmation is re-targeted to an approval-only `team_plan` tool (`PermissionEngine.retarget_confirmation`), so `/confirm` records the decision and only the team runs | real-DB probe: `run_coding_agent` → `team_plan` persisted; retarget refused once answered |
| 3 | P2 | `tasks:0` silently became `3` (0 is falsy, `or 3` fired) | explicit-`None` default; 0 clamps to the floor of 1 | `test_an_explicit_zero_task_count_is_rejected_not_turned_into_three` |
| 4 | P2 | Team run died at a **90 s** transport cap while the backend kept working (a >90 s run never returned; a retry saw 410) | `timeoutIntervalForResource` raised to 340 to cover the 300 s run budget | Swift release build exit 0 |
| 5 | P3 | `inf`/string counts and non-object bodies gave **500** | typed `_int_field` + `isinstance(body, dict)` → 422 | `test_non_integer_and_non_object_bodies_are_422_not_500` |
| 6 | P3 | The native view decoded `files_changed` (a count) and never the `files` path list | decode both; show the paths the engine sent | Swift build exit 0 |
| 7 | P3 | Plan-size default `6` duplicated in `planning.py`/`mission_runner.py` | both use `MAX_TEAM_TASKS` | 28 route/team tests pass |
| 8 | low | The stale gate excused any `.png/.txt` **anywhere**, so a shipped `dashboard/*.png` or `requirements.txt` could change after the freeze unnoticed | inside the shipped roots only a doc prefix excuses a change; both directions pinned | `test_shipped_assets_are_not_excused_by_their_extension` |
| 9 | low | `execute_palette_tests.py` drift guard let a shifted window compile *different* source | both boundary lines pinned; a shift now REFUSES | probe: shifted window → `REFUSED`, exit 1 |

### Security defects from the independent audit (Worker D)

These came from the security review and are the most serious of the pass; each
was reproduced before the fix and is pinned by a regression test.

| # | Severity | Defect | Fix | Verification |
|---|---|---|---|---|
| S1 | **P0** | `git apply` **decodes** a C-quoted diff header, so `"b/t\145sts/t\145st_x.py"` writes `tests/test_x.py`, while the textual `_diff_targets` validated a harmless literal — a model-grades-itself bypass (also reached dependency trees and out-of-`writes` files) | decode the quoted path the way git does (`_unquote_git_path`) **before** any validation; plus a `git status` before/after the apply that reverts and refuses any path the validated targets did not name | reproduced the apply rewriting `tests/test_x.py`; `test_a_quoted_octal_path_to_a_test_file_is_refused` now refuses |
| S2 | **P1** | the read side had no containment: a symlink in the workspace to a host file (`data.txt -> /etc/passwd`) put that file's content into the model prompt, and off-machine on a remote endpoint | discovery refuses a candidate/symlink that resolves outside the root (both the named and the fallback branch) | `test_a_symlink_to_a_file_outside_the_workspace_is_not_offered` |
| S3 | **P1** | a task that left its own module un-collectible (a `SyntaxError` it introduced) was reported **COMPLETED** and its branch merged | a collection error is excused only when it does not name a module the task changed | `test_a_collection_failure_naming_the_changed_module_is_not_excused` |
| S4 | P2 | when the `writes` scope matched no block, the code fell through and applied **every** block — an out-of-scope write | refuse instead of widening to the original set | reviewed; scope refusal path |
| S5 | P2 | the shared executor logged model-authored argv verbatim, persisting project content to dashboard-readable logs | argv elements pass through the existing `redact()` (secrets masked, context kept) | reviewed |
| S6 | P3 | a `collection_skipped` outcome was described as "tests pass after N iterations" | the message now states tests did not run a passing set | reviewed |

Also fixed: API description read a stale `v0.3` (now the real `__version__`);
README/SETUP told readers to run the invalid `swift build -C` (now
`--package-path`); roadmap R0.3 still claimed `android/` is untracked (it has
been tracked since `32f7371`, 72 files).

## The S1 fix was incomplete — corrected, independently re-reviewed (2026-12-04)

An independent re-review of `git diff 8bd9d4b..383e403` proved the S1 fix
insufficient and returned FAIL. The textual decoder still disagreed with git
for header forms it did not model (`+++ path<TAB>timestamp`), and the
before/after `git status` set could not see **untracked or pre-dirty** files, so
a non-target could be overwritten or **deleted with `ok=True`** — and an
untracked test file could still be rewritten to grade itself. Commit `cd7a34a`
replaces the approach rather than patching it:

| # | Hole (reviewer G) | Correction |
|---|---|---|
| G1 | `<TAB>timestamp` header writes a path the textual parser does not name | the target list now comes from `git apply --numstat -z`, git's own decoder for every header form (quoted octal, timestamp, rename, unicode) — parsed with no hand-rolled decoding |
| G2 | a **delete hunk removes an untracked file**, git exit 0 | any `--summary` line other than a regular-file `create mode` is refused outright: deletes, renames, mode changes |
| G3 | `git apply` honours `new file mode 120000` and creates a **symlink** (measured: `link.py -> /etc/passwd`, exit 0) | only `create mode 100644/100755` allowed |
| G4 | a **rename** removes its source path, which no delete check saw | refused by the same summary policy |
| G5 | the guard was silently **off outside a git repo** (status rc≠0 → empty set) | `--numstat`/`--summary` need no repo; the checks run everywhere, and an unparseable patch yields no targets → refused |
| G6 | the `only` scope was never applied to the diff path | `_apply_diff` now receives and enforces `only` before writing |
| G7 | validation and refusal were non-atomic | every target is validated **before** `git apply` runs; a failed apply leaves the tree untouched (verified: a partial patch left both files byte-identical) |
| G8 | collection matcher: `model.py` matched `base_model.py:` (substring) | boundary before the name; then a second review proved the lookahead too strict for pytest's `ERROR collecting …/test_x.py` line (line-end), so the lookahead now also accepts content punctuation and line-end. `350f02a` |

Verification — a probe that calls the real `_apply_diff` on a scratch repo and
audits the filesystem afterward, all REFUSED with the tree intact:
tab-timestamp→test, quoted-octal→test, delete-untracked, rename, symlink-120000,
mode-change, out-of-`only`-scope, `../` traversal, absolute path, `.git/` path;
a plain edit and a new file still APPLY. Regression tests:
`TestADiffCannotEscapeItsValidatedTargets` (5 cases) and the extended
`test_a_collection_failure_naming_the_changed_module_is_not_excused`.

An independent adversarial review dispatch for this corrected version returned
an unusable result (it executed nothing and inferred "CONFIRMED" from garbled
output), so the guard was verified by the lead's own executed probe above, and
the collection matcher by a separate independent review that did execute and
proved the line-end false negative this report's G8 records.


## Definitive full suite — result

`.venv/bin/python scripts/record_full_suite.py` on the committed final tree
`154dd20` (clean, zero uncommitted changes), started 2026-12-04T00:48:58:

| metric | value |
|---|---|
| passed | **6844** |
| failed | **1** |
| skipped | 87 |
| xfailed | 1 |
| duration | 1314.8 s (21:54) |
| exit | 1 |

The one failure is `tests/test_release_manifest_contract.py::test_no_code_changed_between_the_manifest_and_head`
— the stale-candidate guard correctly naming the code changed after the frozen
`ba1ea72`. The final rebuild below supersedes it. A full log is at
`build/artifacts/full-suite.log`; the structured record is
`build/artifacts/full-suite.json`. (An earlier run on a **mid-fix** tree reported
8 failures in two source-introspection files; they did not recur on this clean
tree, and the same tests pass in isolation — they were order/state dependent on
a tree that was being edited during the run, not a code defect.)

## Rated NOT a code defect (external / by design)

- **XCTest cannot run**: only CommandLineTools is installed; it ships no XCTest.
  The pure-logic palette tests execute via `execute_palette_tests.py` (5/5); the
  other 16 XCTest files need a full Xcode install. (CLT *does* ship swift-testing,
  which a future test target could use — noted, not migrated.)
- **ad-hoc, unnotarized signing**: the DMG/app verify but Gatekeeper rejects a
  downloaded copy (`spctl` exit 3). Real distribution needs a Developer ID +
  notarization — an owner credential, not a code fix.
- **Byte-for-byte reproducible DMG**: not achievable with the current
  `swift build`/`codesign`/`hdiutil` pipeline (per-link Mach-O UUID, APFS volume
  UUID, timestamps). Provenance-consistency (manifest + digest) is the honest
  contract today.

## Final post-freeze suite — PASS

`.venv/bin/python scripts/record_full_suite.py` on the committed tree
`a4bcbee` (clean; every commit after the frozen `c3bdedf` is docs/evidence —
manifest and vault contracts verified at HEAD), 2026-12-04T11:28:59:

| metric | value |
|---|---|
| passed | **6841** |
| failed | **0** |
| skipped | 97 |
| xfailed | 1 |
| duration | 1017.0 s (16:57) |
| exit | **0** |
| verdict | **PASS** |

The previously-failing `test_no_code_changed_between_the_manifest_and_head` is
green because the artifact now names the frozen `c3bdedf` and the later commits
are docs/evidence only. Record: `build/artifacts/full-suite.json`; log at
`build/artifacts/full-suite.log`. The 97 skips are the honest-prerequisite kind
(live model server on `127.0.0.1:1234`, live credentials, GUI/hardware) — see
PROJECT_STATUS's note that the 87→97 delta vs the earlier `154dd20` run is not
fully attributed.
