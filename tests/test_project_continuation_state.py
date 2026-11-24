"""Continuation must look at unfinished work, not only at git.

A `git log` says what was committed. It says nothing about a mission that was
planned and never run, or one that stopped half-way — which is what "continue
my project" is asking about. Measured 2026-11-24: the tool answered with a
commit summary while a draft mission for the same project was invisible to it.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.tools.base import ToolContext
from jarvis.tools.project_continuation import project_continuation


@pytest.fixture()
def workspace_root(tmp_path):
    """One open project, and only that one.

    The registry is process-wide, so a second workspace left open by an earlier
    test makes `project=""` ambiguous and the tool refuses before it looks at
    mission state. Closing everything first keeps each test's premise true.
    """
    from jarvis.coding.workspace import get_workspace_registry

    registry = get_workspace_registry()
    for existing in registry.all():
        registry.close(existing.workspace_id)

    root = tmp_path / "proj"
    root.mkdir()
    (root / "src.py").write_text("x = 1\n", encoding="utf-8")
    registry.open(str(root))
    return root


def test_a_draft_mission_is_surfaced_as_the_next_step(workspace_root) -> None:
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    mission = MissionService(get_db()).create(
        request=f"Continue work in {workspace_root}: finish the parser",
        outcome="parser finished",
        steps=[{"title": "Add the tokenizer", "tool": "apply_code_change"},
               {"title": "Test it", "tool": "check_path_exists"}],
    )

    result = asyncio.run(project_continuation(ToolContext(device_id="t"), project=""))

    ids = [m["mission_id"] for m in result.output["unfinished_missions"]]
    assert mission.mission_id in ids, (
        "a draft mission for this project was not surfaced as unfinished work")
    assert "Resume the unfinished mission" in result.output["next_step"]
    assert "Add the tokenizer" in result.output["next_step"]


def test_a_mission_for_another_project_is_not_offered(workspace_root) -> None:
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    other = MissionService(get_db()).create(
        request="Continue work in /some/entirely/different/project: fix a bug",
        steps=[{"title": "Unrelated", "tool": "apply_code_change"}],
    )

    result = asyncio.run(project_continuation(ToolContext(device_id="t"), project=""))
    ids = [m["mission_id"] for m in result.output["unfinished_missions"]]
    assert other.mission_id not in ids, (
        "another project's mission was offered as this project's continuation")
