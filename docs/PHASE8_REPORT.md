# VANTAGE V33 — Phase VIII executive report

**Source:** `4d165f43b746c71fe85e11e4ff05b76c6bd0490f`, branch `feat/v28`, tree
clean (one pre-existing untracked report only). **531 commits ahead of
`origin/main` (`22a1091`); 0 behind.** No force-push; nothing pushed.
**Artifact:** `dist/Vantage-0.2.0.dmg`
sha256 `1783bd81372b0c27884c41b7fc33a9e766d04a7268b82ce9406fbc349553a473`.
**Installed production:** `8e8108a`, ad-hoc signed — **untouched**; data 411
messages / 115 memories, integrity `ok`. **Nothing installed this campaign.**

This report answers the brief's §17 deliverable list. Every claim links an
inspectable artifact or names the command that produced it.

## 1–2. Identity and artifact
- Source SHA / branch: above. Full artifact digest: above, recorded in
  `build/artifacts/release-candidate/RELEASE_MANIFEST.json`, provenance read from
  inside the DMG (`revision=4d165f4`), `codesign --verify --strict` ok.

## 3–4. Worker concurrency and isolation
`build/artifacts/phase8/WORKER-LEDGER.md`. Six Wave-1 workers (A, B, C, D, G, I)
dispatched **concurrently**, each in an **explicitly created** worktree at base
`dd5ebb7` (not `isolation: worktree`, which branches from the default ref — the
Phase VII defect). Each handshake-verified its HEAD/worktree/git-dir before
editing; each committed in its own worktree; the lead cherry-picked into the
authoritative checkout after verifying the diff. Two Wave-2 workers: K-final
(independent review) and the lead's own Team H/J work. Real identities, real
commits (`438415f`, `6f3357d`, `9dbece7`, `a948c96`, `d07f1c3`).

## 5–6. Production incident + isolation
`docs/PHASE7_PROD_POLLUTION_INCIDENT.md` (the 45-row pollution, characterised,
cleaned reversibly with backup, restored to 411/115). Phase VIII re-verified
production at 411/115 integrity ok and **made no production modification**. The
candidate→production isolation is VERIFIED on the frozen bundle: candidate →
REFUSED, **unset-mode → candidate → REFUSED**, production → ALLOWED (`Path.home`
redirected; real profile untouched).

## 7. Production modification this campaign
**None.** Only read-only integrity checks; db size/mtime unchanged.

## 8. Subprocess security
`jarvis/execenv.scrubbed_child_env` at 6 surfaces; 4 live credential leaks closed
(`aae7e8c`); synthetic-secret children cannot read the key or `$JARVIS_HOME/api_token`.
Scope: env-scrub verified; **filesystem sandbox not claimed**.

## 9–10. The 45 → 38 failures, adjudicated
`docs/PHASE8_FAILURE_MANIFEST.md`: every failure individually re-run, proven
pre-existing where not a campaign consequence. **Zero unexplained critical
failures.** The four security-audit probes individually adjudicated (`dd5ebb7`):
S1 stale-message, S2/S3 wrong-layer (write-boundary verified + mutation), S7
genuine gap (strict xfail, mitigated).

## 11–12. Approval/job tracking + recovery
Job row created before execute; claim guard 12-threads→1-winner; denial terminal;
cancelled-job resurrection **fixed** (`b1ac7b2`, mutation). Packaged restart
reconciles crash-left `running`→`incomplete` (script PASS). Continuation with a
live external process: NOT TESTED (needs a real crash).

## 13–14. Native startup + Studio
Startup: `isReadyForOperations` gates the briefing; packaged app launches, answers
as `4d165f4`, shuts down. Native Studio GUI journey: not driven headless
(PARTIAL).

## 15–16. Real multi-agent mission
`docs/PHASE8_MISSION_EVIDENCE.md`: real `LocalCoder`+`run_engineering_task`, 3
modules, a genuine first-pass failure repaired by the bounded loop, 5/5 acceptance
tests pass, **spec sha256 unchanged**, only product modules changed.

## 17–19. AI workspace / documents / canvas / brain
Not regenerated through the native GUI this campaign (R16 NOT_IMPLEMENTED; carried
PARTIAL from Phase VII). Not release-critical for the text/desktop scope.

