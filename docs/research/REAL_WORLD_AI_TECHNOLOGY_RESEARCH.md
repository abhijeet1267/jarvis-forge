# Real-World AI Technology Research (2025–2026)

**Project:** Vantage (Jarvis Forge) — Local-First Personal AI OS on macOS (Apple Silicon)  
**Date:** December 6, 2026  
**Measured Reference Hardware:** Apple M5 Pro, **24 GB unified memory**, macOS 26.3 (`BuildVersion: 25D2125`)  
**Research Provenance:** Executed concurrently by Agent 2 (Real-World AI Research) and Agent 9 (macOS UI/Rendering) and audited against live `.venv` packages by Lead Integrator.

---

## 1. Multimodal & Computer-Use Agents

| Technology | Primary Role | License | Local Apple Silicon Feasibility | RAM / Latency Profile | Integration Complexity | Better than Current Vantage? |
|---|---|---|---|---|---|---|
| **Anthropic Computer Use** | Cloud GUI & browser agent (`computer_toolset_20260801`) | Proprietary API; OSS SDKs | Cloud model; local macOS executor | <200 MB local; ~1.5–4 s/step RTT | Medium | Better vision grounding on unknown UIs; worse privacy/latency than AX |
| **OpenAI CUA & Agents SDK** | Cloud GUI agent + `SandboxAgent` / `UnixLocalSandboxClient` | Proprietary model; MIT SDK | Cloud model; local sandbox harness | <250 MB local; ~1.5–4 s/step RTT | Low–Medium | Strong sandbox abstraction; cloud screen streaming conflicts with local-first |
| **Google Gemini Computer Use** | Unified browser/desktop/mobile `computer_use` tool + injection scan | Proprietary API; Apache 2.0 SDK | Cloud model; local client loop | Negligible local; ~1–3 s/step RTT | Low | Built-in screenshot prompt-injection scan is valuable for cloud fallback |
| **Apple Foundation Models (AFM 3) + macOS Native** | On-device 3B/20B MoE, Vision OCR, `AXUIElement`, `CGEvent`, App Intents | Proprietary OS SDKs | **Optimal (100% local ANE/GPU)** | `AXUIElement` <50 ms; Vision OCR ~50–150 ms; AFM 3 dynamic RAM | Low (Swift-native) | **Direct upgrade** for Vantage's native macOS layer (`MLXLanguageModel` bridge) |
| **UI-TARS-1.5-7B & OmniParser v2** | Open-weight GUI grounding & icon detection (`icon_detect_v3` MIT + Florence-2 MIT) | Apache 2.0 / MIT weights | High (MLX/GGUF + PyTorch MPS) | 5–8 GB RAM (7B 4-bit); 1.2–2.5 s/frame on M5 Pro | Medium–High | **High-value fallback** when `AXUIElement` fails (Electron/canvas apps) |
| **Open Interpreter / Cua (`lume`)** | Local code/CUA harness + Apple Virtualization.framework macOS VMs | MIT | High (native Apple Silicon VMs) | VM overhead 4–8 GB | Medium | Strong isolation pattern for untrusted desktop workflows |

