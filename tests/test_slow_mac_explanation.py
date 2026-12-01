"""The answer to "why is my Mac slow", and the honesty it owes.

A person asking that already suspects something is slow; reciting raw figures
back tells them nothing. What the reply must do is say what was *observed*, name
only the things those observations actually support, and admit that one sample
cannot prove a cause.

These tests drive the composition directly with synthetic observations, so they
hold on a fast machine as well as a slow one -- waiting for a real spike would
make them untestable exactly when the feature matters.
"""

from __future__ import annotations

import pytest

from jarvis.core.orchestrator import JarvisCore

class _Action:
    def __init__(self, tool: str, ok: bool, output: dict) -> None:
        self.tool = tool
        self.ok = ok
        self.output = output
        self.message = ""
        self.summary = ""

class _Response:
    def __init__(self, actions) -> None:
        self.actions = list(actions)

@pytest.fixture()
def compose():
    # Only _slow_mac_explanation is under test; constructing a full core would
    # need a database, a registry and a scheduler for no benefit.
    core = JarvisCore.__new__(JarvisCore)

    def run(status: dict, procs: dict | None = None, status_ok: bool = True) -> str:
        actions = [_Action("system_status", status_ok, status)]
        if procs is not None:
            actions.append(_Action("laptop_processes", True, procs))
        return core._slow_mac_explanation(_Response(actions))

    return run

def _status(**overrides) -> dict:
    base = {
        "cpu_count": 8,
        "uptime": "up 1 day, load averages: 1.0 1.0 1.0",
        "memory_total": "16.0 GB",
        "memory_available_mb": 12000.0,
        "memory_free_mb": 1500.0,
        "memory_wired_mb": 2000.0,
        "memory_compressed_mb": 100.0,
        "disk": "/dev/disk1 500Gi 100Gi 400Gi 20% 1 1 1% /",
    }
    base.update(overrides)
    return base

def test_a_healthy_machine_says_so_without_inventing_a_culprit(compose):
    """"Nothing obvious" is the honest answer when nothing is out of range.

    The reply may not reach for a plausible-sounding cause it did not observe.
    """
    reply = compose(_status(), {"processes": [{"name": "Safari", "cpu": 2.0}]})

    assert "not under memory pressure" in reply
    assert "Nothing in these measurements points at an obvious cause" in reply
    assert "CPU-heavy processes" not in reply
    # It names what this sample cannot capture rather than stopping at "fine".
    assert "thermal" in reply.lower()

def test_a_pressured_machine_names_only_supported_contributors(compose):
    reply = compose(
        _status(
            cpu_count=8,
            uptime="up 1 day, load averages: 22.0 20.0 18.0",
            memory_total="16.0 GB",
            memory_available_mb=900.0,
            memory_compressed_mb=3000.0,
            disk="/dev/disk1 500Gi 480Gi 20Gi 96% 1 1 1% /",
        ),
        {"processes": [{"name": "/usr/bin/mds", "cpu": 45.0},
                       {"name": "backupd", "cpu": 30.0}]},
    )

    assert "more work queued than cores" in reply
    assert "heavy memory pressure" in reply
    assert "compressing memory" in reply
    assert "nearly full disk" in reply
    assert "mds (45%)" in reply
    # A busy process is a contributor, never declared a fault.
    assert "not a fault diagnosis" in reply

def test_compression_is_not_blamed_when_memory_is_comfortable(compose):
    """Compression at comfortable levels is normal; naming it would contradict
    the sentence that just said there is no pressure."""
    reply = compose(
        _status(memory_available_mb=14000.0, memory_compressed_mb=4000.0),
        {"processes": []},
    )

    assert "not under memory pressure" in reply
    assert "compressing memory" not in reply

def test_an_unavailable_observation_produces_no_explanation(compose):
    """If the system figures could not be read, the generic reply must stand --
    inventing a diagnosis from nothing is worse than saying nothing here."""
    assert compose({}, {"processes": []}, status_ok=False) == ""

def test_the_reply_is_plain_text_not_a_figure_dump(compose):
    reply = compose(_status(), {"processes": []})

    # No raw df column table leaks into the sentence.
    assert "/dev/disk1" not in reply
    assert "MemTotal" not in reply