## 20. Model selection + resources
15 deterministic tests (`bbdf21a`). Live: `qwen3.5-9b-heretic` succeeded the
mission; `qwen3.8-27b-mlx`/`gemma-4-12b` exceed the 120s budget, `mist-8b`
mis-formats, `qwen3.8-9b-distill` fails to load (Phase VII observations, not
re-asserted). `LocalCoder` name-hint selection can pick a large model when many
are loaded — mitigated by explicit request / known-good pin.

## 21. Independent reviewer findings
I-review (Wave 1) delivered evidence-backed finding I-R-01 (import-time log/dir
creation) → fixed in `f16ed87`. K-final (R20, frozen artifact) — see gate matrix
/ decision below.

## 22–23. Regression + package provenance
Broad suite: 38 failed / 6374 passed / 76 skipped / 1 xfailed, all 38 adjudicated.
Campaign-touched suites together: **100 passed**. Package: provenance=4d165f4,
integrity+manifest contract 9 passed, packaged acceptance + restart recovery PASS.

## 24. Migration / rollback
Rollback verified sound (Phase VII); installer makes a timestamped backup before
any swap. **R19 PARTIAL**: production-schema migration not re-run on the real
profile (not authorized). Procedure documented.

## 25–26. Gate matrix + owner actions
`docs/PHASE8_GATE_MATRIX.md`. Owner actions: grant Microphone + Speech
Recognition (O01); provide a physical Android device + install the Android SDK
(O02/O03 + Android build); decide on the pre-existing consistency drifts in the
failure manifest (routes/companion/planner-labels/nav-count) which are real but
not release-critical to core desktop safety; authorize install of the exact
digest if desired.

## 27. Decision
See the DECISION section appended below once R20 returns.

---

## DECISION

**CONDITIONAL GO.**

The candidate is safe to present for owner-controlled installation at
`sha256 1783bd81372b0c27884c41b7fc33a9e766d04a7268b82ce9406fbc349553a473`
(revision `4d165f4`), with the limitations below clearly disclosed. The owner
advertised release scope is the **core text/desktop personal-AI environment on
macOS**.

### Why not GO

GO requires the critical native workflows to be *accepted* and migration/rollback
*verified*. Two release-relevant items are not fully verified, honestly:

1. **R19 PARTIAL — production-schema migration not re-run** on the real profile
   (not authorized to touch production). The rollback script is sound and the
   installer backs up before any swap, but a candidate whose schema differs from
   `8e8108a` has not been proven to migrate a live profile in place.
2. **R13/R14 PARTIAL** — the native GUI was verified at launch/readiness and the
   backend answers through the packaged app, but the live SwiftUI conversation
   and Studio journeys were not driven headless.

Neither is a *safety* blocker (R01–R05, R07–R12, R15, R18, R20 all pass), so this
is not NO-GO. But GO's bar ("critical native workflows accepted", "migration and
rollback verified") is not fully met, so it is not GO.

### Why not NO-GO

None of the NO-GO conditions in §16 hold:

- Candidate **cannot** silently access production (R01 VERIFIED, unset-mode
  refused; independent reviewer confirmed).
- **No** production modification this campaign (R04; production 411/115, ok).
- **No** credential exposure (R05); the synthetic-secret child reads nothing.
- **No** genuine unresolved security failure (S7 disclosed + mitigated + xfail;
  R07 adjudicated).
- **No** untracked privileged execution; **no** denied action executes (R10).
- Recovery is **safe** (R11: reconcile verified; cancellation fixed).
- Package identity is **correct** (R18); **independent verification is done**
  (R20 VERIFIED, SAFE).

### What the owner must decide / provide

- **Install authorization** naming the exact digest above (not implied).
- **O01**: grant Microphone + Speech Recognition (one checklist in the ledger).
- **O02/O03**: a physical Android device + Android SDK (blocks the APK rebuild).
- Review the pre-existing consistency drifts in `docs/PHASE8_FAILURE_MANIFEST.md`
  (routes/companion/planner-labels/nav-count) — real, owner-action, not blocking
  core desktop safety.
- The **R19 migration** should be exercised once with owner authorization before
  a production install if the schema differs from `8e8108a`.

### Accepted candidate

One exact artifact: `dist/Vantage-0.2.0.dmg`, sha256
`1783bd81372b0c27884c41b7fc33a9e766d04a7268b82ce9406fbc349553a473`, source
`4d165f4`. Controlled installation: `docs/PHASE8_INSTALL_PROCEDURE.md`. Nothing is
installed by this campaign.
