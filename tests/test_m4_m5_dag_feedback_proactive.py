"""Milestone M4 & M5 tests: Parallel Multi-Agent DAGs, Explicit Feedback Learning,
Proactive Intelligence Brief, and Hardware Pairing Readiness."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from jarvis.agents.dag_orchestrator import (
    DAGNode,
    DAGValidationError,
    ParallelDAGOrchestrator,
    validate_dag,
)
from jarvis.api.app import app
from jarvis.core.feedback_learning import ExplicitFeedbackStore
from jarvis.core.proactive_engine import (
    hardware_pairing_readiness,
    synthesize_proactive_brief,
)
from jarvis.security.auth import TOKEN_HEADER, get_token_store


# ---------------------------------------------------------------------------
# Milestone M4: Parallel Multi-Agent DAGs
# ---------------------------------------------------------------------------


def test_validate_dag_waves_and_rejects_cycles_and_missing_deps():
    nodes = [
        DAGNode("fetch_mail", "email", "search_email"),
        DAGNode("fetch_cal", "calendar", "list_events"),
        DAGNode("summarize", "research", "synthesize", depends_on=("fetch_mail", "fetch_cal")),
    ]
    waves = validate_dag(nodes)
    assert waves == [["fetch_cal", "fetch_mail"], ["summarize"]]

    with pytest.raises(DAGValidationError, match="Cycle detected"):
        validate_dag([
            DAGNode("a", "laptop", "t1", depends_on=("b",)),
            DAGNode("b", "laptop", "t2", depends_on=("a",)),
        ])

    with pytest.raises(DAGValidationError, match="unknown node"):
        validate_dag([DAGNode("a", "laptop", "t1", depends_on=("ghost",))])


@pytest.mark.asyncio
async def test_parallel_dag_orchestrator_runs_concurrently_and_isolates_failures():
    received_upstream: Dict[str, Any] = {}

    async def executor(node: DAGNode, upstream: Dict[str, Any]) -> Dict[str, Any]:
        if node.node_id in ("branch_a", "branch_b"):
            await asyncio.sleep(0.05)
        if node.node_id == "branch_fail":
            return {"ok": False, "error": "upstream timeout"}
        if node.node_id == "merge":
            received_upstream.update(upstream)
        return {"ok": True, "value": f"done:{node.node_id}"}

    orch = ParallelDAGOrchestrator(executor=executor, max_concurrency=3)
    res = await orch.run([
        DAGNode("branch_a", "email", "read"),
        DAGNode("branch_b", "calendar", "read"),
        DAGNode("branch_fail", "home", "read"),
        DAGNode("merge", "research", "join", depends_on=("branch_a", "branch_b")),
        DAGNode("after_fail", "home", "act", depends_on=("branch_fail",)),
    ])

    assert res["ok"] is False
    assert res["max_parallel_observed"] >= 2
    by_id = {r["node_id"]: r for r in res["receipts"]}
    assert by_id["branch_a"]["status"] == "succeeded"
    assert by_id["branch_b"]["status"] == "succeeded"
    assert by_id["merge"]["status"] == "succeeded"
    assert "branch_a" in received_upstream and "branch_b" in received_upstream
    assert by_id["branch_fail"]["status"] == "failed"
    assert by_id["after_fail"]["status"] == "skipped_upstream_failed"


@pytest.mark.asyncio
async def test_parallel_dag_respects_policy_gate():
    orch = ParallelDAGOrchestrator(
        executor=lambda n, u: asyncio.sleep(0, result={"ok": True}),
        policy_fn=lambda n: (n.tool != "unlock_door", "Requires owner approval"),
    )
    res = await orch.run([
        DAGNode("check", "calendar", "list_events"),
        DAGNode("unlock", "home", "unlock_door", depends_on=("check",)),
    ])
    by_id = {r["node_id"]: r for r in res["receipts"]}
    assert by_id["check"]["status"] == "succeeded"
    assert by_id["unlock"]["status"] == "blocked"
    assert "approval" in by_id["unlock"]["error"]


# ---------------------------------------------------------------------------
# Milestone M4: Explicit Feedback Learning
# ---------------------------------------------------------------------------


def test_explicit_feedback_store_adjustments_and_jsonl_export(tmp_path: Path):
    store = ExplicitFeedbackStore(tmp_path / "feedback.db")
    assert stat.S_IMODE(os.stat(tmp_path / "feedback.db").st_mode) == 0o600

    # 3 positive ratings -> small positive bounded boost.
    for _ in range(3):
        store.record(rating="positive", provider="9router", model="claude-sonnet-4-6", role="coding")
    # 3 explicit corrections -> bounded negative adjustment.
    for i in range(3):
        store.record(
            rating="correction",
            provider="9router",
            model="claude-haiku-4-5",
            role="reasoning",
            prompt_summary=f"plan step {i}",
            response_summary="wrong plan",
            correction_text="check calendar first",
        )

    summary = store.summarize(provider="9router")
    assert summary["total"] == 6
    assert summary["by_rating"]["positive"] == 3
    assert summary["by_rating"]["correction"] == 3

    adj = store.routing_adjustments("9router", min_samples=3)
    assert 0.0 < adj["coding:claude-sonnet-4-6"] <= 0.08
    assert -0.15 <= adj["reasoning:claude-haiku-4-5"] < 0.0

    export_path = tmp_path / "prefs.jsonl"
    exp = store.export_preference_pairs(export_path)
    assert exp["pairs_exported"] == 3
    lines = export_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3
    assert json.loads(lines[0])["chosen"] == "check calendar first"


# ---------------------------------------------------------------------------
# Milestone M5: Proactive Intelligence & Hardware Pairing Readiness
# ---------------------------------------------------------------------------


def test_hardware_pairing_readiness_distinguishes_simulated_offline_and_online():
    report = hardware_pairing_readiness(
        home_status={"online": False, "simulated": True, "mode": "simulated", "device_count": 3},
        robot_status={"online": False, "simulated": False, "mode": "ros2", "bridge_error": "connection refused"},
        companion_status={"running": True, "port": 8766, "detail": "running"},
        paired_devices=1,
    )
    subs = report["subsystems"]
    assert subs["home_assistant"]["state"] == "simulated"
    assert subs["home_assistant"]["ready"] is False
    assert subs["ros2_robotics"]["state"] == "configured_offline"
    assert subs["ros2_robotics"]["ready"] is False
    assert subs["android_companion"]["state"] == "configured_online"
    assert subs["android_companion"]["ready"] is True
    assert report["ready_count"] == 1


def test_proactive_brief_synthesizes_prioritized_advisory_suggestions():
    now = datetime.now().astimezone()
    hw = hardware_pairing_readiness(
        home_status={"online": True, "simulated": False, "mode": "home_assistant", "device_count": 4},
        robot_status={"online": False, "simulated": False, "mode": "ros2", "bridge_error": "timeout"},
        companion_status={"running": False, "detail": "LAN mode off"},
        paired_devices=0,
    )
    brief = synthesize_proactive_brief(
        now=now,
        pressure={"free_memory_gb": 4.8, "thermal_state": "serious"},
        upcoming_events=[{"title": "Architecture Review", "start": (now + timedelta(minutes=8)).isoformat()}],
        attention_items=[
            {"kind": "workflow_failed", "title": "Nightly backup failed", "surface": "work", "acknowledged": False},
            {"kind": "task_overdue", "title": "Old muted task", "surface": "planner", "acknowledged": True},
        ],
        hardware_readiness=hw,
        lookahead_minutes=30,
    )
    assert brief["advisory_only"] is True
    assert brief["count"] == 4
    kinds = {s["kind"] for s in brief["suggestions"]}
    assert kinds == {"resource_pressure", "meeting_prep", "attention_action", "hardware_alert"}
    assert brief["suggestions"][0]["priority"] == "high"


def test_m4_m5_api_routes():
    token = get_token_store().token()
    headers = {TOKEN_HEADER: token}
    client = TestClient(app, base_url="http://localhost")

    r_dag = client.post(
        "/agents/dag/plan",
        json={
            "nodes": [
                {"node_id": "n1", "agent": "email", "tool": "search_email"},
                {"node_id": "n2", "agent": "calendar", "tool": "list_events"},
                {"node_id": "n3", "agent": "research", "tool": "summarize", "depends_on": ["n1", "n2"]},
            ]
        },
        headers=headers,
    )
    assert r_dag.status_code == 200
    assert r_dag.json()["max_parallel_width"] == 2

    r_fb = client.post(
        "/agents/feedback",
        json={"rating": "positive", "provider": "9router", "model": "claude-sonnet-4-6", "role": "general"},
        headers=headers,
    )
    assert r_fb.status_code == 200
    assert r_fb.json()["ok"] is True

    r_sum = client.get("/agents/feedback/summary?provider=9router", headers=headers)
    assert r_sum.status_code == 200
    assert r_sum.json()["total"] >= 1

    r_hw = client.get("/hardware/readiness", headers=headers)
    assert r_hw.status_code == 200
    assert set(r_hw.json()["subsystems"].keys()) == {"home_assistant", "ros2_robotics", "android_companion"}

    r_pro = client.get("/proactive/brief", headers=headers)
    assert r_pro.status_code == 200
    assert r_pro.json()["advisory_only"] is True
