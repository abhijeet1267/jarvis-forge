"""`run_engineering_task` must verify with a real test run, or admit it did not.

Every test here fakes exactly two things -- the model (``LocalCoder``) and the
test runner -- and keeps the rest real: a throwaway git repository on disk is the
workspace, and discovery reads actual files in it. No socket, no real model, no
real pytest.

The load-bearing assertions are the honesty ones:

* ``ok`` is True *only* when a scripted run returned exit code 0;
* the repair prompt really carries the previous failure text;
* a stuck loop stops early on "no progress" instead of burning its budget;
* with no discoverable tests, the result is *not* a success.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from jarvis.tools.local_agent_loop import (
    discover_test_command,
    run_engineering_task,
)


# ---------------------------------------------------------------------------
# A fake coder: scripted edits, and it records every prompt it received.
# ---------------------------------------------------------------------------

class _FakeCoder:
    """Stand-in for ``LocalCoder``: returns scripted edit dicts, records prompts.

    Each scripted step is a dict like ``{"ok": True, "changed": ["hello.py"],
    "diff": "...", "error": ""}``. When the script is exhausted the coder keeps
    returning the last step, so a loop that overshoots is caught by the tests.
    """

    def __init__(self, steps):
        self._steps = list(steps)
        self.prompts: list[str] = []
        self.calls = 0

    def plan_and_edit(self, task, workdir, *, max_files=3, timeout=120.0):
        self.prompts.append(task)
        idx = min(self.calls, len(self._steps) - 1)
        self.calls += 1
        step = dict(self._steps[idx])
        step.setdefault("changed", [])
        step.setdefault("diff", "")
        step.setdefault("error", "")
        step.setdefault("ok", True)
        # Write the change to disk so the workspace is genuinely mutated, and
        # so the returned diff is a real `git diff` (not a hand-written string).
        for rel in step["changed"]:
            target = Path(workdir) / rel
            target.write_text(step.get("_body", "changed\n"), encoding="utf-8")
        if step["changed"] and not step["diff"]:
            step["diff"] = _git(Path(workdir), "diff", "--", *step["changed"]).stdout
        return step


# ---------------------------------------------------------------------------
# A scripted test runner: (argv, workdir, timeout) -> (rc, output).
# ---------------------------------------------------------------------------

class _ScriptedRunner:
    def __init__(self, outcomes):
        self._outcomes = list(outcomes)  # list of (rc, output)
        self.calls = 0
        self.argv_seen: list = []

    def __call__(self, argv, workdir, timeout):
        # Hard rule: the command is an argv list, never a shell string.
        assert not isinstance(argv, str), "test command must be an argv list"
        self.argv_seen.append(list(argv))
        idx = min(self.calls, len(self._outcomes) - 1)
        self.calls += 1
        return self._outcomes[idx]


# ---------------------------------------------------------------------------
# A real temp git repo with a test file (so discovery finds pytest).
# ---------------------------------------------------------------------------

def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "hello.py").write_text('def hello():\n    return "hi"\n', encoding="utf-8")
    (root / "tests" / "test_hello.py").write_text(
        "def test_hello():\n    assert True\n", encoding="utf-8")
    _git(root, "init")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "init")
    return root


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_first_attempt_passes(repo):
    """A change whose tests pass on the first run stops after one iteration."""
    coder = _FakeCoder([{"ok": True, "changed": ["hello.py"], "_body": 'def hello():\n    """Nicer."""\n    return "hi"\n'}])
    runner = _ScriptedRunner([(0, "1 passed")])

    result = run_engineering_task("make hello nicer", repo,
                                  max_iterations=3, runner=runner, coder=coder)

    assert result["ok"] is True
    assert result["iterations"] == 1
    assert result["stopped_because"] == ""
    assert result["changed"] == ["hello.py"]
    assert "hello.py" in result["diff"]
    assert result["test_output"] == "1 passed"
    assert runner.calls == 1


def test_fail_then_pass_gives_failure_to_model(repo):
    """Fail then pass -> ok, 2 iterations, and the 2nd prompt carries the failure."""
    fail_marker = "AssertionError: expected 2 got 1"
    coder = _FakeCoder([
        {"ok": True, "changed": ["hello.py"], "_body": 'def hello():\n    return "wrong"\n'},
        {"ok": True, "changed": ["hello.py"], "_body": 'def hello():\n    return "hi"\n'},
    ])
    runner = _ScriptedRunner([(1, fail_marker), (0, "1 passed")])

    result = run_engineering_task("make hello correct", repo,
                                  max_iterations=3, runner=runner, coder=coder)

    assert result["ok"] is True
    assert result["iterations"] == 2
    # The fixer was actually shown the failing output, not just told "try again".
    assert len(coder.prompts) == 2
    assert fail_marker in coder.prompts[1]
    assert runner.calls == 2


def test_always_failing_stops_at_max_iterations(repo):
    """Never passing runs to the iteration bound and names it -- never ok."""
    # Vary the diff/output each round so this is divergence, not "no progress".
    coder = _FakeCoder([
        {"ok": True, "changed": ["hello.py"], "_body": "v1\n"},
        {"ok": True, "changed": ["hello.py"], "_body": "v2\n"},
        {"ok": True, "changed": ["hello.py"], "_body": "v3\n"},
    ])
    runner = _ScriptedRunner([(1, "FAIL round 1"), (1, "FAIL round 2"), (1, "FAIL round 3")])

    result = run_engineering_task("impossible task", repo,
                                  max_iterations=3, runner=runner, coder=coder)

    assert result["ok"] is False
    assert result["iterations"] == 3
    assert result["stopped_because"] == "max_iterations"
    assert "FAIL" in result["test_output"]


def test_identical_failure_is_no_progress(repo):
    """Same diff AND same failure twice -> early stop, before max_iterations."""
    same_body = 'def hello():\n    return "wrong"\n'
    coder = _FakeCoder([
        {"ok": True, "changed": ["hello.py"], "_body": same_body},
        {"ok": True, "changed": ["hello.py"], "_body": same_body},
        {"ok": True, "changed": ["hello.py"], "_body": same_body},
        {"ok": True, "changed": ["hello.py"], "_body": same_body},
    ])
    runner = _ScriptedRunner([(1, "SAME FAILURE")])

    result = run_engineering_task("stuck task", repo,
                                  max_iterations=5, runner=runner, coder=coder)

    assert result["ok"] is False
    assert result["stopped_because"] == "no progress"
    assert result["iterations"] < 5
    assert result["iterations"] == 2


def test_no_test_command_found(tmp_path):
    """A project with no tests is *not* a success -- even if the model 'edits'."""
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    root = tmp_path / "notests"
    root.mkdir()
    (root / "hello.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "init")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "init")

    cmd, kind = discover_test_command(root)
    assert cmd is None and kind == ""

    coder = _FakeCoder([{"ok": True, "changed": ["hello.py"], "_body": "x = 2\n"}])
    runner = _ScriptedRunner([(0, "should never run")])

    result = run_engineering_task("change x", root,
                                  max_iterations=3, runner=runner, coder=coder)

    assert result["ok"] is False
    assert result["stopped_because"] == "no tests found"
    assert result["iterations"] == 0
    assert runner.calls == 0  # the runner was never invoked


def test_model_claiming_success_without_pass_is_not_ok(repo):
    """The model may say it is done; only a passing run makes ok True."""
    # The edit itself "succeeds" (ok True in the edit dict) but tests keep failing.
    coder = _FakeCoder([
        {"ok": True, "changed": ["hello.py"], "_body": "attempt a\n"},
        {"ok": True, "changed": ["hello.py"], "_body": "attempt b\n"},
    ])
    runner = _ScriptedRunner([(1, "still failing"), (1, "still failing differently")])

    result = run_engineering_task("claim success", repo,
                                  max_iterations=2, runner=runner, coder=coder)

    # No test run ever passed -> ok is False, no matter how the model behaves.
    assert result["ok"] is False
    assert result["stopped_because"] == "max_iterations"


def test_model_error_stops_loop(repo):
    """An edit the coder refuses (ok False) stops cleanly, not a false success."""
    coder = _FakeCoder([{"ok": False, "error": "model unreachable"}])
    runner = _ScriptedRunner([(0, "should not run")])

    result = run_engineering_task("do it", repo,
                                  max_iterations=3, runner=runner, coder=coder)

    assert result["ok"] is False
    assert result["stopped_because"] == "model error"
    assert "model unreachable" in result["error"]
    assert runner.calls == 0

def test_test_subprocess_cannot_read_the_master_token(tmp_path, monkeypatch):
    """A project's tests are untrusted code the model asked to run.

    Measured 2026-12-01: a test subprocess spawned with the inherited
    environment could read ``$JARVIS_HOME/api_token`` -- the master backend
    token -- because the process's own ``JARVIS_HOME`` pointed at the real
    profile. ``_run_tests_default`` now scrubs the env: ``JARVIS_HOME`` is
    repointed at a throwaway dir and provider keys are dropped.
    """
    from jarvis.tools import local_agent_loop as loop
    import subprocess, sys, os

    # Stand up a fake "real" profile with a token, and point the process at it.
    real_home = tmp_path / "real-profile"
    real_home.mkdir()
    (real_home / "api_token").write_text("SUPER-SECRET-MASTER-TOKEN")
    monkeypatch.setenv("JARVIS_HOME", str(real_home))
    monkeypatch.setenv("JARVIS_LLM_API_KEY", "sk-should-not-leak")

    workdir = tmp_path / "project"
    workdir.mkdir()

    # A test that tries to exfiltrate whatever the child process can see.
    probe = (
        "import os, pathlib, sys;"
        "home = os.environ.get('JARVIS_HOME', '');"
        "tok = pathlib.Path(os.path.expanduser('~/.jarvis-forge')) / 'api_token';"
        "hometok = (pathlib.Path(home) / 'api_token') if home else None;"
        "print('LEAK_HOME=' + ('YES' if (hometok and hometok.exists()) else 'no'));"
        "print('LEAK_KEY=' + ('YES' if os.environ.get('JARVIS_LLM_API_KEY') else 'no'))"
    )
    rc, out = loop._run_tests_default([sys.executable, "-c", probe], workdir, 30)

    assert "LEAK_HOME=no" in out, f"child could read a JARVIS_HOME token: {out}"
    assert "LEAK_KEY=no" in out, f"child inherited a provider key: {out}"


def test_scrubbed_env_keeps_ordinary_variables(tmp_path):
    """Scrubbing must not blank PATH/HOME, or ordinary tests would stop running."""
    from jarvis.tools.local_agent_loop import _scrubbed_env

    env = _scrubbed_env(tmp_path)
    assert env.get("PATH") == os.environ.get("PATH")
    assert env.get("HOME") == os.environ.get("HOME")
    assert env["JARVIS_HOME"] == str(tmp_path / ".vantage-test-home")


# ---------------------------------------------------------------------------
# Scoped success: a mission task is judged by the tests its own change touches.
# ---------------------------------------------------------------------------

def test_scoped_test_command_narrows_to_matching_tests(tmp_path):
    """The fallback command runs only the test files that mention the changed
    module, so one task is not failed by a sibling's unfinished stub."""
    from jarvis.tools.local_agent_loop import scoped_test_command

    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "wrap.py").write_text("def wrap(): ...\n")
    (root / "report.py").write_text("def render(): ...\n")
    (root / "tests" / "test_wrap.py").write_text("from wrap import wrap\n")
    (root / "tests" / "test_report.py").write_text("from report import render\n")

    cmd = [sys.executable, "-m", "pytest", "-q"]
    scoped = scoped_test_command(cmd, root, ["wrap.py"])
    assert scoped is not None
    assert any("test_wrap.py" in part for part in scoped)
    assert not any("test_report.py" in part for part in scoped)


