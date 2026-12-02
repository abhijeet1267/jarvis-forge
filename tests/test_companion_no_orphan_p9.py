"""A gateway must not outlive its backend (P9).

Measured 2026-12-02: a full-suite run left a companion gateway on :8766 with
``PPID=1``, running 7+ hours, holding a TLS certificate from a temp home that no
longer existed. The backend's lifespan ``finally`` (``jarvis/api/app.py:190``)
stops the gateway cleanly, but a SIGKILLed backend never reaches it, and
``CompanionServer.start`` spawns the child with ``start_new_session=True`` --
so the kernel reparents it to launchd instead of killing it with the parent.

The fix is a parent-death watchdog inside the child: ``CompanionServer.start``
records its own pid in ``COMPANION_PARENT_ENV``, and the gateway's lifespan arms
:func:`jarvis.companion.server.watch_parent_from_env`, which exits the process
once ``jarvis.process.guardian_gone`` says that pid is gone.

Two forms of evidence:

* The fast tests drive :func:`watch_parent` in real subprocesses: one proves it
  fires within the bounded interval after its *actual parent* is SIGKILLed,
  the others prove it does not fire while that parent lives and that the env
  form is inert unless the manager armed it.
* The integration form spawns the real gateway through ``CompanionServer`` and
  reads the child's own environment back, proving the arming happened with the
  spawning backend's pid. The end-to-end kill form (SIGKILL the backend, watch
  the real gateway exit) is a manual check, because after the backend dies the
  gateway is no longer in the test's process tree and its exit is only
  observable by polling a port a real gateway is allowed to hold -- a flaky
  race in CI for no added certainty over the predicate tests above.
"""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jarvis.companion.server import (
    COMPANION_PARENT_ENV,
    PARENT_POLL_SECONDS,
    watch_parent,
    watch_parent_from_env,
)

REPO = Path(__file__).resolve().parent.parent

#: The child half of the death test. It watches the pid it was told (its own
#: parent, started by the harness below) and records the fact that it exited.
_CHILD_CODE = """
import os, sys
from pathlib import Path
from jarvis.companion.server import watch_parent

touchstone = Path(sys.argv[1])
parent_pid = int(sys.argv[2])

def on_exit():
    touchstone.write_text("exited")
    # Same immediate exit the production caller uses: the watchdog runs in a
    # daemon thread, so a bare ``sys.exit`` would end only that thread.
    os._exit(0)

watch_parent(parent_pid, on_exit, interval=0.05)
import time
while True:
    time.sleep(0.02)
"""

#: The parent half: spawns the child above as its OWN child, records the
#: child's pid, then sleeps until the test SIGKILLs it. The child must be a
#: direct child of a process the test can kill -- on macOS ``getppid()`` only
#: names the true parent, so watching "the test's pid" from a grandchild would
#: never see that pid.
_PARENT_CODE = """
import os, subprocess, sys, time
from pathlib import Path

touchstone, child_pid_file = sys.argv[1], sys.argv[2]
child = subprocess.Popen(
    [sys.executable, "-c", sys.argv[3], touchstone, str(os.getpid())],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    env=dict(os.environ, PYTHONPATH=sys.argv[4]),
)
Path(child_pid_file).write_text(str(child.pid))
while True:
    time.sleep(0.2)
"""


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    return env


