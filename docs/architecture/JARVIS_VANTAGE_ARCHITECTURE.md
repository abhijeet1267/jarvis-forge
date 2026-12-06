# Vantage JARVIS-Grade Architecture Blueprint

**Project:** Vantage (Jarvis Forge)  
**Date:** December 6, 2026  
**Baseline Commit:** `d383eedb47274670fadd11f546f567506887a61a` (`main`) + Stage 1 Core Intelligence upgrades

---

## 1. Verified Current Repository Inventory (Live Measurement)
Measured directly in an isolated `JARVIS_HOME` (`VANTAGE_RUNTIME_MODE=acceptance`):
- **Codebase Scale:** **332,999 LOC** across 8 subsystems (`121,136` Python `jarvis/`, `119,290` pytest `tests/`, `59,369` Swift `macos/Vantage/Sources/`, `12,268` Dashboard, `9,810` Android Kotlin, `5,525` scripts/tools, `3,001` iOS paused, `2,600` native Swift executors).
- **Registered Tools:** **229 tools** (`60` gated; risk tiers: `READ 106 · LOW 65 · EXTERNAL 26 · DESTRUCTIVE 29 · PHYSICAL 3`).
- **Deterministic `RulePlanner`:** **77 rules**.
- **Specialist Agents:** **17 agents** (`automation`, `calendar`, `car`, `coding`, `design`, `email`, `home`, `laptop`, `laptop_center`, `memory`, `phone`, `planner`, `research`, `robotics`, `scheduler`, `vision`, `watch`).
- **HTTP/WS API Surface:** **217 routes** in `jarvis/api/app.py` (**373 routes total** across `jarvis/api/*.py`).
- **Test Suite:** **445 test files** (`test_*.py`, including new `tests/test_jarvis_stage1_intelligence.py`).

---

## 2. Subsystem Consolidation (21 Logical Functions -> 8 Modular Layers)

All 21 logical capabilities map onto Vantage's existing modular Python backend (`jarvis/`) and native Swift shell (`macos/Vantage/Sources/`) — zero unnecessary microservices:

| Modular Layer | Existing Vantage Modules Reused | Logical Subsystems Covered | Key Gaps / Stage |
|---|---|---|---|
| **1. Interaction & HUD Shell (Swift)** | `VoiceOperatorV2View`, `VoiceService`, `WakeWordService`, `RealityHUDView`, `AnywhereController`, `ControlTowerView` | Voice Engine, UI Engine, Interruptible Speech | Silero VAD + `VoiceProcessingIO` barge-in, thermal-gated `Canvas`/Metal HUD, RealityKit 3D (Stage 2 & 5) |
| **2. Perception & System Awareness** | `jarvis/vision/` (`screen.py`, `ocr.py`, `diff.py`), `jarvis/tools/desktop_native.py`, `jarvis/tools/system.py` | Perception Engine, System Awareness Engine | Live `SystemPressure` telemetry bus + `mlx-vlm` / OmniParser v2 fallback (Stage 2 & 5) |
| **3. Local-First Model Gateway** | `jarvis/gateway/` (`router.py`, `routing.py`, `local_runtimes.py`, `route_health.py`), `jarvis/interop/local_openai.py` | Local Model Runtime, Model Router | **Stage 1 done:** fixed LM Studio `/v1/models`, mapped all 6 roles, added thermal/RAM downgrade |
| **4. Intent, Planning & Missions** | `jarvis/core/` (`planner.py`, `model_planner.py`, `orchestrator.py`, `missions.py`, `mission_runner.py`, `mission_agents.py`, `steering.py`) | Core Conversation, Intent Engine, Mission Planner, Agent Orchestrator | **Stage 1 started:** `"google <query>"` routing fixed; remaining `intent_eval` argument extractors + parallel DAG runner (Stage 1 & 4) |
| **5. Typed Memory & Context** | `jarvis/memory/` (`store.py`, `hybrid.py`, `graph.py`, `consolidate.py`, `missions.py`, `context.py`) | Memory Engine, Context Engine, Knowledge Engine | Separate 9 typed scopes with TTL + OS-telemetry contradiction detection (Stage 5) |
| **6. Deterministic Trust & Policy** | `jarvis/security/` (`policy.py`, `risk.py`, `intentshield.py`, `egress.py`, `leases.py`, `audit.py`, `privacy.py`) | Permission Engine, Observability & Audit Engine | **Stage 1 done:** hard-blocked audit-log tampering & pairing bypass; AX target-hash confirmation binding (Stage 3) |
| **7. Execution & Verification** | `jarvis/tools/` (46 modules), `jarvis/desktop/`, `jarvis/workflows/verification_engine.py`, `jarvis/core/outcome_assurance.py` | Tool Execution, Desktop Automation, Browser Automation, Verification Engine | Universal post-action verification across desktop/browser/audio tools (Stage 3) |
| **8. Proactive & Ecosystem Layer** | `jarvis/scheduler/`, `jarvis/core/briefing.py`, `jarvis/companion/`, `jarvis/home/`, `jarvis/robotics/`, `jarvis/tools/mcp_tools.py` | Proactive Intelligence, Integration Engine | `origin="proactive"` policy tag; live Matter/Home Assistant & ROS 2 bridges (Stage 5 & 6) |

---

## 3. Core Architectural Flow & Security Invariant
```
[Voice / Text Input] -> [RiskClassifier & IntentShield]
   -> [RulePlanner (77 rules, <5 ms)]
      ├─ Matched ─────────────────────────────────────────────┐
      └─ Unmatched -> [ModelRouter (6 roles + RAM/Thermal)]   │
                      -> [ModelPlanner.propose() (READ/LOW/EXT only)]
                                                              │
   ▼──────────────────────────────────────────────────────────┘
[PermissionEngine.evaluate(Plan)]
   ├─ EXECUTE (READ/LOW) -> [Tool Execution Engine]
   ├─ CONFIRM (EXT/DESTR/PHYS) -> [Multimodal Visual + Spoken Card]
   └─ BLOCK -> [Hash-Chained Audit Log + Honest Refusal]
                    │
                    ▼
[VerificationEngine / OutcomeAssurance] -> [VERIFIED_SUCCESS | HONEST FAILURE]
```
**Invariant:** *The model proposes. The policy engine decides. The tool executes. The verifier checks.*
