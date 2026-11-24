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
    """One open project, and only that one -- closed again afterwards.

    The registry is process-wide, so a second workspace left open by an earlier
    test makes `project=""` ambiguous and the tool refuses before it looks at
    mission state. Closing everything first keeps each test's premise true.

    Closing again on the way out is the half that was missing. Leaving the
    project open leaked into every test that ran afterwards: file commands in
    `test_phase12_command_path.py` resolve against the open project instead of
    the file workspace, and six of them failed -- but only when the whole batch
    ran, so the failure looked like whatever change was made that day. Measured
    2026-11-24; the six reproduce on the unmodified tree in this order.
    """
    from jarvis.coding.workspace import get_workspace_registry

    registry = get_workspace_registry()
    for existing in registry.all():
        registry.close(existing.workspace_id)

    root = tmp_path / "proj"
    root.mkdir()
    (root / "src.py").write_text("x = 1\n", encoding="utf-8")
    registry.open(str(root))
    yield root

    for opened in registry.all():
        registry.close(opened.workspace_id)


def test_a_linked_mission_is_resumed_without_a_warning(workspace_root) -> None:
    """A mission created with this workspace in its scope is authoritative."""
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db
    from jarvis.coding.workspace import get_workspace_registry

    ws = get_workspace_registry().all()[0]
    mission = MissionService(get_db()).create(
        request="finish the parser",
        outcome="parser finished",
        scope={"workspace_id": ws.workspace_id, "workspace_root": str(workspace_root),
               "project": ws.display},
        steps=[{"title": "Add the tokenizer", "tool": "apply_code_change"}],
    )

    result = asyncio.run(project_continuation(ToolContext(device_id="t"), project=""))

    entry = next(m for m in result.output["unfinished_missions"]
                 if m["mission_id"] == mission.mission_id)
    assert entry["association"] == "workspace"
    assert "Resume the unfinished mission" in result.output["next_step"]
    assert "confirm before resuming" not in result.output["next_step"]


def test_a_mission_that_only_mentions_the_path_is_flagged_unconfirmed(workspace_root) -> None:
    """A path inside the request text is evidence, not an association.

    Legacy missions carry no workspace link, so they are surfaced with the
    uncertainty stated rather than silently treated as this project's work.
    """
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    mission = MissionService(get_db()).create(
        request=f"Continue work in {workspace_root}: finish the parser",
        steps=[{"title": "Add the tokenizer", "tool": "apply_code_change"}],
    )

    result = asyncio.run(project_continuation(ToolContext(device_id="t"), project=""))
    entry = next(m for m in result.output["unfinished_missions"]
                 if m["mission_id"] == mission.mission_id)
    assert entry["association"] == "mentioned"
    assert "confirm before resuming" in result.output["next_step"]


def test_a_linked_mission_outranks_a_merely_mentioned_one(workspace_root) -> None:
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db
    from jarvis.coding.workspace import get_workspace_registry

    ws = get_workspace_registry().all()[0]
    svc = MissionService(get_db())
    svc.create(request=f"Continue work in {workspace_root}: legacy",
               steps=[{"title": "Legacy step", "tool": "apply_code_change"}])
    linked = svc.create(request="an unrelated sentence",
                        scope={"workspace_id": ws.workspace_id},
                        steps=[{"title": "Owned step", "tool": "apply_code_change"}])

    result = asyncio.run(project_continuation(ToolContext(device_id="t"), project=""))
    assert result.output["unfinished_missions"][0]["mission_id"] == linked.mission_id
    assert "Owned step" in result.output["next_step"]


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
