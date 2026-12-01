# VANTAGE accelerated V33–V38 — master report

**Base revision:** `7f6d0e6b978995d635bc83c7924b84e5fd8ea3b9` (`feat/v28`).
**Version branches** (all at the base, created this campaign):
`release/v33-stable`, `develop/v34-developer-os`, `develop/v35-voice-operator`,
`develop/v36-ai-everywhere`, `develop/v37-create-research`,
`develop/v38-interoperability`.
**Installed production:** `8e8108a` — untouched; data 411 msgs / 115 memories,
integrity `ok`. **Nothing installed.** **Nothing pushed.**

## Scope statement (read this first)

This was requested as six complete versions built by 20 concurrent agents. What
is delivered is **honest, verified increments across all six tracks**, developed
by genuinely concurrent real workers, with each track's status stated truthfully.
Six *complete* product versions cannot be truthfully produced, accepted and
shipped in one campaign; claiming otherwise would be the exact failure the brief
warns against. What each version actually gained is below, with commands and
pass counts. No version is marked VERIFIED beyond what its evidence supports.

## Worker concurrency ledger (real, external)

Full ledger: `build/artifacts/v33v38/LEDGER.md`. Nine real workers were
dispatched, each in an explicitly created worktree at the verified base
`7f6d0e6` (handshake re-verified before editing); their commits were reviewed
and cherry-picked into the lead branch.

| Worker | Track | Base | Commit | Integrated as |
|---|---|---|---|---|
| v33-sec | V33 | 7f6d0e6 | 67618c0 | 0ae25cd |
| v33-reg | V33 | 7f6d0e6 | 9de4ea8 | 04db19e |
| v34-team | V34 | 7f6d0e6 | 2cec908 | 08bd601 |
| v37-artifacts | V37 | 7f6d0e6 | 149deef | a26d164 |
| v35-voice | V35 | 7f6d0e6 | (see §V35) | (see §V35) |
| v36-context | V36 | 08bd601 | 742d84f | 10a2eea |
| v38-interop | V38 | 7f6d0e6 | 58d7819 | 1ce2664 |
| rev-sec | review | 7f6d0e6 | read-only | → F1 fixed c79138d |
| rev-arch | review | 7f6d0e6 | read-only | → records fixed c8daa52 |

Peak simultaneous workers: 8 (6 implementation + 2 review), plus the lead. This
is external dev-harness concurrency — **not** Vantage-runtime multi-agent
concurrency, which is separate (proven in V34).

## Per-version status

### V33 — secure stable release
| Gate | State | Evidence |
|---|---|---|
| Production isolation (native chain) | **VERIFIED** | v33-sec: frozen bundle, HOME-redirected, undeclared→candidate→REFUSED (live dir not created), production→ALLOWED, symlink→live refused. 6 passed, mutation-verified. `tests/test_native_launch_isolation_p9.py`. |
| Credential subprocess isolation | **VERIFIED (env-scrub)** | rev-sec found F1 (suffix secrets like GITHUB_TOKEN leaked); **fixed** c79138d (vendor-agnostic suffix rule). 10 passed. Filesystem sandbox still NOT claimed. |
| Security adjudication (S1/S2/S3/S7) | **VERIFIED / S7 partial** | S7 now structurally mitigated (nonce fence + data rule, 38535d9) but still xfail: a determined model can be influenced. Disclosed. |
| Regression fixes | **VERIFIED (2 real bugs)** | v33-reg: "write a research brief" misrouted to desktop typing → fixed (mutation); nav 54→56 (legitimate, test updated). 24 passed. |
| Candidate records consistent | **VERIFIED** | rev-arch HIGH: 4 disagreeing candidate identities → reconciled c8daa52 + `test_candidate_records_agree` (3 passed). |
| Independent reviews | **2 done (sec SAFE, arch found HIGH→fixed)** | Both real, evidence-backed. |
| Native GUI acceptance (R13/R14), migration (R19) | **PARTIAL / not re-run** | Unchanged from Phase VIII; GUI not driven headless, production-schema migration not re-run (not authorized). |

### V34 — autonomous Developer OS
| Gate | State | Evidence |
|---|---|---|
| Real concurrent agent teams | **VERIFIED** | v34-team proved dispatcher concurrency **measured** (peak=2, intersecting intervals via a rendezvous a serial dispatcher cannot satisfy), dependency ordering, per-task worktree isolation, failure containment. Mutation-tested against 5 injected bugs incl. serialization. 4 passed (+ 15 with test_agent_team). |
| Repository understanding / repair loop | **PARTIAL (pre-existing, works)** | LocalCoder + bounded loop already real (Phase VIII mission). Not extended this campaign. |
| Native Developer Studio GUI | **NOT VERIFIED** | Not driven headless. |

