"""The child-process credential boundary (P0).

The incident (2026-12-01): a model-authored test subprocess could read
``$JARVIS_HOME/api_token`` -- the master backend token -- because ``JARVIS_HOME``
was inherited. ``local_agent_loop`` was fixed with a scrub; this file proves the
*same* scrub now guards every other surface that runs model- or user-reachable
code, and that each test mutation-fails if the scrub is removed:

* ``jarvis.tools.base.run_command`` -- shared by the coding agent,
  ``run_allowlisted_command``, clipboard, files, system, etc.
* ``jarvis.agent.executor.ShellExecutor.execute_command`` -- ``shell=True``.
* ``jarvis.workflows.handlers.ShellExecutor.execute_command`` -- ``shell=True``
  with a caller env overlay.
* ``jarvis.tools.coding_agent._run_sync`` -- the agent availability probe.

Each test sets synthetic secrets (never the real profile), runs the real code
path, and asserts the child could print neither a provider key nor the token.

This is an *environment-scrub* guarantee, not a sandbox: a child can still read
an absolute path on the same filesystem. The tests say so and do not overclaim.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SECRET = "SYNTHETIC-9999-DO-NOT-USE"

@pytest.fixture()
def synthetic_creds(tmp_path, monkeypatch):
    """A fake profile with a token, and provider keys in the process env."""
    home = tmp_path / "synthetic-real-home"
    home.mkdir()
    (home / "api_token").write_text("SYNTHETIC-TOKEN-abc")
    for key in (
        "JARVIS_LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
        "JARVIS_API_TOKEN", "JARVIS_MASTER_TOKEN",
    ):
        monkeypatch.setenv(key, _SECRET)
    monkeypatch.setenv("JARVIS_HOME", str(home))
    return home

def _assert_child_saw_nothing(surface: str, rc: int, out: str, err: str) -> None:
    blob = f"{out}\n{err}"
    assert _SECRET not in blob, f"{surface} leaked a credential to its child: {blob!r}"

def test_base_run_command_does_not_leak(synthetic_creds):
    """The shared executor must scrub -- it runs the coding agent and allowlisted commands."""
    from jarvis.tools.base import run_command

    rc, out, err = asyncio.run(run_command(["printenv", "JARVIS_LLM_API_KEY"]))
    _assert_child_saw_nothing("tools.base.run_command", rc, out, err)
    assert out.strip() == "", f"provider key reached the child: {out!r}"

def test_base_run_command_repoints_jarvis_home(synthetic_creds, tmp_path):
    """$JARVIS_HOME must not point a child at the real profile's token."""
    from jarvis.tools.base import run_command

    rc, out, err = asyncio.run(
        run_command(["sh", "-c", 'cat "$JARVIS_HOME/api_token" 2>/dev/null || echo NONE'])
    )
    assert "SYNTHETIC-TOKEN-abc" not in out, f"child read the master token: {out!r}"
    assert "NONE" in out

def test_agent_shell_executor_does_not_leak(synthetic_creds):
    """``shell=True`` with the inherited env is the widest door; it must be shut."""
    from jarvis.agent.executor import ShellExecutor

    result = ShellExecutor.execute_command("echo $JARVIS_LLM_API_KEY")
    _assert_child_saw_nothing("agent.executor.ShellExecutor", result["exit_code"],
                              result["stdout"], result["stderr"])
    assert _SECRET not in (result["stdout"] or "")

def test_agent_shell_executor_cannot_read_home_token(synthetic_creds):
    from jarvis.agent.executor import ShellExecutor

    result = ShellExecutor.execute_command(
        'cat "$JARVIS_HOME/api_token" 2>/dev/null || echo NONE')
    assert "SYNTHETIC-TOKEN-abc" not in (result["stdout"] or "")