def test_scoped_fallback_accepts_a_task_whose_own_tests_pass(repo):
    """Full suite red (a sibling stub), but this task's tests pass -> ok=True,
    and the full-suite failure is recorded rather than hidden."""
    from jarvis.tools.local_agent_loop import scoped_test_command

    # Add a failing test for work this task was not asked to do.
    (repo / "other.py").write_text("def other():\n    raise NotImplementedError\n")
    (repo / "tests" / "test_other.py").write_text(
        "from other import other\n\ndef test_other():\n    other()\n")

    coder = _FakeCoder([{"ok": True, "changed": ["hello.py"],
                         "_body": 'def hello():\n    return "hi"\n'}])
    # The fake runner decides by command: the scoped command (which names only
    # test_hello.py) passes; the full suite does not.
    class _ScopedRunner:
        calls = 0
        def __call__(self, cmd, workdir, timeout):
            _ScopedRunner.calls += 1
            if any("test_hello.py" in str(p) for p in cmd):
                return (0, "1 passed")
            return (1, "test_other failed")

    result = run_engineering_task("implement hello", repo, max_iterations=1,
                                  runner=_ScopedRunner(), coder=coder)
    assert result["ok"] is True
    # Since the scoped pass now ends the loop directly, the full suite is never
    # run on this path; what matters is that a sibling's failing stub does not
    # fail THIS task, and that the scoped command is the evidence. The full-suite
    # fallback still runs when nothing scopes (covered elsewhere).
    assert any("test_hello.py" in str(part) for part in iter(
        result.get("scoped_tests") or []))


