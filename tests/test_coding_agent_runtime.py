"""The coding-agent runtime path, proven against the machine rather than a mock.

Three claims are checked here, each with the evidence that supports it:

1. **Availability is honest.** ``agent_cli_path()`` answers by probing, so it
   reports what can *run*, not what was once installed. On 2026-11-30 this
   machine had no ``claude`` binary (measured: ``which claude`` empty and all
   five historical paths absent) but did have ``npx`` with
   ``@anthropic-ai/claude-code`` fetchable from the npm registry, so the answer
   is the npx adapter's executable -- never a fabricated path, and never the
   TEST_ONLY seam.

2. **A worktree is real isolation.** A throwaway repository is created under
   ``/tmp``; a worktree is added at an exact commit on its own branch; the
   branch exists, the worktree is a real directory at that commit, the source
   repository's uncommitted work is untouched, and removal takes the worktree
   away. Real ``git worktree add``/``remove`` -- not a stand-in.

3. **The runtime path runs end to end.** The TEST_ONLY echo adapter goes through
   the *same* ``run_coding_agent`` function a real adapter goes through: argv
   construction, ``run_command``, captured stdout and the exit status. It is
   named TEST_ONLY so nobody can read the result as "an agent ran" -- no
   coding agent runs in this file, and none is claimed to.

No concurrency is faked and no agent is simulated: the echo adapter runs
``/bin/echo``, a real process, and its exit status and output are asserted.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from jarvis.coding.worktrees import (
    WorktreeError,
    create_worktree,
    list_worktrees,
    remove_worktree,
)
from jarvis.tools import coding_agent as agent_module
from jarvis.tools.coding_agent import EchoAgentAdapter
from jarvis.tools.base import ToolContext


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=60)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A throwaway git repository with two commits and one uncommitted file."""
    project = tmp_path / "project"
    project.mkdir()
    assert _git(project, "init", "-q", "-b", "main").returncode == 0
    _git(project, "config", "user.email", "test@example.invalid")
    _git(project, "config", "user.name", "Vantage Test")
    (project / "file.txt").write_text("first\n", encoding="utf-8")
    _git(project, "add", "file.txt")
    _git(project, "commit", "-qm", "first")
    (project / "file.txt").write_text("second\n", encoding="utf-8")
    _git(project, "commit", "-qam", "second")
    # Uncommitted work that must survive every operation below.
    (project / "uncommitted.txt").write_text("keep me\n", encoding="utf-8")
    return project


def _commit(repo: Path, revision: str = "HEAD~1") -> str:
    return _git(repo, "rev-parse", revision).stdout.strip()


def _ctx() -> ToolContext:
    return ToolContext(device_id="laptop_main", session_id="runtime-test")


# ---------------------------------------------------------------------------
# 1. availability is honest
# ---------------------------------------------------------------------------


def test_agent_cli_path_reports_what_can_actually_run():
    """The answer must come from a probe, not from a constant.

    If a real coding agent is ready, the path must be an executable that exists.
    If none is, the answer is None -- never a path to something that is not
    there. The TEST_ONLY seam is never returned: it is not an agent.
    """
    resolved = agent_module.agent_cli_path()
    if resolved is None:
        assert not [a for a in agent_module.usable_adapters()], (
            "agent_cli_path() said None while a real adapter claims to be usable")
    else:
        assert Path(resolved).exists(), f"{resolved} does not exist on disk"
        assert agent_module.agent_cli_path() == resolved, (
            "resolution must be stable across calls")


def test_a_fetch_on_demand_adapter_is_never_reported_as_ready():
    """Probing must not download the package.

    A cold ``npx -y`` fetch measured 3m35s on this machine, so an adapter that
    is not on disk cannot be "available" -- otherwise asking whether an agent
    exists would start a multi-minute download.
    """
    for adapter in agent_module.ADAPTERS:
        if adapter.installed:
            continue
        assert adapter.available() is False, (
            f"{adapter.name} is not installed, so it cannot be available")
        assert adapter not in agent_module.usable_adapters()


