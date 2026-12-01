# V34–V38 remaining-work ledger (resume from here)

Machine-readable intent, human-readable table. Base: `5214b1d`. Update this file
as tasks complete; do not restart the campaign. Legend: state ∈
READY, RUNNING, WAITING_DEPENDENCY, WAITING_APPROVAL, BLOCKED_EXTERNAL,
REVIEW_REQUIRED, FAILED, COMPLETED_UNVERIFIED, VERIFIED.

## V33 — secure stable release

| ID | Task | State | Evidence / blocker |
|---|---|---|---|
| V33-1 | 4-layer profile isolation (get_settings, ensure_dirs, Database, lifespan) | **VERIFIED** | native bundle refuses candidate+unset, allows production (R01 proof on 5214b1d) |
| V33-2 | S7 prompt-injection mitigation | **PARTIAL** | nonce fence + data-not-instructions rule; genuine deeper gap → xfail(strict) |
| V33-3 | Credential subprocess scrub (suffix-based) | **VERIFIED** | 10 passed; independent F1 fixed |
| V33-4 | Companion health + pair routes + allowlist pin | **VERIFIED** | v33-defects 56 passed; port-in-use defect fixed |
| V33-5 | Candidate build with latest fixes | **VERIFIED** | 5214b1d dmg 69d33535; packaged acceptance + R01 |
| V33-6 | Native GUI acceptance (startup/briefing/Studio live) | **WAITING_APPROVAL** | needs owner GUI session; HTTP readiness verified |
| V33-7 | Production-schema migration (R19) | **BLOCKED_EXTERNAL** | not authorized to touch production; needs isolated prod-schema copy |
| V33-8 | Install candidate | **WAITING_APPROVAL** | owner must authorize digest 69d33535…c87a76 |

## V34 — autonomous Developer OS

| ID | Task | State | Evidence / blocker |
|---|---|---|---|
| V34-1 | Concurrent dispatcher (per-task worktrees, dep ordering) | **VERIFIED** | 3-worktree live mission, measured overlap 12.2s, dep edge honoured |
| V34-2 | Real 3-worker model-backed mission + genuine repair | **VERIFIED** | spec 10/10 unchanged, sha256 before==after; repair of real dedup bug |
| V34-3 | Native Developer Studio live UI | **BLOCKED_EXTERNAL** | needs owner GUI; SwiftUI views exist |
| V34-4 | NL goal → validated task graph | **VERIFIED** | jarvis/coding/planning.plan_from_goal; rejects cycle/missing-dep/ownership; model can't grant perms; 10 passed (d2d5fa6) |
| V34-5 | Provider adapters (Claude Code / Codex / etc.) | **PARTIAL** | coding_agent adapter exists; multi-provider discovery not extended |

## V35 — JARVIS voice operator

| ID | Task | State | Evidence / blocker |
|---|---|---|---|
| V35-1 | Voice actions do not bypass confirmation ("okay"≠consent) | **VERIFIED** | bug fixed, mutation-verified, 22+96 passed |
| V35-2 | Reference resolution / no-guess | **VERIFIED** | resolves only verified same-session entities |
| V35-3 | Live mic + Speech Recognition | **BLOCKED_EXTERNAL** | owner must grant Microphone+Speech; not done by automation |
| V35-4 | Trusted computer-use operator (AXUI, verified effect) | **PARTIAL** | desktop tools exist, confirmation-gated; verified-effect loop not newly exercised |

## V36 — AI Everywhere / contextual

| ID | Task | State | Evidence / blocker |
|---|---|---|---|
| V36-1 | Clipboard untrusted + no silent collection | **VERIFIED** | grep-verified, 10 passed |
| V36-2 | Contextual selection transforms (explain/summarize/...) | **VERIFIED** | jarvis/context/selected.py, permission-routed, 18 passed |
| V36-3 | Global hotkey / floating panel live UI | **BLOCKED_EXTERNAL** | Swift AnywhereController exists; not driven headless |

## V37 — generative + research workspace

