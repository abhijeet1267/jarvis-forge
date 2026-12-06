"""Verification tests for Voice Operator gaps G3 (deterministic fast path),
D5 (stray 'okay' refusal), and G6/D12 (persistent CapabilityRegistry).
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.api.app import _spoken_decision
from jarvis.core.deterministic import try_deterministic
from jarvis.core.models import CommandRequest
from jarvis.interop.capability_registry import CapabilityRegistry, choose_model


def test_g3_deterministic_conversions_and_math_under_1s():
    t0 = time.perf_counter()
    # Currency with explicit cached badge + timestamp
    fx = try_deterministic("Convert 25 USD to INR")
    assert fx is not None
    assert fx.intent == "deterministic_currency"
    assert "2112.5" in fx.reply
    assert "[cached]" in fx.reply
    assert fx.data["rate_source"] == "cached"
    assert fx.data["rate_timestamp"]

    # Units: temperature, storage, length, weight, speed
    temp = try_deterministic("100 C to F")
    assert temp is not None and "212" in temp.reply
    stor = try_deterministic("2 GB to MB")
    assert stor is not None and "2000" in stor.reply
    dist = try_deterministic("5 km to miles")
    assert dist is not None and "3.1069" in dist.reply
    wt = try_deterministic("10 kg to lbs")
    assert wt is not None and "22.0462" in wt.reply

    # Percentages & financial math
    pct = try_deterministic("18% of 2500")
    assert pct is not None and "450" in pct.reply
    inc = try_deterministic("increase 1200 by 15%")
    assert inc is not None and "1380" in inc.reply
    ci = try_deterministic("compound interest 10000 at 8% for 5 years")
    assert ci is not None and "14693.28" in ci.reply

    # Safe decimal arithmetic (zero eval)
    arith = try_deterministic("(25 + 15) * 3 / 4")
    assert arith is not None and "= 30" in arith.reply

    # Timezone conversion + date delta
    tz = try_deterministic("convert 3:30 pm EST to IST")
    assert tz is not None and "Asia/Kolkata" in tz.reply
    now = datetime(2026, 12, 6, 9, 0, 0).astimezone()
    delta = try_deterministic("How many hours until 2026-12-08 09:00", now=now)
    assert delta is not None and "48 hour" in delta.reply

    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0, f"deterministic suite took {elapsed:.3f}s (>= 1.0s)"


def test_g3_orchestrator_fast_path_zero_llm(tmp_path, monkeypatch):
    import importlib
    import jarvis.config as _cfg
    import jarvis.db.database as _db

    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("VANTAGE_RUNTIME_MODE", "acceptance")
    importlib.reload(_cfg)
    _db._DB = None
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    # Add an exam task so "hours until my exam" resolves deterministically
    due = datetime.now().astimezone() + timedelta(hours=24)
    core.planner_service.create_task("Physics Exam", due_at=due)

    t0 = time.perf_counter()
    res_fx = asyncio.run(core.handle(CommandRequest(text="Convert 25 USD to INR", source="voice")))
    res_exam = asyncio.run(core.handle(CommandRequest(text="How many hours until my exam?", source="voice")))
    elapsed = time.perf_counter() - t0

    assert res_fx.model_used == "deterministic"
    assert "2112.5" in res_fx.reply
    assert res_exam.model_used == "deterministic"
    assert "hour" in res_exam.reply.lower()
    assert elapsed < 1.0


def test_d5_stray_okay_never_approves_destructive_action():
    assert _spoken_decision("okay") is None
    assert _spoken_decision("ok") is None
    assert _spoken_decision("Hey Jarvis, okay") is None
    assert _spoken_decision("yes") is True
    assert _spoken_decision("no") is False


def test_g6_d12_capability_registry_persists_atomically_and_handles_corrupt_json(tmp_path, caplog):
    reg_file = tmp_path / "capability_registry.json"
    now = 1_700_000_000.0

    r1 = CapabilityRegistry(path=reg_file)
    r1.record("qwen3.8-9b-distill", task="planning", loadable=True,
              inference_ok=True, structured_ok=True, latency_ms=6400.0, now=now)
    r1.record("slow-27b", task="planning", loadable=True,
              inference_ok=False, failure_reason="timeout", now=now)
    assert reg_file.exists()

    # Simulate backend restart with a fresh registry instance reading the same file
    r2 = CapabilityRegistry(path=reg_file)
    choice = choose_model(["slow-27b", "qwen3.8-9b-distill"], task="planning", now=now + 10, registry=r2)
    assert choice == "qwen3.8-9b-distill"
    ev = r2.evidence("qwen3.8-9b-distill")
    assert ev is not None
    assert ev.latency_ms == 6400.0
    assert ev.success_count == 1

    # Corrupt JSON must log a warning and fall back cleanly rather than crash
    reg_file.write_text("{not valid json", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        r3 = CapabilityRegistry(path=reg_file)
    assert r3.evidence("qwen3.8-9b-distill") is None
    assert any("corrupt capability registry" in rec.message for rec in caplog.records)


def test_g3_fx_staleness_policy_fresh_vs_stale():
    from datetime import timezone

    fresh_now = datetime(2026, 12, 7, 23, 0, 0, tzinfo=timezone.utc)
    fresh = try_deterministic("Convert 25 USD to INR", now=fresh_now)
    assert fresh is not None
    assert fresh.intent == "deterministic_currency"
    assert fresh.data["stale"] is False
    assert "2112.5" in fresh.reply
    assert "[cached]" in fresh.reply

    stale_now = datetime(2026, 12, 15, 0, 0, 0, tzinfo=timezone.utc)
    stale = try_deterministic("Convert 25 USD to INR", now=stale_now)
    assert stale is not None
    assert stale.intent == "deterministic_currency_stale"
    assert stale.data["stale"] is True
    assert stale.data["age_days"] >= 14.0
    assert "stale" in stale.reply.lower()
    assert "2026-12-01T00:00:00Z" in stale.reply
    assert "2112.5" not in stale.reply


def test_g3_stage05_no_shadowing_on_planner_probes():
    probes = [
        "open Safari",
        "set a reminder for 5 pm to call Mom",
        "email Alice about the 25 USD invoice",
        "summarize my last 3 emails",
        "create a folder named project-2026 in Desktop",
        "delete old screenshots from last 7 days",
        "convert report.pdf to docx",
        "how many hours until the build finishes",
        "increase volume by 15%",
    ]
    for utterance in probes:
        assert try_deterministic(utterance) is None, f"Stage 0.5 stole {utterance!r}"


def test_d5_e2e_voice_okay_leaves_destructive_confirmation_pending(tmp_path, monkeypatch):
    import importlib
    import sys
    from fastapi.testclient import TestClient
    import jarvis.config as _cfg
    import jarvis.db.database as _db
    import jarvis.security.auth as _auth
    from jarvis.core.models import ActionResult, PlannedAction, PolicyDecision, RiskLevel
    from jarvis.registry.tools import ToolSpec

    importlib.import_module("jarvis.api.app")
    api_mod = sys.modules["jarvis.api.app"]

    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("VANTAGE_RUNTIME_MODE", "acceptance")
    importlib.reload(_cfg)
    _db._DB = None
    _auth._token_store = None
    api_mod._core = None

    core = api_mod.get_core()
    handler_calls = []

    async def fake_destructive_handler(ctx, **params):
        handler_calls.append(dict(params))
        return ActionResult(ok=True, tool="d5_destructive_probe", message="executed")

    core.tools.register(
        ToolSpec(
            name="d5_destructive_probe",
            agent="file",
            risk=RiskLevel.DESTRUCTIVE,
            requires_confirmation=True,
            reversible=False,
            description="Test destructive action for D5 approval guard.",
        ),
        fake_destructive_handler,
    )

    gate = core.policy.evaluate(
        PlannedAction(
            tool="d5_destructive_probe",
            params={"target": "sample_file.txt"},
            device="laptop_main",
        ),
        session_id="sess-d5",
        requested_surface="voice",
    )
    assert gate.decision is PolicyDecision.CONFIRM
    confirmation_id = gate.confirmation_id
    assert confirmation_id

    token = _auth.get_token_store().token()
    client = TestClient(api_mod.app, base_url="http://localhost")
    resp = client.post(
        "/command",
        json={"text": "okay", "source": "voice", "session_id": "sess-d5"},
        headers={_auth.TOKEN_HEADER: token},
    )
    assert resp.status_code == 200

    pending_ids = [row["confirmation_id"] for row in core.policy.pending()]
    assert confirmation_id in pending_ids, f"Confirmation {confirmation_id} was wrongly resolved!"
    assert handler_calls == [], f"Destructive handler executed on stray 'okay': {handler_calls}"

    audit_rows = core.audit.recent(limit=50)
    approvals = [
        r for r in audit_rows
        if r.get("tool") == "d5_destructive_probe"
        and r.get("result") in ("success", "approved")
    ]
    assert approvals == [], f"Audit unexpectedly recorded approval: {approvals}"


def test_g6_endpoint_isolation_and_persisted_planning_selection(tmp_path, monkeypatch):
    import importlib
    import jarvis.config as _cfg
    import jarvis.interop.capability_registry as _cap
    from jarvis.tools.local_coder import LocalCoder

    ep_a = "lmstudio-server-a"
    ep_b = "aistudio-server-b"
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("VANTAGE_RUNTIME_MODE", "acceptance")
    importlib.reload(_cfg)

    _cap.DEFAULT_REGISTRY.record(
        "qwen3.8-9b-distill",
        task="planning",
        endpoint=ep_a,
        loadable=True,
        inference_ok=True,
        structured_ok=True,
        latency_ms=4200.0,
    )
    _cap.DEFAULT_REGISTRY.record(
        "large-27b",
        task="planning",
        endpoint=ep_a,
        loadable=True,
        inference_ok=False,
        failure_reason="timeout",
    )
    assert (tmp_path / "capability_registry.json").exists()

    # Simulate cold start with a fresh profile-bound registry instance
    _cap.DEFAULT_REGISTRY = CapabilityRegistry(profile_bound=True)

    choice_a = choose_model(
        ["large-27b", "qwen3.8-9b-distill"],
        task="planning",
        endpoint=ep_a,
        registry=_cap.DEFAULT_REGISTRY,
    )
    assert choice_a == "qwen3.8-9b-distill"
    assert "recent successful planning inference" in choice_a.reason
    assert LocalCoder._choose_model(
        ["large-27b", "qwen3.8-9b-distill"], endpoint=ep_a, task="planning"
    ) == "qwen3.8-9b-distill"
    assert _cap.DEFAULT_REGISTRY.evidence("qwen3.8-9b-distill", endpoint=ep_a) is not None

    # Same model name on a DIFFERENT endpoint must NOT inherit endpoint A's evidence
    choice_b = choose_model(
        ["large-27b", "qwen3.8-9b-distill"],
        task="planning",
        endpoint=ep_b,
        registry=_cap.DEFAULT_REGISTRY,
    )
    assert choice_b == "large-27b"
    assert "no recent planning evidence" in choice_b.reason
    assert _cap.DEFAULT_REGISTRY.evidence("qwen3.8-9b-distill", endpoint=ep_b) is None


def test_f1_single_shared_affirmation_set_and_guided_backchannel_reply(tmp_path, monkeypatch):
    """F1: app.py and voice/session.py share the exact same affirmation frozenset,
    and a refused backchannel ('okay') returns what TO say instead of a dead end."""
    import importlib
    import sys
    from fastapi.testclient import TestClient
    import jarvis.config as _cfg
    import jarvis.db.database as _db
    import jarvis.security.auth as _auth
    import jarvis.voice.session as voice_session
    from jarvis.core.models import ActionResult, PlannedAction, PolicyDecision, RiskLevel
    from jarvis.registry.tools import ToolSpec

    importlib.import_module("jarvis.api.app")
    api_mod = sys.modules["jarvis.api.app"]

    # Identity pin: ONE shared frozenset object, zero drift
    assert api_mod._VOICE_APPROVALS is voice_session.VOICE_APPROVALS
    assert api_mod._VOICE_APPROVALS is voice_session.AFFIRMATIVE
    assert api_mod._VOICE_DENIALS is voice_session.VOICE_DENIALS
    assert isinstance(api_mod._VOICE_APPROVALS, frozenset)

    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("VANTAGE_RUNTIME_MODE", "acceptance")
    importlib.reload(_cfg)
    _db._DB = None
    _auth._token_store = None
    api_mod._core = None

    core = api_mod.get_core()
    called = []

    async def fake_handler(ctx, **params):
        called.append(params)
        return ActionResult(ok=True, tool="f1_probe", message="ran")

    core.tools.register(
        ToolSpec(
            name="f1_probe",
            agent="file",
            risk=RiskLevel.DESTRUCTIVE,
            requires_confirmation=True,
            reversible=False,
            description="F1 backchannel guidance test tool.",
        ),
        fake_handler,
    )
    gate = core.policy.evaluate(
        PlannedAction(tool="f1_probe", params={"x": 1}, device="laptop_main"),
        session_id="sess-f1",
        requested_surface="voice",
    )
    assert gate.decision is PolicyDecision.CONFIRM

    token = _auth.get_token_store().token()
    client = TestClient(api_mod.app, base_url="http://localhost")
    for backchannel in ("okay", "ok", "sure", "yeah", "yep", "yup"):
        assert backchannel not in api_mod._VOICE_APPROVALS
        resp = client.post(
            "/command",
            json={"text": backchannel, "source": "voice", "session_id": "sess-f1"},
            headers={_auth.TOKEN_HEADER: token},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["needs_confirmation"] is True
        assert body["confirmation_id"] == gate.confirmation_id
        assert "say 'yes' or 'approve'" in body["reply"].lower()
    assert called == []


def test_f2_fresh_profile_prefers_configured_role_model_over_27b(tmp_path, monkeypatch):
    """F2: on a fresh profile with no evidence, planning selection prefers the
    configured role model (JARVIS_LLM_REASONING_MODEL) instead of picking 27B."""
    monkeypatch.setenv("JARVIS_LLM_REASONING_MODEL", "qwen3.8-9b-distill")
    reg = CapabilityRegistry(path=tmp_path / "fresh_capreg.json")

    choice = choose_model(
        ["qwen3.8-27b-mlx", "qwen3.8-9b-distill"],
        task="planning",
        registry=reg,
    )
    assert choice == "qwen3.8-9b-distill"
    assert "configured role model" in choice.reason
