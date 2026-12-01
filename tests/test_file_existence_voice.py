"""check_path_exists: the one answer it may never give wrongly.

A dictation engine emits no punctuation, so a request for "voice-test.txt"
arrives as "voice test.txt". The planner turns the spoken form back into a
filename, but which separator the real file uses is not something a recogniser
can tell us. The tool resolves that against the directory it can read; answering
"No" to a file that is right there is the failure this covers.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.tools.base import ToolContext
from jarvis.tools.files import check_path_exists


def run(path: str, directory: str = ""):
    return asyncio.run(check_path_exists(ToolContext(device_id="test"), path=path,
                                         directory=directory))


def test_a_dictated_name_finds_the_hyphenated_file(tmp_path) -> None:
    (tmp_path / "voice-test.txt").write_text("x", encoding="utf-8")
    result = run("voice test.txt", str(tmp_path))
    assert result.ok
    assert result.output["exists"] is True
    assert result.output["path"].endswith("voice-test.txt")


def test_space_underscore_and_hyphen_spellings_are_the_same_name(tmp_path) -> None:
    (tmp_path / "quarterly_report.md").write_text("x", encoding="utf-8")
    result = run("quarterly report.md", str(tmp_path))
    assert result.output["exists"] is True
    assert result.output["path"].endswith("quarterly_report.md")


def test_an_absent_file_is_still_reported_absent(tmp_path) -> None:
    (tmp_path / "present.txt").write_text("x", encoding="utf-8")
    result = run("nothing like it.txt", str(tmp_path))
    assert result.ok
    assert result.output["exists"] is False


def test_two_candidates_do_not_produce_a_guess(tmp_path) -> None:
    # "voice-test.txt" and "voice_test.txt" are two different files. Picking one
    # would report a file the person did not name, and answering "No" would be a
    # false negative about a file that is right there. The answer must ask.
    (tmp_path / "voice-test.txt").write_text("a", encoding="utf-8")
    (tmp_path / "voice_test.txt").write_text("b", encoding="utf-8")
    result = run("voice test.txt", str(tmp_path))
    assert result.output["resolved"] is False
    assert result.output["resolution"] == "ambiguous"
    assert sorted(result.output["candidates"]) == ["voice-test.txt", "voice_test.txt"]
    assert "more than one file" in result.message


def test_a_mangled_name_is_never_reported_as_absent(tmp_path) -> None:
    # Measured 2026-11-24 on a real recording: "check whether voice-test.txt
    # exists" was transcribed as "check weather voice - test.XT exists", giving
    # the name "test.XT". That matched nothing exactly, and the tool answered
    # "No ... the file does not" about a file that was present. A name that
    # cannot be resolved is not evidence of absence.
    (tmp_path / "voice-test.txt").write_text("x", encoding="utf-8")
    result = run("test.XT", str(tmp_path))
    assert result.output["resolved"] is False
    assert result.output["resolution"] == "unresolved"
    assert "voice-test.txt" in result.output["candidates"]


def test_a_name_with_nothing_near_it_is_reported_absent(tmp_path) -> None:
    (tmp_path / "unrelated-notes.md").write_text("x", encoding="utf-8")
    result = run("quarterly-budget.txt", str(tmp_path))
    assert result.output["exists"] is False
    assert "resolved" not in result.output


def test_an_exact_name_is_never_second_guessed(tmp_path) -> None:
    (tmp_path / "notes.txt").write_text("exact", encoding="utf-8")
    (tmp_path / "no tes.txt").write_text("wrong", encoding="utf-8")
    result = run("notes.txt", str(tmp_path))
    assert result.output["path"].endswith("notes.txt")
    assert result.output["exists"] is True