| ID | Task | State | Evidence / blocker |
|---|---|---|---|
| V37-1 | Real DOCX / PPTX | **VERIFIED** | reopened with docx/pptx, 6 passed |
| V37-2 | Real XLSX + deterministic analysis | **VERIFIED** | openpyxl round-trip, exact stats, 11 passed; create_spreadsheet tool e2e |
| V37-3 | Grounded research with verified citations | **VERIFIED** | re-reads cited line; insufficient-evidence honest; 10 passed |
| V37-4 | Native Create Studio live (preview/edit/export) | **BLOCKED_EXTERNAL** | needs owner GUI session |
| V37-5 | CSV/XLSX import + formula-injection guard | **VERIFIED** | importers.py typed import; REAL export formula-injection (`=cmd|`) closed via sanitize_cell; 32 passed (228fcb8). Canvas component expansion still PARTIAL |

## V38 — optional interoperability

| ID | Task | State | Evidence / blocker |
|---|---|---|---|
| V38-1 | Versioned interop contract + graceful absence | **VERIFIED** | 30 passed |
| V38-2 | Local OpenAI-compatible inference (server IDENTIFIED as LM Studio, not AI Studio) | **VERIFIED** | real inference; /api/v0/models+lsof prove LM Studio; capability registry choose_model (4057b95) |
| V38-3 | LIVE ActionMesh discovery | **VERIFIED (unauth)** | live :57121 → REJECTED 401, not faked |
| V38-4 | Live authenticated ActionMesh delegation + receipt | **BLOCKED_EXTERNAL** | needs owner-provided scoped ActionMesh credential (401 confirmed live) |
| V33-9 | Cross-process approval claim safety | **VERIFIED** | policy.py:687 atomic UPDATE...WHERE state='pending' via execute_rowcount; 10 rounds → 10 winners/10 losers; mutation (drop WHERE) → 2 winners; RLock is in-process only (f9f535b) |
| V36-4 | Native Anywhere backend endpoint | **VERIFIED (backend)** | POST /context/transform authenticated, size/action-validated, no clipboard read, 8 passed (53be21e); Swift panel still has NO backend call (native wiring TODO) |

## Campaign-2 integration commit map
`34fa54f` (openpyxl) → 056ce6e (XLSX) → fe04d91 (contextual) → 41cfa3d (live AI
Studio) → ae8c0a1 (grounded research) → c81347c (planner routing) → 1e26d25 (live
ActionMesh discovery) → e8f25c7 (3-worker mission) → 5214b1d (V33 defects) →
1c7806e (candidate record).

## How to resume
1. `git rev-parse HEAD` should be ≥ 1c7806e; if not, this ledger's base moved — re-read.
2. Pick the highest-priority `READY`/`WAITING_DEPENDENCY` task whose deps are met.
3. For BLOCKED_EXTERNAL items, only proceed with explicit owner action (GUI session,
   permission grant, scoped credential, install authorization).
4. Do not re-verify VERIFIED items whose evidence still holds.

---

## Campaign 3 updates (2026-12-01)

Base `9ea2253`. Corrections made by the lead this pass:

- **Immutable release storage added**: `releases/<ver>/<sha>/<digest>/` with a
  guard (`tests/test_immutable_releases_p9.py`). Historical `4d165f4`/`1783bd81`
  DMG recorded UNAVAILABLE (overwritten before storage existed; source in git).
- **Atomic binary artifact write**: `DesignAssetStore.save_bytes()` — temp file →
  validate (openpyxl load) → atomic os.replace → record only on success. Fixes
  the text-placeholder-then-overwrite defect (`28fae1b`, `9ea2253`).
- **Branch reconciliation**: all version branches carry the verified integrated
  HEAD; the V33 candidate `5214b1d` deliberately includes accumulated verified
  capability code — recorded as a cumulative build, not a blind experimental
  merge (documented in `docs/V33_CANDIDATE_2026-12-01.md`).

Workers dispatched this pass: v34-nl-plan (NL goal→task graph), v37-datastudio
(CSV/XLSX import + formula-injection guard), v38-aistudio (server identity +
capability registry), v33-xproc (real two-process claim race), v36-anywhere
(native Anywhere backend endpoint).


## Campaign 4 completions (2026-12-01)