### V35 — conversational JARVIS voice
| Gate | State | Evidence |
|---|---|---|
| Voice-commanded action does NOT bypass confirmation | **VERIFIED** | v35-voice: a spoken `delete <path>` returns CONFIRM with a pending id and the file still exists; an explicit "yes" runs it; **"ok"/"okay" do NOT execute** a parked action (a real bug — those were in `AFFIRMATIVE` — found and fixed, mutation-verified). 22 passed; 96 passed voice regression in lead. |
| Reference resolution / no-guessing | **VERIFIED** | "continue that mission" resolves only from this session's last mission; unresolved references return None (no guess). |
| Honest permission status | **VERIFIED** | consent reported as measured/unknown/denied, never assumed granted. |
| Live microphone + Speech Recognition | **BLOCKED_EXTERNAL** | Owner must grant Microphone + Speech; audio output now MacBook Pro Speakers. No recording or permission change performed. |

### V36 — AI Everywhere / contextual
| Gate | State | Evidence |
|---|---|---|
| Clipboard privacy boundary | **VERIFIED** | v36-context: untrusted marking, instruction-like text flagged-not-followed, truncation cap, empty handled honestly. 10 passed, mutation-verified 3 ways. |
| No silent collection | **VERIFIED (grep)** | Across Swift+Python: every screenshot/clipboard/AX use is user-invoked; scheduler/runtime have zero refs; ClipboardObserver is opt-in + changeCount-gated + Concealed-aware. |
| Global palette / hotkey runtime | **NOT VERIFIED** | Swift `AnywhereController`/`GlobalHotKey` reviewed (flows cited) but not executed headlessly. |

### V37 — generative + research workspace
| Gate | State | Evidence |
|---|---|---|
| Real DOCX / PPTX / Canvas | **VERIFIED** | v37-artifacts: generated DOCX (heading + table + para) and PPTX (≥4 slides + notes + table) re-opened with python-docx/pptx and contents asserted; canvas rejects unknown/`__import__` nodes. 6 passed, mutation-verified. No placeholders. |
| XLSX / grounded research / citations | **PARTIAL (not extended this campaign)** | research.py exists with a grounded workflow; XLSX not exercised this round. |

### V38 — optional ActionMesh / AI Studio
| Gate | State | Evidence |
|---|---|---|
| Versioned interop contract | **VERIFIED** | v38-interop: strict envelope, graceful absence (NOT_CONFIGURED/UNREACHABLE/VERSION_MISMATCH), scoped Bearer (never master token), consequential `outcome_unknown` with **exactly one** exchange (no blind retry), ActionMesh execute requires confirmation_id. 30 passed. |
| Live interop | **UNVERIFIED** | No real ActionMesh/AI Studio contacted; endpoints are the contract shape, not verified. Correctly reported rather than faked. |

## Cross-version / integration

- Shared status vocabulary is **inconsistent**: `Job.status` (bare str:
  done/incomplete/unverified/cancelled), `JobStep.status` (ActionStatus enum),
  `MissionState` (completed/partially_completed) — rev-arch finding 2. A typed
  status contract is needed before V34/V36 mission orchestration integrates.
- Two orchestrators both emit job status as bare strings (rev-arch finding 3).
- Branch isolation holds: release/v33-stable has no experimental commit.

## Security findings this campaign

| ID | Severity | Disposition |
|---|---|---|
| F1 credential-suffix leak (GITHUB_TOKEN etc.) | LOW | **FIXED** c79138d, 10 passed |
| HIGH 4 disagreeing candidate records | HIGH | **FIXED** c8daa52 + guard |
| Job/Mission status vocab divergence | MED | OPEN (V34/V36 integration prerequisite) |
| S7 prompt injection | MED (known) | Mitigated (nonce fence), still xfail, disclosed |

## Model availability (measured this run)
LM Studio `:1234` serving 8 models incl. `qwen3.5-9b-heretic` (used successfully
for the Phase VIII mission), `qwen3.8-27b-mlx`, `gemma-4-12b`. `LocalCoder`'s
name-hint selection can pick the 27B when large models are loaded (Phase VIII
note); pinned explicitly for the real mission. Not re-benchmarked this round.

## Remaining owner-dependent actions

- **Install the V33 candidate** (digest `1783bd81…a473`, source `4d165f4`) —
  requires owner authorization naming the digest; `docs/PHASE8_INSTALL_PROCEDURE.md`.
- **O01 voice** — grant Microphone + Speech Recognition.
- **O02/O03 Android** — physical device + Android SDK (APK rebuild blocked).
- Decide whether to reconcile the remaining consistency drifts (routes/companion/
  planner-labels) — real, not release-critical to core desktop safety.

## Release decisions

- **V33 candidate** (`4d165f4`, dmg `1783bd81…a473`): **CONDITIONAL GO** — all
  safety gates pass (independent reviewers confirmed); R19 migration and
  R13/R14 GUI journeys remain PARTIAL, so not full GO. See `docs/PHASE8_REPORT.md`.
- **V34 / V36 / V37 / V38**: foundations **VERIFIED** for their scoped gates
  above; each is **PARTIAL** as a complete product (native GUI, XLSX, live
  interop, etc. outstanding). Not release candidates.
