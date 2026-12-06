"""Authorized recovery: a monitored goal may repair what a person named, and nothing else.

The gap this closes: `GoalStore` observed and recorded failure but carried no
recovery action at all. Monitoring existed; authorized recovery did not.

Two defects were measured while building it, and both are pinned here because
either alone makes the feature useless:

* A refused connection classified as UNKNOWN. UNKNOWN deliberately neither
  increments nor resets `consecutive_failures`, so a dead service was invisible
  forever and recovery could never trigger.
* A recovery command waited on the launched program's exit. A service daemon
  never exits, so every recovery blocked for its full 30s timeout and reported
  failure even when the service came up perfectly.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from jarvis.core.goalguard import (
    DEFAULT_MAX_RECOVERIES,
    GoalStore,
    attempt_recovery,
    run_due_recoveries,
)

# A server that answers 200 and never exits -- the shape a real service has, and
# the shape that exposed the blocking-executor defect.
_SERVICE = """
import http.server, socketserver, sys
PORT = int(sys.argv[1])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"healthy")
    def log_message(self, *a): pass
socketserver.TCPServer.allow_reuse_address = True
with socketserver.TCPServer(("127.0.0.1", PORT), H) as s:
    s.serve_forever()
"""

@pytest.fixture()
def service_script(tmp_path):
    path = tmp_path / "svc.py"
    path.write_text(_SERVICE)
    return path

@pytest.fixture()
def store(tmp_path):
    return GoalStore(tmp_path / "goals.json")

@pytest.fixture()
def running(service_script):
    """A live instance on a port picked by the OS, cleaned up afterwards."""
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    proc = subprocess.Popen([sys.executable, str(service_script), str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            import urllib.request
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1).read()
            break
        except Exception:
            time.sleep(0.05)
    else:
        proc.kill()
        pytest.fail("the disposable service never came up")

    yield proc, port
    proc.kill()
    proc.wait(timeout=5)
    subprocess.run(["pkill", "-f", str(service_script)], check=False)

# -- the negative controls, which matter most ------------------------------

def test_a_goal_with_no_recovery_never_acts(store):
    goal = store.add({"kind": "http", "target": "http://127.0.0.1:1/",
                      "interval_seconds": 30})

    result = attempt_recovery(goal)

    assert result["attempted"] is False
    assert "no recovery was authorized" in result["detail"]

def test_a_disabled_goal_does_not_recover(store):
    goal = store.add({
        "kind": "http", "target": "http://127.0.0.1:1/", "interval_seconds": 30,
        "recovery": {"kind": "start_command", "command": [sys.executable, "-c", "pass"]},
    })
    store.disable(goal.goal_id)

    result = attempt_recovery(store.get(goal.goal_id))

    assert result["attempted"] is False
    assert "disabled" in result["detail"]

def test_the_attempt_budget_is_bounded(store):
    goal = store.add({
        "kind": "http", "target": "http://127.0.0.1:1/", "interval_seconds": 30,
        "max_recoveries": 1,
        "recovery": {"kind": "start_command", "command": [sys.executable, "-c", "pass"]},
    })

    first = attempt_recovery(goal)
    assert first["attempted"] is True
    store.record_recovery(goal.goal_id, attempted=True, ok=True, detail="ran")

    # The stored count is what the bound reads, not a fresh guess.
    second = attempt_recovery(store.get(goal.goal_id))
    assert second["attempted"] is False
    assert "budget spent" in second["detail"]

def test_a_refused_pid_is_not_touched(store):
    """The pid was authorized for one command line; a different one is refused."""
    goal = store.add({
        "kind": "http", "target": "http://127.0.0.1:1/", "interval_seconds": 30,
        "recovery": {
            "kind": "restart_command",
            "command": [sys.executable, "-c", "pass"],
            # This process is alive but is not that command line.
            "allow_pid": 1,
        },
    })

    result = attempt_recovery(goal)

    assert result["attempted"] is False
    assert "refusing to act on a process this goal was not authorized" in result["detail"]


def test_unreadable_live_pid_fails_closed(store, monkeypatch):
    """If ps cannot read a live PID (e.g. root/sandbox EPERM), recovery must fail closed."""
    from jarvis.core import goalguard

    monkeypatch.setattr(goalguard, "_pid_command_line", lambda _pid: None)
    monkeypatch.setattr(goalguard, "_pid_is_alive", lambda _pid: True)
    goal = store.add({
        "kind": "http", "target": "http://127.0.0.1:1/", "interval_seconds": 30,
        "recovery": {
            "kind": "restart_command",
            "command": [sys.executable, "-c", "pass"],
            "allow_pid": 4242,
        },
    })

    result = attempt_recovery(goal)

    assert result["attempted"] is False
    assert "could not be verified" in result["detail"]

# -- validation of the authorization itself --------------------------------

def test_a_string_command_is_refused(store):
    """A string would have to be split into argv, and that is where injection lives."""
    with pytest.raises(ValueError, match="must be a list of arguments"):
        store.add({
            "kind": "http", "target": "http://127.0.0.1:1/", "interval_seconds": 30,
            "recovery": {"kind": "start_command", "command": "python svc.py"},
        })

def test_an_unknown_recovery_kind_is_refused(store):
    with pytest.raises(ValueError, match="not a recovery kind"):
        store.add({
            "kind": "http", "target": "http://127.0.0.1:1/", "interval_seconds": 30,
            "recovery": {"kind": "kill_everything", "command": ["ls"]},
        })

def test_a_goal_without_recovery_defaults_to_observe_only(store):
    goal = store.add({"kind": "http", "target": "http://127.0.0.1:1/",
                      "interval_seconds": 30})

    assert goal.recovery == {}
    assert goal.max_recoveries == DEFAULT_MAX_RECOVERIES

# -- the journey -----------------------------------------------------------

def test_a_dead_local_service_is_reported_failed_to_the_monitor(store, service_script):
    """A refusal is evidence the monitor may act on; the verifier keeps its own rule.

    `observe_http` calls an unreachable endpoint UNKNOWN on purpose -- as a
    verifier it must not manufacture a failure out of a network condition -- and
    that contract is pinned in `test_selfhealing.py`. The monitor needs the
    opposite answer for a *local* refusal, and that reclassification lives in
    `_observe_for_monitor` so neither layer can silently redefine the other.
    """
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]  # bound then released: nothing listens

    store.add({"kind": "http", "target": f"http://127.0.0.1:{port}/",
               "interval_seconds": 30})

    outcomes = run_due_recoveries(store, now=time.time())

    assert outcomes[0]["result"] == "failed", outcomes[0]["detail"]

def test_the_verifier_still_reports_an_unreachable_endpoint_as_unknown():
    """The layer below keeps its contract: unreachable is not 'down'."""
    import socket

    from jarvis.core.selfhealing import observe_http

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    assert observe_http(f"http://127.0.0.1:{port}/", timeout=0.5).result == "unknown"

def test_a_refused_remote_host_is_not_treated_as_down():
    """A refused remote address says nothing about this machine's services."""
    from jarvis.core.goalguard import Goal, _observe_for_monitor

    goal = Goal(goal_id="g", kind="http", target="http://198.51.100.9/")
    assert _observe_for_monitor(goal).result == "unknown"

