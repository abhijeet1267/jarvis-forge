# Vantage -> JARVIS Transformation Roadmap

**Project:** Vantage (Jarvis Forge)  
**Date:** December 6, 2026  
**Status:** Stages 1–6 + Local LM Studio Model Manager implemented and unit-verified on local `main`

## Stage 1 — Core Intelligence & Local-First Foundation (Completed: `8e844db`, `baa7ad0`, `d31c876`)
- [x] Fix `local_runtimes.py` LM Studio `/v1/models` discovery bug (`ISS-001`).
- [x] Map all 6 roles (`fast`, `general`, `reasoning`, `coding`, `vision`, `research`) + live macOS `vm_stat`/load/thermal downgrade (`jarvis/gateway/system_pressure.py`) in `ModelRouter` (`ISS-002`).
- [x] Hard-block audit-log tampering and pairing-bypass attempts in `RiskClassifier` (`ISS-003`).
- [x] Deterministic planner upgrades (`"google <query>"`, `"where did I put ..."`, `"what is the weather"`, mouse-vs-file disambiguation) — `intent_eval.py` (`n=101`) improved outcome `89.1% -> 92.1%`, routing_hit `82.8% -> 88.1%`, hallucinated `0`.
- [x] Local AI Studio & LM Studio Model Manager (`jarvis/gateway/lmstudio_manager.py`, `/ai/local-models*`, native Interop UI card for one-click Start Server / Load / Unload / Unload All).

## Stage 2 — Full-Duplex Voice & Multimodal Perception (Completed: `c4ce9b7`)
- [x] Apple `VoiceProcessingIO` hardware AEC + atomic `bargeInAndListen()` in `VoiceService.swift` & `VoiceOperatorV2View.swift` (with persisted UI toggle & aligned `~1.25s` silence copy).
- [x] Visual UI-state hash & post-actuation transition verification (`jarvis/vision/state_hash.py`).
- [x] Local model inventory (`11` host LM Studio models, `85.60 GB`) mapped to M5 Pro 24 GB tiers in `docs/architecture/LOCAL_AI_MODEL_STRATEGY.md`.

## Stage 3 — Verified Desktop & Browser JARVIS (Completed: `79fdd3a`)
- [x] `expected_state_hash` TOCTOU commit gate wired into `desktop_press_element` (aborts with `toctou_aborted=True` if target shifted).
- [x] Untrusted web-text prompt-injection sanitization (`sanitize_untrusted_web_text`) wired into `browser_read`.
- [x] Independent audio output verification (`ObservationEngine.current_audio_output_device` & `verify_audio_output_device`).

## Stage 4 — Autonomous Multi-Agent Missions (Completed: `861a301`)
- [x] `MissionBudget` (`max_steps`, `max_waves`, `max_wall_seconds`) with clean `PAUSED` checkpoints on both sequential and parallel DAG runs.
- [x] Parallel pause/resume/terminal-guard parity in `MissionRunner.run_parallel()` + `checkpoint_snapshot()`.
- [x] Independent post-execution `MissionVerifierAgent` (`jarvis/core/mission_verifier.py`) + `/missions/{id}/pause`, `/checkpoint`, `/verify-report` API routes.

## Stage 5 — Proactive Intelligence, Memory Graph & Thermal-Gated HUD (Completed: `20367bd`)
- [x] 9 typed `MemoryScope` tiers with `DEFAULT_SCOPE_TTL_SECONDS`, expiry-aware `MemoryStore.search()`, and `prune_expired()`.
- [x] OS-Telemetry Mission Memory Reconciliation (`jarvis/memory/reconcile.py` + `POST /memory/reconcile`) superseding stale file/branch claims with `SOURCE_OBSERVED_TOOL_RESULT` provenance.
- [x] `origin="proactive"` policy boundary in `PermissionEngine.evaluate()` (READ allowed; LOW/EXTERNAL forced to `CONFIRM` bypassing standing grants; DESTRUCTIVE/PHYSICAL hard `BLOCK`).
- [x] Thermal-gated SwiftUI `Canvas` HUD (`ThermalHUDMonitor.swift` + `RealityHUDView.swift`) driven by live `ProcessInfo.processInfo.thermalState`.

## Stage 6 — Connected Ecosystem (Completed)
- [x] Android companion voice + approval parity over TLS `:8766` (`/voice/status`, `/voice/transcribe`, `/confirmations`, `/confirm/*`) with `/missions/*/pause` denied at both gateway and backend.
- [x] Authorized Home Assistant / Matter REST bridge (`HomeAssistantTransport` with post-actuation state verification) + `PHYSICAL` confirmation escalation for security-sensitive home actuators (`door`, `lock`, `alarm`, `camera`, `emergency`).
- [x] Authorized ROS 2 rosbridge JSON transport (`Ros2BridgeTransport` shaping `Twist`, `JointTrajectory`, and `String` envelopes) behind `RiskLevel.PHYSICAL` gates.

## Host Verification Status
- [x] Host `swift build --package-path macos/Vantage -c release` verified (`Build complete! 58.26s` at `2787fc7`, zero warnings in JARVIS files; 6 pre-existing Swift compiler warnings cleaned up).
- [x] Host `pytest -q tests/test_companion_gateway.py` verified (`52 passed, 1 skipped in 22.10s`).
- [ ] Optional owner release promotion: run `./installers/macos/build_dmg.sh --native` to produce `dist/Vantage-0.2.0.dmg` + SHA-256 digest before any explicit owner approval to update `/Applications/Vantage.app`.
