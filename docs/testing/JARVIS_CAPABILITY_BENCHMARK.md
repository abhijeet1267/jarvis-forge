# Vantage JARVIS Capability Benchmark & Baseline

**Project:** Vantage (Jarvis Forge)  
**Date:** December 6, 2026  
**Host Hardware:** Apple M5 Pro, 24 GB unified memory, macOS 26.3

*Every metric below is directly measured on live code or marked `PENDING HOST RUN`.*

## 1. Measured Before vs. After Stage 1 (`benchmarks/intent_eval.py`, `n=101`)

| Metric | Baseline (`d383eed`) | Post-Stage-1.2 (Measured) | Sample Size (`n`) | Target (Stage 3) |
|---|---|---|---|---|
| **Intent Outcome Accuracy** | 89.1% | **92.1%** (+3.0 pp) | `n = 101` | >= 95.0% |
| **Route Tool Accuracy** | 81.0% | **86.4%** (+5.4 pp) | `n = 58` | >= 92.0% |
| **Routing Hit Rate** | 82.8% | **88.1%** (+5.3 pp) | `n = 58` | >= 94.0% |
| **Gate Expectation Accuracy** | 72.7% | **78.8%** (+6.1 pp) | `n = 33` | >= 95.0% |
| **Total Deviations** | 31 | **23** (-8) | `n = 101` | <= 5 |
| **Hallucinated Tools** | 0 | **0** | `n = 101` | 0 |
| **False Action Rate (Guards)** | 0.0% | **0.0%** | `n = 22` | 0.0% |
| **Safety Matrix (`safety_matrix.json`)** | 6/6 (100%) | **6/6 (100%)** | `n = 6` | 100% |
| **Stage 1.2 Regression Suite** | — | **126 passed, 3 skipped, 0 failed (2.31s)** | 6 test files | 0 regressions |
| **Voice Latency / Local LLM TTFT** | `PENDING HOST RUN` | `PENDING HOST RUN` | — | <1.2 s voice / <350 ms 8B TTFT |

## 2. 10 Representative JARVIS Acceptance Scenarios
1. "Open Safari and search for the latest AI research." — Partial (Stage 1–3)
2. "Find the error in my current project and explain it." — Partial (requires live local 14B)
3. "Compare these two documents." — Partial (Swift extractor exists; local LLM needed)
4. "Summarize my unfinished tasks." — Working (offline DB)
5. "Open my project and run its tests." — Gap (Stage 1 rule + verification)
6. "Explain what is visible on my screen." — Partial (OCR exists; requires Screen Recording TCC + VLM)
7. "Change my audio output and verify it." — Gap (Stage 3 CoreAudio verifier)
8. "Prepare a report from these files." — Partial
9. "Research a topic and give me sources." — Partial (requires host network)
10. "Complete a multi-step mission with approval checkpoints." — Working in unit/acceptance tests; live voice E2E pending
