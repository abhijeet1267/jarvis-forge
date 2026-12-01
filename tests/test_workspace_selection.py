"""The project a person selected is the project the work belongs to.

Missions used to be scoped automatically only when **exactly one** project was
open; with several open the backend declined to attribute anything, so a
multi-project user got missions with no project at all. The app now sends its
selection as command context, and the backend resolves it against its own
registry.

The resolution matters as much as the precedence: an id that is not currently
open is ignored rather than recorded, because `scope` is what the mission is
allowed to touch.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.coding.workspace import get_workspace_registry
from jarvis.core.models import CommandRequest
from jarvis.core.orchestrator import JarvisCore

@pytest.fixture()
def registry():
    reg = get_workspace_registry()
    before = [w.workspace_id for w in reg.all()]
    for workspace_id in before:
        reg.close(workspace_id)
    yield reg
    for w in reg.all():
        reg.close(w.workspace_id)

@pytest.fixture()
def two_projects(registry, tmp_path):
    for name in ("alpha", "beta"):
        (tmp_path / name).mkdir()
    return registry.open(str(tmp_path / "alpha")), registry.open(str(tmp_path / "beta"))

def _scope_for(core, context):
    response = asyncio.run(core.handle(CommandRequest(
        text="write a file called note.txt with the content hi",
        source="native", device_id="laptop_main", session_id="sel-test",
        context=context)))
    mission = core.missions.get(response.mission_id) if response.mission_id else None
    return (mission.scope if mission else {}) or {}

def test_the_explicit_selection_wins_over_an_arbitrary_project(two_projects):
    alpha, beta = two_projects

    scope = _scope_for(JarvisCore(), {"workspace_id": beta.workspace_id})

    assert scope.get("workspace_id") == beta.workspace_id, (
        "with two projects open, the selected one must be the one recorded")
    assert scope.get("project") == beta.display

def test_a_selection_that_is_not_open_is_ignored(two_projects):
    """Scope is what the mission may touch, so a stale id must not be recorded."""
    alpha, beta = two_projects

    scope = _scope_for(JarvisCore(), {"workspace_id": "WS-not-currently-open"})

    assert scope.get("workspace_id") != "WS-not-currently-open"
    assert scope == {}, "nothing should be attributed when the selection is stale"

def test_no_selection_with_one_project_still_attributes(registry, tmp_path):
    """The old behaviour, unchanged for the single-project case."""
    (tmp_path / "only").mkdir()
    only = registry.open(str(tmp_path / "only"))

    scope = _scope_for(JarvisCore(), {})

    assert scope.get("workspace_id") == only.workspace_id

def test_no_selection_with_two_projects_attributes_nothing(two_projects):
    scope = _scope_for(JarvisCore(), {})

    assert scope == {}, (
        "with two projects open and no selection, guessing one would be wrong")