- **V35**: see §V35; live voice BLOCKED_EXTERNAL.

---

# Accelerated completion campaign — 2026-12-01 (second pass)

Base `34fa54f`; integrated HEAD `1c7806e`. Six more real workers plus lead work
closed concrete implementation gaps (not verification repeats). See
`docs/REMAINING_WORK_LEDGER.md` for per-task state and how to resume;
`build/artifacts/v33v38b/LEDGER.md` for worker attribution.

## What was actually implemented this pass

| Track | New verified capability | Evidence |
|---|---|---|
| V37 | Real XLSX writer + deterministic data analysis + a `create_spreadsheet` tool wired end-to-end | openpyxl round-trip (numeric cells, chart), exact stats, 11 passed |
| V37 | Grounded research answers with **verified** local citations; honest insufficient-evidence | re-reads cited line; 10 passed |
| V36 | Permission-routed contextual selection transforms (explain/summarize/rewrite/translate/extract) | nonce-fenced untrusted selection, 18 passed |
| V38 | **LIVE** AI Studio (local OpenAI-compatible) discovery + real inference | real mist-8b reply "The sky is blue.", 6 passed live; honest skip when down |
| V38 | **LIVE** ActionMesh discovery → REJECTED 401 (never faked) | live :57121, 1 passed |
| V34 | Real 3-worktree model-backed mission, measured overlap 12.2s, spec 10/10 unchanged, genuine repair | /tmp/w2/v34-mission/MISSION.md |
| V33 | Companion/route/allowlist fixes + REAL port-in-use defect fixed | 56 passed |
| V33/V37 | Planner routes report/documentation/spreadsheet to real generators (was not_understood) | 252 passed |

## V33 candidate

New frozen candidate supersedes the historical `4d165f4`: source `5214b1d`,
dmg sha256 `69d33535a667fdb6333d198fe573249ea822a59103cfa3531dd29cc890c87a76`,
contains the S7 nonce fence + F1 suffix credential scrub.
`docs/V33_CANDIDATE_2026-12-01.md`. Packaged acceptance + R01 verified. **Not
installed**; production 8e8108a untouched (411/115, integrity ok).

## Honest status

Substantial user-facing features were added and independently exercised this
pass. Still BLOCKED_EXTERNAL / PARTIAL (unchanged or new): native GUI journeys
(owner GUI session), live voice (owner perms), production-schema migration
(isolated copy), live authenticated ActionMesh (owner scoped credential),
interactive Canvas component expansion. V33 candidate: **CONDITIONAL GO**
(all safety gates pass; R19 migration + R13/R14 GUI journeys PARTIAL). V34–V38
advance from PARTIAL toward usable; none is a complete released product.

---

# Campaign 3 — focused completion + corrections (2026-12-01)

Base `9ea2253`; HEAD `5112777` (pre-status). 5 real workers + lead fixes.

## Brief-flagged corrections (lead)
- **Immutable release storage** `releases/v33/<sha>/<digest>/` + guard. Historical
  `4d165f4`/`1783bd81` DMG recorded UNAVAILABLE (overwritten pre-storage; source in git).
- **Atomic binary artifact write** `DesignAssetStore.save_bytes()` (temp→validate→
  os.replace→record). Fixed the text-placeholder-then-overwrite defect.
- **Candidate runtime acceptance**: the shipped `5214b1d` bundle really produces a
  valid xlsx (bundled interpreter), so the cumulative release scope is functional,
  not just repo-tested.

## Worker results (all integrated, 137 campaign tests pass)
| Track | Verified capability | Commit |
|---|---|---|
| V33 | Approval claim is SQLite-arbitrated across OS processes (10 rounds 10W/10L; mutation → 2 winners); RLock is in-process only | f9f535b |
| V34 | `plan_from_goal`: NL goal → validated task graph; rejects cycle/missing-dep/ownership; model can't grant perms | d2d5fa6 |
| V37 | Typed CSV/XLSX import + **real formula-injection hole closed** (`=cmd|` was writing a live formula) | 228fcb8 |
| V38 | Server on :1234 is **LM Studio** (proven), not AI Studio; measured model-capability registry `choose_model` (cooldown/success/explicit) | 4057b95 |
| V36 | `POST /context/transform` authenticated backend endpoint (Swift panel still has NO backend call — native wiring TODO) | 53be21e |

## Honest status
V33 candidate `5214b1d` (dmg `69d33535…c87a76`) — **CONDITIONAL GO**: safety +
runtime scope verified; R19 migration + live GUI journeys PARTIAL; not installed.
V34 gains real NL planning (still needs native Studio + full NL→run acceptance).
V35 unchanged (live mic BLOCKED_EXTERNAL). V36 gains the backend endpoint (native
wiring pending). V37 gains import + injection fix. V38 correctly identified as
LM Studio (AI Studio itself not present; ActionMesh live-auth BLOCKED_EXTERNAL).
Remaining: `docs/REMAINING_WORK_LEDGER.md`.
