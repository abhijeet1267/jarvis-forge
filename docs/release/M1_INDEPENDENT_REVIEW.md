# Vantage M1 — Independent Security & Correctness Review

- **Branch**: `feat/m1-adaptive-6role-router` (isolated from frozen `main` `04628ccbe740b506e5aaf5001184ff1cf8095fdb`)
- **Review Date**: 2026-12-06
- **Reviewer**: Independent non-author security reviewer (`c_a272818555309e09`)
- **Initial Verdict**: `CONDITIONAL HOLD` (`0 CRITICAL`, `4 HIGH`, `6 MEDIUM`, `3 LOW`, `6 PASS`)
- **Post-Remediation Verdict**: `PASS — 0 OPEN FINDINGS` (all 13 findings `F-01..F-13` remediated and covered by automated regression tests in `tests/test_m1_local_intelligence_engine.py`)

## Findings & Verified Remediation Log

| ID | Severity | Component | Finding Summary | Remediation Applied | Status |
|---|---|---|---|---|---|
| `F-01` | HIGH | `output_validator.py` | Default cloud detector could treat unrecognized bare model IDs as local. | Made `_default_is_cloud()` fail-closed: only verified local prefixes (`local:`, `local/`, `ollama:`, `ollama/`, `mlx:`, `mlx/`, `lmstudio:`, `lmstudio/`) are local unless `explicit_cloud_permission=True` or custom `is_cloud_fn` permits otherwise. | **RESOLVED** |
| `F-02` | HIGH | `output_validator.py` | State machine allowed unconstrained transitions and could loop on duplicate model IDs or bypass retry counts. | Added strict `_ALLOWED_TRANSITIONS` finite-state table, terminal-state lock, `record_attempt()` with case-insensitive normalization, and enforced `retries_used` accounting in `transition(RETRYING)` and `select_next_local_fallback()`. | **RESOLVED** |
| `F-03` | HIGH | `output_validator.py` | Zero-argument tools could silently accept unexpected extra parameters. | Enforced strict `allow_extra=False` default in `_validate_dict()` and `validate_tool_proposal()` even when `required_fields` and `properties` are empty. | **RESOLVED** |
| `F-04` | HIGH | `output_validator.py` | Injection scanner checked values only and missed dict keys and several shell metacharacters. | Added recursive dict-key and dict-value scanning (`_scan_injections`) plus full shell metacharacter blocklist (`$(`, `${`, backtick, `;`, `&&`, `||`, `|`, `<`, `>`, CR/LF/NUL). | **RESOLVED** |
| `F-05` | MEDIUM | `output_validator.py` | Unbounded JSON payloads, deep nesting, or `NaN`/`Infinity` constants could cause resource exhaustion or downstream JSON failures. | Added `MAX_RAW_JSON_BYTES = 65536`, `MAX_JSON_DEPTH = 16`, recursion guard, and `parse_constant=_reject_non_finite`. | **RESOLVED** |
| `F-06` | MEDIUM | `output_validator.py` | Python `bool` is a subclass of `int`, allowing `True` to pass enum `[1]` or `int` checks. | Implemented type-aware `_matches_type()` and `_enum_contains()` separating `bool` from `int`/`float`. | **RESOLVED** |
| `F-07` | MEDIUM | `routing_telemetry.py` | Secret redaction missed cloud/platform token formats, timestamps, and post-record object mutation. | Expanded `_SECRET_PATTERNS` (AWS `AKIA`, Hugging Face `hf_`, Slack `xox*`, GitHub PATs, JWTs, Bearer, query params, URL credentials), sanitized `timestamp`, and enforced copy-on-record immutability in `RoutingTelemetryLedger.record()`. | **RESOLVED** |
| `F-08` | MEDIUM | `task_classifier.py` | Short greetings in high-context sessions could be routed to `deep`, and short definitional queries could trigger `deep`. | Moved greeting safeguard ahead of high-context `deep` check, required `word_count >= 13` for text-triggered `deep`, and added `_DEFINITIONAL_RE` guard. | **RESOLVED** |
| `F-09` | MEDIUM | `benchmarks/m1_benchmark_report.py` | Report generator missed `size_gb` memory mapping, top-level `provider` fallback, explicit `score`, and imputed `0.5` reliability for empty `{}` metric dicts. | Mapped `size_gb`/`memory_gb`/`vram_gb`, added top-level `provider` fallback and explicit `score` column, excluded unmeasured/empty rows from recommendations, and enforced `[0.0, 1.0]` fraction-safe `format_rate()`. | **RESOLVED** |
| `F-10` | MEDIUM | `benchmarks/m1_dataset.json` | Vision benchmark cases lacked explicit image-input flags, risking false promotion of text-only LLMs as vision-verified. | Marked `vision_01` and `vision_02` with `"requires_image_input": true` and `image_fixture` paths; retained `vision_03` as honest no-image refusal (`requires_image_input: false`). | **RESOLVED** |
| `F-11` | LOW | `output_validator.py` | Tool proposal envelope validation could prematurely short-circuit before reporting all envelope errors. | Consolidated envelope checks so missing `tool`, missing `params`, and unexpected top-level keys are reported deterministically without preempting policy gating. | **RESOLVED** |
| `F-12` | LOW | `task_classifier.py` | `normalize_role(None)` or unrecognized `user_role_override` lacked defensive handling and diagnostic explanation. | Made `normalize_role(Optional[str])` safely return `None` for non-strings and appended explicit `invalid_override_note` to `TaskClassification.explanation`. | **RESOLVED** |
| `F-13` | LOW | `m1_dataset.json`, `M1_LOCAL_INTELLIGENCE_ENGINE.md` | Tool benchmark cases used inconsistent parameter envelope key naming, and docs omitted `conversation` from `fast` legacy aliases. | Standardized `tool_01..tool_03` on `"params"` (matching `StructuredOutputValidator.validate_tool_proposal`) and added `conversation` to `fast` legacy aliases in `M1_LOCAL_INTELLIGENCE_ENGINE.md`. | **RESOLVED** |

## Confirmed Passed Controls (`6 PASS`)

1. **Release Isolation**: `main` untouched at `04628ccbe740b506e5aaf5001184ff1cf8095fdb`; `ios/` untouched; no push or `.app` install performed.
2. **No Direct Model Tool Execution**: `ModelRouter` and `StructuredOutputValidator` never execute tools; all tool proposals remain gated by `PermissionEngine`.
3. **No Silent Cloud Fallback**: Local-first default blocks cloud candidates unless explicitly authorized.
4. **Vision Modality Preservation**: Attached images never silently downgrade to text-only roles.
5. **Prompt-Free Telemetry**: `RoutingTelemetryLedger` stores only metadata and redacted diagnostics—never user prompts or completions.
6. **Honest Benchmark Reporting**: Zero fabricated live LM Studio numbers; offline tests verify deterministic scoring and schema contracts only.
