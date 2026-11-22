"""AGENT 04 / v2.8.2: a mission-status question is answered from the mission ledger.

The defect: "what is my mission status" reached intent ``unknown``. The existing
follow-up routes read the *job* table (``get_current_task``) or diagnose one
finished failure (``explain_last_failure``); neither reports the state of a
mission. This file pins the new behaviour end to end:

* the planner routes each status sentence to ``get_mission_status``;
* the tool reports goal, state, steps, pending approval, verdict, failure reason
  and receipt, reading only the mission store;
* it never claims completion for a mission whose conditions were never checked;
* with several plausible missions and none bound to the session it asks which;
* with no mission at all it says so plainly.

Pre-fix, :func:`test_planner_routes_mission_status_questions` fails because these
sentences parse to ``unknown`` (or the wrong store). That is the regression the
task exists to fix.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from jarvis.core.missions import MissionService, MissionState
from jarvis.core.planner import RulePlanner
from jarvis.db.database import Database
from jarvis.registry.apps import AppRegistry
from jarvis.tools import build_default_registry
from jarvis.tools.base import ToolContext
from jarvis.tools.mission_status import get_mission_status


@pytest.fixture(scope="module")
def planner():
    return RulePlanner(build_default_registry(), AppRegistry())


@pytest.fixture()
def service(tmp_path):
    """A real mission store on a throwaway database."""
    return MissionService(Database(path=tmp_path / "missions.db"))


class _StubPolicy:
    """Just enough of the permission engine to answer "is this id still pending"."""

    def __init__(self, state_by_id=None):
        self._states = dict(state_by_id or {})

    def get_confirmation(self, confirmation_id):
        if confirmation_id in self._states:
            return {"confirmation_id": confirmation_id, "state": self._states[confirmation_id]}
        return None


class _StubCore:
    def __init__(self, service, policy=None):
        self.missions = service
        self.policy = policy or _StubPolicy()
        self.db = service.db


def _ctx(core, session_id="SESS-test"):
    return ToolContext(core=core, session_id=session_id)


def _running(service, request="check the time", tool="get_time"):
    m = service.create(request, steps=[{"step_id": "S1", "title": tool, "tool": tool,
                                        "params": {}}])
    service.transition(m.mission_id, MissionState.PLANNED)
    service.transition(m.mission_id, MissionState.RUNNING)
    return m


def _parked(service, request="write a note", confirmation="CONF-deadbeef"):
    m = service.create(request, steps=[{"step_id": "S1", "title": "write note.txt",
                                        "tool": "write_file",
                                        "params": {"path": "/tmp/note.txt"}}])
    service.transition(m.mission_id, MissionState.PLANNED)
    service.transition(m.mission_id, MissionState.RUNNING)
    service.mark_step(m.mission_id, "S1", status="pending",
                      detail=f"awaiting approval: requires approval; confirmation {confirmation}")
    service.transition(m.mission_id, MissionState.AWAITING_APPROVAL)
    return m


# -- planner routing: the defect, and no collateral capture ----------------

@pytest.mark.parametrize("text,focus", [
    ("what is my mission status", ""),
    ("what is running right now", "running"),
    ("is my task finished", ""),
    ("what happened to my last mission", "last"),
    ("show my current mission", ""),
    ("show the current mission", ""),
    ("is my mission complete", ""),
    ("mission progress", ""),
])
def test_planner_routes_mission_status_questions(planner, text, focus):
    """Every status sentence reaches the mission-status read, with the right focus.

    Fails on the pre-fix planner: these were ``unknown`` or read the job table.
    """
    plan = planner.parse(text)
    assert plan.intent == "mission_status", f"{text!r} -> {plan.intent!r}"
    assert [a.tool for a in plan.actions] == ["get_mission_status"]
    assert plan.actions[0].params.get("focus") == focus


@pytest.mark.parametrize("text,expected_tool", [
    ("what is the current task", "get_current_task"),   # jobs, not missions
    ("show my current task", "get_current_task"),
    ("did it work", "get_current_task"),
    ("my tasks", "list_tasks"),                         # the task list
    ("why did my last task fail", "explain_last_failure"),
    ("why did my last mission fail", "explain_last_failure"),
    ("what's running", "laptop_processes"),             # the cockpit's "what's running"
    ("cancel that", "stop_current_task"),
])
def test_mission_rule_does_not_steal_nearby_routes(planner, text, expected_tool):
    """The narrow rule must not capture the routes that already worked."""
    plan = planner.parse(text)
    assert [a.tool for a in plan.actions] == [expected_tool], (
        f"{text!r} was captured by the mission rule: {plan.intent!r}")


def test_mission_id_in_the_sentence_is_carried_through(planner):
    plan = planner.parse("status of mission MIS-abc123def456")
    assert plan.intent == "mission_status"
    assert plan.actions[0].params.get("mission_id") == "MIS-abc123def456"


# -- the tool: honest reports from the store -------------------------------

@pytest.mark.asyncio
async def test_no_missions_is_said_plainly(service):
    core = _StubCore(service)
    result = await get_mission_status(_ctx(core))
    assert result.ok
    assert result.output.get("found") is False
    assert "no missions" in result.message.lower()


@pytest.mark.asyncio
async def test_a_running_mission_reports_its_real_state_and_never_claims_complete(service):
    m = _running(service)
    core = _StubCore(service)
    result = await get_mission_status(_ctx(core))
    out = result.output
    assert out["found"] is True
    assert out["mission_id"] == m.mission_id
    assert out["state"] == "running"
    # No condition was checked, so the verdict is unknown and the words say so.
    assert out["verdict"] == "unknown"
    assert m.mission_id in result.message
    assert "unknown" in result.message.lower()
    assert "verified" not in result.message.lower().replace("independently verified", "")
    assert f"/missions/{m.mission_id}/receipt" in result.message


@pytest.mark.asyncio
async def test_a_parked_mission_reports_awaiting_approval_and_the_confirmation(service):
    m = _parked(service, confirmation="CONF-abc123")
    core = _StubCore(service, policy=_StubPolicy({"CONF-abc123": "pending"}))
    result = await get_mission_status(_ctx(core))
    out = result.output
    assert out["state"] == "awaiting_approval"
    assert "awaiting" in result.message.lower()
    assert "CONF-abc123" in result.message
    assert "approval" in result.message.lower()


@pytest.mark.asyncio
async def test_an_explicit_id_reports_that_exact_mission(service):
    first = _running(service, request="first")
    second = _running(service, request="second")
    core = _StubCore(service)
    result = await get_mission_status(_ctx(core), mission_id=first.mission_id)
    assert result.output["mission_id"] == first.mission_id
    assert second.mission_id not in result.message


@pytest.mark.asyncio
async def test_an_unknown_explicit_id_is_reported_not_substituted(service):
    _running(service)
    core = _StubCore(service)
    result = await get_mission_status(_ctx(core), mission_id="MIS-doesnotexist")
    assert result.output["found"] is False
    assert "no record" in result.message.lower()


@pytest.mark.asyncio
async def test_several_active_missions_and_none_bound_asks_which(service):
    """Two open missions, neither tied to this session: ask, never guess."""
    _running(service, request="alpha")
    _parked(service, request="beta")
    core = _StubCore(service)
    result = await get_mission_status(_ctx(core, session_id="SESS-unrelated"))
    out = result.output
    assert out["found"] is False
    assert out.get("needs_selection") is True
    assert "which" in result.message.lower()
    assert len(out.get("candidates") or []) == 2


@pytest.mark.asyncio
async def test_the_status_questions_own_stub_is_never_reported(service):
    """A status question records its own ledger stub; it must not answer itself."""
    stub = service.create("what is my mission status",
                          steps=[{"step_id": "S1", "title": "get_mission_status",
                                  "tool": "get_mission_status", "params": {}}])
    service.transition(stub.mission_id, MissionState.PLANNED)
    service.transition(stub.mission_id, MissionState.RUNNING)
    service.transition(stub.mission_id, MissionState.PARTIALLY_COMPLETED)
    core = _StubCore(service)
    result = await get_mission_status(_ctx(core))
    assert result.output["found"] is False
    assert stub.mission_id not in result.message


@pytest.mark.asyncio
async def test_a_session_bound_mission_wins_over_the_pile(service):
    """This session created a mission; that one is reported, not a stranger's."""
    mine = _running(service, request="mine")
    _running(service, request="someone else's")
    core = _StubCore(service)
    # The audit ledger records which session raised which mission.
    service.db.execute(
        "INSERT INTO action_logs (log_id, session_id, intent, tool, risk, result, detail) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("LOG-test", "SESS-mine", "mine", "get_time", "read", "success",
         json.dumps({"mission_id": mine.mission_id})))
    result = await get_mission_status(_ctx(core, session_id="SESS-mine"))
    assert result.output["mission_id"] == mine.mission_id