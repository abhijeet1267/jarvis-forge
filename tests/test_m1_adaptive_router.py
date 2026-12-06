"""Milestone M1 tests: Local Model Benchmark Harness & Adaptive 6-Role Router."""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from benchmarks import local_model_bench as bench
from jarvis.api.app import app
from jarvis.gateway import adaptive_router as ar
from jarvis.gateway.route_health import get_route_health, reset_route_health
from jarvis.gateway.router import ModelRouter
from jarvis.security.auth import TOKEN_HEADER, get_token_store

SAMPLE_24GB_INVENTORY = {
    "models": [
        {"id": "lfm3-1.7b", "kind": "llm", "params": "1.7B", "arch": "lfm3", "size": "1.10 GB", "loaded": True},
        {"id": "qwen3.8-9b-distill", "kind": "llm", "params": "9B", "arch": "qwen35", "size": "5.78 GB", "loaded": False},
        {"id": "gemma-4-12b-it-heretic", "kind": "llm", "params": "12B", "arch": "gemma4", "size": "7.56 GB", "loaded": False},
        {"id": "qwen3.8-27b-mlx", "kind": "llm", "params": "27B", "arch": "qwen3_5", "size": "16.08 GB", "loaded": False},
        {"id": "qwen2.5-coder-7b", "kind": "llm", "params": "7B", "arch": "qwen2", "size": "4.68 GB", "loaded": False},
        {"id": "text-embedding-nomic-embed-text-v1.5", "kind": "embedding", "params": "Nomic BERT", "arch": "nomic", "size": "84.11 MB", "loaded": True},
    ],
    "free_memory_gb": 14.0,
    "total_memory_gb": 24.0,
    "thermal_state": "nominal",
}