| Task | State | Evidence |
|---|---|---|
| V36-3 Native Anywhere → /context/transform | **VERIFIED (wiring+build)** | Swift posts via authed APIClient, mirrors backend contract, handles errors; `swift build` OK (5e257cd). Live GUI drive needs owner session. |
| V34-6 NL goal → plan → AgentTeam | **VERIFIED (backend)** | `run_mission_from_goal` validates before dispatch, dependency order, honest failure (1e49a88). Native Studio drive needs owner session. |
| V37-6 Artifact crash recovery | **VERIFIED** | `reconcile()` removes only own temps; reports (not deletes) unrecorded/missing; idempotent (037c4b2). |
| V38-5 AI Studio presence | **VERIFIED (identity) / BLOCKED_EXTERNAL (auth)** | AI Studio.app + studio_api.py:17801 (StudioAPI/2) confirmed; all paths 401 → needs scoped credential (e6c955b). |
| V33-10 Fresh candidate with C3+C4 fixes | **VERIFIED** | 44ae395 dmg a08ab9b5…; 5214b1d preserved immutably. |

Still BLOCKED_EXTERNAL: native GUI drive (owner session), AI Studio auth, ActionMesh auth, live voice (perms), production-schema migration.

## Campaign 5 — executable remaining work (2026-12-01, from stale-directive resume)

Actual state at resume: HEAD `0b92b72` (directive's `4444cbe`/`5214b1d` baseline
was already superseded by Campaign 4's `44ae395`).

| Task | State | Evidence |
|---|---|---|
| V33-7a Migration acceptance (synthetic) | **VERIFIED** | old-schema DB → real Database() migrates; canonical content hash identical; idempotent; rollback copy re-migrates; 5 passed (3b146f9). Production untouched. |
| V33-3b F1 suffix gap closed | **VERIFIED** | PGPASSWORD/MYSQL_PWD/REDISCLI_AUTH/DATABASE_URL/DOCKER_AUTH_CONFIG... now dropped; 11 credential-boundary tests (2d0a755) |
| V38 F2 redirect follow | **VERIFIED (latent)** | probe refuses redirects; live discovery unchanged (14 passed, e93ee43) |
| V33-10 Independent security review (rev-sec2) | **VERIFIED** | SAFE on reviewed axes; 81 passed + 1 xfailed; 2 findings (both now fixed) |
| Branch discipline | **FIXED** | release/v33-stable pinned at accepted source 44ae395; integration/v33-v38 + develop/* at dev trunk e93ee43; not all-same-HEAD |

Still BLOCKED_EXTERNAL / WAITING_APPROVAL (unchanged, genuinely owner/hardware/credential):
native GUI drive, live voice (perms), AI Studio auth, ActionMesh auth, production-schema
migration against a real isolated prod copy, installation (owner digest approval).

## Note: candidate freshness
F1/F2 fixes + migration test landed AFTER the 44ae395 build. A fresh candidate
should be cut when the stable-release scope next advances; 44ae395 remains the
last immutable accepted artifact containing the Campaign 3+4 fixes.

## Campaign 6 (2026-12-02) — consolidation recovery + native unblock

The repo was consolidated into /AppData/Vantage (feat/v28 merged to main). During
consolidation the acceptance-center commit `9904c56` was orphaned (on no branch);
recovered via cherry-pick (conflict on the app.py router-mount region resolved by
keeping BOTH interop and acceptance mounts) → `421f12f`.

| Item | State | Evidence |
|---|---|---|
| Orphaned acceptance-center recovered | **VERIFIED** | `421f12f`; 33 route tests pass; live /acceptance/center returns real per-item status |
| Native view-layer acceptance UNBLOCKED | **VERIFIED** | scene-id moved to MainWindowScene (f6deb68) → offscreen harness renders Home 2360x2000, Devices 2200x1520 (docs/NATIVE_VIEW_ACCEPTANCE.md) |
| `verify_packaged_app.sh` frozen-manifest fix | **VERIFIED** | bdc14f8; packaged acceptance passes at 3fbc12a with doc-only HEAD |
| F1/F2 re-verified on final revision | **VERIFIED** | docs/F1F2_FINAL_VERIFICATION.md |
| Interop status/test routes | **VERIFIED** | live: lm_studio ok, ai_studio REACHABLE_AUTH_REQUIRED, actionmesh 401 |
| Owner Acceptance Session prepared | **DONE** | docs/OWNER_ACCEPTANCE_SESSION.md |

Consolidation integrity: production 8e8108a untouched (411/115, ok); all 3
immutable candidates preserved (5214b1d, 44ae395, 3fbc12a); 254 P9 tests pass.

Genuinely remaining work is now owner/external only: live voice perms, scoped
AI Studio / ActionMesh credentials, live GUI interaction, real-prod-copy
migration authorization, install approval of 6904a384…83a1.
