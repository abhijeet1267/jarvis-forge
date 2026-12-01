# V33–V38 final gate matrix (2026-12-02)

Source HEAD on `main` after consolidation. Accepted V33 candidate: `3fbc12a`
(dmg `6904a384c924bc320d7dbc2ec94284a4af3447677e7c072099cde230fbc883a1`).
Installed production: `8e8108a` (untouched). Evidence levels: source impl /
unit / integration / live-provider / native-view / packaged / independent.

## V33 — secure stable release
| Gate | State | Scope |
|---|---|---|
| Production isolation | VERIFIED | 4-layer guard; bundle proof candidate/unset→REFUSED, production→ALLOWED |
| Credential boundary | VERIFIED | suffix + named DB/registry names dropped; child sees none |
| Execution isolation | PARTIAL | env-scrub verified; **filesystem sandbox NOT claimed** (trusted-project assumption) |
| Prompt injection (S7) | PARTIAL (honest) | nonce fence + data rule; semantic injection not solved; xfail(strict) |
| Durable approvals / claim | VERIFIED | atomic SQL claim; denial terminal; cross-process 10W/10L |
| Restart recovery | VERIFIED (reconcile) | crash-left running→incomplete; cancelled stays cancelled |
| Native view rendering | VERIFIED | offscreen harness renders Home+Devices real PNGs |
| Native live interaction | BLOCKED_EXTERNAL | offscreen proves render, not live clicks; optional owner session |
| Migration (synthetic) | VERIFIED | content preserved, idempotent, rollback re-migrates |
| Migration (real prod copy) | BLOCKED_EXTERNAL | needs owner-authorized isolated copy; production never read |
| Package identity | VERIFIED | 3fbc12a; packaged acceptance, R01, integrity, immutable |
| Independent security review | VERIFIED | SAFE on reviewed axes; F1/F2 re-verified on final revision |

## V34 — autonomous Developer OS
| Real LocalCoder + bounded repair | VERIFIED |
| Concurrent AgentTeam (measured overlap) | VERIFIED |
| NL goal → validated task graph (plan_from_goal) | VERIFIED |
| goal → plan → AgentTeam runner | VERIFIED (backend) |
| Repository indexing / patch-oriented editing | PARTIAL (full-file + diff; not patch-only) |
| External coding-agent adapters | PARTIAL (local coder; external discovery not extended) |
| Native Developer Studio | PARTIAL — views exist, render; live mission drive needs GUI |

## V35 — conversational JARVIS
| Voice does not bypass confirmation ("okay"≠consent) | VERIFIED |
| Reference resolution / no-guess | VERIFIED |
| Speech pipeline software | VERIFIED |
| Live microphone + Speech | BLOCKED_EXTERNAL (owner grant) |
| Trusted computer-use (verified effect loop) | PARTIAL (tools exist, confirmation-gated) |

## V36 — AI Everywhere
| Clipboard untrusted + no silent collection | VERIFIED |
| Contextual transform API (/context/transform) | VERIFIED |
| Swift Anywhere → /context/transform wiring | VERIFIED (builds) |
| Live global panel interaction | BLOCKED_EXTERNAL (owner GUI) |
| Browser/MCP depth | PARTIAL |

## V37 — Create & Research
| Recoverable binary artifact write (atomic + reconcile) | VERIFIED |
| DOCX / PPTX / XLSX real generation | VERIFIED |
| Typed CSV/XLSX import + formula-injection closed | VERIFIED |
| Deterministic analytics | VERIFIED |
| Grounded research citations (verified) | VERIFIED |
| Interactive Canvas / native Data Studio live | PARTIAL / BLOCKED_EXTERNAL (GUI) |

## V38 — interoperability
| LM Studio (:1234) identified + inference | VERIFIED |
| AI Studio (:17801) identified (StudioAPI/2) | VERIFIED |
| Interop status/test routes (honest auth-required) | VERIFIED |
| AI Studio authenticated inference | BLOCKED_EXTERNAL (scoped credential) |
| ActionMesh (:57121) reachability + 401 handling | VERIFIED |
| ActionMesh authenticated delegation + receipt | BLOCKED_EXTERNAL (scoped credential) |

## Release decisions
- **V33 `3fbc12a` (6904a384…83a1): CONDITIONAL GO.** Release-critical safety,
  synthetic migration, native view-rendering, package identity, independent
  security review accepted. Excluded optional scope: live voice, live AI
  Studio/ActionMesh auth, live GUI interaction, real-prod-copy migration.
  Installation requires explicit owner approval of the digest.
- **V34–V38:** mixed VERIFIED/PARTIAL/BLOCKED_EXTERNAL per above; no version is a
  complete accepted product — each has verified core capability plus
  owner-gated or GUI-gated remainder.
