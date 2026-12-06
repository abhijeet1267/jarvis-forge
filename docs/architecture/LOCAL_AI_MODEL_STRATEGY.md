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

## 3. Verified Host LM Studio Inventory (Measured `lms ls`, 2026-12-06 — 11 Models, 85.60 GB)

| Role in Vantage `ModelRouter` | Installed Local Model (`lms ls`) | Params / Arch | Size on Disk | 24 GB M5 Pro Fit |
|---|---|---|---|---|
| **Fast / Intent / Quick Chat** (`llm_fast_model`) | `lfm3-1.7b` | 1.7B (`lfm3`) | 1.10 GB | Always resident |
| **General / Everyday Tool-Calling** (`llm_model`) | `qwen3.8-9b-distill` (fallback: `mist-8b`, 4.80 GB) | 9B (`qwen35`) / 8B (`qwen3`) | 5.78 GB | **Default daily driver** |
| **Mid-Heavy Reasoning / Coding** (`llm_reasoning_model`) | `ternary-bonsai-2.5-27b` or `gemma-4-12b-it-heretic` | 27B ternary (`qwen35`) / 12B (`gemma4`) | 7.67 GB / 7.56 GB | Comfortable alongside audio/UI |
| **Heavy Single-Task Coding** (`llm_coding_model`) | `qwen3.8-27b-mlx` (auto-downgraded to `fast` if free RAM <6 GB or thermal `.serious`) | 27B (`qwen3_5`) | 16.08 GB | Single-task only (unload others) |
| **Local Memory Embeddings** (`llm_embed_model`) | `text-embedding-nomic-embed-text-v1.5` | Nomic BERT | 84.11 MB | Always resident |

*Additional installed models on disk:* `qwen3.5-9b-heretic` (6.70 GB), `qwen3.8-9b-distill-uncensored-heretic` (6.41 GB), `inkling-2-mini-uncensored` (128x1.8B MoE, 13.34 GB), `qwen3.8-27b-darrellbest-heretic-mlx-g64-affine` (16.08 GB). *Ollama:* not installed.

---

## 4. Local Model Learning & Fine-Tuning Policy
Do **not** fine-tune prematurely. First optimize deterministic rules, domain-narrowed tool schemas, few-shot examples, and procedural memory. Only if local 8B–14B tool-calling accuracy plateaus below 90% on Vantage benchmarks should sanitized, approved interactions be curated for MLX/LoRA fine-tuning with a strict before/after benchmark and base-model rollback.
