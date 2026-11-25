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


# ---------------------------------------------------------------------------
# An explicit selection wins when several projects are open
# ---------------------------------------------------------------------------

def test_the_selected_project_is_where_a_bare_name_lands(planner, registry, tmp_path):
    """With A and B open, a file request went to neither project.

    ``_selected_workspace`` honoured a selection only when exactly one project
    was open, so a multi-project user -- the case selection exists for -- fell
    back to the global file workspace. The app sends its choice in
    ``request.context["workspace_id"]`` and the mission path already honoured it;
    the planner never received it.
    """
    a, b = tmp_path / "projA", tmp_path / "projB"
    a.mkdir()
    b.mkdir()
    wa = registry.open(str(a))
    wb = registry.open(str(b))

    plan = planner.parse("write a file called note.txt containing hello",
                         {"workspace_id": wb.workspace_id})

    assert plan.actions, plan.direct_reply
    assert plan.actions[0].params["path"] == str((b / "note.txt").resolve())

    # The other project is not used, and is not the write target either.
    other = planner.parse("write a file called other.txt containing x",
                          {"workspace_id": wa.workspace_id})
    assert other.actions[0].params["path"] == str((a / "other.txt").resolve())

def test_a_stale_selection_does_not_become_scope(planner, registry, tmp_path):
    """An id that is not open is context the registry cannot confirm.

    Selection is context, not authority: a closed or invented id must not put a
    file in a project, and must not reach an unrelated project either. It falls
    back exactly as "no selection" does.
    """
    for name in ("projA", "projB"):
        (tmp_path / name).mkdir()
        registry.open(str(tmp_path / name))

    plan = planner.parse("write a file called stale.txt containing y",
                         {"workspace_id": "WS-does-not-exist"})

    expected = os.path.realpath(os.path.expanduser(get_settings().file_workspace))
    assert plan.actions[0].params["path"] == os.path.join(expected, "stale.txt")

def test_two_open_projects_with_no_selection_still_do_not_pick_one(
        planner, registry, tmp_path):
    """Unchanged by the selection work: guessing would be worse than falling back."""
    for name in ("projA", "projB"):
        (tmp_path / name).mkdir()
        registry.open(str(tmp_path / name))

    plan = planner.parse("write a file called none.txt containing x", {})

    expected = os.path.realpath(os.path.expanduser(get_settings().file_workspace))
    assert plan.actions[0].params["path"] == os.path.join(expected, "none.txt")

def test_a_selected_project_does_not_widen_containment(planner, registry, tmp_path):
    """Selecting B tells me where you mean; it does not let you leave."""
    b = tmp_path / "projB"
    b.mkdir()
    wb = registry.open(str(b))

    plan = planner.parse("write a file called ../../../etc/evil.txt containing z",
                         {"workspace_id": wb.workspace_id})

    assert plan.actions == []
