"""Tests for Vantage M1 Local Intelligence Engine and review remediations."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from benchmarks import m1_benchmark_report as report_mod
from jarvis.api.app import app
from jarvis.gateway.output_validator import (
    BoundedRecoveryController,
    MAX_JSON_DEPTH,
    MAX_RAW_JSON_BYTES,
    RoutingState,
    StructuredOutputValidator,
)
from jarvis.gateway.router import ModelRouter
from jarvis.gateway.routing_telemetry import (
    RoutingEvent,
    RoutingTelemetryLedger,
    get_routing_telemetry,
    reset_routing_telemetry,
)
from jarvis.gateway.task_classifier import (
    M1_ROLES,
    classify_task,
    normalize_role,
)
from jarvis.security.auth import TOKEN_HEADER, get_token_store

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_task_classifier_covers_all_six_roles():
    assert classify_task("Hi Vantage!").role == "fast"
    assert classify_task("Compare trade-offs and plan a migration strategy.").role == "reasoning"
    assert classify_task("Debug this Python Traceback in router.py:\n```python\ndef f(): pass\n```").role == "coding"
    assert classify_task("Look up weather", requires_tools=True).role == "tool"
    assert classify_task("Read this screenshot", has_images=True).role == "vision"
    assert classify_task(
        "Perform a comprehensive audit and system architecture evaluation across all backend modules "
        "to synthesize memory pressure, latency, and security trade-offs."
    ).role == "deep"


def test_task_classifier_f08_and_f12():
    res_hi = classify_task("Good morning Vantage!", context_chars=40_000)
    assert res_hi.role == "fast"
    assert res_hi.latency_priority == "high"

    assert classify_task("What is architecture evaluation?").role != "deep"

    res_vis = classify_task("Describe image", has_images=True, available_vision=False)
    assert res_vis.role == "vision"
    assert res_vis.unsupported_modality == "vision"

    assert normalize_role(None) is None
    assert normalize_role("conversation") == "fast"
    assert normalize_role("complex_planning") == "deep"

    res_bad = classify_task("Hi Vantage", user_role_override="nonexistent_role")
    assert res_bad.role == "fast"
    assert "nonexistent_role" in res_bad.explanation


def test_f01_f02_recovery_controller_fail_closed_and_bounded():
    ctrl = BoundedRecoveryController(max_retries=1, explicit_cloud_permission=False)
    ctrl.transition(RoutingState.CLASSIFYING)
    ctrl.transition(RoutingState.ROUTING)
    ctrl.record_attempt("lmstudio:Model-A")

    picked = ctrl.select_next_local_fallback(["remote-model", "LMSTUDIO:model-a", "local:model-b"])
    assert picked == "local:model-b"
    assert not ctrl.can_retry()

    ctrl.transition(RoutingState.GENERATING)
    with pytest.raises(ValueError, match="Retry budget exhausted"):
        ctrl.transition(RoutingState.RETRYING)
    assert ctrl.select_next_local_fallback(["local:model-c"]) is None

    ctrl.transition(RoutingState.COMPLETED)
    with pytest.raises(ValueError, match="terminal state"):
        ctrl.transition(RoutingState.ROUTING)

    ctrl_cloud = BoundedRecoveryController(max_retries=1, explicit_cloud_permission=True)
    assert ctrl_cloud.select_next_local_fallback(["remote-model"]) == "remote-model"


def test_f03_f04_f05_f06_f11_structured_output_validator():
    validator = StructuredOutputValidator()

    # F-03: zero-arg tool rejects extra params
    assert validator.validate_tool_proposal(
        json.dumps({"tool": "ping", "params": {}}),
        allowed_tools={"ping": {}},
    ).ok is True
    assert validator.validate_tool_proposal(
        json.dumps({"tool": "ping", "params": {"extra": 1}}),
        allowed_tools={"ping": {}},
    ).ok is False

    # F-04: dict-key and value metacharacter check
    allowed = {"lookup": {"required_fields": ["name"], "field_types": {"name": str, "meta": dict}}}
    res_key = validator.validate_tool_proposal(
        json.dumps({"tool": "lookup", "params": {"name": "ok", "meta": {"a;b": "v"}}}),
        allowed_tools=allowed,
    )
    assert res_key.ok is False and res_key.injection_detected is True

    # F-05: size, depth, non-finite JSON guards
    oversized = json.dumps({"a": "x" * (MAX_RAW_JSON_BYTES + 10)})
    assert validator.validate_json(oversized, required_fields=["a"]).ok is False

    deep_obj: dict = {}
    cur = deep_obj
    for _ in range(MAX_JSON_DEPTH + 3):
        nxt: dict = {}
        cur["k"] = nxt
        cur = nxt
    assert validator.validate_json(json.dumps(deep_obj), required_fields=["k"]).ok is False
    assert validator.validate_json('{"score": NaN}', required_fields=["score"]).ok is False

    # F-06: type-aware enum and bool/int separation
    assert validator.validate_json('{"flag": true}', required_fields=["flag"], allowed_enums={"flag": [1]}).ok is False
    assert validator.validate_json('{"count": true}', required_fields=["count"], field_types={"count": int}).ok is False

    # F-11: envelope errors reported together without preempting policy gate
    res_env = validator.validate_tool_proposal(json.dumps({"extra": 123}), allowed_tools={"ping": {}})
    assert res_env.ok is False and res_env.requires_policy_gate is True
    assert len(res_env.errors) >= 3


def test_f07_telemetry_immutability_and_summary():
    ledger = RoutingTelemetryLedger(max_events=8)
    ev = RoutingEvent(
        role="coding",
        model_id="lmstudio:qwen3-8b",
        provider="lmstudio",
        local=True,
        selection_reason="selected local coding model",
        latency_ms=25,
        schema_valid=True,
    )
    ledger.record(ev)
    ev.selection_reason = "mutated"
    assert ledger.recent(1)[0]["selection_reason"] == "selected local coding model"

    summary = ledger.diagnostic_report()
    assert summary["total_recorded"] == 1
    assert summary["local_ratio"] == 1.0
    assert summary["schema_pass_rate"] == 1.0
    assert summary["latency_ms"]["p95"] == 25.0


def test_f09_f10_f13_benchmark_dataset_and_report():
    dataset = json.loads((REPO_ROOT / "benchmarks" / "m1_dataset.json").read_text(encoding="utf-8"))
    cases = {c["id"]: c for c in dataset["cases"]}
    assert len(cases) == 18

    counts = {r: 0 for r in M1_ROLES}
    for c in cases.values():
        counts[c["role"]] += 1
    assert all(n == 3 for n in counts.values())

    assert cases["vision_01"]["requires_image_input"] is True
    assert cases["vision_02"]["requires_image_input"] is True
    assert cases["vision_03"]["requires_image_input"] is False
    for tid in ("tool_01", "tool_02", "tool_03"):
        assert cases[tid]["required_keys"] == ["tool", "params"]

    assert report_mod.format_rate(0.95) == "95.0%"
    assert report_mod.format_rate(95.0).startswith("invalid(")

    md = report_mod.render_report({
        "provider": "lmstudio",
        "hardware": {"cpu": "Apple M5 Pro", "cores": 18, "total_memory_gb": 24.0, "available_memory_gb": 11.02},
        "results": [
            {"model": "qwen3-8b", "role": "coding", "size_gb": 5.2, "ttft_ms": 180.0, "tokens_per_sec": 62.5, "reliability": 1.0, "score": 96.4},
            {"model": "empty-unmeasured", "role": "reasoning"},
        ],
    })
    assert "`lmstudio`" in md and "5.20" in md and "96.40" in md and "`qwen3-8b`" in md
    assert "| `reasoning` | *(none — run live benchmark)* |" in md


def test_model_router_route_text_and_diagnostics_api():
    reset_routing_telemetry()
    settings = SimpleNamespace(
        home=None,
        llm_enabled=True,
        ai_provider="lmstudio",
        llm_base_url="http://127.0.0.1:1234/v1",
        llm_api_key="",
        llm_model="qwen3-8b",
        llm_fast_model="qwen3-4b",
        llm_reasoning_model="qwen3-14b",
        llm_coding_model="qwen3-coder",
        llm_research_model="qwen3-14b",
        vision_model="qwen2.5-vl",
    )
    router = ModelRouter(settings, pressure_probe=lambda: {"thermal_state": "nominal", "free_memory_gb": 11.0})

    cls_code, choice_code = router.route_text("Fix this Python Traceback in app.py")
    assert cls_code.role == "coding"
    assert choice_code.role == "coding"
    assert choice_code.model == "qwen3-coder"

    cls_vis, choice_vis = router.route_text("Read chart", has_images=True, available_vision=False)
    assert cls_vis.unsupported_modality == "vision"
    assert choice_vis.provider == "refused"

    token = get_token_store().token()
    headers = {TOKEN_HEADER: token, "Sec-Fetch-Site": "same-origin"}
    client = TestClient(app, base_url="http://localhost")

    resp = client.get("/ai/router/diagnostics", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["summary"]["total_recorded"] >= 2
    assert body["summary"]["status_counts"].get("BLOCKED", 0) >= 1
    assert len(body["recent_events"]) >= 2


def test_vision_png_fixtures_and_dataset_dry_run_end_to_end(tmp_path: Path):
    from benchmarks import local_model_bench as bench

    # Verify both deterministic PNG fixtures exist and have valid PNG signatures.
    for rel in ("benchmarks/fixtures/vision_01_ui_card.png", "benchmarks/fixtures/vision_02_chart.png"):
        p = REPO_ROOT / rel
        assert p.is_file()
        raw = p.read_bytes()
        assert raw.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(raw) > 500

    out_json = tmp_path / "m1_ds_dry_run.json"
    rc = bench.main([
        "--dry-run",
        "--dataset",
        "benchmarks/m1_dataset.json",
        "--output",
        str(out_json),
    ])
    assert rc == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["dataset_id"] == "vantage-m1-6role-benchmark"
    assert len(payload["results"]) == 12  # 2 models x 6 M1 roles

    # Text-only lfm3-1.7b must NOT be vision_verified; gemma-4-12b-it-heretic IS vision_verified.
    vis_by_model = {r["model"]: r for r in payload["results"] if r["role"] == "vision"}
    assert vis_by_model["lfm3-1.7b"]["vision_verified"] is False
    assert vis_by_model["gemma-4-12b-it-heretic"]["vision_verified"] is True

    # Report generator consumes the dataset runner output directly and promotes only the vision-verified model.
    md = report_mod.render_report(payload)
    assert "| `vision` | `gemma-4-12b-it-heretic` |" in md
    assert "| `fast` |" in md
    assert "| `deep` |" in md

