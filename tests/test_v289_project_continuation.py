"""Project continuation tests (v2.89).

"Continue this project / what did we do last time / what changed" answered from
the open-workspace registry plus the workspace's real git state. The properties
that matter:

* a project resolves by name (or by being the only one open) and its recent
  commit subjects come from the repository itself, not a fixture;
* uncommitted changes are reported with their names;
* a workspace whose folder vanished is reported as ``available: false``, not an
  exception -- the registry can outlive the directory;
* an unknown project is a clean ``fail`` result.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from jarvis.coding.workspace import get_workspace_registry
from jarvis.tools.base import ToolContext
from jarvis.tools.project_continuation import project_continuation

NEEDS_GIT = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytest.fixture(autouse=True)
def _clean_registry():
    """The workspace registry is process-wide; keep these tests isolated."""
    registry = get_workspace_registry()
    for ws in registry.all():
        registry.close(ws.workspace_id)
    yield
    for ws in registry.all():
        registry.close(ws.workspace_id)


@pytest.fixture()
def ctx() -> ToolContext:
    return ToolContext()


@pytest.fixture()
def git_repo(tmp_area: Path) -> Path:
    """A real git repo with one commit, named so it can be resolved by name."""
    root = tmp_area / "continuation-demo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "a.txt").write_text("one\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "a.txt"], check=True)
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "add the first line"],
        check=True,
    )
    return root


# ---------------------------------------------------------------------------
# Resolve by name + recent commits
# ---------------------------------------------------------------------------
@NEEDS_GIT
@pytest.mark.asyncio
async def test_resolves_by_name_and_reports_the_last_commit(
    ctx: ToolContext, git_repo: Path
) -> None:
    workspace = get_workspace_registry().open(str(git_repo))
    assert workspace is not None
    try:
        result = await project_continuation(ctx, project=workspace.display)
        assert result.ok, result.error
        assert result.output["project"] == "continuation-demo"
        assert result.output["root"] == str(workspace.root)
        assert result.output["available"] is True
        assert result.output["is_git_repo"] is True
        assert "add the first line" in result.output["recent_commits"][0]
        assert result.output["changed_count"] == 0

        # With exactly one workspace open, an empty project name picks it too.
        defaulted = await project_continuation(ctx)
        assert defaulted.ok, defaulted.error
        assert defaulted.output["workspace_id"] == workspace.workspace_id
    finally:
        get_workspace_registry().close(workspace.workspace_id)


# ---------------------------------------------------------------------------
# Dirty tree reports the changed files
# ---------------------------------------------------------------------------
@NEEDS_GIT
@pytest.mark.asyncio
async def test_reports_changed_files_when_dirty(ctx: ToolContext, git_repo: Path) -> None:
    workspace = get_workspace_registry().open(str(git_repo))
    assert workspace is not None
    try:
        (git_repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")  # modified
        (git_repo / "b.txt").write_text("new\n", encoding="utf-8")  # untracked

        result = await project_continuation(ctx, project="continuation-demo")
        assert result.ok, result.error
        assert result.output["changed_count"] == 2
        assert set(result.output["changed_files"]) == {"a.txt", "b.txt"}
        assert "review them" in result.output["next_step"]
    finally:
        get_workspace_registry().close(workspace.workspace_id)


# ---------------------------------------------------------------------------
# A vanished directory is reported, not raised
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_vanished_directory_is_unavailable_without_raising(
    ctx: ToolContext, git_repo: Path
) -> None:
    workspace = get_workspace_registry().open(str(git_repo))
    assert workspace is not None
    try:
        shutil.rmtree(git_repo)  # the folder is gone; the registry still holds it
        result = await project_continuation(ctx, project="continuation-demo")
        assert result.ok, result.error
        assert result.output["available"] is False
        assert result.output["recent_commits"] == []
        assert result.output["changed_files"] == []
        assert "no longer exists" in result.message
    finally:
        get_workspace_registry().close(workspace.workspace_id)


# ---------------------------------------------------------------------------
# Unknown project is a clean failure
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_unknown_project_fails(ctx: ToolContext) -> None:
    result = await project_continuation(ctx, project="does-not-exist")
    assert not result.ok
    assert "No open project" in (result.error or "")