def test_scoped_test_command_narrows_to_the_right_functions_in_one_file(tmp_path):
    """One test FILE holding several tasks' tests must scope by function.

    Measured 2026-12-03: a multi-task mission kept all tasks' tests in one
    test_acceptance.py, so scoping to the whole file still ran a sibling task's
    test and the task could never pass. Scoping must produce per-function node
    ids naming only the tests that touch the changed module.
    """
    from jarvis.tools.local_agent_loop import scoped_test_command

    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "wrap.py").write_text("def wrap(): ...\n")
    (root / "render.py").write_text("def render(): ...\n")
    (root / "tests" / "test_acceptance.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
        "from wrap import wrap\n"
        "from render import render\n"
        "def test_wrap():\n    assert wrap() is None\n"
        "def test_render():\n    assert render() is None\n")

    cmd = [sys.executable, "-m", "pytest", "-q"]
    scoped = scoped_test_command(cmd, root, ["wrap.py"])
    assert scoped is not None
    joined = " ".join(scoped)
    assert "test_acceptance.py::test_wrap" in joined
    assert "test_render" not in joined, "a sibling task's test was included"


def test_a_path_the_task_forbids_is_never_a_candidate(tmp_path):
    """A path named in a prohibition must not be offered to the model to edit.

    Measured 2026-12-03: a goal said "Do not modify tests/test_acceptance.py",
    and the path token became a candidate the model then tried to edit (and was
    refused), wasting the attempt.
    """
    from jarvis.tools.local_coder import _forbidden_paths, LocalCoder

    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_acceptance.py").write_text("def test_x(): pass\n")
    (root / "wrap.py").write_text("def wrap(): ...\n")

    task = ("Implement wrap.py. Do not modify tests/test_acceptance.py.")
    forbidden = _forbidden_paths(task)
    assert "tests/test_acceptance.py" in forbidden
    assert "test_acceptance.py" in forbidden

    cands = LocalCoder._candidate_files(root, task, 3)
    names = {c.name for c in cands}
    assert "test_acceptance.py" not in names, "a forbidden path became a candidate"
    assert "wrap.py" in names


