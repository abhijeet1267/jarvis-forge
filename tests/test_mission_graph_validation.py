"""Creation-time mission graph validation.

A dependency graph that cannot be executed must be refused when the mission is
created, not discovered at execution time. Before this validation existed,
`MissionService.create()` and `POST /missions` accepted every shape below, and
the malformed plan reached the runner, where only the `run_parallel`
stranded-step guard (commit e66a844) caught it -- late, and only on some paths.

The rejection mechanism asserted here is `jarvis.core.missions.MissionGraphError`
(a `ValueError`), carrying a list of `{step_id, reason}` dicts. Over HTTP the
create route answers 422 with `detail.error == "invalid_plan_graph"` and the
same structured errors.

Backward compatibility is also pinned: a mission row written before this
validation (or by any other means) still *loads*, and its broken graph is
surfaced read-only through `Mission.graph_errors()` / `to_dict()["graph_errors"]`
rather than being silently repaired or making the mission unreadable.
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import TEST_TOKEN

from jarvis.core.missions import (
    MissionGraphError,
    MissionService,
    MissionStep,
    mission_graph_errors,
)

HEADERS = {"X-JARVIS-Token": TEST_TOKEN, "Host": "127.0.0.1"}


@pytest.fixture()
def service(tmp_path):
    """A mission service over a private database, so rows never leak."""
    from jarvis.db.database import Database

    return MissionService(Database(tmp_path / "graph-validation.db"))


def _reasons(exc: MissionGraphError):
    return " | ".join(str(e.get("reason") or "") for e in exc.errors)


# -- shapes refused at creation ---------------------------------------------

def test_a_dependency_on_a_step_that_does_not_exist_is_refused(service):
    """`S1` waits on `S9`, which is not in the plan, so it can never run."""
    with pytest.raises(MissionGraphError) as raised:
        service.create("missing dependency", steps=[
            {"step_id": "S1", "title": "a", "tool": "read_file",
             "depends_on": ["S9"]},
        ])

    assert raised.value.errors, "the refusal carried no structured errors"
    assert raised.value.errors[0]["step_id"] == "S1"
    assert "S9" in raised.value.errors[0]["reason"]
    assert service.list() == [], "a refused mission was persisted anyway"


def test_a_step_that_depends_on_itself_is_refused(service):
    with pytest.raises(MissionGraphError) as raised:
        service.create("self dependency", steps=[
            {"step_id": "S1", "title": "a", "tool": "read_file",
             "depends_on": ["S1"]},
        ])

    assert "itself" in _reasons(raised.value)
    assert service.list() == []


def test_a_dependency_cycle_is_refused(service):
    with pytest.raises(MissionGraphError) as raised:
        service.create("cycle", steps=[
            {"step_id": "S1", "title": "a", "tool": "read_file",
             "depends_on": ["S2"]},
            {"step_id": "S2", "title": "b", "tool": "read_file",
             "depends_on": ["S1"]},
        ])

    reason = _reasons(raised.value)
    assert "cycle" in reason
    assert "S1" in reason and "S2" in reason
    assert service.list() == []


def test_duplicate_step_ids_are_refused(service):
    with pytest.raises(MissionGraphError) as raised:
        service.create("duplicate ids", steps=[
            {"step_id": "S1", "title": "a", "tool": "read_file"},
            {"step_id": "S1", "title": "b", "tool": "write_file"},
        ])

    assert "more than once" in _reasons(raised.value)
    assert service.list() == []


def test_an_empty_step_id_is_refused(service):
    """A blank id cannot be depended on, reported, or attributed a status."""
    with pytest.raises(MissionGraphError) as raised:
        service.create("empty id", steps=[
            {"step_id": "  ", "title": "a", "tool": "read_file"},
        ])

    assert "empty id" in _reasons(raised.value)


def test_every_problem_is_reported_at_once(service):
    """One refusal names each bad step, not only the first one checked."""
    with pytest.raises(MissionGraphError) as raised:
        service.create("several problems", steps=[
            {"step_id": "S1", "title": "a", "tool": "read_file",
             "depends_on": ["S9"]},
            {"step_id": "S2", "title": "b", "tool": "read_file",
             "depends_on": ["S2"]},
        ])

    listed = {e["step_id"] for e in raised.value.errors}
    assert {"S1", "S2"} <= listed


# -- valid plans are still accepted -----------------------------------------

def test_a_valid_sequential_mission_is_still_accepted(service):
    mission = service.create("sequential", steps=[
        {"step_id": "S1", "title": "a", "tool": "read_file"},
        {"step_id": "S2", "title": "b", "tool": "read_file",
         "depends_on": ["S1"]},
    ])

    assert [s.step_id for s in mission.steps] == ["S1", "S2"]
    assert mission.graph_errors() == []
    assert mission.validate_graph() is None
    assert mission.to_dict()["graph_errors"] == []


def test_a_valid_dependent_mission_is_still_accepted(service):
    """A diamond is a real graph: S4 waits for two independent branches."""
    mission = service.create("diamond", steps=[
        {"step_id": "S1", "title": "a", "tool": "read_file"},
        {"step_id": "S2", "title": "b", "tool": "read_file",
         "depends_on": ["S1"]},
        {"step_id": "S3", "title": "c", "tool": "read_file",
         "depends_on": ["S1"]},
        {"step_id": "S4", "title": "d", "tool": "read_file",
         "depends_on": ["S2", "S3"]},
    ])

    assert mission.graph_errors() == []
    assert len(mission.steps) == 4


def test_a_dependency_declared_later_in_the_list_is_allowed(service):
    """Declaration order is not execution order; a forward reference is valid."""
    mission = service.create("forward reference", steps=[
        {"step_id": "S1", "title": "a", "tool": "read_file",
         "depends_on": ["S2"]},
        {"step_id": "S2", "title": "b", "tool": "read_file"},
    ])

    assert mission.graph_errors() == []


def test_a_mission_with_no_steps_is_still_accepted(service):
    """The planner may fail after the request is recorded; an empty plan is a
    draft, not a malformed graph."""
    mission = service.create("no plan yet")
    assert mission.steps == []
    assert mission.graph_errors() == []


# -- the wire ---------------------------------------------------------------

def _client():
    from fastapi.testclient import TestClient
    from jarvis.api.app import app

    return TestClient(app, base_url="http://127.0.0.1:8765")


def test_the_create_route_refuses_a_malformed_graph_with_a_422_error_code():
    client = _client()
    response = client.post("/missions", headers=HEADERS, json={
        "request": "a plan that cannot run",
        "steps": [{"step_id": "S1", "title": "a", "tool": "read_file",
                   "depends_on": ["S-missing"]}],
    })

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "invalid_plan_graph"
    assert detail["errors"], "the route did not carry the structured errors"
    assert any("S-missing" in str(e.get("reason") or "")
               for e in detail["errors"]), detail
    assert "linear" not in str(detail), "the refusal leaked an unrelated reason"


def test_the_create_route_still_accepts_a_valid_graph():
    client = _client()
    response = client.post("/missions", headers=HEADERS, json={
        "request": "a plan that can run",
        "steps": [{"step_id": "S1", "title": "a", "tool": "read_file"},
                  {"step_id": "S2", "title": "b", "tool": "read_file",
                   "depends_on": ["S1"]}],
    })

    assert response.status_code == 200, response.text
    assert response.json()["graph_errors"] == []


# -- steering replaces the plan, so it gets the same check ------------------

def test_a_revision_that_introduces_a_broken_graph_is_refused(service):
    """Steering is a second way to write a plan; it must not bypass validation."""
    mission = service.create("steer me", steps=[
        {"step_id": "S1", "title": "a", "tool": "read_file"},
        {"step_id": "S2", "title": "b", "tool": "read_file",
         "depends_on": ["S1"]},
    ])

    with pytest.raises(MissionGraphError) as raised:
        service.apply_revision(
            mission.mission_id,
            steps=[{"step_id": "S1"},
                   {"step_id": "S2", "depends_on": ["S9"]}],
            reason="a revision that cannot run")

    assert "S9" in _reasons(raised.value)
    # Nothing was committed: the stored plan and revision are unchanged.
    reloaded = service.get(mission.mission_id)
    assert reloaded.plan_revision == 0
    assert reloaded.graph_errors() == []
    assert [s.depends_on for s in reloaded.steps] == [[], ["S1"]]


def test_a_valid_revision_is_still_applied(service):
    mission = service.create("steer me", steps=[
        {"step_id": "S1", "title": "a", "tool": "read_file"},
    ])

    revised = service.apply_revision(
        mission.mission_id,
        steps=[{"step_id": "S1"},
               {"step_id": "S2", "title": "b", "tool": "read_file",
                "depends_on": ["S1"]}],
        reason="add a dependent step")

    assert revised.plan_revision == 1
    assert revised.graph_errors() == []


def test_the_steer_route_refuses_a_broken_revision_with_a_422_error_code():
    client = _client()
    mission_id = client.post("/missions", headers=HEADERS, json={
        "request": "steer over the wire",
        "steps": [{"step_id": "S1", "title": "a", "tool": "read_file"}],
    }).json()["mission_id"]

    response = client.post(f"/missions/{mission_id}/steer", headers=HEADERS,
                           json={"steps": [{"step_id": "S1",
                                            "depends_on": ["S9"]}],
                                 "reason": "a revision that cannot run"})

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["error"] == "invalid_plan_graph"
    fetched = client.get(f"/missions/{mission_id}", headers=HEADERS).json()
    assert fetched["plan_revision"] == 0, "the refused revision was applied"


# -- legacy rows: read truthfully, never silently repaired -------------------

def test_a_persisted_row_with_a_broken_graph_still_loads_and_is_surfaced(service):
    """Backward compatibility: a row written before validation existed is not
    rejected on read, not repaired, and its broken graph is reported.

    The row is rewritten directly to simulate a legacy record -- the public
    creation path now refuses such a plan, which is the point of this file.
    """
    mission = service.create("legacy shape", steps=[
        {"step_id": "S1", "title": "a", "tool": "read_file"},
        {"step_id": "S2", "title": "b", "tool": "read_file"},
    ])
    broken = [s.to_dict() for s in mission.steps]
    broken[0]["depends_on"] = ["S2"]
    broken[1]["depends_on"] = ["S1"]
    service.db.execute("UPDATE missions SET steps = ? WHERE mission_id = ?",
                       (json.dumps(broken), mission.mission_id))

    loaded = service.get(mission.mission_id)
    assert loaded is not None, "a legacy mission became unreadable"
    assert loaded.graph_errors(), "the broken graph was not surfaced"
    assert "cycle" in loaded.graph_errors()[0]["reason"]
    assert loaded.to_dict()["graph_errors"], "the payload hides the problem"
    with pytest.raises(MissionGraphError):
        loaded.validate_graph()

    # Nothing rewrote the row: the stored plan is still what it was.
    reloaded = service.get(mission.mission_id)
    assert [s.depends_on for s in reloaded.steps] == [["S2"], ["S1"]]


def test_a_broken_edge_into_already_finished_work_is_not_called_invalid():
    """A legacy oddity that no longer blocks anything is harmless.

    A dependency on a step that is already `done`/`failed`/`skipped` is
    satisfied for scheduling, so it cannot strand anything. Reporting it would
    call a finished mission invalid on the strength of an edge that can no
    longer matter.
    """
    errors = mission_graph_errors([
        MissionStep(step_id="S1", title="ran", status="done",
                    depends_on=["S-missing"]),
        MissionStep(step_id="S2", title="next", depends_on=["S1"]),
    ])
    assert errors == []


def test_a_missing_dependency_on_a_pending_step_is_still_reported():
    """The exemption is only for finished work; a pending step is still stuck."""
    errors = mission_graph_errors([
        MissionStep(step_id="S1", title="pending", status="pending",
                    depends_on=["S-missing"]),
    ])
    assert errors and "S-missing" in errors[0]["reason"]
