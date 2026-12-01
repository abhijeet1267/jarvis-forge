"""The approval claim is arbitrated by SQLite, not by the in-process RLock.

Two things guard one confirmation, and they cover different scopes:

* ``jarvis/core/orchestrator.py`` ``_CONFIRM_EXECUTION_LOCK`` is a
  ``threading.RLock``. It serialises the read-check-``UPDATE`` window for
  callers *inside one interpreter*. It is process-local: a second OS process
  shares no memory with it, so two app instances / the backend and a CLI
  pointed at one profile are not covered by it at all.
* ``PermissionEngine.resolve`` (``jarvis/security/policy.py``) performs the
  claim itself with a conditional write:

      UPDATE confirmations
         SET state=?, resolved_at=?, approved_by_session=?, approved_surface=?
       WHERE confirmation_id=? AND state='pending'

  through ``Database.execute_rowcount`` (``jarvis/db/database.py``), and acts
  only on ``rowcount == 1``. SQLite serialises writers on the database file
  (WAL), so exactly one process can move a ``pending`` row. The rowcount -- not
  the RLock -- is the cross-process arbitration.

This test proves that second claim against REAL separate OS processes on one
shared profile, over repeated rounds, the way the shipped deployment actually
runs (macOS backend + a second instance, or a CLI, on one ``jarvis.db``). It
uses a temporary ``JARVIS_HOME``; it never touches a production profile.

If the SQLite claim were not genuinely cross-process safe, some round would
show two ``claimed=True`` (both winners) or zero (no one able to act). The test
counts winners and losers across all rounds and asserts exactly one of each per
round.
"""

from __future__ import annotations

import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import time

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

_ROUNDS = 10

#: The child that mints one confirmation and prints its id. It runs on its own
#: process/connection, then exits, so the racing children below start from a
#: clean shared database with no writer left holding the file.
_SEED = r"""
import sys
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

#: The racing child. It imports the application, spins on a "go" file until the
#: parent releases both children at once (so their read-then-``UPDATE`` windows
#: genuinely overlap), then resolves the SAME confirmation and reports whether
#: IT was the caller that moved the row.
_CHILD = r"""
import json, os, sys, time
sys.path.insert(0, sys.argv[1])
from jarvis.core.orchestrator import JarvisCore
core = JarvisCore()
go = sys.argv[3]
deadline = time.time() + 60
while not os.path.exists(go):
    if time.time() > deadline:
        print(json.dumps({"error": "go-file never appeared"}))
        sys.exit(3)
rec = core.policy.resolve(sys.argv[2], True, approver_session="s",
                          approver_surface="dashboard") or {}
print(json.dumps({"state": rec.get("state"), "claimed": rec.get("claimed")}))
"""


@pytest.fixture()
def profile(tmp_path):
    home = tmp_path / "profile"
    home.mkdir()
    return home


def _env(home: pathlib.Path) -> dict:
    env = dict(os.environ)
    env["JARVIS_HOME"] = str(home)
    env["PYTHONPATH"] = str(REPO_ROOT)
    return env


def _mint(home: pathlib.Path) -> str:
    done = subprocess.run(
        [sys.executable, "-c", _SEED, str(REPO_ROOT)],
        capture_output=True, text=True, timeout=180, env=_env(home),
        cwd=str(REPO_ROOT),
    )
    assert done.returncode == 0, done.stderr[-2000:]
    cid = done.stdout.strip().splitlines()[-1].strip()
    assert cid.startswith("CONF-"), f"no confirmation id in: {done.stdout!r}"
    return cid


def _race(home: pathlib.Path, cid: str) -> list[dict]:
    """Start two processes, release them together, return both results."""
    go = home / "GO"
    if go.exists():
        go.unlink()
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _CHILD, str(REPO_ROOT), cid, str(go)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=_env(home), cwd=str(REPO_ROOT),
        )
        for _ in range(2)
    ]
    # Give both children time to import and reach the spin loop, then release
    # them at the same instant.
    time.sleep(0.35)
    go.write_text("go")
    results = []
    for p in procs:
        out, err = p.communicate(timeout=180)
        assert p.returncode == 0, err[-2000:]
        results.append(json.loads(out.strip().splitlines()[-1]))
    go.unlink(missing_ok=True)
    return results


def test_exactly_one_of_two_processes_wins_each_round(profile):
    """Over 10 rounds, every round has exactly one winner and one loser."""
    total_wins = 0
    total_losses = 0
    for round_no in range(_ROUNDS):
        cid = _mint(profile)
        results = _race(profile, cid)

        winners = [r for r in results if r.get("claimed") is True]
        losers = [r for r in results if r.get("claimed") is not True]

        assert len(winners) == 1, (
            f"round {round_no}: exactly one process must be allowed to act; "
            f"got {results}")
        assert len(losers) == 1, (
            f"round {round_no}: exactly one process must be refused; "
            f"got {results}")
        # The loser still SEES the settled state (the winner's result). That is
        # precisely why `claimed` -- not `state` -- decides who may execute.
        assert losers[0]["state"] == "approved", losers[0]

        # Independently confirm on the shared file that the row settled exactly
        # once: one resolution timestamp, one approving session, state approved.
        conn = sqlite3.connect(str(profile / "jarvis.db"))
        try:
            row = conn.execute(
                "SELECT state, resolved_at, approved_by_session, approved_surface "
                "FROM confirmations WHERE confirmation_id = ?", (cid,),
            ).fetchone()
        finally:
            conn.close()
        assert row is not None, f"round {round_no}: confirmation vanished"
        state, resolved_at, approved_by_session, approved_surface = row
        assert state == "approved", (round_no, row)
        assert resolved_at, (round_no, row)
        assert approved_by_session == "s", (round_no, row)
        assert approved_surface == "dashboard", (round_no, row)

        total_wins += len(winners)
        total_losses += len(losers)

    # Aggregate: one winner and one loser per round, every round.
    assert total_wins == _ROUNDS, f"{total_wins}/{_ROUNDS} rounds had a winner"
    assert total_losses == _ROUNDS, f"{total_losses}/{_ROUNDS} rounds had a loser"
    print(f"WINNERS={total_wins} LOSERS={total_losses} ROUNDS={_ROUNDS}")
