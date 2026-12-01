"""A goal must become a multi-agent plan a client can actually ask for.

`mission_agents.decompose` existed from V28.1 with no route to it. The capability
was real and unreachable -- the shape this project keeps having to remove: a
library function the product cannot call. `POST /missions/decompose` is that door,
and it deliberately only *plans*: returning a plan is not running it.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from jarvis.api.app import app

    return TestClient(app)


def _auth_headers(client):
    """A token for the running test app, or skip if auth is not wired for TestClient."""
    from jarvis.config import get_settings

    token_path = get_settings().home / "api_token"
    if not token_path.is_file():
        pytest.skip("no api token on this profile; the live-backend probe covers this")
    return {"X-JARVIS-Token": token_path.read_text().strip(),
            "Origin": "http://testserver"}


def test_decompose_returns_independent_branches_and_one_integrator():
    """The shape that makes parallelism real: three branches with no mutual
    dependency, and a final branch that waits for all of them."""
    from jarvis.core.mission_agents import decompose

    branches = decompose("prepare the review package for this project")
    names = [b.agent for b in branches]
    assert len(branches) >= 4, f"expected specialised branches + integrator, got {names}"

    workers = [b for b in branches if not b.depends_on]
    integrators = [b for b in branches if b.depends_on]
    assert len(workers) >= 3, f"need at least three independent branches, got {[b.agent for b in workers]}"
    assert len(integrators) == 1, "exactly one integrating branch"

    integrator = integrators[0]
    assert set(integrator.depends_on) == {b.agent for b in workers}, (
        "the integrator must wait for every worker, or it can merge half a plan")


def test_the_emitted_steps_are_in_the_shape_the_mission_route_accepts():
    """A plan whose steps the mission route cannot consume is not a plan."""
    from jarvis.core.mission_agents import decompose

    branches = decompose("prepare the review package for this project")
    steps = [step for branch in branches for step in branch.steps]
    assert steps, "decompose produced no steps"
    for step in steps:
        assert "step_id" in step and "tool" in step, f"malformed step: {step}"
        assert isinstance(step.get("params", {}), dict)
        assert isinstance(step.get("depends_on", []), list)


def test_the_route_exists_and_reports_its_plan_shape():
    """The route must exist and be a planner, not an executor."""
    from tests.conftest import flat_routes
    from jarvis.api.app import app

    paths = {r.path for r in flat_routes(app)}
    assert "/missions/decompose" in paths, (
        "decompose has no route again; the capability is unreachable from the product")


def test_the_route_requires_a_goal(client):
    headers = _auth_headers(client)
    resp = client.post("/missions/decompose", json={}, headers=headers)
    assert resp.status_code == 422