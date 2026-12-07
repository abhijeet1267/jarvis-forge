# Vantage M1 — Local Intelligence Engine

## Overview

Milestone M1 upgrades Vantage from static single-model selection into an **Adaptive 6-Role Local Intelligence Engine** that routes requests by measured capability, protects system memory and thermal headroom, validates structured outputs before they reach policy/tool boundaries, bounds retries without silent cloud fallback, and records secret-free routing telemetry.

All M1 work is isolated on branch `feat/m1-adaptive-6role-router`, preserving the frozen `0.2.0` release candidate on `main` (`04628ccbe740b506e5aaf5001184ff1cf8095fdb`).

## Verified Host Environment

Measured directly on the target Apple Silicon workstation (`sysctl` / `vm_stat`, 2026-12-06):

- **CPU**: `Apple M5 Pro` (`arm64`), `18` physical / `18` logical cores
- **Unified Memory**: `24.00 GiB` (`25,769,803,776` bytes)
- **Available Memory at Discovery**: `11.02 GiB` (`0` throttled pages)
- **Live LM Studio Discovery & Benchmarking**: Must be executed in host Terminal outside the sandbox so loopback (`127.0.0.1:1234`) and local runtime paths are reachable. No live inference scores are fabricated in offline runs.

## Canonical 6-Role Routing Contract

| Canonical M1 Role | Purpose | Legacy Aliases | Pressure Step-Down |
|---|---|---|---|
| `fast` | Greetings, short Q&A, low-latency commands | `simple_command`, `memory`, `conversation`, `general` | Always eligible |
| `reasoning` | Multi-step planning, trade-offs, causal analysis | `planning` | Steps down to `fast` under serious/critical thermal state or `< 6.0 GiB` free RAM |
| `coding` | Code synthesis, debugging, stack traces, refactoring | `coding` | Steps down to `fast` under memory/thermal pressure |
| `tool` | Strict JSON extraction and structured tool proposals | `tool` | Validated strictly by `StructuredOutputValidator` |
| `vision` | Image and screenshot perception | `vision` | **Never silently dropped**; refuses with `unsupported_modality="vision"` if unavailable |
| `deep` | High-context (`>= 6,000` tokens) or multi-document architecture synthesis | `complex_planning`, `research`, `deep` | Steps down to `fast` under memory/thermal pressure |

## Architecture & Module Map

1. **Deterministic Task Classifier (`jarvis/gateway/task_classifier.py`)**
   - `classify_task()` produces a frozen `TaskClassification` without LLM or network calls.
   - Precedence: Vision safeguard → Explicit `user_role_override` → Explicit tool/structured flags → Greeting safeguard (even in high-context sessions) → Coding signals → High-context / multi-document `deep` cues (requiring `word_count >= 13` and non-definitional phrasing) → Reasoning cues → Text-inferred structured JSON cues → Short-query `fast` → General `fast`.
   - `normalize_role()` safely accepts `None` or unknown strings and maps legacy names bidirectionally (`LEGACY_TO_M1_ROLE`, `M1_TO_LEGACY_ROLE`).

2. **Structured Output Validator & Bounded Recovery (`jarvis/gateway/output_validator.py`)**
   - `StructuredOutputValidator.validate_json()` and `validate_tool_proposal()` enforce:
     - Payload size cap (`MAX_RAW_JSON_BYTES = 65536`), nesting depth cap (`MAX_JSON_DEPTH = 16`), and rejection of non-finite JSON constants (`NaN`, `Infinity`, `-Infinity`).
     - Type-aware enum validation (preventing Python `True == 1` / `False == 0` confusion).
     - Strict `allow_extra=False` on zero-argument tools.
     - Recursive dict-key and dict-value prompt-injection and shell metacharacter scanning.
     - Models **never** receive direct tool execution authority (`requires_policy_gate=True` on physical tools, errors, or injections).
   - `BoundedRecoveryController` enforces an explicit finite-state transition table (`RoutingState`), bounded `max_retries`, normalized attempted-model deduplication (`record_attempt()`), and fail-closed local-only fallback (`_default_is_cloud()` only treats verified local prefixes as local unless `explicit_cloud_permission=True`).

3. **Secret-Free Routing Telemetry (`jarvis/gateway/routing_telemetry.py`)**
   - `RoutingTelemetryLedger` maintains a thread-safe bounded ring buffer (`max_events=256`) of `RoutingEvent` metadata.
   - Never stores user prompts or model responses; redacts API keys, AWS/HF/Slack/GitHub tokens, JWTs, Bearer headers, query secrets, and URL credentials across all fields including timestamps, and deep-copies on record to prevent post-record mutation.

4. **Gateway & API Integration (`jarvis/gateway/router.py`, `jarvis/api/app.py`)**
   - `ModelRouter.route()` supports all canonical roles (`fast`, `general`, `reasoning`, `coding`, `tool`, `vision`, `research`, `deep`) and records every routing decision to `get_routing_telemetry()`.
   - `ModelRouter.route_text()` runs `classify_task()` and routes the resulting role, blocking vision requests cleanly when `unsupported_modality == "vision"`.
   - `GET /ai/router/profile` exposes active 6-role assignments, pressure state, and local recommendations.
   - `GET /ai/router/diagnostics` (`Protected`) returns `summary` (`diagnostic_report()`) and `recent_events` from `get_routing_telemetry()`.

5. **Reproducible Benchmarks (`benchmarks/m1_dataset.json`, `benchmarks/m1_benchmark_report.py`, `benchmarks/local_model_bench.py`)**
   - `m1_dataset.json` defines 18 cases (3 per canonical M1 role). Vision cases requiring real visual input (`vision_01`, `vision_02`) are marked `requires_image_input: true` with `image_fixture` paths so text-only models cannot be promoted as vision-verified; `vision_03` verifies honest no-image refusal.
   - `m1_benchmark_report.py` renders Markdown reports from raw benchmark JSON, mapping `size_gb`/`memory_gb`/`vram_gb`, falling back to top-level `provider`, excluding unmeasured `{}` rows from recommendations (zero imputed reliability), and keeping rate formatting strictly `[0.0, 1.0]` fraction-safe.

## Running Verification

Offline unit, security, and API regression suite (isolated profile):

```bash
JARVIS_HOME=/tmp/vantage-m1-final .venv/bin/python -m pytest -q \
  tests/test_m1_local_intelligence_engine.py \
  tests/test_m1_adaptive_router.py
```

Live LM Studio benchmark on the host Mac (run in macOS Terminal with LM Studio server active on `127.0.0.1:1234`):

```bash
JARVIS_HOME=/tmp/vantage-m1-bench .venv/bin/python benchmarks/local_model_bench.py --provider lmstudio
```