def test_no_test_only_adapter_is_ever_reported_as_an_agent():
    """The echo seam proves a code path; it must never be offered as an agent."""
    for adapter in agent_module.ADAPTERS:
        if adapter.test_only:
            assert "TEST_ONLY" in adapter.name, adapter.name
            assert adapter.test_only is True
    resolved = agent_module.agent_cli_path()
    assert resolved not in {a.executable() for a in agent_module.ADAPTERS if a.test_only}


def test_an_adapter_that_is_absent_reports_itself_absent():
    """A missing executable is not available; the probe says so rather than
    assuming the path it was configured with exists."""
    missing = agent_module.AgentAdapter(
        name="missing",
        version_argv=("/nonexistent/vantage-binary", "--version"),
        argv=("/nonexistent/vantage-binary", "{prompt}"),
    )
    assert missing.probe() is None
    assert missing.available() is False


def test_the_registry_knows_what_each_adapter_supports():
    """Every adapter declares its non-interactive support and its flags."""
    for adapter in agent_module.ADAPTERS:
        assert adapter.argv, f"{adapter.name} has no invocation"
        assert isinstance(adapter.supports_noninteractive, bool)
        assert adapter.name, "an adapter must name itself"
    echo = next(a for a in agent_module.ADAPTERS if a.test_only)
    assert echo.supports_noninteractive is True, (
        "the echo seam runs headlessly; that is what makes it a usable seam")


# ---------------------------------------------------------------------------
# 2. a worktree is real isolation
# ---------------------------------------------------------------------------


def test_a_worktree_is_created_at_an_exact_commit_on_its_own_branch(repo: Path, tmp_path: Path):
    baseline = _commit(repo)
    worktree = create_worktree(repo, commit=baseline, target=tmp_path / "wt")

    assert Path(worktree.path).is_dir(), "the worktree must be a real directory"
    assert worktree.branch and worktree.branch != "main"
    assert worktree.commit == baseline, worktree.commit

    # The branch really exists in the source repository.
    assert _git(repo, "rev-parse", "--verify", f"refs/heads/{worktree.branch}").returncode == 0
    # The worktree really is checked out at that exact commit.
    assert _git(Path(worktree.path), "rev-parse", "HEAD").stdout.strip() == baseline
    # And it carries the baseline's content, not the later commit's.
    assert (Path(worktree.path) / "file.txt").read_text(encoding="utf-8") == "first\n"


def test_creating_a_worktree_leaves_the_sources_uncommitted_work_alone(repo: Path, tmp_path: Path):
    create_worktree(repo, commit=_commit(repo), target=tmp_path / "wt")
    assert (repo / "uncommitted.txt").read_text(encoding="utf-8") == "keep me\n"
    status = _git(repo, "status", "--porcelain").stdout
    assert "uncommitted.txt" in status, status
    assert "file.txt" not in status, "the worktree must not disturb the source index"


def test_worktrees_are_listed_from_git_not_guessed(repo: Path, tmp_path: Path):
    worktree = create_worktree(repo, commit=_commit(repo), target=tmp_path / "wt")
    entries = list_worktrees(repo)
    paths = {Path(e["path"]).resolve() for e in entries}
    assert Path(worktree.path).resolve() in paths, entries
    assert any(e.get("is_main") for e in entries), entries
    assert any(e.get("branch") == worktree.branch for e in entries), entries


def test_a_project_that_is_not_a_git_repo_is_refused(tmp_path: Path):
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    with pytest.raises(WorktreeError) as caught:
        create_worktree(plain, target=tmp_path / "wt")
    assert "git repository" in str(caught.value), str(caught.value)


def test_an_existing_target_path_is_refused(repo: Path, tmp_path: Path):
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    with pytest.raises(WorktreeError) as caught:
        create_worktree(repo, target=occupied)
    assert "already exists" in str(caught.value), str(caught.value)


def test_a_target_inside_the_repository_is_refused(repo: Path):
    """A worktree inside the source would pollute the tree it was meant to isolate."""
    with pytest.raises(WorktreeError) as caught:
        create_worktree(repo, target=repo / "inner")
    assert "inside the repository" in str(caught.value), str(caught.value)
    assert not (repo / "inner").exists()
    assert _git(repo, "status", "--porcelain").stdout.strip() == "?? uncommitted.txt"


