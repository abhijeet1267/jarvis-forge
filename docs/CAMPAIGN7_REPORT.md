# Campaign 7 — final consolidated report (V33–V38)

Date: 2026-12-02. This continues Campaign 6 from `833be2b`; it does not repeat
prior campaigns. Every claim below is backed by a committed change or a measured
command; numbers are re-measured, not carried over.

## 1. Exact state
- **Resumed HEAD:** `833be2b`.
- **Campaign-7 HEAD:** see `git rev-parse HEAD`; the last candidate record is
  `b136c9c`. Commits added: `f07d878`, `93b8cf2`, `11457dd`, `d5997d8`,
  `79b7c98`, `5f63515`, `c175088`, `b136c9c` (+ doc/test commits).
- **Stable release branch:** `release/v33-stable` (was `10bb8ab`).
- **Installed production:** `8e8108a` — **untouched**. Nothing installed. Nothing pushed.

## 2. Current V33 candidate
- **Source:** `5f63515` (clean tree at build).
- **Artifact:** `dist/Vantage-0.2.0.dmg` and the immutable copy
  `releases/v33/5f63515/0099fab9…b842/Vantage-0.2.0.dmg`.
- **Full SHA-256:** `0099fab9641ba59ab180d1952c999d7a0b28d24ae3b56dd68c6809f5066eb842`.
- **Signature:** ad-hoc (verify ok; NOT notarized). Bundle `com.jarvisforge.vantage`,
  301 M, python-build-standalone 3.11.18.
- **Verified on this bundle:** packaged acceptance + native isolation (R01) +
  package integrity = **13 passed**; vault inventory 8 passed.

## 3. Release-binary inventory (real, not per record)
| Source | Digest | Binary |
|---|---|---|
| **5f63515 (current)** | 0099fab9…b842 | **AVAILABLE_VERIFIED** (new this campaign) |
| 10bb8ab | 3513a4d5…b54e | AVAILABLE_VERIFIED (stale by source; DMG in vault) |
| 3907f47 | 0027d9e0…ef31 | AVAILABLE_VERIFIED |
| 3fbc12a | 6904a384…c3a1 | UNAVAILABLE (record only) |
| 44ae395 | a08ab9b5…77ff | UNAVAILABLE (record only) |
| 5214b1d | 69d33535…c87a76 | UNAVAILABLE (record only) |

Vault: `releases/v33/<source>/<digest>/` (records git-tracked; DMGs on disk in the
same in-repo dir). `docs/RELEASE_VAULT.md`; guarded by
`tests/test_immutable_releases_p9.py`.

## 4. Real defects found and fixed this campaign
1. **Interop transport followed redirects (C7-R07, security).** A local 302
   rewrote the POST to GET and forwarded the `Authorization` header off-machine —
   measured. Now refused. (`jarvis/interop/_base.py`)
2. **Interop sentence budget never reached the worker (C7-R08).** Read inside a
   thread where the contextvar is `inf`; a 0.25 s budget let a 1.0 s exchange run
   to 1.0 s. Now resolved in the calling thread.
3. **`list_directory` got an empty path** when `file_workspace` was unset; the
   registry rejected it. Now resolves to an absolute Path (CWD fallback kept).
4. **"add a task to finish the report" was routed to `create_documentation`**
   (the word "report"), so the task was never added. Now `add_task`.
5. **Companion gateway outlived a SIGKILLed backend** (7+ h orphan measured; now
   exits in 0.63 s — `tests/test_companion_no_orphan_p9.py`).
6. **Release manifest script pointed at a deleted pre-consolidation venv** (could
   not write a manifest); phase89 + native-isolation used stale bundle paths.
7. **`capability_missing` was dead code** for a hallucinated tool; now named.

## 5. Native acceptance (the campaign centrepiece)
- **13 real SwiftUI views render headlessly** (L2): Home, AI Workspace,
  Conversations, Developer Studio, Mission Center, Approvals, Voice Operator,
  Anywhere, Create Studio, Research, Devices, Connections, Settings. Real sources,
  no mock views. `docs/C7_NATIVE_ACCEPTANCE.md`.
- **L4 interaction**: 10 new button-closure checks + 16 v27 checks pass — e.g.
  Approvals **deny** proves the held write did NOT run (`path_exists=false`);
  Mission Center **cancel** sticks on a fresh read and is idempotent; Create
  Studio's `ok:false` branch gives an honest refusal. NOT a pixel click; no TCC
  grant taken.
- **Honest gaps**: Data Studio and Owner Acceptance Center have **no native
  SwiftUI view** (absent, not untested); live voice (TCC), packaged workflow (L5),
  and owner/device (L6) are out of scope for a headless pass.

## 6. V34 live autonomous mission
NL goal → validated 3-task graph → per-task worktrees → **measured 3.533 s
overlap, peak_concurrent=2** → dependency order held → immutable acceptance spec
(sha256 `3168789b…df5`) **5/5 unchanged**. Four prior mist-8b attempts failed
honestly on a delimiter format mismatch, with the bounded repair path exercised.
`docs/C7_MISSION_EVIDENCE.md`.

## 7. Regression
Full deterministic suite (excluding browser files, which were each run green in
isolation, and the slow 316 s r96 harness, also green): **6599 passed, 29 failed,
83 skipped, 1 xfailed** (851 s). Of the 29:
- 5 were my `project_scoped_files` regression, **now fixed** (CWD fallback).
- 1 is the manifest stale-window, **expected** and cleared by the new candidate.
- 1 was r97, **now fixed** (task-add routing).
- 22 are the pre-existing live-model set (r23/39b/42) that assume an always-ready
  model; LM Studio aborts a `mist-8b` cold load. Deterministic r23 subset now passes.

## 8. Independent review
`f07d878` reviewed: planner / companion watchdog / release changes **SAFE**; one
MED path-traversal in the manifest test guard was found and **fixed** (`93b8cf2`).

## 9. V33–V38 status
Full per-gate matrix in `docs/GATE_MATRIX_FINAL.md`. Summary: V33 safety,
migration (synthetic), native rendering + interaction, package identity VERIFIED;
V34 core + live mission VERIFIED; V35/V36/V37 core VERIFIED with live/visible
remainders; V38 authenticated integration **BLOCKED_EXTERNAL architecturally** (no
secure interop credential store exists — not a missing owner token).

## 10. Release decision
**CONDITIONAL GO** for V33 candidate `5f63515` / `0099fab9…b842`. Mandatory
safety/correctness/native/migration/independent-review gates pass; the excluded
scope is the explicitly-optional live voice, authenticated AI Studio/ActionMesh
(architecturally blocked), live GUI interaction, and real-prod-copy migration.
**GO does not authorize installation** — the owner must name the exact digest.

## 11. Production was NOT modified
Production `8e8108a` and its data (411 messages / 115 memories) were not touched.
No system permission was changed. No external service received project data.