def _fake_local_settings(home: Path, **overrides):
    defaults = dict(
        home=home,
        llm_enabled=True,
        ai_provider="lmstudio",
        llm_base_url="http://127.0.0.1:1234/v1",
        llm_api_key="",
        llm_model="qwen3.8-9b-distill",
        llm_fast_model="lfm3-1.7b",
        llm_reasoning_model="qwen3.8-27b-mlx",
        llm_coding_model="qwen2.5-coder-7b",
        llm_research_model="gemma-4-12b-it-heretic",
        vision_model="gemma-4-12b-it-heretic",
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_parse_size_and_params_and_classify_excludes_embeddings():
    assert ar.parse_size_gb("5.78 GB") == 5.78
    assert abs(ar.parse_size_gb("512 MB") - 0.5) < 1e-4
    assert ar.parse_params_b("1.7B") == 1.7
    assert ar.parse_params_b("", "qwen2.5-coder-7b") == 7.0

    emb = ar.classify_local_model(SAMPLE_24GB_INVENTORY["models"][-1])
    assert emb.is_embedding is True
    assert emb.vision_capable is False

    gemma = ar.classify_local_model(SAMPLE_24GB_INVENTORY["models"][2])
    assert gemma.vision_capable is True
    assert gemma.size_gb == 7.56

    coder = ar.classify_local_model(SAMPLE_24GB_INVENTORY["models"][4])
    assert coder.coding_specialized is True


def test_recommend_role_assignments_respects_ram_budget_and_excludes_embeddings():
    # Free RAM = 14.0 GB -> safe budget = 10.0 GB -> 27B (16.08 GB) does NOT fit.
    profile = ar.recommend_role_assignments(SAMPLE_24GB_INVENTORY, provider_id="lmstudio")
    assert set(profile.roles.keys()) == set(ar.ROLE_NAMES)

    for role in ar.ROLE_NAMES:
        models = [c.model for c in profile.candidates_for(role)]
        assert "text-embedding-nomic-embed-text-v1.5" not in models

    assert profile.primary_for("fast").model == "lfm3-1.7b"
    assert profile.primary_for("coding").model == "qwen2.5-coder-7b"
    assert profile.primary_for("vision").model == "gemma-4-12b-it-heretic"
    # Reasoning must NOT pick the 16.08 GB 27B when safe budget is 10.0 GB.
    assert profile.primary_for("reasoning").model != "qwen3.8-27b-mlx"
    assert profile.primary_for("reasoning").memory_fit is True

    # With 21 GB free RAM (safe budget 17.0 GB), 27B fits and wins reasoning.
    ample = dict(SAMPLE_24GB_INVENTORY, free_memory_gb=21.0)
    ample_profile = ar.recommend_role_assignments(ample, provider_id="lmstudio")
    assert ample_profile.primary_for("reasoning").model == "qwen3.8-27b-mlx"
    assert ample_profile.primary_for("reasoning").memory_fit is True


def test_role_profile_store_persists_with_0600_and_multi_provider_isolation(tmp_path: Path):
    store = ar.RoleProfileStore(tmp_path)
    p1 = ar.recommend_role_assignments(SAMPLE_24GB_INVENTORY, provider_id="lmstudio")
    p2 = ar.RoleProfile(
        provider_id="ollama",
        roles={
            r: [ar.RoleCandidate(model="llama3.2:3b", source="benchmark", score=0.91, size_gb=2.0)]
            for r in ar.ROLE_NAMES
        },
        updated_at=time.time(),
        source="benchmark",
    )
    saved = store.save(p1)
    store.save(p2)

    assert saved.is_file()
    mode = stat.S_IMODE(os.stat(saved).st_mode)
    assert mode == 0o600

    loaded_lms = store.load("lmstudio")
    loaded_ol = store.load("ollama")
    assert loaded_lms is not None and loaded_lms.primary_for("fast").model == "lfm3-1.7b"
    assert loaded_ol is not None and loaded_ol.primary_for("fast").model == "llama3.2:3b"
    assert store.load("openai") is None

    # Expired profile is not fresh.
    stale = ar.RoleProfile(provider_id="lmstudio", roles=p1.roles, updated_at=time.time() - 30 * 86400)
    assert stale.is_fresh() is False


def test_model_router_3tier_pressure_and_unhealthy_fallback(tmp_path: Path):
    reset_route_health()
    profile = ar.RoleProfile(
        provider_id="lmstudio",
        roles={
            "fast": [ar.RoleCandidate(model="lfm3-1.7b", source="benchmark", score=0.95, size_gb=1.1, p50_ms=65)],
            "general": [ar.RoleCandidate(model="qwen3.8-9b-distill", source="benchmark", score=0.92, size_gb=5.78, p50_ms=210)],
            "reasoning": [
                ar.RoleCandidate(model="qwen3.8-27b-mlx", source="benchmark", score=0.97, size_gb=16.08, p50_ms=980),
                ar.RoleCandidate(model="qwen3.8-9b-distill", source="benchmark", score=0.89, size_gb=5.78, p50_ms=240),
                ar.RoleCandidate(model="lfm3-1.7b", source="benchmark", score=0.72, size_gb=1.1, p50_ms=70),
            ],
            "coding": [
                ar.RoleCandidate(model="qwen2.5-coder-7b", source="benchmark", score=0.94, size_gb=4.68, p50_ms=190),
                ar.RoleCandidate(model="qwen3.8-9b-distill", source="benchmark", score=0.88, size_gb=5.78, p50_ms=240),
            ],
            "research": [ar.RoleCandidate(model="gemma-4-12b-it-heretic", source="benchmark", score=0.91, size_gb=7.56)],
            "vision": [ar.RoleCandidate(model="gemma-4-12b-it-heretic", source="benchmark", score=0.93, size_gb=7.56)],
        },
        updated_at=time.time(),
        total_memory_gb=24.0,
        source="benchmark",
    )
    settings = _fake_local_settings(tmp_path)

    # Tier 1: Ample RAM (19.5 GB free) -> 27B allowed for reasoning.
    r_ample = ModelRouter(
        settings,
        pressure_probe=lambda: {"free_memory_gb": 19.5, "thermal_state": "nominal"},
        role_profile=profile,
    )
    c_ample = r_ample.route("planning")
    assert c_ample.role == "reasoning"
    assert c_ample.model == "qwen3.8-27b-mlx"
    assert "adaptive(benchmark)" in c_ample.reason

    # Tier 2: Mid-tier RAM (9.0 GB free -> 6.5 GB active headroom) -> steps down 27B to 9B mid-tier.
    r_mid = ModelRouter(
        settings,
        pressure_probe=lambda: {"free_memory_gb": 9.0, "thermal_state": "nominal"},
        role_profile=profile,
    )
    c_mid = r_mid.route("planning")
    assert c_mid.role == "reasoning"
    assert c_mid.model == "qwen3.8-9b-distill"
    assert "stepped down qwen3.8-27b-mlx" in c_mid.reason

    # Tier 3: Severe pressure (4.5 GB free or thermal=serious) -> downgrades role to fast.
    r_low = ModelRouter(
        settings,
        pressure_probe=lambda: {"free_memory_gb": 4.5, "thermal_state": "nominal"},
        role_profile=profile,
    )
    c_low = r_low.route("planning")
    assert c_low.role == "fast"
    assert c_low.model == "lfm3-1.7b"

    # Unhealthy route fallback: mark coding primary unhealthy -> selects 2nd candidate.
    health = get_route_health()
    for _ in range(5):
        health.record("lmstudio", "qwen2.5-coder-7b", ok=False, source="chat", category="timeout")
    c_code = r_ample.route("coding")
    assert c_code.model == "qwen3.8-9b-distill"
    assert "route_unhealthy" in c_code.reason

    # role_table() reports all 6 roles cleanly.
    table = r_ample.role_table()
    assert set(table.keys()) == set(ar.ROLE_NAMES)
    reset_route_health()


def test_benchmark_scoring_rubrics_and_dry_run_cli(tmp_path: Path):
    # Hallucinated tool name is penalized & fails schema check.
    score_bad, ok_bad, detail_bad = bench._score_reasoning_plan(
        "", {"steps": [{"tool": "magic_teleporter", "params": {}}]}
    )
    assert ok_bad is False
    assert "magic_teleporter" in detail_bad
    assert score_bad < 0.5

    # Valid coding fix passes AST + execution check.
    score_code, ok_code, _ = bench._score_coding_bugfix(
        "",
        {
            "bug": "off-by-one in range",
            "fixed_code": "def moving_average(xs, k):\n    return [sum(xs[i:i+k]) / k for i in range(len(xs) - k + 1)]",
        },
    )
    assert ok_code is True
    assert score_code == 1.0

    # Dry-run CLI writes complete JSON report and ranks all 6 roles.
    out_file = tmp_path / "bench_out.json"
    rc = bench.main(["--dry-run", "--output", str(out_file)])
    assert rc == 0
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert len(payload["models_evaluated"]) == 2
    assert set(payload["recommended_profile"]["roles"].keys()) == set(ar.ROLE_NAMES)
    # Every probe in dry-run should pass with score 1.0.
    for row in payload["results"]:
        for role_metrics in row["roles"].values():
            assert role_metrics["score"] == 1.0
            assert role_metrics["schema_pass_rate"] == 1.0


def test_router_profile_api_endpoint(monkeypatch):
    from jarvis.gateway import lmstudio_manager as mgr
    from jarvis.gateway import system_pressure as sp

    monkeypatch.setattr(
        sp,
        "read_system_pressure",
        lambda **kw: {"free_memory_gb": 14.0, "total_memory_gb": 24.0, "thermal_state": "nominal"},
    )
    monkeypatch.setattr(mgr, "list_local_models", lambda: SAMPLE_24GB_INVENTORY)

    token = get_token_store().token()
    headers = {TOKEN_HEADER: token, "Sec-Fetch-Site": "same-origin"}
    client = TestClient(app, base_url="http://localhost")

    resp = client.get("/ai/router/profile", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert set(data["active_roles"].keys()) == set(ar.ROLE_NAMES)
    assert data["pressure"]["total_memory_gb"] == 24.0
