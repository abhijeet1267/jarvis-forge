"""A sentence that asks to see a directory must reach a directory listing.

The defect this file pins: "list the files" (and four sibling phrasings)
matched no listing rule and either fell through to "unknown" or, when it did
match the old narrow pattern, routed to a workspace-id clarification ("Which
workspace? Give me its id (WS-…)") or defaulted the path to the whole home
directory (``~``). Nothing about the sentence asked for a coding workspace, and
listing every file under ``~`` is not what "list the files" means.

Contract pinned here
  * the five positive sentences route to ``list_directory`` whose ``path`` is
    the configured ``settings.file_workspace`` -- never ``~``;
  * an explicit directory named in the sentence wins over the workspace;
  * the three negative sentences stay off the listing route (code inspection,
    a coding/write request, a calendar query);
  * nothing defaults to the entire home directory.

The planner is driven directly (the same ``RulePlanner`` the API builds), so
these assertions are about routing, not about a mocked HTTP hop.
"""

from __future__ import annotations

import os

import pytest

from jarvis.config import get_settings
from jarvis.core.planner import RulePlanner
from jarvis.tools import build_default_registry


@pytest.fixture(scope="module")
def planner() -> RulePlanner:
    return RulePlanner(build_default_registry())


@pytest.fixture()
def workspace(tmp_path):
    """Point the configured file workspace at a scratch dir (restored after)."""
    settings = get_settings()
    original = settings.file_workspace
    settings.file_workspace = str(tmp_path)
    try:
        yield tmp_path
    finally:
        settings.file_workspace = original


def _first_action(plan):
    return plan.actions[0] if plan.actions else None


# ---------------------------------------------------------------------------
# Positives: these are directory listings, scoped to the configured workspace
# ---------------------------------------------------------------------------

POSITIVE_SENTENCES = [
    "list the files",
    "show files in this folder",
    "what files are here",
    "list files in my workspace",
    "show the contents of this directory",
]


@pytest.mark.parametrize("sentence", POSITIVE_SENTENCES)
def test_a_listing_sentence_routes_to_list_directory(planner, workspace, sentence):
    plan = planner.parse(sentence)
    action = _first_action(plan)
    assert plan.intent == "list_directory", f"{sentence!r} -> {plan.intent!r}"
    assert action is not None and action.tool == "list_directory", (
        f"{sentence!r} -> {action.tool if action else None!r}"
    )


@pytest.mark.parametrize("sentence", POSITIVE_SENTENCES)
def test_a_listing_sentence_targets_the_configured_workspace(
    planner, workspace, sentence
):
    plan = planner.parse(sentence)
    action = _first_action(plan)
    assert action is not None
    path = (action.params or {}).get("path")
    assert path == str(workspace), f"{sentence!r} -> path={path!r}"


@pytest.mark.parametrize("sentence", POSITIVE_SENTENCES)
def test_a_listing_sentence_never_defaults_to_the_whole_home_directory(
    planner, workspace, sentence
):
    """The old rule fell back to ``~``; nobody asked for every file in home."""
    plan = planner.parse(sentence)
    action = _first_action(plan)
    assert action is not None
    path = (action.params or {}).get("path") or ""
    home = os.path.expanduser("~")
    assert path != "~" and path != home, f"{sentence!r} listed home: {path!r}"


# ---------------------------------------------------------------------------
# An explicit directory in the sentence wins over the configured workspace
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "sentence,expected",
    [
        ("list files in /tmp", "/tmp"),
        ("show files in ~/Documents", "~/Documents"),
    ],
)
def test_an_explicit_directory_wins(planner, workspace, sentence, expected):
    plan = planner.parse(sentence)
    action = _first_action(plan)
    assert plan.intent == "list_directory", f"{sentence!r} -> {plan.intent!r}"
    assert action is not None
    assert (action.params or {}).get("path") == expected


# ---------------------------------------------------------------------------
# Negatives: these contain list/files words but are NOT directory listings
# ---------------------------------------------------------------------------

def test_listing_functions_in_a_source_file_is_not_a_directory_listing(planner):
    sentence = "list the functions in this source file"
    plan = planner.parse(sentence)
    assert plan.intent != "list_directory", f"{sentence!r} became a listing"
    action = _first_action(plan)
    tool = action.tool if action else ""
    assert tool != "list_directory"


def test_write_a_program_that_lists_files_is_not_a_directory_listing(planner):
    sentence = "write a program that lists files"
    plan = planner.parse(sentence)
    assert plan.intent != "list_directory", f"{sentence!r} became a listing"
    action = _first_action(plan)
    tool = action.tool if action else ""
    assert tool != "list_directory"


def test_list_my_calendar_events_is_not_a_directory_listing(planner):
    sentence = "list my calendar events"
    plan = planner.parse(sentence)
    assert plan.intent != "list_directory", f"{sentence!r} became a listing"
    action = _first_action(plan)
    assert action is not None and action.tool == "list_events", (
        f"{sentence!r} -> {action.tool if action else None!r}"
    )