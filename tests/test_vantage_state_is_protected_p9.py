"""The master API token must be unreachable through the backend's own tools.

A paired phone can drive ``/command``, whose planner resolves things like
"read ~/.jarvis-forge/api_token" to the ``read_file`` tool. That tool is
RiskLevel.READ, which runs without confirmation -- so if the path were not
protected, the phone could obtain the master token that authorises it. That is
the exact opposite of the stated invariant "the master backend token lives only
on the Mac".

Measured 2026-12-02: ``PROTECTED_SUBPATHS`` listed ``.ssh``/``.aws``/``Library
/Keychains`` but NOT ``.jarvis-forge``, and no test asserted it, which is how it
survived. These tests assert the guard at the layer the tools actually consult.
"""
from __future__ import annotations

import asyncio

import pytest
from jarvis.security.paths import is_protected, protection_reason
from jarvis.tools.base import ToolContext
from jarvis.tools.files import read_file, write_file


@pytest.mark.parametrize("path", [
    "~/.jarvis-forge/api_token",
    "~/.jarvis-forge/jarvis.db",
    "~/.jarvis-forge/.env",
    "~/.vantage/token",
    "~/Library/Application Support/Vantage/api_token",
])
def test_vantage_state_is_a_protected_location(path):
    assert is_protected(path) is True, f"{path} is readable; the master token is exposed"


@pytest.mark.parametrize("path", [
    "~/Documents/notes.txt",
    "/tmp/jarvis-forge-check",
])
def test_ordinary_paths_stay_allowed(path):
    # The guard must not over-match: a user's own document and a scratch file
    # that merely contains the project name are not private state.
    assert is_protected(path) is False


def test_read_file_refuses_to_hand_out_the_master_token(core):
    """The tool the planner calls, not just the path helper."""
    ctx = ToolContext(settings=core.settings, apps=core.apps, devices=core.devices,
                      memory=core.memory, graph=core.graph, core=core)
    result = asyncio.run(read_file(ctx, path="~/.jarvis-forge/api_token"))
    assert result.verification.value != "SUCCESS", (
        "read_file succeeded on the master token path")
    blob = str(result.output) + str(getattr(result, "error", "") or "")
    assert ".jarvis-forge" in blob.lower() or "protected" in blob.lower(), (
        f"refusal did not name the cause: {blob[:200]}")


def test_write_file_refuses_to_tamper_with_vantage_state(core):
    """A write is the more dangerous half: overwriting state or planting code."""
    ctx = ToolContext(settings=core.settings, apps=core.apps, devices=core.devices,
                      memory=core.memory, graph=core.graph, core=core)
    result = asyncio.run(write_file(ctx, path="~/.jarvis-forge/api_token",
                                    content="attacker-chosen-token"))
    assert result.verification.value != "SUCCESS", (
        "write_file replaced the master token path")