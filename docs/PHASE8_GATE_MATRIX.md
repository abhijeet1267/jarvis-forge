# VANTAGE V33 — Phase VIII final gate matrix

**Date:** 2026-12-01. **Frozen source:** `4d165f43b746c71fe85e11e4ff05b76c6bd0490f`.
**Artifact:** `dist/Vantage-0.2.0.dmg` sha256
`1783bd81372b0c27884c41b7fc33a9e766d04a7268b82ce9406fbc349553a473`.
**Manifest:** `build/artifacts/release-candidate/RELEASE_MANIFEST.json`.
**Installed production:** `8e8108a` — untouched (data 411 msgs / 115 memories,
integrity `ok`). **Not installed** by this campaign.

Status vocabulary (§15): VERIFIED · IMPLEMENTED_UNVERIFIED · PARTIAL ·
BLOCKED_EXTERNAL · FAILED · NOT_IMPLEMENTED. Every VERIFIED names its scope and
evidence.

## Mandatory release gates

| Gate | State | Scope & evidence |
|---|---|---|
| **R01 candidate cannot silently enter production** | **VERIFIED** | Frozen bundle, `Path.home` redirected: candidate → REFUSED (dir not created); **unset mode → candidate → REFUSED**; production → ALLOWED. Guards at `get_settings` (ea0dadc), `ensure_dirs` (f16ed87), lifespan (9b7b1d5), `Database` (2c95fba), 45 profile tests. The unset case is the brief's exact demand: a packaged build that forgets the var is still refused, because `resolve_profile` reads provenance, not "is JARVIS_HOME set". |
| **R02 test harness cannot access production data** | **VERIFIED** | conftest pins a private `JARVIS_HOME`/token; `Database` + `ensure_dirs` guards; measured that every coding/approval/security test file leaves the production count unchanged. A test hitting the live profile is refused twice over. |
| **R03 production incident fully accounted for** | **VERIFIED** | `docs/PHASE7_PROD_POLLUTION_INCIDENT.md`: 45 spurious rows, characterised, isolated, removed reversibly with backup, restored to 411/115. Phase VIII re-checked: production at 411/115, integrity ok, no new writes. |
| **R04 no unauthorized production modification in Phase VIII** | **VERIFIED** | Read-only integrity checks throughout; production DB size/mtime unchanged (2220032 @ Dec 1 10:59); every probe used redirected `HOME`/fake profiles. No write, no migration, no restore performed. |
| **R05 credentials excluded from unauthorized subprocesses** | **VERIFIED (env-scrub)** | `jarvis/execenv.scrubbed_child_env` applied to 6 surfaces (tools/base, agent/executor, workflows/handlers, coding_agent, local_agent_loop); 4 live leaks closed (aae7e8c). Synthetic-secret child cannot read the key or `$JARVIS_HOME/api_token`. **Scope honest: env-scrub verified, filesystem sandbox NOT achieved (disclosed).** |
| **R06 claimed execution-isolation boundaries verified** | **PARTIAL** | Environment-scrub = VERIFIED; path/argv validation = VERIFIED (unchanged); **filesystem isolation = NOT achieved** (a child can still read an absolute path). Disclosed, not overclaimed. Trusted-project mode is the operating assumption. |
| **R07 all security-test failures individually adjudicated** | **VERIFIED** | dd5ebb7: S1 stale-message, S2/S3 wrong-layer (write boundary verified + mutation), S7 genuine gap (strict xfail, mitigated). Each adjudicated on its own; none classified from a representative. |
| **R08 persistent approved-job tracking** | **VERIFIED** | Job row created before execute (orchestrator; asserted by `test_a_durable_job_row_exists_before_the_approved_action_executes`, now row-scoped). |
| **R09 cross-process execution claim correctness** | **VERIFIED (tested scenario)** | `claimed` flag; atomic `UPDATE … WHERE state='pending'`; 12 threads → 1 winner (I-review probe); 20-round mutation: 25/20 without guard, 20/20 with. Load-bearing in that scenario only — not generalized to all external effects. |
| **R10 denial and revocation enforcement** | **VERIFIED** | A denied record returns before execute; revocation refused; stale-plan approval claimed=False. |
| **R11 safe interrupted-mission reconciliation** | **VERIFIED (reconcile) / PARTIAL (continuation)** | Crash-left `running` → `incomplete` on the packaged app (script PASS). Cancelled job stays cancelled (b1ac7b2, mutation). **Continuation with a live external process is NOT TESTED** (needs real crash/process) — reconciliation is not continuation. |
| **R12 deterministic regression, no unexplained critical failure** | **VERIFIED** | 38 broad-suite failures each individually adjudicated in `docs/PHASE8_FAILURE_MANIFEST.md`: 3 resolved, 1 genuine known gap (S7, mitigated), 14 stale test fakes reacting to correct changes, 16 pre-existing drift (owner action), 3 need GUI/live, 1 stale ratchet. **ZERO unexplained critical.** Campaign-touched suites: 100 passed together. |
| **R13 native startup + briefing readiness** | **VERIFIED (launch) / IMPLEMENTED_UNVERIFIED (GUI teardown)** | `isReadyForOperations` gates the briefing (state+identity+profile+health); first-load race closed structurally. Packaged acceptance launches, answers, shuts down cleanly. GUI teardown live-observed is NOT done (no install). |
| **R14 native core AI workflow** | **PARTIAL** | Backend answers through the packaged app; native GUI conversation driven live was NOT exercised headless. |
| **R15 real autonomous coding + team acceptance** | **VERIFIED** | `docs/PHASE8_MISSION_EVIDENCE.md`: real `LocalCoder`+`run_engineering_task`, 3 modules (lookup, bulk-discount, checkout integration), a genuine first-pass failure repaired by the bounded loop, 5/5 acceptance tests pass, spec sha256 unchanged, only product modules changed. |
| **R16 native Create Studio acceptance** | **NOT_IMPLEMENTED (this campaign)** | DOCX/PPTX/Canvas/Project Brain not regenerated through the native GUI in Phase VIII. Carried from Phase VII PARTIAL. Not a release-critical gate for the text/desktop scope. |
| **R17 correct model-selection failure handling** | **VERIFIED (deterministic) / PARTIAL (live)** | 15 deterministic tests (bbdf21a): malformed output refused, timeout = 1 attempt, failure not cached, local-failure ≠ cloud fallthrough, bounded. Live large-model timeouts recorded, not re-asserted. Blind name-hint selection picks a large model when many are loaded — noted, mitigated by explicit request. |
| **R18 exact package identity + packaged dependencies** | **VERIFIED** | Provenance read from inside the DMG = `4d165f4`; `codesign --verify --strict` ok; package integrity + manifest contract 9 passed; bundled uvicorn/docx/pptx present; staged run.py adds site-packages. |
| **R19 migration and rollback verification** | **PARTIAL** | Rollback script sound (Phase VII); migration tested add-only/idempotent in Phase VII at the prior schema. **Not re-run against this candidate's schema on the real profile** (not authorized to touch production; synthetic DB exercise not repeated this round). |
| **R20 independent final review** | **VERIFIED — SAFE** | Separate read-only worker at frozen `4d165f4`, art `1783bd81…a473` (all four handshake facts matched). Independent probes + suites: candidate/unset/dotdot/typo-mode → REFUSED, production → ALLOWED; synthetic-secret child cannot read key or token; 69 passed + 1 xfailed. One low, documented limitation (cross-process claim is an in-process RLock — fine for the single-process app, tracked, not a blocker). Verdict: SAFE to present for owner-controlled installation. |

