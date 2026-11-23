"""The open coding workspaces must survive a restart.

The registry used to be in-memory only: opening a project and relaunching the app
reported zero workspaces even though nothing was wrong. These tests pin the fix
at the layer that matters -- a fresh ``WorkspaceRegistry`` (what a new process
builds) over the same profile database restores the previous list, dedupes a
re-open of the same folder, keeps a deleted folder as unavailable rather than
dropping or recreating it, and forgets a closed one.
"""

from __future__ import annotations

import shutil

from jarvis.coding.workspace import WorkspaceRegistry


def _reg() -> WorkspaceRegistry:
    # `load=True` (the default) is exactly what a new process does at startup.
    return WorkspaceRegistry()


def test_an_opened_workspace_survives_a_restart(tmp_path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    opened = _reg().open(str(project))
    assert opened is not None

    restored = _reg()  # a "restarted" registry over the same profile DB
    ids = {w.workspace_id for w in restored.all()}
    assert opened.workspace_id in ids
    assert any(w.root == project.resolve() for w in restored.all())


def test_reopening_the_same_folder_does_not_duplicate(tmp_path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    first = _reg().open(str(project))
    again = _reg().open(str(project))  # fresh registry, same folder
    assert first is not None and again is not None
    assert again.workspace_id == first.workspace_id
    assert len([w for w in _reg().all() if w.root == project.resolve()]) == 1


def test_a_deleted_folder_is_kept_and_marked_not_recreated(tmp_path) -> None:
    project = tmp_path / "gone"
    project.mkdir()
    opened = _reg().open(str(project))
    assert opened is not None
    shutil.rmtree(project)  # the folder vanishes while the app is "down"

    restored = _reg()
    assert opened.workspace_id in {w.workspace_id for w in restored.all()}
    assert not project.exists(), "restoring a workspace must not recreate its folder"


def test_closing_forgets_the_workspace_across_restart(tmp_path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    opened = _reg().open(str(project))
    assert opened is not None
    assert _reg().close(opened.workspace_id) is True
    assert opened.workspace_id not in {w.workspace_id for w in _reg().all()}
