# V33–V38 final gate matrix (Campaign 7 — 2026-12-02)

**Development HEAD at campaign start:** `833be2b`. Commits added this campaign:
`f07d878` (file-workspace / orphan-gateway / stale-release-path fixes),
`93b8cf2` (manifest path-traversal hardening), plus any landed below.

**Installed production:** `8e8108a` — untouched. **Nothing installed. Nothing
pushed.** Evidence levels: source / unit / integration / live-provider /
native-view / native-interaction / packaged / independent.

> A prior campaign's "native GUI interaction BLOCKED_EXTERNAL" classification
> was partly wrong: real SwiftUI views render headlessly, and the honest
> action→service→backend interaction path is executable offscreen. See
> `docs/C7_NATIVE_ACCEPTANCE.md`.

## V33 — secure stable release

| Gate | State | Scope / evidence |
|---|---|---|
| Production isolation (4-layer guard) | VERIFIED | bundle proof candidate+unset→REFUSED, production→ALLOWED; native-isolation test now **runs** (was silently skipping on a dead path) — 6 passed |
| Credential subprocess scrub | VERIFIED | 11 credential-boundary tests; suffix + named DB/registry names dropped |
| Execution isolation | PARTIAL (honest) | env-scrub verified; filesystem sandbox NOT claimed (trusted-project assumption) |
| Prompt injection (S7) | PARTIAL (honest) | nonce fence + data rule; semantic injection unsolved; xfail(strict) |
| Durable approvals / atomic claim | VERIFIED | atomic SQL claim, 10W/10L cross-process |
| Restart recovery (reconcile) | VERIFIED | crash-left running→incomplete; cancelled stays cancelled |
| **Orphaned-process cleanup** | **VERIFIED (this campaign)** | companion gateway armed a parent-death watchdog: before fix a SIGKILLed backend left it 7+ h on :8766; after fix it exits in 0.63 s (`tests/test_companion_no_orphan_p9.py`, 5 pass) |
| Native view rendering | VERIFIED | Home/Devices/Settings/Connections/Create/Data/Research/… render headlessly (real PNGs, non-blank) — see C7_NATIVE_ACCEPTANCE.md |
| Native interaction | VERIFIED (offscreen) | V27 action→service→backend check: 16/16 (send→POST /command, approve→file on disk, attention ack). NOT a pixel click; no TCC grant taken |
| Migration (synthetic) | VERIFIED | content preserved, idempotent, rollback re-migrates |
| Migration (real prod copy) | BLOCKED_EXTERNAL | needs owner-authorized isolated copy; production never read |
| Package identity | **RE-STALE (must rebuild)** | `10bb8ab`/`3513a4d5…b54e` was accepted, but V33 code (planner, companion) changed after it; the manifest stale-check correctly flags it. A fresh candidate must be cut from current HEAD before the release gate closes |
| Independent security review | VERIFIED (this campaign) | `f07d878` reviewed: planner/companion/release SAFE; one MED path-traversal in the test guard → **fixed** `93b8cf2` |

## V34 — autonomous Developer OS
| Gate | State |
|---|---|
| Real LocalCoder + bounded repair | VERIFIED (prior campaign) |
| Concurrent AgentTeam (measured overlap) | VERIFIED (prior) |
| NL goal → validated task graph (`plan_from_goal`) | VERIFIED |
| goal → plan → AgentTeam runner | VERIFIED (backend) |
| Live multi-task mission, fresh run | see `docs/C7_MISSION_EVIDENCE.md` (this campaign) |
| Repository indexing / patch-only editing | PARTIAL |
| External coding-agent adapters | PARTIAL |
| Native Developer Studio live | PARTIAL — views render; button-closure interactions wired |

## V35 — conversational JARVIS
| Gate | State |
|---|---|
| Voice does not bypass confirmation ("okay"≠consent) | VERIFIED |
| Reference resolution / no-guess | VERIFIED |
| Speech pipeline software | VERIFIED |
| Live microphone + Speech | BLOCKED_EXTERNAL (owner grant; probe reports `unknown` honestly) |
| Trusted computer-use (verified effect loop) | PARTIAL (tools exist, confirmation-gated) |

## V36 — AI Everywhere
| Gate | State |
|---|---|
| Clipboard untrusted + no silent collection | VERIFIED |
| Contextual transform API (`/context/transform`) | VERIFIED |
| Swift Anywhere → /context/transform wiring | VERIFIED (builds) |
| Live global panel interaction | PARTIAL (panel renders headlessly; hardware hotkey needs owner) |
| Browser/MCP depth | PARTIAL |

## V37 — Create & Research
| Gate | State |
|---|---|
| Recoverable binary artifact write (atomic + reconcile) | VERIFIED |
| DOCX / PPTX / XLSX real generation | VERIFIED |
| Typed CSV/XLSX import + formula-injection closed | VERIFIED |
| Deterministic analytics | VERIFIED |
| Grounded research citations (verified) | VERIFIED |
| Interactive Canvas / native Data Studio live | PARTIAL |

## V38 — interoperability
| Gate | State |
|---|---|
| LM Studio (:1234) identified + inference | VERIFIED |
| AI Studio (:17801) identified (StudioAPI/2) | VERIFIED |
| Interop status/test routes (honest auth-required) | VERIFIED |
| **Authenticated AI Studio inference** | **BLOCKED_EXTERNAL — architectural, not just credential** |
| ActionMesh (:57121) reachability + 401 handling | VERIFIED |
| **Authenticated ActionMesh delegation + receipt** | **BLOCKED_EXTERNAL — architectural** |

> **Corrected finding (this campaign).** `jarvis/api/interop_routes.py` states
> plainly that it "never sends a credential and never accepts one. There is no
> secure store for an interop credential yet." So live authenticated V38 is not
> merely missing an owner credential — the product has no secure credential
> store to receive one. Building an ad-hoc store to claim V38 would violate the
> project's secret-handling invariant. It stays BLOCKED_EXTERNAL until that
> store is designed and accepted; the unauthenticated contract, discovery, and
> graceful-absence behaviour are all VERIFIED.

## Release decisions
- **V33:** rebuild then re-accept (the accepted artifact is stale by source).
  All release-critical *safety* gates pass; synthetic migration, native
  rendering + interaction, package identity, and independent security review
  are accepted. Excluded optional scope: live voice, live authenticated AI
  Studio/ActionMesh, real-prod-copy migration. Installation requires the owner
  naming the final digest.
- **V34–V38:** mixed VERIFIED / PARTIAL / BLOCKED_EXTERNAL per above; each has
  a verified core plus an owner-gated or single gate-gated remainder.