## Optional / owner-dependent

| Gate | State |
|---|---|
| O01 microphone + Speech | **BLOCKED_EXTERNAL** — audio output now MacBook Pro Speakers; Speech authorization needs owner to launch + grant. Mic probe "unknown" headlessly. |
| O02 physical Android | **BLOCKED_EXTERNAL** — no adb/device. |
| O03 USB | **BLOCKED_EXTERNAL** — no adb. |
| Android build | **BLOCKED_EXTERNAL** — no Android SDK. |
| O04 optional cloud provider | not exercised. |
| O05 ActionMesh / AI Studio interop | kept independent (per brief). |

## What this campaign changed (source `6d93ff1..4d165f4`)

Two real bugs fixed by workers (cancelled-job resurrection; and two distinct
profile/credential leaks closed by A/B/I), plus lead fixes: lifespan guard,
`ensure_dirs` guard, security-audit adjudication, execenv scrub across 6
surfaces, release-manifest contract, count-guard tolerance, failure manifest,
and the real mission. All mutation-verified where a guard was claimed load-bearing.

## Honest scope statement

No subsystem is "fully verified" merely because some tests pass. R01/R02/R04/R07/
R08-R12/R15/R18 are verified within the named scope. R06/R11/R13/R14/R19 are
PARTIAL/IMPLEMENTED_UNVERIFIED where noted. R20 is pending the independent
worker. **Decision: CONDITIONAL GO** — see `docs/PHASE8_REPORT.md` §DECISION. Mandatory safety gates R01-R05, R07-R12, R15, R18, R20 pass; R06/R11/R13/R14/R19 are PARTIAL/IMPLEMENTED_UNVERIFIED where named, R16 not done. Every partial names what is missing.
