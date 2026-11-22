"""Three ways to ask about a project, three different answers — one of them wrong.

"What changed in this project" reached no rule at all (`unknown`). Routing it to
`project_summary` was not the fix either: that tool reads the *memory graph*, the
projects a person registers by hand, so it answered "you have no projects tracked
yet" about a code workspace that was open with two changed files. A confident answer
about the wrong store is worse than no answer.

The change question belongs to `laptop_project_status`, which reads the open
workspace and its real git state. And that tool had a second defect: it collected
`changed_files` from git and then printed only "dirty", and it printed a count of
*source* files as "0 files" — which reads as "this project is empty" when the files
are .txt.

These tests use a real temporary git repository so the numbers are the repository's
own, not a fixture's.
"""

from __future__ import annotations

import subprocess

import pytest


@pytest.fixture(scope="module")
def planner():
    from jarvis.core.orchestrator import JarvisCore

    return JarvisCore().planner


@pytest.mark.parametrize("sentence", [
    "what changed in this project",
    "show me the project changes",
    "what has changed in my project",
])
def test_a_change_question_reaches_the_project_tool(planner, sentence):
    plan = planner.parse(sentence)
    assert plan.intent == "laptop_center_project_status", (
        f"{sentence!r} routed to {plan.intent!r}; a change question must reach the "
        "tool that reads the open workspace, not the memory graph")
    assert plan.actions and plan.actions[0].tool == "laptop_project_status"


def test_a_status_question_keeps_its_existing_target(planner):
    """Widening one rule must not steal another rule's sentence."""
    assert planner.parse("project status").intent in {
        "project_summary", "laptop_center_project_status"}


def test_a_change_sentence_is_not_a_coding_request(planner):
    """It must not fall through to the coding workspace prompt."""
    assert planner.parse("what changed in this project").intent != "coding"


@pytest.fixture()
def git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a.txt").write_text("one\n")
    subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "init"], check=True)
    # One modified, one untracked -> two changed files.
    (repo / "a.txt").write_text("one\ntwo\n")
    (repo / "b.txt").write_text("new\n")
    return repo


@pytest.mark.asyncio
async def test_the_status_line_reports_the_real_change_count(git_repo):
    """The number the question asked for must come from git, not from 'dirty'."""
    from jarvis.config import get_settings
    from jarvis.tools.base import ToolContext
    from jarvis.tools.laptop_center import laptop_project_status

    from jarvis.coding.workspace import get_workspace_registry

    workspace = get_workspace_registry().open(str(git_repo), name="probe")
    assert workspace is not None

    ctx = ToolContext(settings=get_settings(), device_id="laptop_main")
    result = await laptop_project_status(ctx, project=workspace.workspace_id)
    text = getattr(result, "message", "") or ""
    assert "changed file" in text, f"the reply does not mention changes: {text!r}"
    assert "2 changed file" in text, f"expected the repo's two changes, got: {text!r}"


@pytest.mark.asyncio
async def test_the_status_line_does_not_call_source_files_just_files(git_repo):
    """'0 files' for a repo holding two .txt files reads as empty. Say 'source'."""
    from jarvis.config import get_settings
    from jarvis.tools.base import ToolContext
    from jarvis.tools.laptop_center import laptop_project_status

    from jarvis.coding.workspace import get_workspace_registry

    workspace = get_workspace_registry().open(str(git_repo), name="probe2")
    ctx = ToolContext(settings=get_settings(), device_id="laptop_main")
    result = await laptop_project_status(ctx, project=workspace.workspace_id)
    text = getattr(result, "message", "") or ""
    assert "source file" in text, (
        f"a count of source files is being printed as bare 'files': {text!r}")