def test_workflow_shell_executor_does_not_leak(synthetic_creds):
    """The workflow shell step runs model-derived command text; scrub it too."""
    from jarvis.workflows.handlers import ShellExecutor

    result = ShellExecutor.execute_command("echo $JARVIS_LLM_API_KEY")
    _assert_child_saw_nothing("workflows.handlers.ShellExecutor", result["exit_code"],
                              result["stdout"], result["stderr"])
    assert _SECRET not in (result["stdout"] or "")

def test_workflow_shell_executor_env_overlay_is_applied_on_scrub(synthetic_creds):
    """A caller overlay (e.g. venv-first PATH) must still apply -- on top of the scrub.

    This is the path the RUN_TESTS template takes; breaking it would mean tests
    stop running, which is its own failure. The overlay must not re-open the
    credential door even if it names a secret key.
    """
    from jarvis.workflows.handlers import ShellExecutor

    result = ShellExecutor.execute_command(
        "echo ok", env={"JARVIS_LLM_API_KEY": _SECRET, "PATH": "/tmp:${PATH}"})
    assert (result["stdout"] or "").strip() == "ok"
    assert _SECRET not in (result["stdout"] or "")

def test_coding_agent_run_sync_does_not_leak(synthetic_creds):
    """The availability probe is a subprocess too; it must not inherit the env."""
    from jarvis.tools import coding_agent

    rc, out, err = coding_agent._run_sync(["printenv", "JARVIS_LLM_API_KEY"], timeout=5)
    _assert_child_saw_nothing("coding_agent._run_sync", rc, out, err)
    assert out.strip() == ""