def test_a_monitored_service_is_detected_and_recovered(store, running, service_script):
    """The whole journey: observe, fail, recover, and be verified by the world."""
    proc, port = running
    url = f"http://127.0.0.1:{port}/"
    goal = store.add({
        "kind": "http", "target": url, "expect_body": "healthy",
        "interval_seconds": 30,
        "recovery": {"kind": "start_command",
                     "command": [sys.executable, str(service_script), str(port)]},
    })

    baseline = run_due_recoveries(store, now=time.time())
    assert baseline[0]["result"] == "verified"

    # Controlled failure. The fixture kills the original at teardown too, but
    # the failure has to happen now, mid-test.
    proc.kill()
    proc.wait(timeout=5)
    time.sleep(0.2)

    outcomes = run_due_recoveries(store, now=time.time() + 31)
    record = outcomes[0]

    assert record["result"] == "failed", record["detail"]
    assert record["recovery_attempted"] is True, record.get("recovery_detail")
    assert record["recovered"] is True, record.get("after_recovery")

    after = store.get(goal.goal_id)
    assert after.last_result == "verified"
    assert after.recovery_count == 1

    # And the world, asked directly rather than through our own observer.
    import urllib.request
    body = urllib.request.urlopen(url, timeout=5).read().decode()
    assert body == "healthy"

def test_recovery_that_does_not_fix_anything_is_not_reported_as_fixed(
        store, service_script):
    """A command that exits 0 proves a process spawned, never that it serves."""
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    store.add({
        "kind": "http", "target": f"http://127.0.0.1:{port}/",
        "interval_seconds": 30,
        # Succeeds, and changes nothing about the service.
        "recovery": {"kind": "start_command", "command": [sys.executable, "-c", "pass"]},
    })

    outcomes = run_due_recoveries(store, now=time.time())
    record = outcomes[0]

    assert record["recovery_attempted"] is True
    assert record["recovered"] is False, "an exit-0 command was taken as proof"