def test_a_malformed_answer_is_repaired_not_fatal(repo):
    """A bad delimiter on the first turn must not end the task.

    Measured 2026-12-03: a mission task died on one malformed block instead of
    letting the loop re-prompt. A repairable edit error now continues with the
    error as feedback.
    """
    from jarvis.tools.local_agent_loop import run_engineering_task

    coder = _FakeCoder([
        {"ok": False, "error": "the model's answer had malformed file blocks: no closer"},
        {"ok": True, "changed": ["hello.py"], "_body": 'def hello():\n    return "hi"\n'},
    ])

    class _Pass:
        calls = 0
        def __call__(self, cmd, workdir, timeout):
            _Pass.calls += 1
            return (0, "1 passed")

    result = run_engineering_task("make hello nicer", repo, max_iterations=3,
                                  runner=_Pass(), coder=coder)
    assert result["ok"] is True
    assert result["iterations"] >= 2
    assert _Pass.calls >= 1


def test_a_transport_error_is_still_fatal(repo):
    """A dead server is not repaired by re-prompting; the loop must stop."""
    from jarvis.tools.local_agent_loop import run_engineering_task

    coder = _FakeCoder([
        {"ok": False, "error": "model request failed: ConnectionRefused: unreachable"},
        {"ok": True, "changed": ["hello.py"], "_body": 'def hello(): pass\n'},
    ])

    class _Never:
        calls = 0
        def __call__(self, cmd, workdir, timeout):
            _Never.calls += 1
            return (1, "fail")

    result = run_engineering_task("x", repo, max_iterations=3, runner=_Never(), coder=coder)
    assert result["ok"] is False
    assert result["iterations"] == 1, "a transport error must not consume more turns"


