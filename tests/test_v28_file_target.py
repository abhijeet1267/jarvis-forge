"""A typed sentence must name the file it actually writes.

The defect this file pins: "create a file named notes.txt in /tmp/x containing
hello" parsed the *path* group lazily with no directory half, so it captured
`notes.txt in /tmp/x` — the word "in" and the directory both became part of the
filename. Because that string does not look absolute, it was then re-rooted under
the file workspace, and the approval prompt offered the user
`~/JARVIS_REAL_TEST/notes.txt in /tmp/x`: a path nobody typed, pointing at a file
that could never be the one they asked for.

The assertions below are about the *target*, not the wording, because the correct
behaviour is that the resolved path and the sentence agree. A refusal is a valid
outcome for a directory outside the workspace; silently writing somewhere else is
not.
"""

from __future__ import annotations

import pytest

from jarvis.config import get_settings


@pytest.fixture()
def planner(workspace):
    """A planner whose settings already point at the scratch workspace.

    Depends on ``workspace`` so the workspace patch is applied BEFORE the core
    is built. Without that dependency pytest may construct the core first — it
    captures settings at init — and the planner then reads the global workspace
    while the test expects the scratch one. Measured 2026-12-03: that ordering
    was the whole leak.
    """
    from jarvis.core.orchestrator import JarvisCore

    return JarvisCore().planner


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    """Point the file workspace at a scratch dir so nothing touches real data.

    Assigns to the LIVE settings instance and restores it in teardown. The
    original assigned without restoring, so the scratch workspace leaked into
    every later test that resolves a bare path against `file_workspace`.
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "file_workspace", str(tmp_path))
    # A project left open by another test module would override the workspace
    # patch: the planner resolves an open project before the global workspace.
    # Close whatever is open so this test sees exactly what it set.
    try:
        from jarvis.coding.workspace import get_workspace_registry
        reg = get_workspace_registry()
        for ws in reg.all():
            reg.close(ws.workspace_id)
    except Exception:  # noqa: BLE001 - no registry in this build is fine
        pass
    return tmp_path


def _plan(planner, sentence):
    return planner._write_file(sentence, sentence)


def test_a_directory_after_in_is_not_part_of_the_filename(planner, workspace):
    planned = _plan(planner, f"create a file named notes.txt in {workspace} containing hello")
    assert planned is not None
    path = (planned.params or {}).get("path")
    assert path == str(workspace / "notes.txt"), (
        f"the directory leaked into the filename: {path!r}")


def test_the_word_in_never_appears_in_a_resolved_path(planner, workspace):
    """The original defect in one assertion, independent of any other detail."""
    planned = _plan(planner, f"create a file named notes.txt in {workspace} containing hello")
    path = (planned.params or {}).get("path") or ""
    assert " in " not in path, f"the filename still contains the word 'in': {path!r}"
    assert "notes.txt" in path


def test_a_bare_name_still_lands_in_the_workspace(planner, workspace):
    planned = _plan(planner, "create a file named notes.txt containing hello")
    assert (planned.params or {}).get("path") == str(workspace / "notes.txt")


def test_a_target_outside_the_workspace_is_refused_not_rerooted(planner, workspace):
    """The second half of the original bug: a re-rooted path is a wrong target.

    `/tmp/elsewhere/notes.txt` is a perfectly clear instruction that lands outside
    the workspace. The right answer is to say so, naming both locations — not to
    quietly write into the workspace under a mangled name.
    """
    assert str(workspace) not in "/tmp/elsewhere"
    planned = _plan(planner, "create a file named notes.txt in /tmp/elsewhere containing hello")
    if planned is not None and (planned.params or {}).get("path"):
        pytest.fail(
            "a file outside the workspace was planned for writing: "
            f"{(planned.params or {}).get('path')!r}")
    # The refusal must name the target the user actually asked for.
    assert planned is not None and "notes.txt" in (planned.note or "")


def test_content_is_captured_and_the_filename_is_not(planner, workspace):
    planned = _plan(planner, "make a file called report.md with the contents: draft text")
    assert (planned.params or {}).get("content") == "draft text\n"
    assert (planned.params or {}).get("path") == str(workspace / "report.md")
