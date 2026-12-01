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
def planner():
    from jarvis.core.orchestrator import JarvisCore

    return JarvisCore().planner


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    """Point the file workspace at a scratch dir so nothing touches real data."""
    get_settings().file_workspace = str(tmp_path)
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
