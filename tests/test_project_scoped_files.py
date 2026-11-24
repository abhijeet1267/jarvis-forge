"""A file request goes where the person is looking, and nowhere else.

Measured 2026-11-24: a project was open, the mission recorded its root, and a
spoken "write a file called note.txt" still targeted `~/JARVIS_REAL_TEST`. The
mission record and the action disagreed about which project the work belonged
to, so Mission Control named one directory while the file landed in another.

The rule the fix keeps:

* exactly one open project -> that project is where a bare file name resolves;
* no project open -> the configured global file workspace, as before;
* several open -> the global fallback, never an arbitrary pick, because putting
  a file in a project the person did not name is worse than the old behaviour;
* containment is measured against whichever root is chosen, so a project being
  open never widens what a spoken sentence may touch.
"""

from __future__ import annotations

import os

import pytest

from jarvis.config import get_settings
from jarvis.core.planner import RulePlanner
from jarvis.tools import build_default_registry

@pytest.fixture()
def planner():
    return RulePlanner(build_default_registry())

@pytest.fixture()
def registry():
    """The real workspace registry, with everything closed before and after.

    These tests are about "what is open right now", so ambient state would make
    them pass or fail for reasons unrelated to the code under test.
    """
    from jarvis.coding.workspace import get_workspace_registry

    reg = get_workspace_registry()
    before = [w.workspace_id for w in reg.all()]
    for workspace_id in before:
        reg.close(workspace_id)
    yield reg
    for w in reg.all():
        reg.close(w.workspace_id)
    for workspace_id in before:
        reg.close(workspace_id)

def test_no_open_project_uses_the_global_file_workspace(planner, registry):
    expected = os.path.expanduser(get_settings().file_workspace)

    assert str(planner._selected_workspace()) == os.path.realpath(expected)

def test_one_open_project_is_the_selected_workspace(planner, registry, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    registry.open(str(project))

    assert planner._selected_workspace() == project.resolve()

def test_a_bare_file_name_lands_in_the_open_project(planner, registry, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    registry.open(str(project))

    path, refusal = planner._anchored("note.txt")

    assert refusal is None, refusal
    assert path == str((project / "note.txt").resolve())

def test_two_open_projects_do_not_pick_one(planner, registry, tmp_path):
    """Guessing would put the file in a project the person did not name."""
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        registry.open(str(tmp_path / name))

    selected = str(planner._selected_workspace())
    assert selected == os.path.realpath(os.path.expanduser(
        get_settings().file_workspace))

# -- containment outranks the selection ------------------------------------

def test_an_open_project_does_not_permit_an_escape(planner, registry, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    registry.open(str(project))

    path, refusal = planner._anchored("../../../etc/passwd")

    assert path is None
    assert refusal and "outside" in refusal

def test_an_open_project_does_not_permit_an_absolute_path_elsewhere(
        planner, registry, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    registry.open(str(project))

    path, refusal = planner._anchored("/etc/hosts")

    assert path is None
    assert refusal and "outside" in refusal

def test_a_path_outside_the_project_is_refused_even_though_it_exists(
        planner, registry, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "outside.txt").write_text("elsewhere")
    registry.open(str(project))

    path, refusal = planner._anchored(str(tmp_path / "outside.txt"))

    assert path is None, path
    assert refusal