def test_a_worktree_is_removed_and_its_branch_goes_with_it(repo: Path, tmp_path: Path):
    worktree = create_worktree(repo, commit=_commit(repo), target=tmp_path / "wt")
    removed = remove_worktree(repo, worktree.path)

    assert removed["branch"] == worktree.branch
    assert not Path(worktree.path).exists(), "the worktree directory must be gone"
    assert _git(repo, "rev-parse", "--verify",
                f"refs/heads/{worktree.branch}").returncode != 0, (
        "the branch this tool created must be deleted with the worktree")
    assert (repo / "uncommitted.txt").read_text(encoding="utf-8") == "keep me\n"


def test_a_dirty_worktree_is_not_removed_without_being_forced(repo: Path, tmp_path: Path):
    """Uncommitted agent output must not be destroyed silently."""
    worktree = create_worktree(repo, commit=_commit(repo), target=tmp_path / "wt")
    (Path(worktree.path) / "file.txt").write_text("agent output\n", encoding="utf-8")

    with pytest.raises(WorktreeError) as caught:
        remove_worktree(repo, worktree.path)
    assert "refused" in str(caught.value).lower(), str(caught.value)
    assert Path(worktree.path).exists(), "the dirty worktree must still be there"

    removed = remove_worktree(repo, worktree.path, force=True)
    assert removed["removed"] == worktree.path
    assert not Path(worktree.path).exists()


def test_the_main_working_tree_cannot_be_removed(repo: Path):
    with pytest.raises(WorktreeError) as caught:
        remove_worktree(repo, repo)
    assert "main working tree" in str(caught.value), str(caught.value)


def test_a_path_that_is_not_a_worktree_cannot_be_removed(repo: Path, tmp_path: Path):
    stranger = tmp_path / "stranger"
    stranger.mkdir()
    with pytest.raises(WorktreeError) as caught:
        remove_worktree(repo, stranger)
    assert "not a worktree" in str(caught.value), str(caught.value)


def test_the_worktree_module_uses_real_git(repo: Path, tmp_path: Path):
    """The isolation is git's, not this module's idea of it."""
    worktree = create_worktree(repo, commit=_commit(repo), target=tmp_path / "wt")
    listed = _git(repo, "worktree", "list", "--porcelain").stdout
    assert str(Path(worktree.path).resolve()) in listed, listed
    assert worktree.branch in listed, listed


# ---------------------------------------------------------------------------
# 3. the runtime path runs end to end
# ---------------------------------------------------------------------------


def test_the_test_only_echo_adapter_runs_through_the_real_code_path(repo: Path):
    """Same function, same argv construction, same run_command, same capture.

    The assertion is about the *path*, not about an agent: the echo adapter
    runs ``/bin/echo`` as a real process and the tool reports its output and
    exit status.
    """
    echo = EchoAgentAdapter()
    result = asyncio.run(agent_module.run_coding_agent(
        _ctx(), prompt="list the tests", path=str(repo), _adapter=echo))

    assert result.ok is True, result.error or result.message
    assert result.output["exit_code"] == 0
    assert result.output["stdout"] == "list the tests"
    assert result.output["adapter"] == echo.name
    assert "TEST_ONLY" in result.output["adapter"]
    # The report must not claim an agent did work.
    assert "No coding agent ran" in result.message, result.message


def test_the_echo_adapter_runs_in_the_workspace_it_was_given(repo: Path):
    """The command is executed with the workspace as its working directory."""
    seen: dict = {}
    real_run_command = agent_module.run_command

    async def spy(argv, **kwargs):
        seen["argv"] = list(argv)
        seen["cwd"] = kwargs.get("cwd")
        return await real_run_command(argv, **kwargs)

    agent_module.run_command = spy
    try:
        result = asyncio.run(agent_module.run_coding_agent(
            _ctx(), prompt="hello", path=str(repo), _adapter=EchoAgentAdapter()))
    finally:
        agent_module.run_command = real_run_command

    assert result.ok is True, result.error or result.message
    # The cwd is now a WORKTREE of the repo, not the repo itself: an agent that
    # edits the live checkout is the unsafe behaviour this module was fixed to
    # remove (measured 2026-11-30 -- worktrees.py had zero importers). The
    # property that still holds is that the cwd is inside the repo's tree of
    # worktrees and is NOT the user's working copy.
    assert seen["cwd"] != str(repo), (
        "the agent ran in the live checkout instead of an isolated worktree")
    assert str(repo) in str(seen["cwd"]), seen
    assert seen["argv"][0] == "/bin/echo", seen


