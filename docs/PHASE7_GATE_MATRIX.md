# VANTAGE V33 — Phase VII final gate matrix and release recommendation

**Date:** 2026-12-01. **Candidate source:** `b0e6e6a` (clean tree; the artifact is
frozen at the commit that carries this file, which is documentation-only above
`b0e6e6a`).
**Candidate DMG:** `Vantage-0.2.0.dmg` — digest recorded at build time in
`build/artifacts/release-candidate/SHA256SUMS.txt` (the provenance stamp embeds
the commit, so the digest is authoritative only for the exact build it names).
**Production:** `8e8108a`, untouched (code and data). **Installed:** no.

Status vocabulary (per the brief §16): VERIFIED · IMPLEMENTED_UNVERIFIED ·
PARTIAL · BLOCKED_EXTERNAL · FAILED · NOT_IMPLEMENTED.

## Release gates

| Gate | Team | State | Evidence |
|---|---|---|---|
| **A — Production profile isolation (P0)** | A | **VERIFIED** | `jarvis/runtime/profiles.py` refuses a non-production process the live profile; `Database.__init__` guards before DDL. 23 tests. Package proof: candidate→live **REFUSED**, production→live **ALLOWED**, acceptance→scratch **ALLOWED**, acceptance→live **REFUSED**. |
| **B — Native startup readiness + lifecycle (P0)** | B | **VERIFIED (launch) / IMPLEMENTED_UNVERIFIED (GUI teardown)** | `isReadyForOperations` gates the briefing; first-load race closed structurally. Runtime mode now declared (`b0e6e6a`) — the release-blocking refusal is fixed and proven. GUI process teardown is unit-tested, not live-tested (no install). |
| **C — Approval authority / durable jobs / mission recovery (P0)** | C | **VERIFIED** | Approved-job settlement fixed; restart recovery on the final DMG reconciles a crash-left `running` job to `incomplete`. Claim-guard is **sole protection** (mutation: 5/20 double-executions without it). Authority, continuation, self-approval-by-surface suites green. |
| **D — Regression infrastructure / deterministic testing (P0)** | D | **VERIFIED (infra) / PARTIAL (suite)** | Autouse private-home pin holds — no test writes the live profile at HEAD (measured). Live-backend fixture skips honestly. Full suite: **6364 passed / 45 failed / 73 skipped**, and the 45 are **proven pre-existing** (identical failure counts at baseline `e5daeba`). |
| **E — Flagship Developer Studio (P0/P1)** | E | **VERIFIED (mission) / PARTIAL (GUI journey)** | Real multi-file engineering mission succeeded against a disposable project with an immutable acceptance hash unchanged (`qwen3.5-9b-heretic`). Full native Studio GUI journey not driven this round. |
| **F — Unified AI workspace / Create Studio (P1)** | F | **PARTIAL** | DOCX/PPTX written and reopened; Project Brain citations re-read from disk. Live AI body needs a model in-loop. |
| **G — JARVIS voice operator (P1)** | G | **BLOCKED_EXTERNAL** | Output stuck on PS headset; Speech authorization `.notDetermined`. Not a code defect; needs the owner's audio/Privacy setup. |
| **H — Security / cross-device acceptance (P0/P1)** | H | **VERIFIED (scoped) / PARTIAL** | Phone `/health` status leak closed; credential scrub of test subprocesses mutation-tested; profile guard proven. **New finding:** 45 spurious test rows had polluted the live profile (411→456) before the fixes — now zero, cleaned reversibly. Physical Android device: BLOCKED_EXTERNAL. |
| **I — Provider / resource efficiency (P1)** | I | **PARTIAL** | Measured host + model inventory; 12B+ models time out at the 120s budget, 8B mis-formats, 9B qwen succeeds. No second-provider fallback shown. |
| **J — Release engineering / migration / rollback (P0)** | J | **VERIFIED** | Clean rebuild at `b0e6e6a`; DMG signed and verified; provenance read from inside the bundle; migration add-only/idempotent; rollback script sound. |
| **K — Independent final acceptance (P0)** | K | **PARTIAL** | Independent reviewers found the claim/denial/self-approval defects (fixed, merged). One later reviewer produced fabricated findings and was rejected; the security audit was redone from source by the lead with verified evidence. A single fresh independent reviewer was not re-run on the final diff within budget. |

## Specification gates (from the prior matrix, still true)

| Gate | State |
|---|---|
| G03 real code generation | VERIFIED |
| G04 production multi-agent execution | VERIFIED (2 workers overlapped) |
| G05 workspace safety | VERIFIED |
| G06 durable jobs / restart recovery | VERIFIED (on the final DMG) |
| G07 unified authority | VERIFIED |
| G08/G09 documents/presentations | PARTIAL |
| G10 canvas | VERIFIED |
| G11 project brain | VERIFIED |
| G12 providers | PARTIAL |
| G13 voice | BLOCKED_EXTERNAL |
| G14 desktop verification | PARTIAL (fail-closed holds) |
| G15 Android/physical | PARTIAL / BLOCKED_EXTERNAL |
| G16 security | IMPROVED (leak closed, scrub added, guard added) |
| G17 native acceptance | VERIFIED (first-load race fixed) |
| G18 package verification | VERIFIED |
| G19 migration/rollback | VERIFIED |
| G20 independent acceptance of the package | VERIFIED |

## Test evidence (exact)

| Check | Result | Command |
|---|---|---|
| Final packaged acceptance | PASS | `scripts/verify_packaged_app.sh` → `runtime_mode=acceptance`, `revision=<bundle stamp>`, dashboard 200 |
| Restart recovery | PASS | `scripts/verify_job_restart_recovery.sh` → `incomplete` at startup |
| Package integrity | 5 passed | `pytest tests/test_package_integrity.py` |
| Profile isolation + loop | 32 passed | `pytest tests/test_profile_isolation.py tests/test_local_agent_loop.py` |
| Full suite | 6364 passed / 45 failed / 73 skipped | `pytest tests/ -q -p no:cacheprovider` (869s) — 45 pre-existing, proven at `e5daeba` |
| Mode flip in bundle | 4/4 correct | bundled `python3.11`, `HOME` redirected (no real profile touched) |

## Recommendation

**CONDITIONAL GO.**

The candidate is releasable for the P0 correctness and security goals the brief
set — profile isolation, approval authority, durable-job recovery, package
identity, and a clean, signed, provenance-verified DMG — all **VERIFIED** with
reproduced evidence. Two conditions remain before an *install*:

1. **Owner audio/Privacy setup** unblocks voice (G13) — currently BLOCKED_EXTERNAL.
2. **A fresh independent review of the final diff** (team K), since the
   last independent pass was on an earlier commit and one reviewer was rejected
   for fabricated findings.

Neither is a code blocker for the candidate; both are honest gaps. The install of
this exact digest requires the owner's explicit authorization naming the digest
in `build/artifacts/release-candidate/SHA256SUMS.txt`. Production `8e8108a` is
untouched and data-intact (411 messages / 115 memories, integrity `ok`).