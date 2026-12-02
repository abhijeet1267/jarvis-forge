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

**V33: GO** — candidate `3442a30` is built from a clean tree, the manifest
contract passes, the packaged app is verified, and the critical token-exposure
defect is fixed and regression-tested. Installation is the owner's separate act.

**V38: CONDITIONAL GO** — the security architecture and interop clients are
complete and the credentials route is live; the native config screen and live
authenticated inference remain (the latter needs owner credentials).

Production `8e8108a` untouched. Nothing installed or pushed.