def _wait_for(predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_watchdog_exits_when_its_parent_dies_abruptly(tmp_path):
    """The core promise: a real child exits within the bounded interval after
    its *direct parent* is SIGKILLed -- no lifespan, no finally, no stop()."""
    touchstone = tmp_path / "exited"
    child_pid_file = tmp_path / "child.pid"
    parent = subprocess.Popen(
        [sys.executable, "-c", _PARENT_CODE,
         str(touchstone), str(child_pid_file), _CHILD_CODE, str(REPO)],
        cwd=str(REPO), env=_env(),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    child_pid = None
    try:
        assert _wait_for(child_pid_file.exists, timeout=10), (
            "the harness parent never spawned its watcher child")
        child_pid = int(child_pid_file.read_text())

        # The watchdog must NOT fire while the parent is alive.
        time.sleep(0.5)
        assert not touchstone.exists(), (
            "the watchdog fired while its parent was still alive")
        assert _pid_exists(child_pid), "the watcher child exited early"

        # Kill ONLY the parent, abruptly: no lifespan, no finally.
        os.kill(parent.pid, signal.SIGKILL)
        parent.wait()

        assert _wait_for(touchstone.exists, timeout=PARENT_POLL_SECONDS + 5), (
            "the watcher did not exit within "
            f"{PARENT_POLL_SECONDS + 5:.1f}s of its parent being SIGKILLed")
        # And it is really gone, not just a thread that ended: the production
        # caller exits the process, so the pid must stop being signalable.
        assert _wait_for(lambda: not _pid_exists(child_pid), timeout=5), (
            "the watcher recorded its exit but the process is still running")
    finally:
        for pid in (parent.pid, child_pid):
            if pid and _pid_exists(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def test_watchdog_does_not_fire_while_its_parent_lives():
    """The other half: a live parent must not be mistaken for a dead one.

    Without this, an immediate exit would pass the death test above while
    making the gateway useless in normal operation.
    """
    code = f"""
import sys
from jarvis.companion.server import watch_parent
watch_parent({os.getpid()}, lambda: sys.exit(0), interval=0.05)
import time
while True:
    time.sleep(0.02)
"""
    child = subprocess.Popen([sys.executable, "-c", code], cwd=str(REPO),
                             env=_env(), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        time.sleep(PARENT_POLL_SECONDS * 10)
        assert child.poll() is None, (
            "the watchdog exited although its parent was alive")
    finally:
        child.kill()
        child.wait(timeout=5)


def test_watch_parent_from_env_is_inert_unless_armed(monkeypatch):
    """Only CompanionServer.start sets the variable. A gateway built in-process
    (TestClient, a manual run) must not acquire a watchdog tied to whatever
    pid happened to start it."""
    monkeypatch.delenv(COMPANION_PARENT_ENV, raising=False)
    assert watch_parent_from_env(lambda: None, interval=0.05) is None
    monkeypatch.setenv(COMPANION_PARENT_ENV, "not-a-pid")
    assert watch_parent_from_env(lambda: None, interval=0.05) is None
    monkeypatch.setenv(COMPANION_PARENT_ENV, "1")
    assert watch_parent_from_env(lambda: None, interval=0.05) is None


def test_watch_parent_from_env_arms_for_a_dead_parent(monkeypatch):
    """The env form reaches ``watch_parent``: a pid that is already gone fires."""
    proc = subprocess.Popen(["true"])
    proc.wait()
    monkeypatch.setenv(COMPANION_PARENT_ENV, str(proc.pid))
    fired = []
    thread = watch_parent_from_env(lambda: fired.append(True), interval=0.02)
    assert thread is not None
    thread.join(timeout=5)
    assert fired == [True], "an env-armed watchdog did not notice a dead parent"


# ---------------------------------------------------------------------------
# Integration form: the real gateway is spawned armed (no kill needed)
# ---------------------------------------------------------------------------
def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_the_real_gateway_is_spawned_with_the_backend_pid_it_watches():
    """The gateway's own environment names the pid that spawned it, and that pid
    is this process (the backend, in production). This is the fact the old
    ``start()`` never established -- and without it the child has nothing to
    watch, which is how a gateway survived a SIGKILLed backend.

    Read back from the live child via ``ps -wwE`` (macOS exposes a process's
    environment), so this asserts on the real spawn path, not a reimplementation.
    """
    from jarvis.companion.server import CompanionServer
    from jarvis.config import get_settings

    settings = get_settings().model_copy(
        update={"lan_mode": False, "companion_port": _free_port()})
    gw = CompanionServer(settings=settings)
    try:
        status = gw.start()
        assert status.running is True, status.detail
        child_pid = gw._proc.pid

        out = subprocess.run(["ps", "-wwE", "-p", str(child_pid)],
                             capture_output=True, text=True, timeout=10).stdout
        assert re.search(rf"\b{COMPANION_PARENT_ENV}={os.getpid()}(?:\s|$)", out), (
            "the gateway child was not told which pid spawned it; without that "
            "it cannot notice its backend is gone")

        # The watchdog is a backstop, not a startup gate: the gateway serves
        # while its parent (this test) is alive.
        assert gw._proc.poll() is None
    finally:
        gw.stop()
    with socket.socket() as probe:
        probe.settimeout(1.0)
        assert probe.connect_ex(("127.0.0.1", settings.companion_port)) != 0, (
            "the gateway child survived CompanionServer.stop()")
