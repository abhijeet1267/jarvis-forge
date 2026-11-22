"""V28.7 — typing into a named element without keyboard focus (set_element_value).

Measured problem this closes
---------------------------
The executor could click, but it could not TYPE into a chosen target from a
background process. macOS will not let a background process hold focus: measured
repeatedly, ``type ... expect_app=vantage-probe`` returned ``target_stale`` ("the
frontmost application is Safari, not vantage-probe; nothing was typed") because
Safari reclaimed focus between the ``focus`` call and the ``type`` call. The
keyboard path posts events at whatever macOS has focused, and that focus belongs
to whatever the person is actually looking at. The guard that refuses it is
correct and stays.

The supported answer is the Accessibility value path: write ``kAXValueAttribute``
on the element itself. That posts no events and needs no focus. This module pins
three properties of the operation that exposes it:

1. it is a *new* operation, registered in ``consumedKeysByOp`` with its real
   parameters, so the v28.3 selector guard governs it like every other op;
2. it refuses an unrecognised selector instead of falling back to the frontmost
   application — the same defect v28.3 closed for ``inspect``;
3. it is NOT the old keyboard path: its implementation posts no CGEvents and
   does not consult ``expect_app``. It identifies its target by AX identity
   (application= + keyword= + role=), not by whatever is frontmost.

A fourth property — that the write is verifiable — is asserted against the
staged binary and a disposable probe, but only when both are available; a set
that cannot be confirmed is reported ``failed`` by the operation, never
``verified``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SWIFT_EXECUTOR = REPO_ROOT / "native" / "desktop_executor" / "main.swift"
STAGING_BINARY = REPO_ROOT / "native" / "desktop_executor" / "vantage-desktop.staging"
PROBE_STATE = Path("/tmp/vantage_probe_app/state.json")

OP = "set_element_value"

#: The real parameters the operation reads. `application` is required (no
#: frontmost fallback); `value` is required but may be empty (to clear a field).
REAL_PARAMETERS = {"application", "keyword", "role", "value"}


def _source() -> str:
    assert SWIFT_EXECUTOR.is_file(), f"the executor source is missing at {SWIFT_EXECUTOR}"
    return SWIFT_EXECUTOR.read_text()


def _consumed_table(source: str) -> dict[str, set[str]]:
    """Parse ``let consumedKeysByOp: [String: Set<String>] = [ ... ]``."""
    block = re.search(
        r"let consumedKeysByOp:\s*\[String:\s*Set<String>\]\s*=\s*\[(.*?)\n\]",
        source,
        re.DOTALL,
    )
    assert block, "consumedKeysByOp was not found; the selector guard would be blind"
    table: dict[str, set[str]] = {}
    for line in block.group(1).splitlines():
        entry = re.match(r'\s*"([a-z_]+)":\s*\[(.*?)\]', line)
        if not entry:
            continue
        table[entry.group(1)] = set(re.findall(r'"([^"]+)"', entry.group(2)))
    return table


def _dispatch_block(source: str, op: str) -> str:
    """The body of ``case "op":`` in the dispatch switch up to the next case."""
    match = re.search(rf'^case "{re.escape(op)}":(.*?)(?=^case "|^default:)',
                      source, re.DOTALL | re.MULTILINE)
    assert match, f"the dispatch has no case for {op}"
    return match.group(1)


# -- 1. the operation exists and is registered for the selector guard --------

def test_the_operation_is_dispatched():
    source = _source()
    assert re.search(rf'^case "{OP}":', source, re.MULTILINE), (
        f"{OP} is not in the dispatch switch; the operation does not exist")


def test_the_operation_is_in_the_consumed_keys_table():
    """An op absent from the table is unguarded by `rejectUnconsumedKeys`."""
    table = _consumed_table(_source())
    assert OP in table, (
        f"{OP} is dispatched but absent from consumedKeysByOp, so the v28.3 "
        f"selector guard cannot refuse a stray selector key for it")
    assert REAL_PARAMETERS <= table[OP], (
        f"{OP} dropped real parameter(s) {sorted(REAL_PARAMETERS - table[OP])}; "
        f"the guard would now refuse a valid call")
    # The operation must not silently gain a focus-based parameter: that would be
    # the keyboard path creeping back in.
    assert "expect_app" not in table[OP], (
        f"{OP} lists expect_app; it is meant to identify its target by AX, not by "
        f"whatever is frontmost")


@pytest.mark.parametrize("key", ["pid", "window", "x", "y"])
def test_the_guard_refuses_an_unrecognised_selector(key):
    """Replay the guard: a key not in the op's consumed set is refused.

    `pid=`/`window=`/coordinates are not parameters of this operation, so the
    guard computes ``provided - consumed`` and refuses. There is no fall-through
    to the frontmost application.
    """
    consumed = _consumed_table(_source())[OP]
    provided = {"application", "keyword", "value", key}
    assert key in (provided - consumed), (
        f"{OP} accepted {key!r}; the guard would fall through or ignore it")


# -- 2. it is NOT the old keyboard `type` path ------------------------------

def test_the_implementation_posts_no_keyboard_events():
    """The whole point is to avoid the event path macOS gates on focus."""
    block = _dispatch_block(_source(), OP)
    # The dispatch case only forwards arguments; the real work is in the op
    # function it calls. Assert on that function's body too.
    source = _source()
    opfunc = re.search(
        r"func opSetElementValue\([^)]*\)\s*->\s*Never\s*\{(.*?)\n\}\n",
        source, re.DOTALL)
    assert opfunc, "opSetElementValue was not found"
    body = opfunc.group(1)
    for forbidden in (".post(tap:", "CGEvent(", "keyboardSetUnicodeString",
                      "CGWarpMouseCursorPosition"):
        assert forbidden not in body, (
            f"opSetElementValue uses {forbidden}; it is meant to be the AX value "
            f"path, not the keyboard/event path that depends on focus")
    assert "AXUIElementSetAttributeValue" in body, (
        "opSetElementValue does not call AXUIElementSetAttributeValue; it is not "
        "the supported AX write path")
    assert "kAXValueAttribute" in body, (
        "opSetElementValue does not target kAXValueAttribute")
    # There must be a readback: a set that cannot be confirmed is not a success.
    assert "AXUIElementCopyAttributeValue" in body, (
        "opSetElementValue never reads the value back; an unconfirmed set would be "
        "reported as a success")
    assert ".post(tap:" not in block, "the dispatch for set_element_value posts an event"
    assert "expect_app" not in block, (
        "the dispatch for set_element_value forwards expect_app; it must not use the "
        "focus-based path")


def test_the_operation_reports_verified_only_from_the_readback():
    """`verified` must be emitted after a readback comparison, not on the setter."""
    source = _source()
    opfunc = re.search(
        r"func opSetElementValue\([^)]*\)\s*->\s*Never\s*\{(.*?)\n\}\n",
        source, re.DOTALL)
    assert opfunc, "opSetElementValue was not found"
    body = opfunc.group(1)
    # The only `.verified` emit must be guarded by a readback equality check.
    assert "readBack == value" in body, (
        "the operation never compares the readback to the requested value, so it "
        "cannot tell a taken write from a discarded one")
    verified_at = body.find(".verified")
    compare_at = body.find("readBack == value")
    assert verified_at != -1 and compare_at != -1 and compare_at < verified_at, (
        "`.verified` is emitted before the readback comparison; an unconfirmed set "
        "could be reported as verified")


# -- 3. the staged binary refuses an unknown selector (integration) ----------

@pytest.mark.skipif(not os.access(STAGING_BINARY, os.X_OK),
                    reason="staging binary not built; run native/desktop_executor/build.sh")
@pytest.mark.parametrize("bad", ["pid=99999", "x=10"])
def test_the_staging_binary_refuses_an_unrecognised_selector(bad):
    """A stray selector is refused before any AX read (safe without a target)."""
    completed = subprocess.run(
        [str(STAGING_BINARY), OP, "application=vantage-probe", "keyword=probe.field",
         "value=X", bad],
        capture_output=True, text=True, timeout=20,
    )
    assert completed.returncode == 2, (
        f"{OP} {bad} exited {completed.returncode}, not the refusal code 2; "
        f"stdout={completed.stdout!r}")
    result = json.loads(completed.stdout)
    assert result["status"] == "blocked", result
    assert bad.split("=")[0] in result.get("unconsumed", []), result


@pytest.mark.skipif(not os.access(STAGING_BINARY, os.X_OK),
                    reason="staging binary not built; run native/desktop_executor/build.sh")
def test_the_staging_binary_refuses_a_non_text_role():
    """A button is not a settable text field; the write must be refused.

    This needs a disposable probe to be running to resolve the element; when it
    is not, the call returns target_not_found (also a refusal) and the test says
    so rather than passing on an absent target.
    """
    if not _probe_running():
        pytest.skip("the input fixture is not running; cannot resolve a button to refuse")
    completed = subprocess.run(
        [str(STAGING_BINARY), OP, "application=vantage-probe", "keyword=probe.click",
         "role=AXButton", "value=X"],
        capture_output=True, text=True, timeout=20,
    )
    result = json.loads(completed.stdout)
    assert result["status"] == "blocked", result
    assert result.get("refused_role") == "AXButton", result


# -- 4. the AX write is witnessed by the probe itself (integration) ----------

def _probe_running() -> bool:
    probe = subprocess.run(["/usr/bin/pgrep", "-f", "vantage-probe"],
                           capture_output=True, text=True)
    return probe.returncode == 0


def _read_state() -> dict:
    import time
    for _ in range(40):
        try:
            return json.loads(PROBE_STATE.read_text())
        except (OSError, json.JSONDecodeError):
            time.sleep(0.05)
    raise AssertionError("the probe's state file never became readable")


@pytest.mark.skipif(not os.access(STAGING_BINARY, os.X_OK),
                    reason="staging binary not built; run native/desktop_executor/build.sh")
def test_the_ax_write_is_witnessed_by_the_probe_itself():
    """The independent witness is the probe's OWN state file, not the executor.

    The target is `probe.shortcut`: an NSTextView-backed AXTextArea. Its value
    length is published to /tmp/vantage_probe_app/state.json from inside the
    probe process, so a length change cannot be produced by the executor's own
    claim. A SwiftUI `TextField` (probe.field) accepts the AX value and reads it
    back but does not reflect external AX writes in its SwiftUI binding, so the
    NSTextView control is the element whose value-change is independently
    observable.

    A successful AX set with no witness is reported as unverified by the
    operation; here we assert the witness moved.
    """
    if not _probe_running():
        pytest.skip("the input fixture is not running; no independent witness available")

    before = _read_state().get("field_text_length")
    assert isinstance(before, int), f"probe did not publish field_text_length: {before}"

    marker = "CANONq"
    completed = subprocess.run(
        [str(STAGING_BINARY), OP, "application=vantage-probe",
         "keyword=probe.shortcut", "role=AXTextArea", f"value={marker}"],
        capture_output=True, text=True, timeout=20,
    )
    result = json.loads(completed.stdout)
    assert result["status"] == "verified", (
        f"the staged AX write was not verified: {result}")
    assert result["readback"] == marker, result

    after = _read_state().get("field_text_length")
    assert after == len(marker), (
        f"the probe's own field_text_length did not change to {len(marker)} "
        f"(before={before}, after={after}); a successful AX set with no witness "
        f"would have to be reported as unverified")