# JARVIS Engineering Learning Path (Project Learning Intelligence)

**Project:** Vantage (Jarvis Forge)  
**Date:** December 6, 2026

1. **Local Inference on Apple Silicon (MLX & `llama.cpp`):** Unified memory bandwidth vs FLOPS, KV-cache scaling on 24 GB RAM, 4-bit quantization, and GBNF grammar-constrained JSON.
2. **Deterministic Policy Engines & Capability Security (OAP / CaMeL):** Separating untrusted data planes from control planes, capability attenuation across subagents, and visual AX-hash TOCTOU protection.
3. **Full-Duplex Real-Time Audio:** Silero VAD (<1 ms/frame), Apple `VoiceProcessingIO` vs WebRTC AEC3 echo cancellation, and streaming ASR/TTS barge-in.
4. **macOS Native Automation & Grounding:** `AXUIElement`, `ScreenCaptureKit`, Apple Vision OCR, `CGEvent`, and TCC preservation via strict codesign sealing.
5. **GPU-Efficient macOS HUDs:** `SwiftUI Canvas` + `TimelineView` frame budgets, `Accelerate` (`vDSP`) off-thread FFT, non-activating `NSPanel`, `ProcessInfo.ThermalState`, and `RealityKit` ECS (replacing soft-deprecated `SceneKit`).
6. **Subprocess Timeout Hygiene & SQLite Hot-Path Tuning (Capability 04):** Bounding both sync (`subprocess.run`) and async (`asyncio.wait_for` + `proc.kill()`) OS CLI helpers (`security`, `whisper-cli`, native Speech helper); query-term-scoped BM25 statistics (`-41%` search latency without cache staleness); partial SQLite indexes + chunked transactional `DELETE` batching (`-63%` expiry pruning, `-72%` provenance lookups).
