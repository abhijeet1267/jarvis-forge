"""Resuming a project's unfinished work executes, and grants nothing extra.

`project_continuation` reported that a project had unfinished missions and
returned them as structured data -- but nothing in the tree consumed
`unfinished_missions`. "Continue my project" described the work and stopped.

`resume_project_mission` is the acting half, kept separate on purpose: the
report is documented read-only and registered at `RiskLevel.READ`, so giving it
a parameter that executes would make a read tool able to change the world and
hand every caller a capability it never asked for.

The rule these tests pin hardest is that resuming is not a way around approval.
Execution goes through the same runner a fresh request uses, so a step that
needs a person still stops for one.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.coding.workspace import get_workspace_registry
from jarvis.core.missions import MissionState
from jarvis.tools import build_default_registry
from jarvis.tools.base import ToolContext

@pytest.fixture()
def core():
    from jarvis.core.orchestrator import JarvisCore

    return JarvisCore()

@pytest.fixture()
def project(tmp_path):
    registry = get_workspace_registry()
    before = [w.workspace_id for w in registry.all()]
    for workspace_id in before:
        registry.close(workspace_id)
    workspace = registry.open(str(tmp_path))
    yield workspace
    for w in registry.all():
        registry.close(w.workspace_id)

@pytest.fixture()
def resume(core):
    return build_default_registry().handler("resume_project_mission")

#: How each terminal state is legally reached from `running`. The transition
#: table is enforced, and so is the rule that `completed` needs every condition
#: verified -- neither is something a test may bypass, so this only uses paths
#: the service actually allows.
_TO_TERMINAL = {
    "cancelled": [MissionState("cancelled")],
    "failed": [MissionState("failed")],
    "partially_completed": [MissionState("verifying"),
                            MissionState("partially_completed")],
}

def _mission(core, workspace_id, content="RESUMED", state="running"):
    # A real condition is required: the service refuses to complete a mission
    # with nothing to check, which is the correct rule and not something a test
    # fixture should work around.
    created = core.missions.create(
        "do the work", scope={"workspace_id": workspace_id},
        conditions=[{"condition_id": "C1", "statement": "the note exists",
                     "verifier": {"kind": "file_absent", "path": "/tmp/vantage-never.txt"}}],
        steps=[{"step_id": "S1", "title": "write", "tool": "write_file",
                "params": {"path": "/tmp/vantage-resume-probe.txt", "content": content}}])
    core.missions.transition(created.mission_id, MissionState("planned"), actor="test")
    core.missions.transition(created.mission_id, MissionState("running"), actor="test")
    for target in _TO_TERMINAL.get(state, []):
        core.missions.transition(created.mission_id, target, actor="test", reason="test")
    return created.mission_id

# -- refusals --------------------------------------------------------------

def test_a_mission_with_no_project_link_is_refused(resume, core, project):
    mission_id = _mission(core, workspace_id="")

    result = asyncio.run(resume(ToolContext(device_id="laptop_main", core=core),
                                mission_id=mission_id))

    assert result.ok is False
    assert "not linked to a project" in result.summary

def test_a_mission_from_a_closed_project_is_refused(resume, core, project):
    mission_id = _mission(core, project.workspace_id)
    get_workspace_registry().close(project.workspace_id)

    result = asyncio.run(resume(ToolContext(device_id="laptop_main", core=core),
                                mission_id=mission_id))

    assert result.ok is False
    assert "not open" in result.summary

@pytest.mark.parametrize("terminal", ["cancelled", "failed", "partially_completed"])
def test_a_finished_mission_is_not_resumed(resume, core, project, terminal):
    mission_id = _mission(core, project.workspace_id, state=terminal)

    result = asyncio.run(resume(ToolContext(device_id="laptop_main", core=core),
                                mission_id=mission_id))

    assert result.ok is False
    assert "nothing to" in result.summary

def test_an_unknown_mission_is_refused(resume, core, project):
    result = asyncio.run(resume(ToolContext(device_id="laptop_main", core=core),
                                mission_id="MIS-does-not-exist"))

    assert result.ok is False
    assert "no mission" in result.summary

# -- the safety property ---------------------------------------------------

def test_resuming_does_not_skip_the_approval(core, project):
    """The whole point: resume runs the plan, it does not authorize it."""
    mission_id = _mission(core, project.workspace_id)
    resume = build_default_registry().handler("resume_project_mission")

    asyncio.run(resume(ToolContext(device_id="laptop_main", core=core),
                       mission_id=mission_id))

    mission = core.missions.get(mission_id)
    assert mission.state == MissionState("awaiting_approval").value, mission.reason
    assert mission.steps[0].status == "pending"
    assert "approval" in (mission.steps[0].detail or "").lower()

def test_the_tool_is_gated_and_not_a_read(core):
    """A read tool that executes hands every reader a side effect."""
    registry = build_default_registry()

    report = registry.get("project_continuation")
    resume = registry.get("resume_project_mission")

    assert int(report.risk) == 0, "the report tool must stay read-only"
    assert int(resume.risk) > 0, "the resuming tool must be gated"
    assert resume.required_parameters == ("mission_id",)

# -- resuming from the states the report calls resumable -------------------

@pytest.mark.parametrize("start", ["paused", "blocked", "recovering"])
def test_a_stopped_mission_can_actually_be_resumed(tmp_path, start):
    """The report lists these as resumable; `run()` has to agree.

    Measured 2026-11-24: `run()` only moved to RUNNING from PLANNED and
    AWAITING_APPROVAL. A mission resumed from paused, blocked or recovering ran
    its steps and then died on the final move to VERIFYING with
    "paused -> awaiting_approval is not a legal transition" -- the work had
    happened and the ledger called the run illegal. The transition table already
    allowed all three; the runner simply never used those edges.
    """
    from jarvis.core.missions import MissionService
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.core.mission_runner import MissionRunner
    from jarvis.api.missions_routes import _executor_factory, _gate_factory

    core = JarvisCore()
    target = tmp_path / "resumed.txt"
    mission = core.missions.create(
        "resume me", conditions=[{"condition_id": "C1", "statement": "the file exists",
                                  "verifier": {"kind": "file_contains",
                                               "path": str(target), "needle": "R"}}],
        steps=[{"step_id": "S1", "title": "write", "tool": "write_file",
                "satisfies": "C1",
                "params": {"path": str(target), "content": "R"}}])
    for state in ("planned", "running", start):
        core.missions.transition(mission.mission_id, MissionState(state), actor="test")

    runner = MissionRunner(core.missions, execute_step=_executor_factory(core),
                           permission=_gate_factory(core))
    # Must not raise. The step needs approval, so the honest end state is a park.
    resumed = asyncio.run(runner.run(mission.mission_id))

    assert resumed.state == MissionState("awaiting_approval").value, resumed.reason

def test_a_verifying_mission_is_not_silently_resumed(tmp_path):
    """VERIFYING is a different question: its steps already ran."""
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.core.mission_runner import MissionRunner
    from jarvis.api.missions_routes import _executor_factory, _gate_factory

    core = JarvisCore()
    mission = core.missions.create(
        "already verifying", conditions=[
            {"condition_id": "C1", "statement": "the file is absent",
             "verifier": {"kind": "file_absent", "path": str(tmp_path / "gone.txt")}}],
        steps=[{"step_id": "S1", "title": "read", "tool": "read_file",
                "params": {"path": str(tmp_path / "gone.txt")}}])
    for state in ("planned", "running", "verifying"):
        core.missions.transition(mission.mission_id, MissionState(state), actor="test")

    runner = MissionRunner(core.missions, execute_step=_executor_factory(core),
                           permission=_gate_factory(core))
    resumed = asyncio.run(runner.run(mission.mission_id))

    # It settles rather than raising; a verifying mission is not re-executed.
    assert resumed.state in (MissionState("completed").value,
                             MissionState("partially_completed").value,
                             MissionState("failed").value), resumed.state
# -- the route the native app can actually reach ---------------------------

def _resume_endpoint():
    import importlib

    from jarvis.api import missions_routes

    router = missions_routes.build_router(lambda: None)
    route = next((r for r in router.routes
                  if getattr(r, "path", "") == "/missions/{mission_id}/resume"), None)
    assert route is not None, (
        "no resume route: the gated tool existed but nothing could reach it")
    return route.endpoint

def test_the_resume_route_exists_and_delegates_to_the_gated_tool():
    """A capability nothing can call is not a capability."""
    import inspect

    source = inspect.getsource(_resume_endpoint())

    assert "resume_project_mission" in source, (
        "the route must go through the gated tool, not a second execution path")

def test_the_route_resumes_a_paused_mission(core, project):
    mission_id = _mission(core, project.workspace_id)
    core.missions.transition(mission_id, MissionState("paused"), actor="test")

    out = asyncio.run(_resume_endpoint()(mission_id, None))

    assert out["ok"] is True
    # The step needs a person; resuming runs the plan, it does not authorize it.
    assert out["mission"]["state"] == MissionState("awaiting_approval").value

def test_the_route_refuses_a_mission_with_no_project(core, project):
    from fastapi import HTTPException

    mission_id = _mission(core, workspace_id="")

    with pytest.raises(HTTPException) as refused:
        asyncio.run(_resume_endpoint()(mission_id, None))

    assert refused.value.status_code == 409
    assert "not linked" in str(refused.value.detail)
