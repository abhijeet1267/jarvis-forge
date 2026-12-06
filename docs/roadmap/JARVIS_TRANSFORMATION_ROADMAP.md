# Vantage -> JARVIS Transformation Roadmap

**Project:** Vantage (Jarvis Forge)  
**Date:** December 6, 2026

## Stage 1 — Core Intelligence & Local-First Foundation (In Progress — Core Fixes Landed)
- [x] Fix `local_runtimes.py` LM Studio `/v1/models` discovery bug (`ISS-001`).
- [x] Map all 6 roles (`fast`, `general`, `reasoning`, `coding`, `vision`, `research`) + thermal/RAM downgrade in `ModelRouter` (`ISS-002`).
- [x] Hard-block audit-log tampering and pairing-bypass attempts in `RiskClassifier` (`ISS-003`).
- [x] Add deterministic `"google <query>"` web-search routing in `RulePlanner` (`ISS-004` partial).
- [ ] Run host LM Studio M5 Pro 8B vs 14B latency/RAM benchmark and wire live macOS `ThermalState`/memory probe into `ModelRouter`.
- [ ] Close remaining `intent_eval.py` argument extraction deviations (`write_file`, `create_event`, `schedule_task`, `run_workspace_tests`).

## Stage 2 — Full-Duplex Voice & Multimodal Perception
- Integrate Silero VAD + Apple `VoiceProcessingIO` AEC barge-in + Moonshine/Parakeet/`mlx-whisper` ASR + Kokoro-82M TTS.
- Wire Apple Vision OCR + `AXUIElement` + local `mlx-vlm` (Qwen2.5-VL-7B) + MIT OmniParser v2 fallback.
- Complete live host W1–W5 Voice Operator acceptance.

## Stage 3 — Verified Desktop & Browser JARVIS
- Universal `Observe -> Plan -> Gate -> Act -> Observe -> Verify` across desktop, browser, and audio-device tools.
- Visual `AXUIElement` target-hash binding on high-risk confirmation cards.
- Browser DOM prompt-injection sanitization and download quarantine.

## Stage 4 — Autonomous Multi-Agent Missions
- True parallel async DAG mission execution with isolated git worktrees, pause/resume/cancel, budget caps, and an independent Verifier Agent.

## Stage 5 — Proactive Intelligence, Memory Graph & Futuristic HUD
- 9 typed memory scopes with TTL + OS-telemetry contradiction detection.
- `origin="proactive"` policy boundary (never auto-executing side effects).
- Thermal-gated SwiftUI `Canvas`/Metal HUD, non-activating `NSPanel` compact overlay, and lazy RealityKit 3D topology view.

## Stage 6 — Connected Ecosystem
- Android companion voice/approval parity over `:8766`, plus authorized Home Assistant/Matter and ROS 2 bridges behind `PHYSICAL` gates.