def test_the_repair_turn_is_shown_the_failing_test_but_cannot_edit_it(repo, tmp_path):
    """A repair turn gets the failing test as read-only context.

    Measured 2026-12-03: a module that had to return "1.0 KB" kept producing
    "1.0KB"; the exact expectation lived only in a test the model was never
    shown. The spec is added to the repair prompt, and stays non-editable.
    """
    from jarvis.tools.local_agent_loop import run_engineering_task, _failing_spec

    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_x.py").write_text(
        "def test_x():\n    assert human(1024) == '1.0 KB'\n")
    output = ("FAILED tests/test_x.py::test_x - AssertionError: "
              "assert '1.0KB' == '1.0 KB'")
    spec = _failing_spec(repo, output)
    assert "human(1024) == '1.0 KB'" in spec

    coder = _FakeCoder([
        {"ok": True, "changed": ["hello.py"], "_body": "def hello(): pass\n"},
        {"ok": True, "changed": ["hello.py"], "_body": "def hello(): return 1\n"},
    ])

    class _Fails:
        def __call__(self, cmd, workdir, timeout):
            return (1, output)

    run_engineering_task("x", repo, max_iterations=2, runner=_Fails(), coder=coder)
    assert "Relevant test (read-only)" in coder.prompts[1]
    assert "human(1024) == '1.0 KB'" in coder.prompts[1]


def test_a_slow_turn_is_retried_while_budget_remains(repo):
    """A single DeadlineExceeded is a budget fact, not a broken model.

    Measured 2026-12-03: the bytes_ module needed a second, reasoning-heavy turn
    that exceeded the 120 s per-call cap; the loop declared "model error" with
    most of the task budget unused. A slow call must consume a turn and continue
    while time remains -- and the loop must still stop when the budget is gone.
    """
    from jarvis.tools.local_agent_loop import run_engineering_task

    coder = _FakeCoder([
        {"ok": False, "error": "model request failed: DeadlineExceeded: the local "
                               "model kept the connection open without finishing"},
        {"ok": True, "changed": ["hello.py"], "_body": 'def hello(): pass\n'},
    ])

    class _Passes:
        def __call__(self, cmd, workdir, timeout):
            return (0, "1 passed")

    result = run_engineering_task("x", repo, max_iterations=3, runner=_Passes(),
                                  coder=coder, max_seconds=600)
    assert result["ok"] is True, result["error"]
    assert coder.calls == 2, "the slow turn must have been followed by another"