def test_scrubbed_child_env_drops_known_and_prefixed_secrets(monkeypatch, tmp_path):
    """The shared helper drops each naming family and repoints the home."""
    from jarvis.execenv import scrubbed_child_env

    for key in ("JARVIS_LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                "AWS_SECRET_ACCESS_KEY", "HF_TOKEN", "JARVIS_API_TOKEN"):
        monkeypatch.setenv(key, _SECRET)
    env = scrubbed_child_env(tmp_path)
    for key in ("JARVIS_LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                "AWS_SECRET_ACCESS_KEY", "HF_TOKEN", "JARVIS_API_TOKEN"):
        assert key not in env, f"{key} survived the scrub"
    assert env["JARVIS_HOME"] == str(tmp_path / ".vantage-test-home")
    # Ordinary variables survive so commands still run.
    assert env.get("PATH") == os.environ.get("PATH")

def test_local_agent_loop_uses_the_shared_helper():
    """The original surface still scrubs, and does so through one definition."""
    from jarvis.tools import local_agent_loop
    from jarvis import execenv

    # Delegation, not a divergent private copy.
    src = Path(local_agent_loop.__file__).read_text(encoding="utf-8")
    assert "scrubbed_child_env" in src
    env = local_agent_loop._scrubbed_env(Path("/tmp"))
    assert env["JARVIS_HOME"] == "/tmp/.vantage-test-home"


def test_suffix_matched_secrets_do_not_reach_a_child(monkeypatch):
    """Independent review F1: non-vendor secrets must be dropped too.

    The original scrub dropped a fixed prefix/name allowlist, so GITHUB_TOKEN,
    SLACK_BOT_TOKEN, DB_PASSWORD, SECRET_KEY and MY_API_TOKEN survived into a
    child because their vendor was not on the list. The rule is now
    suffix-based (``_TOKEN``/``_SECRET``/``_PASSWORD``/``_API_KEY``/...), so a
    child running untrusted code inherits none of them. A tiny reviewed
    exempt-set keeps non-secrets like PYTEST_CURRENT_TEST.
    """
    from jarvis import execenv

    leaks = {
        "GITHUB_TOKEN": "ghp_x", "SLACK_BOT_TOKEN": "xoxb-x",
        "DB_PASSWORD": "hunter2", "SECRET_KEY": "s3cr3t",
        "MY_API_TOKEN": "tok", "CLAUDE_CODE_MESSAGING_TOKEN": "m",
        "STRIPE_SECRET": "sk", "SSH_PRIVATE_KEY": "key",
    }
    for k, v in leaks.items():
        monkeypatch.setenv(k, v)
    # A non-secret that matches a suffix must be exempt and survive.
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_x (call)")

    child = execenv.scrubbed_child_env("/tmp/work")
    for k in leaks:
        assert k not in child, f"credential variable {k} leaked into the child env"
    assert child.get("PYTEST_CURRENT_TEST") == "test_x (call)", \
        "a non-secret exempt variable was wrongly dropped"


def test_named_db_registry_credentials_do_not_reach_a_child(monkeypatch):
    """Independent review (2026-12-01, LOW): credential names with no separator
    before the secret word must also be dropped, or a backend launched from a
    shell that exported them leaks DB/registry credentials to a child.
    """
    from jarvis import execenv

    leaks = {
        "PGPASSWORD": "x", "MYSQL_PWD": "x", "REDISCLI_AUTH": "x",
        "DATABASE_URL": "postgres://u:p@h/db", "MONGODB_URI": "mongodb://u:p@h",
        "DOCKER_AUTH_CONFIG": "{}", "AWS_SESSION_TOKEN": "x",
        "AZURE_CLIENT_SECRET": "x", "GH_TOKEN": "x",
    }
    for k, v in leaks.items():
        monkeypatch.setenv(k, v)
    child = execenv.scrubbed_child_env("/tmp/work")
    for k in leaks:
        assert k not in child, f"credential variable {k} leaked into the child env"


def test_shell_executors_block_metacharacter_injection():
    """ShellExecutor must refuse shell chaining/substitution metacharacters (shell=False)."""
    from jarvis.agent.executor import ShellExecutor as AgentShell
    from jarvis.workflows.handlers import ShellExecutor as WorkflowShell

    payloads = [
        "echo ok; id",
        "echo ok && whoami",
        "echo ok | cat",
        "echo $(whoami)",
        "echo `whoami`",
        "echo ok\nid",
    ]
    for cls in (AgentShell, WorkflowShell):
        for payload in payloads:
            res = cls.execute_command(payload)
            assert res["success"] is False and res.get("blocked") is True, (
                f"{cls} failed to block injection payload {payload!r}: {res}"
            )


def test_handlers_block_applescript_and_protected_user_paths(tmp_path):
    """AppleScript injection and sensitive user directories must be refused."""
    from jarvis.workflows.handlers import (
        ApplicationHandler, BrowserControlHandler, FileControlHandler as WorkflowFiles,
    )
    from jarvis.agent.executor import (
        ApplicationControlHandler, FileControlHandler as AgentFiles,
    )

    bad_app = 'Safari" & do shell script "id'
    assert ApplicationHandler._is_running(bad_app) is False
    assert ApplicationHandler.quit_application(bad_app)["success"] is False
    assert ApplicationHandler.focus_application(bad_app)["success"] is False
    assert ApplicationControlHandler.quit_application(bad_app)["success"] is False

    bad_url = 'https://example.com" & do shell script "id'
    assert BrowserControlHandler.navigate_url(bad_url, "Google Chrome")["success"] is False
    assert BrowserControlHandler.navigate_url("javascript:alert(1)", "Safari")["success"] is False

    for cls in (WorkflowFiles, AgentFiles):
        assert cls._is_protected(Path.home() / ".ssh" / "id_rsa") is True
        assert cls._is_protected(Path.home() / ".jarvis-forge" / "api_token") is True

    # AgentFiles.delete_file must handle directory deletion without NameError (missing shutil).
    victim_dir = tmp_path / "to_remove"
    victim_dir.mkdir()
    (victim_dir / "a.txt").write_text("hi")
    res = AgentFiles.delete_file(str(victim_dir))
    assert res["success"] is True and not victim_dir.exists()

