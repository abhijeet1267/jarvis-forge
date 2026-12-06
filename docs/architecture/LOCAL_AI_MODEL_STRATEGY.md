# Local-First AI Model Strategy & Routing Architecture

**Project:** Vantage (Jarvis Forge)  
**Date:** December 6, 2026  
**Target Host:** Apple M5 Pro, **24 GB unified memory**, macOS 26.3

---

## 1. Hardware Envelope & Memory Budget (24 GB Unified Memory)

| Budget Slice | Allocation | Purpose |
|---|---|---|
| macOS + WindowServer + Active Apps | 6.0 – 8.0 GB | OS headroom, browser, IDE, `Vantage.app` |
| Resident Audio + Embeddings + Vision | 1.5 – 2.5 GB | Silero VAD (2 MB) + Moonshine/Parakeet ASR (0.6–1.2 GB) + Kokoro-82M TTS (0.4 GB) + embeddings (0.3 GB) |
| **Primary Local LLM Slot (MLX 4-bit)** | **6.0 – 12.0 GB** | Qwen3-8B (6–8 GB) default resident; Qwen3-14B (10–12 GB) for complex coding/reasoning |
| Safety Headroom (Zero-Swap Margin) | 2.0 – 4.0 GB | Prevents macOS memory compression / SSD swap stalls |

**Hard Rule on 24 GB:** Avoid running 27B–32B 4-bit models (17–22 GB) concurrently with voice/vision pipelines and desktop apps.

---

## 2. Stage 1 Fixes Implemented & Verified

1. **Fixed `jarvis/gateway/local_runtimes.py` (`ISS-001`):** Changed `lmstudio` `models_path` from `"/models"` to `"/v1/models"` so `detect_runtime("lmstudio")` queries the real OpenAI-compatible `/v1/models` endpoint. Verified in `tests/test_jarvis_stage1_intelligence.py`.
2. **Upgraded `jarvis/gateway/router.py` & `jarvis/config.py` (`ISS-002`):** Added optional `llm_coding_model` / `llm_research_model` settings, mapped all 6 roles (`fast`, `general`, `reasoning`, `coding`, `vision`, `research`) in `ModelRouter.route()`, and added injectable `pressure_probe` automatic downgrade (`reasoning`/`coding`/`research` -> `fast` when `thermal_state in ("serious", "critical")` or `free_memory_gb < 6.0`).

---

## 3. Intelligent Local-First Model Routing Table

| Task Type | Preferred Tier | Target Model (24 GB M5 Pro) | Fallback Chain | Cloud Escalation Policy |
|---|---|---|---|---|
| Simple commands & OS queries | Tier 0: Deterministic | `RulePlanner` (77 rules, <5 ms) | Local Fast (3B–4B) | Never |
| Intent classification / memory tagging | Tier 1: Local Fast | Gemma 4 E4B / Qwen3-4B (MLX 4-bit) | Local General (8B) | Never |
| Routine tool selection & short chat | Tier 2: Local General | Qwen3-8B (MLX 4-bit, ~45 tok/s) | RulePlanner clarification | Only on explicit user opt-in |
| Complex coding / multi-step planning | Tier 3: Local Heavy | Qwen3-14B (MLX 4-bit, ~25 tok/s) | Auto-downgrade to `fast`/`8B` under thermal/RAM pressure | Explicit user authorization + PII scrub |
| Screen / Image / PDF Vision | Tier 2V: Native + Local VLM | Apple Vision OCR + `AXUIElement` -> Qwen2.5-VL-7B (`mlx-vlm`) | OmniParser v2 -> Cloud VLM (opt-in) | Never send raw screenshots without consent |
| ASR / TTS / VAD | Tier 1A: Local Audio | Silero VAD + Moonshine/Parakeet + Kokoro-82M | Apple `SFSpeechRecognizer` / `AVSpeechSynthesizer` | Never |

---

## 4. Local Model Learning & Fine-Tuning Policy
Do **not** fine-tune prematurely. First optimize deterministic rules, domain-narrowed tool schemas, few-shot examples, and procedural memory. Only if local 8B–14B tool-calling accuracy plateaus below 90% on Vantage benchmarks should sanitized, approved interactions be curated for MLX/LoRA fine-tuning with a strict before/after benchmark and base-model rollback.
