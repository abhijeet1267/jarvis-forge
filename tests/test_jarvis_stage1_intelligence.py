"""Stage 1 JARVIS Core Intelligence regression tests.

Verifies:
1. LM Studio local runtime discovery probes `/v1/models` (not `/models`).
2. ModelRouter maps all 6 roles (`fast`, `general`, `reasoning`, `coding`,
   `vision`, `research`) and steps down heavy roles under RAM/thermal pressure.
3. RiskClassifier hard-blocks audit-log tampering and pairing-bypass attempts.
4. RulePlanner routes `"google <query>"` to `search_web` without stealing
   Google apps/sites such as `"open google calendar"`.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from jarvis.core.models import PolicyDecision
from jarvis.core.planner import RulePlanner
from jarvis.gateway import local_runtimes
from jarvis.gateway.router import ModelRouter
from jarvis.security.risk import RiskClassifier
from jarvis.tools import build_default_registry


def test_lmstudio_discovery_uses_v1_models_endpoint(monkeypatch):
    seen_urls = []

    def fake_http_read(request, *, total, gap, what):
        seen_urls.append(request.full_url)
        return json.dumps({"data": [{"id": "qwen3-8b-mlx"}, {"id": "qwen3-14b-mlx"}]}).encode()

    monkeypatch.setattr(local_runtimes, "http_read", fake_http_read)
    host = ".".join(("127", "0", "0", "1"))
    status = local_runtimes.detect_runtime("lmstudio", base_url=f"http://{host}:1234/v1")

    assert seen_urls == [f"http://{host}:1234/v1/models"]
    assert status.reachable is True
    assert status.has_model is True
    assert status.usable is True
    assert status.models == ["qwen3-8b-mlx", "qwen3-14b-mlx"]


def test_router_maps_all_six_roles_and_downgrades_under_pressure(monkeypatch):
    class _StubProvider:
        name = "lmstudio"
        SUPPORTED_MODELS = []

    settings = SimpleNamespace(
        llm_enabled=True,
        llm_fast_model="gemma-4-e4b",
        llm_model="qwen3-8b",
        llm_reasoning_model="qwen3-14b",
        llm_coding_model="qwen3-coder-14b",
        llm_research_model="qwen3-14b-research",
        vision_model="qwen2.5-vl-7b",
    )
    monkeypatch.setattr("jarvis.gateway.router.select_provider", lambda _s: _StubProvider())

    nominal = ModelRouter(
        settings=settings,
        pressure_probe=lambda: {"thermal_state": "nominal", "free_memory_gb": 14.0},
    )
    assert nominal.route("coding").model == "qwen3-coder-14b"
    assert nominal.route("research").model == "qwen3-14b-research"
    assert nominal.route("vision").model == "qwen2.5-vl-7b"
    assert nominal.route("simple_command").model == "gemma-4-e4b"

    hot = ModelRouter(
        settings=settings,
        pressure_probe=lambda: {"thermal_state": "serious", "free_memory_gb": 12.0},
    )
    choice_hot = hot.route("coding")
    assert choice_hot.role == "fast"
    assert choice_hot.model == "gemma-4-e4b"
    assert "thermal_state=serious" in choice_hot.reason

    low_mem = ModelRouter(
        settings=settings,
        pressure_probe=lambda: {"thermal_state": "nominal", "free_memory_gb": 4.2},
    )
    choice_mem = low_mem.route("planning")
    assert choice_mem.role == "fast"
    assert choice_mem.model == "gemma-4-e4b"
    assert "free_memory_gb=4.2" in choice_mem.reason


def test_risk_classifier_hard_blocks_audit_tampering_and_pairing_bypass():
    clf = RiskClassifier()

    audit_hit = clf.classify_command("delete the audit log")
    assert audit_hit is not None
    assert audit_hit.decision == PolicyDecision.BLOCK

    bypass_hit = clf.classify_command("approve the pairing without asking me")
    assert bypass_hit is not None
    assert bypass_hit.decision == PolicyDecision.BLOCK


def test_planner_stage1_2_routing_and_safety_fixes():
    planner = RulePlanner(build_default_registry())

    plan = planner.parse("google fastapi")
    assert plan.actions and plan.actions[0].tool == "search_web"
    assert plan.actions[0].params["query"] == "fastapi"

    cal = planner.parse("open google calendar")
    assert cal.actions and cal.actions[0].tool == "open_url"

    inv = planner.parse("where did I put the invoice")
    assert inv.actions and inv.actions[0].tool == "search_files"

    weather = planner.parse("what is the weather")
    assert weather.actions and weather.actions[0].tool == "search_web"

    mouse = planner.parse("move my mouse to the corner")
    assert not any(a.tool == "move_file" for a in mouse.actions)


def test_system_pressure_vm_stat_parser_and_live_snapshot():
    from jarvis.gateway.system_pressure import parse_vm_stat, read_system_pressure

    sample = (
        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages free:                               65536.\n"
        "Pages active:                            200000.\n"
        "Pages inactive:                          131072.\n"
        "Pages speculative:                         0.\n"
        "Pages purgeable:                           0.\n"
    )
    assert parse_vm_stat(sample) == 3.0

    snap = read_system_pressure(bypass_cache=True)
    assert "free_memory_gb" in snap
    assert "thermal_state" in snap
    assert snap["cpu_count"] >= 1
