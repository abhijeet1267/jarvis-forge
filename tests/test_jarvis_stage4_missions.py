"""Stage 4 verification: parallel DAG wave execution with budget caps,
pause/resume checkpoints, independent MissionVerifierAgent, and mission API routes.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from jarvis.api.app import app
from jarvis.core.mission_runner import (
    MissionBudget,
    MissionRunner,
    Verification,
)
from jarvis.core.mission_verifier import MissionVerifierAgent
from jarvis.core.missions import ConditionStatus, MissionService, MissionState
from jarvis.db.database import get_db
from jarvis.security.auth import TOKEN_HEADER, get_token_store


def _allow_all(_step, _mission):
    return {"allowed": True, "decision": "EXECUTE", "reason": "ok"}


@pytest.mark.asyncio
async def test_parallel_dag_budget_pause_checkpoint_and_resume():
    service = MissionService(get_db())
    mission = service.create(
        "Build and verify two parallel modules then integrate",
        conditions=[{"condition_id": "C1", "statement": "All 3 steps verified"}],
        steps=[
            {"step_id": "S1", "title": "Branch A", "tool": "get_time", "params": {}},
            {"step_id": "S2", "title": "Branch B", "tool": "get_time", "params": {}},
            {
                "step_id": "S3",
                "title": "Integrate A+B",
                "tool": "get_time",
                "params": {},
                "depends_on": ["S1", "S2"],
            },
        ],
    )

    executed = []

    async def execute_step(step, _m):
        executed.append(step.step_id)
        await asyncio.sleep(0.01)
        return SimpleNamespace(ok=True, message=f"{step.step_id} ok")

    runner = MissionRunner(service, execute_step=execute_step, permission=_allow_all)

    # Wave 1 runs S1 & S2 concurrently; max_waves=1 pauses cleanly BEFORE Wave 2 (S3)
    paused = await runner.run_parallel(
        mission.mission_id,
        budget=MissionBudget(max_waves=1),
        max_concurrent=2,
    )
    assert paused.state == MissionState.PAUSED.value
    assert "wave budget reached" in paused.reason
    assert set(executed) == {"S1", "S2"}

    # Inspect checkpoint snapshot
    snap = runner.checkpoint_snapshot(mission.mission_id)
    assert snap["state"] == MissionState.PAUSED.value
    assert snap["resumable"] is True
    assert set(snap["completed_steps"]) == {"S1", "S2"}
    assert snap["pending_steps"] == ["S3"]
    assert snap["next_ready_steps"] == ["S3"]

    # Resume parallel run from PAUSED checkpoint without re-running S1/S2
    finished = await runner.run_parallel(
        mission.mission_id,
        verifiers={
            "C1": lambda _m: Verification("C1", ConditionStatus.VERIFIED, "confirmed on disk")
        },
        max_concurrent=2,
    )
    assert finished.state == MissionState.COMPLETED.value
    assert executed.count("S1") == 1
    assert executed.count("S2") == 1
    assert executed.count("S3") == 1

    # Re-calling run_parallel on a terminal mission is a safe no-op
    again = await runner.run_parallel(mission.mission_id)
    assert again.state == MissionState.COMPLETED.value
    assert len(executed) == 3


@pytest.mark.asyncio
async def test_sequential_step_budget_pauses_and_resumes():
    service = MissionService(get_db())
    mission = service.create(
        "Two sequential checks",
        conditions=[{"condition_id": "C1", "statement": "Done"}],
        steps=[
            {"step_id": "S1", "title": "First", "tool": "get_time", "params": {}},
            {"step_id": "S2", "title": "Second", "tool": "get_time", "params": {}, "depends_on": ["S1"]},
        ],
    )
    ran = []

    async def execute_step(step, _m):
        ran.append(step.step_id)
        return SimpleNamespace(ok=True, message="ok")

    runner = MissionRunner(service, execute_step=execute_step, permission=_allow_all)
    paused = await runner.run(mission.mission_id, budget=MissionBudget(max_steps=1))
    assert paused.state == MissionState.PAUSED.value
    assert ran == ["S1"]

    resumed = await runner.run(
        mission.mission_id,
        verifiers={"C1": lambda _m: Verification("C1", ConditionStatus.VERIFIED, "verified")},
    )
    assert resumed.state == MissionState.COMPLETED.value
    assert ran == ["S1", "S2"]


def test_independent_mission_verifier_agent_audits_conditions_and_dirty_repo(tmp_path):
    service = MissionService(get_db())
    mission = service.create(
        "Audit target mission",
        conditions=[{"condition_id": "C1", "statement": "Artifact created"}],
        steps=[{"step_id": "S1", "title": "Write", "tool": "get_time", "params": {}}],
    )
    service.transition(mission.mission_id, MissionState.PLANNED, actor="test", reason="planned")
    service.transition(mission.mission_id, MissionState.RUNNING, actor="test", reason="running")
    service.mark_step(mission.mission_id, "S1", status="done", detail="ok", actor="test")
    service.transition(mission.mission_id, MissionState.VERIFYING, actor="test", reason="verifying")
    service.record_condition(
        mission.mission_id, "C1",
        status=ConditionStatus.VERIFIED,
        observation="file sha256 matched",
        evidence_id="AUD-1234",
    )
    done = service.transition(mission.mission_id, MissionState.COMPLETED, actor="test", reason="done")

    # Clean repo -> verified & passed
    clean_report = MissionVerifierAgent(probe_git_status=lambda _p: []).audit(
        done, repo_path=str(tmp_path), require_evidence=True
    )
    assert clean_report.passed is True
    assert clean_report.verdict == "verified"
    assert clean_report.evidence_ids == ["AUD-1234"]

    # Dirty repo -> anomalies flagged, passed=False
    dirty_report = MissionVerifierAgent(probe_git_status=lambda _p: ["untracked.tmp"]).audit(
        done, repo_path=str(tmp_path), require_evidence=True
    )
    assert dirty_report.passed is False
    assert dirty_report.repo_dirty_files == ["untracked.tmp"]
    assert any("uncommitted" in a for a in dirty_report.anomalies)


def test_mission_checkpoint_pause_and_verify_report_api_routes():
    token = get_token_store().token()
    client = TestClient(app, base_url="http://localhost")
    headers = {TOKEN_HEADER: token}

    created = client.post(
        "/missions",
        json={
            "request": "Check time in two steps",
            "conditions": [{"condition_id": "C1", "statement": "Checked"}],
            "steps": [
                {"step_id": "S1", "title": "First", "tool": "get_time", "params": {}},
                {"step_id": "S2", "title": "Second", "tool": "get_time", "params": {}, "depends_on": ["S1"]},
            ],
        },
        headers=headers,
    )
    assert created.status_code == 200
    mid = created.json()["mission_id"]

    # Run with max_steps=1 budget -> pauses at checkpoint
    run_resp = client.post(
        f"/missions/{mid}/run",
        json={"parallel": True, "budget": {"max_steps": 1}},
        headers=headers,
    )
    assert run_resp.status_code == 200
    assert run_resp.json()["state"] == "paused"

    # Checkpoint endpoint returns exact progress
    cp = client.get(f"/missions/{mid}/checkpoint", headers=headers)
    assert cp.status_code == 200
    cp_body = cp.json()
    assert cp_body["resumable"] is True
    assert cp_body["completed_steps"] == ["S1"]
    assert cp_body["pending_steps"] == ["S2"]

    # Verify-report endpoint runs independent audit
    vr = client.get(f"/missions/{mid}/verify-report", headers=headers)
    assert vr.status_code == 200
    vr_body = vr.json()
    assert vr_body["passed"] is False
    assert vr_body["pending_steps"] == ["S2"]