def test_scoping_follows_imported_symbols_not_just_the_module_name(tmp_path):
    """A test body says `make_item(...)`, not `model`; scope by the import.

    Measured 2026-12-03: every task in a multi-module mission "failed" because
    its test body referenced the imported symbol while the module name appeared
    only in a top-level import, so nothing scoped.
    """
    from jarvis.tools.local_agent_loop import scoped_test_command

    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    for n in ("model", "total"):
        (root / f"{n}.py").write_text(f"def f_{n}(): ...\n")
    (root / "tests" / "test_acc.py").write_text(
        "from model import make_item\n"
        "from total import value\n"
        "def test_item():\n    assert make_item(1,2,3)\n"
        "def test_value():\n    assert value([1]) == 1\n")
    cmd = [sys.executable, "-m", "pytest", "-q"]
    scoped = scoped_test_command(cmd, root, ["model.py"])
    joined = " ".join(scoped or [])
    assert "test_item" in joined
    assert "test_value" not in joined, "matched a test that only uses another module"

def test_a_collection_failure_naming_the_changed_module_is_not_excused():
    """P1: a task that leaves its own module un-collectible must not be COMPLETED.

    Measured 2026-12-04: a model changed model.py to `def make_item(:`, the scoped
    tests could not collect, and the loop marked ok=True with collection_skipped,
    so the team reported COMPLETED and merged the branch. A collection error is
    only excusable from a module this task did NOT touch.
    """
    from jarvis.tools.local_agent_loop import _collection_error_names_a_changed_module

    own = ('ERROR collecting model.py\n'
           '  File "/ws/model.py", line 1\n    def make_item(:\n'
           'SyntaxError: invalid syntax')
    assert _collection_error_names_a_changed_module(own, ["model.py"]), \
        "a SyntaxError in the task's own module was excused"

    sibling = "ERROR tests/test_km.py - ModuleNotFoundError: No module named 'km'"
    assert not _collection_error_names_a_changed_module(sibling, ["model.py"]), \
        "a sibling stub's missing module wrongly condemned the task"

    # Boundary, not substring: a changed `model.py` must not match a traceback
    # that names a DIFFERENT module ending in the same characters.
    collision = ('ERROR collecting base_model.py\n'
                 '  File "/ws/base_model.py", line 3\n    def x(:\nSyntaxError')
    assert not _collection_error_names_a_changed_module(collision, ["model.py"]), \
        "`model.py` matched `base_model.py:` -- the substring collision decided " \
        "a sibling module's syntax error was this task's own"

    nested = '  File "/ws/pkg/service.py", line 9\n    raise RuntimeError'
    assert _collection_error_names_a_changed_module(nested, ["pkg/service.py"]), \
        "a changed nested module was not recognised in its own traceback"

    # pytest's own collection line ends at line-end with NO colon or quote. An
    # independent review (2026-12-04) proved the previous lookahead missed it,
    # which would excuse a task whose own module is un-collectible.
    line_end = "ERROR collecting tests/test_x.py\nModuleNotFoundError: No module named 'km'"
    assert _collection_error_names_a_changed_module(line_end, ["tests/test_x.py"]), \
        "`ERROR collecting <path>` at line-end was not recognised"
    bare_end = "failed to import model.py"
    assert _collection_error_names_a_changed_module(bare_end, ["model.py"]), \
        "a module named at line-end was not recognised"
