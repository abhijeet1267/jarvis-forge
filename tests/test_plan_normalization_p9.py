"""The plan validator accepts benign model variants, rejects broken plans.

Measured 2026-12-03: a local model produced a perfectly good four-task graph
with {"id": 1, "goal": ..., "depends_on": [1]} and the strict validator threw it
away, so a sound mission could not start. The validator now normalizes a
numeric id and a `goal` synonym, while still refusing a broken plan.
"""
from __future__ import annotations

from jarvis.coding.planning import _clean_plan


def test_numeric_ids_and_goal_synonym_are_normalized():
    raw = {"tasks": [
        {"id": 1, "goal": "implement a", "depends_on": [], "writes": ["a.py"]},
        {"id": 2, "goal": "implement b", "depends_on": [1], "writes": ["b.py"]},
    ]}
    tasks, err = _clean_plan(raw, max_tasks=8)
    assert err == "", err
    assert [t["id"] for t in tasks] == ["t1", "t2"]
    assert tasks[1]["depends_on"] == ["t1"]
    assert tasks[0]["goal"] == "implement a"


def test_a_broken_plan_is_still_refused():
    # A task with no writable description is a real error.
    raw = {"tasks": [{"id": "t1", "writes": ["a.py"]}]}
    tasks, err = _clean_plan(raw, max_tasks=8)
    assert tasks is None and err, "a task with no description was accepted"


def test_a_duplicate_writer_is_still_refused_at_the_team_boundary():
    """Overlapping writers are caught by AgentTeam.plan, not _clean_plan."""
    import pytest
    from jarvis.coding.agent_team import AgentTeam, AgentTeamError
    tasks = [
        {"id": "t1", "description": "a", "goal": "a", "depends_on": [], "writes": ["x.py"]},
        {"id": "t2", "description": "b", "goal": "b", "depends_on": [], "writes": ["x.py"]},
    ]
    with pytest.raises(AgentTeamError):
        AgentTeam().plan(tasks)


def test_a_task_that_writes_nothing_is_refused():
    """An empty-write task has no artefact; it must not survive into the plan.

    Measured 2026-12-03: a model appended phantom tasks with `writes: []` that
    only depended on the real ones, so the mission could never complete.
    """
    from jarvis.coding.planning import _clean_plan
    raw = {"tasks": [
        {"id": "t1", "description": "real", "writes": ["a.py"]},
        {"id": "t2", "description": "phantom", "depends_on": ["t1"], "writes": []},
    ]}
    tasks, err = _clean_plan(raw, max_tasks=8)
    assert tasks is None and "writes no files" in err, (tasks, err)