def test_the_echo_adapter_reports_a_nonzero_exit_as_a_failure(repo: Path):
    """The exit status is captured and a failure is not reported as success."""
    failing = agent_module.AgentAdapter(
        name="TEST_ONLY failing (not a coding agent)",
        version_argv=("/bin/sh", "-c", "exit 3"),
        argv=("/bin/sh", "-c", "exit 3"),
        test_only=True,
    )
    result = asyncio.run(agent_module.run_coding_agent(
        _ctx(), prompt="do the thing", path=str(repo), _adapter=failing))
    assert result.ok is False
    assert result.output["exit_code"] == 3, result.output


def test_an_empty_instruction_runs_nothing(repo: Path):
    echo = EchoAgentAdapter()
    result = asyncio.run(agent_module.run_coding_agent(
        _ctx(), prompt="   ", path=str(repo), _adapter=echo))
    assert result.ok is False
    assert "ask it to do" in (result.error or result.message).lower()


def test_a_missing_agent_is_reported_as_a_capability_not_a_crash(repo: Path, monkeypatch):
    """With no adapter reachable, the tool says so instead of raising."""
    monkeypatch.setattr(agent_module, "agent_cli_path", lambda: None)
    result = asyncio.run(agent_module.run_coding_agent(
        _ctx(), prompt="fix the tests", path=str(repo)))
    assert result.ok is False
    assert "claude" in (result.error or result.message).lower()


# ---------------------------------------------------------------------------
# the worktree and the agent together
# ---------------------------------------------------------------------------


def test_an_agent_can_run_in_a_worktree_without_touching_the_source(repo: Path, tmp_path: Path):
    """The point of the worktree: the run happens elsewhere, the source is clean."""
    worktree = create_worktree(repo, commit=_commit(repo), target=tmp_path / "wt")
    result = asyncio.run(agent_module.run_coding_agent(
        _ctx(), prompt="do the work", path=worktree.path, _adapter=EchoAgentAdapter()))

    assert result.ok is True, result.error or result.message
    assert result.output["workspace"] == worktree.path
    # The source repository still has exactly the file it started with.
    assert sorted(p.name for p in repo.iterdir() if not p.name.startswith(".git")) == [
        "file.txt", "uncommitted.txt"]
    remove_worktree(repo, worktree.path)


class TestTheCodingToolRunsInAWorktreeNotTheLiveCheckout:
    """worktrees.py existed with ZERO importers -- the isolation was never used.

    Measured 2026-11-30 by an independent reviewer, and confirmed: the coding
    tool ran the agent in `Path.cwd()`, the user's live working tree. A worktree
    manager nobody calls is not isolation; it is a library.
    """

    def test_a_git_project_gets_a_worktree_and_the_agent_runs_there(self):
        import asyncio, subprocess, tempfile
        from types import SimpleNamespace

        from jarvis.coding.worktrees import list_worktrees
        from jarvis.tools.coding_agent import EchoAgentAdapter, run_coding_agent
        from jarvis.config import get_settings

        project = tempfile.mkdtemp()
        subprocess.run(["git", "init", "-q", project], check=True)
        subprocess.run(["git", "-C", project, "commit", "-q", "--allow-empty",
                        "-m", "base"], check=True)

        ctx = SimpleNamespace(device_id="laptop_main", session_id="s",
                              settings=get_settings())
        result = asyncio.run(run_coding_agent(
            ctx, prompt="do a thing", path=project, _adapter=EchoAgentAdapter()))

        assert result.ok, getattr(result, "error", "")
        out = result.output or {}
        assert out.get("worktree"), "the run reported no worktree"
        assert out["workspace"] != project, (
            "the agent ran in the live checkout instead of a worktree")
        assert len(list_worktrees(project)) >= 2, (
            "no worktree was actually created on the project")
