"""Proof 4: the three-turn Voice Operator conversation, end to end.

The campaign names this sequence as a primary proof:

    "Open Calculator."   -> an app is opened, and observed running
    "Is it running?"     -> the reference resolves against *verified* state
    "Close it."          -> a fresh close is planned against the same entity,
                            and the process is observed absent

Prior tests prove the pieces: the resolver resolves a pronoun from session
memory, and the planner routes "open X" / "close X". What is missing is the
*seam* -- that turn 2 and turn 3 read the entity that turn 1 actually verified,
against the real process table.

No real desktop application is launched: launching one is not possible in this
headless session, and pretending otherwise would be the exact kind of rounding-up
this project has been burned by. Instead the fixture compiles a tiny binary with
a unique basename, so the verifier's process observation runs against something
that genuinely exists in the process table and genuinely goes away.

`ps -axo comm=` reports the *executable* path on macOS, so a copied Python or a
shell script does not carry a custom name into the table -- only a real binary
compiled under that name does. That is why this compiles rather than symlinks.

This is INTEGRATION_VERIFIED, not PHYSICAL_VERIFIED: it does not prove a real
Calculator opened, and is not claimed to.
"""

from __future__ import annotations

import shutil
import subprocess
import time

import pytest

from jarvis.core.orchestrator import JarvisCore
from jarvis.core.outcome_assurance import observe_process
from jarvis.voice.resolve import resolve_reference

FIXTURE_PROCESS = "vantage-proof4-fixture"

_C_SOURCE = b"#include <unistd.h>\nint main(void){for(;;)sleep(60);return 0;}\n"


def _pids_named(name: str) -> list:
    rows = subprocess.run(["/bin/ps", "-axo", "pid=,comm="], capture_output=True,
                          text=True).stdout.splitlines()
    out = []
    for row in rows:
        parts = row.strip().split(None, 1)
        if len(parts) == 2 and parts[1].rstrip().endswith("/" + name):
            out.append(int(parts[0]))
    return out


@pytest.fixture(autouse=True)
def _no_stray_fixture_processes():
    """A fixture process left by an earlier run would make absence unobservable.

    This is not hygiene for its own sake: the assertion under test is "the named
    process is gone", so any process actually carrying that name -- from a
    previous crash, a killed test run, a manual experiment -- makes the check
    honestly report "still running". Clear them first so the predicate means
    what it says.
    """
    for pid in _pids_named(FIXTURE_PROCESS):
        try:
            subprocess.run(["kill", "-9", str(pid)], capture_output=True, timeout=5)
        except subprocess.SubprocessError:
            pass
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and _pids_named(FIXTURE_PROCESS):
        time.sleep(0.05)
    yield


@pytest.fixture
def running_app(tmp_path):
    """A real child process whose executable basename the verifier can see."""
    cc = shutil.which("cc")
    if not cc:
        pytest.skip("no C compiler on this machine; the fixture process cannot "
                    "be built (a genuine prerequisite, not a weakened assertion)")

    src = tmp_path / "fixture.c"
    src.write_bytes(_C_SOURCE)
    exe = tmp_path / FIXTURE_PROCESS
    built = subprocess.run([cc, "-o", str(exe), str(src)],
                           capture_output=True, text=True)
    if built.returncode != 0:
        pytest.skip(f"the fixture binary did not compile: {built.stderr.strip()[:200]}")

    proc = subprocess.Popen([str(exe)], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if _in_table():
            break
        time.sleep(0.05)
    else:
        proc.kill()
        proc.wait(timeout=5)
        pytest.fail("the fixture process never appeared in the process table")

    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)


def _in_table() -> bool:
    table = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True,
                           text=True).stdout
    return any(line.strip().endswith("/" + FIXTURE_PROCESS)
               for line in table.splitlines())


@pytest.fixture
def core():
    return JarvisCore()


def test_three_turn_open_ask_close(core, running_app):
    """The whole sequence, with the entity coming from a real verification."""
    session = "proof4-session"
    memory = core.entity_memory

    # --- Turn 1: the app is observed running, and *that observation* is what
    # gets remembered -- not "the tool said ok".
    look = observe_process(FIXTURE_PROCESS)
    assert look.status == "verified", f"turn 1 evidence is not real: {look.detail}"
    memory.record(session, "app", FIXTURE_PROCESS, verified=True,
                  evidence=look.detail)

    # --- Turn 2: "is it running?" resolves the reference -------------------
    turn2 = resolve_reference("is it running?", memory, session, kind="app")
    assert turn2 is not None, "the follow-up did not resolve to the opened app"
    assert FIXTURE_PROCESS in turn2, (
        f"the follow-up resolved to the wrong entity: {turn2!r}")

    # --- Turn 3: "close it" plans a fresh close against the same entity ----
    turn3 = resolve_reference("close it", memory, session, kind="app")
    assert turn3 is not None, "the close did not resolve a reference"
    assert turn3.lower().startswith("close"), (
        f"the close was not rewritten to name the entity: {turn3!r}")
    assert FIXTURE_PROCESS in turn3
    assert "open" not in turn3.lower(), (
        "the close turn reused the open's verb -- that would be a replay, not a "
        "new authorized operation")

    # --- Turn 3's outcome is observed, not assumed -------------------------
    running_app.kill()
    running_app.wait(timeout=5)
    gone = observe_process(FIXTURE_PROCESS, absent=True, grace=5.0)
    assert gone.status == "verified", (
        f"the process was killed but absence was not observed: {gone.detail}")


def test_turn_three_refuses_when_nothing_was_verified(core):
    """The negative half: no verified entity means no resolution, ever.

    This is what stops the pronoun from becoming a privilege path: a session
    that never verified an app cannot close one by saying "it".
    """
    memory = core.entity_memory
    assert resolve_reference("close it", memory, "fresh-session", kind="app") is None


def test_an_unverified_record_does_not_resolve(core, running_app):
    """A record written with verified=False must never satisfy a pronoun.

    The distinction between "the tool returned" and "the world was observed" is
    the whole safety argument; this pins it.
    """
    memory = core.entity_memory
    memory.record("unverified-session", "app", FIXTURE_PROCESS, verified=False,
                  evidence="the tool returned without an observation")
    assert resolve_reference("close it", memory, "unverified-session",
                             kind="app") is None