*Sources: [Claude Computer Use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool), [OpenAI Agents SDK](https://openai.com/index/the-next-evolution-of-the-agents-sdk/), [Gemini Computer Use](https://aistudio.google.com/docs/computer-use), [Apple AFM 3](https://machinelearning.apple.com/research/introducing-third-generation-of-apple-foundation-models), [UI-TARS GitHub](https://github.com/bytedance/ui-tars), [OmniParser GitHub](https://github.com/microsoft/omniparser).*

---

## 2. Local LLM & VLM Inference on Apple Silicon (24 GB M5 Pro)

### 2.1 Runtimes
- **MLX (`mlx-lm`, `mlx-vlm`, Swift `MLXLanguageModel`):** MIT license; zero-copy unified memory with lazy op fusion. On Apple M5, MLX delivers **3.33x–4.06x faster TTFT** vs M4 on Qwen 14B 4-bit and 21–87% higher peak throughput than `llama.cpp` ([Apple MLX 2026 Guide](https://www.digitalapplied.com/blog/apple-mlx-framework-local-ai-developers-2026-guide); [mlx-lm GitHub](https://github.com/ml-explore/mlx-lm)).
- **`llama.cpp` (Metal):** MIT license; GGUF data-only weights with GBNF grammar-constrained JSON output ([ggml-org GitHub](https://github.com/ggml-org)).
- **LM Studio (`lms` CLI + `llmster`):** Closed GUI (free personal/work) + MIT CLI/MLX engine; runs both MLX and GGUF with continuous batching (v0.4.0+) on loopback `:1234` ([Ollama vs LM Studio 2026](https://ollamaherd.com/guides/ollama-vs-lm-studio-vs-vllm)). Wired in Vantage (`jarvis/interop/local_openai.py`), and the `/v1/models` discovery bug in `jarvis/gateway/local_runtimes.py` is now fixed in Stage 1.
- **Ollama:** MIT daemon on loopback `:11434`; supports `llama.cpp` and MLX. Disable cloud fallback explicitly to guarantee local-only execution.

### 2.2 Local Model Families for 24 GB Unified Memory
Safe concurrent AI memory budget on 24 GB macOS is **~16–18 GB**.

| Family | Recommended 24 GB Variants | License | Tool-Calling & JSON | 4-bit RAM (incl. KV) | Expected M5 Pro Speed | Vantage Role |
|---|---|---|---|---|---|---|
| **Qwen 3 / Qwen2.5-VL** | Qwen3-8B, Qwen3-14B, Qwen2.5-VL-7B | Apache 2.0 | **Best-in-class** native tool calling | 8B: 6–8 GB; 14B: 10–12 GB | 8B: ~40–55 tok/s; 14B: ~22–32 tok/s | Primary general, planning, & coding local tiers |
| **Gemma 3 / Gemma 4** | Gemma 4 E4B (edge), Gemma 3 12B | Gemma 4: Apache 2.0 | Strong (Gemma 4 agentic-tuned) | 4B: 3.5–4.5 GB; 12B: 9–11 GB | 4B: ~65–90 tok/s; 12B: ~25–35 tok/s | Fast router, short chat, & lightweight vision |
| **DeepSeek-R1 Distills** | R1-Distill-Qwen-14B | MIT | Needs `<think>` stripping before JSON parse | 14B: 10–12 GB | ~22–30 tok/s | Optional deep reasoning |
| **Llama 3.x / 4** | Llama 3.1 8B (Llama 4 Scout 109B infeasible on 24 GB) | Llama Community License | Reliable on 8B | 6–8 GB | ~40–55 tok/s | Secondary fallback |

---

## 3. Local Voice & Audio Pipeline

| Component | Recommended Technology | License | RAM / Latency (Apple Silicon) | Security & Integration Notes |
|---|---|---|---|---|
| **Primary ASR** | `mlx-whisper` / `whisper.cpp` (`large-v3-turbo`) or **Parakeet TDT 0.6B v3** | MIT / CC-BY-4.0 | ~0.6–1.5 GB; 0.3–0.85 s | Gate with Silero VAD to eliminate Whisper silence hallucinations ([Pinggy 2026 STT](https://pinggy.io/blog/best_open_source_self_hosted_speech_to_text_models/)). |
| **Ultra-Light Streaming ASR** | **Moonshine** (Tiny 27 MB / Base 61 MB) | MIT | <100 ms chunks; negligible RAM | Ideal for always-on wake/barge-in without Whisper's 30 s padding. |
| **Primary Neural TTS** | **Kokoro-82M** (MLX / ONNX) | Apache 2.0 | ~350–500 MB; <200 ms TTFB | Keep Apple `AVSpeechSynthesizer` (<30 ms, 0 MB) as instant fallback. Avoid `piper1-gpl` in-process (GPL-3.0) and archived `chatterbox`. |
| **VAD** | **Silero VAD** (ONNX) | MIT | ~2 MB; <1 ms / 30 ms frame | Zero telemetry; replaces fixed silence timers in Voice Operator. |
| **Echo Cancellation (Barge-In)** | Apple `AVAudioEngine` `VoiceProcessingIO` (default) -> WebRTC AEC3 (optional stereo) | Proprietary / BSD-3-Clause | <10 ms | `VoiceProcessingIO` is 1-line native Swift; watch Bluetooth AirPods ducking ([Recall.ai AEC](https://www.recall.ai/blog/acoustic-echo-cancellation)). |
| **Speaker ID** | 3D-Speaker CAM++ (`sherpa-onnx` / CoreML) | MIT / CC-BY-4.0 | ~100–200 MB; 50–150 ms | Local encrypted embeddings only; **never** sole auth factor for destructive actions. |

---

## 4. Memory, Browser, Native macOS UI & Current `.venv` Gap
- **Orchestration & Memory:** Retain Vantage's native async `JarvisOrchestrator` + `MissionRunner` and local SQLite hybrid + graph store (`jarvis/memory/hybrid.py`, `graph.py`), adding `sqlite-vec` and bi-temporal valid-time/transaction-time supersession in Stage 5.
- **Browser Automation:** `playwright` is installed in `.venv`; pair with strict domain allowlists and CaMeL-style control/data separation.
- **Native macOS HUD:** `SwiftUI Canvas` + `TimelineView` (paused when idle) + Metal shaders for 2D HUD/waveforms, non-activating `NSPanel` for floating overlays, and lazy-mounted **RealityKit** (not soft-deprecated SceneKit) gated by `ProcessInfo.ThermalState` and `accessibilityReduceMotion`.
- **Current `.venv` Audit:** `playwright`, `httpx 0.28.1`, `PIL 13.0.0`, and `pydantic 2.14.3` are installed; `mlx`, `mlx_lm`, `mlx_vlm`, `mlx_whisper`, `llama_cpp`, `psutil`, `sqlite_vec`, `kokoro`, `numpy`, `cv2`, and `pytesseract` are not yet installed.
