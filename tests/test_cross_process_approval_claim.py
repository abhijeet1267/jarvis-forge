"""Two OS processes approving one confirmation must execute it once.

This is the case neither a thread nor a coroutine test can cover. A thread and
a coroutine share one interpreter, one SQLite connection and one in-process
lock, so anything they prove about `_CONFIRM_EXECUTION_LOCK` or a shared
connection says nothing about the deployment this project actually ships: the
macOS app's backend and a CLI, or two app instances pointed at one profile,
are separate processes on one database file.

The defect this pins, measured 2026-11-30:

* `resolve()` claimed the row conditionally (`WHERE state = 'pending'`), so
  exactly one process won `rowcount == 1`.
* But it returned `self.get_confirmation(...)` to the loser -- a record whose
  state is the *winner's* `approved`. Both processes therefore observed
  `STATE=approved`; only one had actually settled it.
* A caller that decides on `state` alone executes on both.

The fix is that `resolve()` reports `claimed`, and the orchestrator refuses to
execute without it. These tests spawn real subprocesses against one temporary
profile, so a regression shows up as a second execution, not as a passing
in-process test.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

#: The child that mints one confirmation and prints its id.
_SEED = r"""
import sys, json
sys.path.insert(0, sys.argv[1])
from jarvis.core.orchestrator import JarvisCore
from jarvis.core.models import PlannedAction, PolicyDecision
core = JarvisCore()
result = core.policy.evaluate(PlannedAction(
    tool="run_coding_agent",
    params={"prompt": "cross-process claim probe"},
    device="laptop_main",
))
assert result.decision is PolicyDecision.CONFIRM, result.reason
print(result.confirmation_id)
"""

#: The child that resolves one confirmation and reports what it can act on.
_RESOLVE = r"""
import sys, json
sys.path.insert(0, sys.argv[1])
from jarvis.core.orchestrator import JarvisCore
core = JarvisCore()
rec = core.policy.resolve(sys.argv[2], True, approver_session="s",
                          approver_surface="dashboard") or {}
print(json.dumps({"state": rec.get("state"), "claimed": rec.get("claimed")}))
"""


@pytest.fixture()
def profile(tmp_path):
    home = tmp_path / "profile"
    home.mkdir()
    return home


def _run(home: pathlib.Path, code: str, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["JARVIS_HOME"] = str(home)
    env["PYTHONPATH"] = str(REPO_ROOT)
    return subprocess.run(
        [sys.executable, "-c", code, str(REPO_ROOT), *args],
        capture_output=True, text=True, timeout=180, env=env, cwd=str(REPO_ROOT),
    )


def _mint(home: pathlib.Path) -> str:
    done = _run(home, _SEED)
    assert done.returncode == 0, done.stderr[-2000:]
    cid = done.stdout.strip().splitlines()[-1].strip()
    assert cid.startswith("CONF-"), f"no confirmation id in: {done.stdout!r}"
    return cid


def test_exactly_one_of_two_processes_may_act_on_a_confirmation(profile):
    """The property that makes the claim safe across processes."""
    cid = _mint(profile)

    # Launch both as close together as the OS allows, both resolving the SAME
    # confirmation. Whichever reaches the UPDATE first wins; the other must be
    # told it did not.
    procs = [subprocess.Popen(
        [sys.executable, "-c", _RESOLVE, str(REPO_ROOT), cid],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env={**os.environ, "JARVIS_HOME": str(profile),
             "PYTHONPATH": str(REPO_ROOT)},
        cwd=str(REPO_ROOT),
    ) for _ in range(2)]
    outs = [p.communicate(timeout=180) for p in procs]

    results = []
    for p, (out, err) in zip(procs, outs):
        assert p.returncode == 0, err[-2000:]
        results.append(json.loads(out.strip().splitlines()[-1]))

    winners = [r for r in results if r.get("claimed") is True]
    losers = [r for r in results if r.get("claimed") is not True]

    assert len(winners) == 1, (
        f"exactly one process must be allowed to act; got {results}")
    assert len(losers) == 1, f"exactly one process must be refused; got {results}"
    # The loser still SEES approved -- that is the winner's result, and it is
    # exactly why `claimed` has to exist and be consulted.
    assert losers[0]["state"] == "approved", (
        "the loser should observe the settled state (this is what made the old "
        f"code execute twice), got {losers[0]!r}")
    assert losers[0]["claimed"] is False


def test_a_second_resolve_is_not_claimed_even_when_it_runs_later(profile):
    """No race needed: re-resolving a settled confirmation settles nothing."""
    cid = _mint(profile)
    first = _run(profile, _RESOLVE, cid)
    assert first.returncode == 0, first.stderr[-2000:]
    first_result = json.loads(first.stdout.strip().splitlines()[-1])
    assert first_result == {"state": "approved", "claimed": True}, first_result

    second = _run(profile, _RESOLVE, cid)
    assert second.returncode == 0, second.stderr[-2000:]
    second_result = json.loads(second.stdout.strip().splitlines()[-1])
    assert second_result == {"state": "approved", "claimed": False}, second_result