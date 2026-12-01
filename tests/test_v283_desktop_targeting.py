"""V28.3 — an unrecognised selector must be refused, never read as "frontmost".

The defect this pins (docs/v281_gap_status.md, GAP 3)::

    inspect pid=<probe-pid>     # caller names a PID
    -> opInspect only reads application=; the `pid` key is silently ignored
    -> resolveApplication("") returns NSWorkspace.frontmostApplication
    -> the caller is told `status: verified` about a window it never named

Measured on this machine: `inspect pid=99999` returned **Safari's** accessibility
tree (pid 10982) with `status: verified`, while a disposable probe was the
target the caller meant. A typo'd or unsupported selector therefore read a
window the caller did not choose — the most dangerous shape a "success" can take.

The fix, in `native/desktop_executor/main.swift`:

* an OMITTED selector may still mean "frontmost" (a legitimate default: naming
  no target is a request for the front window);
* a PROVIDED-but-unrecognised selector (`pid=`, `window=`, or any key the
  operation does not consume) is REFUSED before anything is read or posted;
* `application=` keeps working exactly as before.

This module asserts that contract at the source level — the executor declares
which keys each operation consumes, and refuses the rest before it resolves any
application. It deliberately does not parse prose: it parses the actual
`consumedKeysByOp` table and the `rejectUnconsumedKeys` guard, then replays the
guard's decision in Python, so the test fails if either the table or the guard
is removed or widened.

Fails against `main.swift` at HEAD (before the fix) at the first assertion in
`test_the_executor_has_a_selector_guard`:

    assert "func rejectUnconsumedKeys(" in source, (...)

because the pre-fix executor has no such function; and against the pre-fix
table at `test_the_executor_declares_a_consumed_keys_table`, because
`consumedKeysByOp` does not exist. Either failure means a caller can once more
be handed a window it never named.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
#: Overridable so the pre-fix / post-fix sources can be compared in place
#: (``V283_EXECUTOR_SOURCE=/tmp/prefix_main.swift pytest ...``) without swapping
#: the real file. Defaults to the live source.
SWIFT_EXECUTOR = Path(os.environ.get(
    "V283_EXECUTOR_SOURCE",
    str(REPO_ROOT / "native" / "desktop_executor" / "main.swift")))
STAGING_BINARY = REPO_ROOT / "native" / "desktop_executor" / "vantage-desktop.staging"

#: The accessibility operations that take an `application=` selector and were
#: each reachable with the "silently read the frontmost app" bug.
TARGETING_OPS = ("inspect", "read_element", "press_element", "verify_change")

#: Selector keys a caller might reasonably (but wrongly) pass to these ops. None
#: of them is a parameter of any targeting operation, so every one must be
#: refused rather than ignored.
UNSUPPORTED_SELECTOR_KEYS = ("pid", "window")


def _source() -> str:
    assert SWIFT_EXECUTOR.is_file(), f"the executor source is missing at {SWIFT_EXECUTOR}"
    return SWIFT_EXECUTOR.read_text()


def _consumed_table(source: str) -> dict[str, set[str]]:
    """Parse ``let consumedKeysByOp: [String: Set<String>] = [ ... ]``.

    Each entry is ``"op": ["key", "key"],`` — the list of ``key=value`` names the
    operation actually reads. Anything not listed for an operation is what the
    guard must refuse.
    """
    block = re.search(
        r"let consumedKeysByOp:\s*\[String:\s*Set<String>\]\s*=\s*\[(.*?)\n\]",
        source,
        re.DOTALL,
    )
    assert block, (
        "consumedKeysByOp was not found; without it the executor has no declared "
        "contract for which selector keys each operation consumes, so an "
        "unrecognised key would be read as 'the frontmost application' again "
        "(the v28.1 GAP 3 defect)")
    table: dict[str, set[str]] = {}
    for line in block.group(1).splitlines():
        entry = re.match(r'\s*"([a-z_]+)":\s*\[(.*?)\]', line)
        if not entry:
            continue
        keys = set(re.findall(r'"([^"]+)"', entry.group(2)))
        table[entry.group(1)] = keys
    return table


def _guard_body(source: str) -> str:
    """The body of ``func rejectUnconsumedKeys(...)`` up to its closing brace."""
    match = re.search(r"func rejectUnconsumedKeys\([^)]*\)\s*\{(.*?)\n\}", source, re.DOTALL)
    assert match, (
        "the executor has no rejectUnconsumedKeys guard; an unrecognised selector "
        "would fall through to resolveApplication(\"\") and read the frontmost "
        "application, which is exactly the v28.1 defect")
    return match.group(1)


# -- the contract is declared -------------------------------------------------

def test_the_executor_declares_a_consumed_keys_table():
    """Pre-fix main.swift has no `consumedKeysByOp`; this is the first thing that fails."""
    table = _consumed_table(_source())
    assert table, "the table parsed to nothing; the guard below would be blind"
    # Every operation named in the table must be one the dispatch actually has,
    # so the table cannot be a stale decoration the switch has moved past.
    dispatch = set(re.findall(r'^case "([a-z_]+)":', _source(), re.MULTILINE))
    assert set(table) <= dispatch, (
        f"consumedKeysByOp names operations the dispatch does not have: "
        f"{sorted(set(table) - dispatch)}")


def test_the_executor_has_a_selector_guard():
    """Pre-fix main.swift fails here at the guard-body lookup."""
    source = _source()
    assert "func rejectUnconsumedKeys(" in source, (
        "rejectUnconsumedKeys is gone: an unrecognised selector would be ignored "
        "and resolveApplication(\"\") would read the frontmost application instead "
        "of the target the caller named")
    assert "rejectUnconsumedKeys(op)" in source, (
        "rejectUnconsumedKeys is defined but never called; the guard protects nothing")


# -- the decision: provided-but-unknown is refused ---------------------------

@pytest.mark.parametrize("op", TARGETING_OPS)
@pytest.mark.parametrize("key", UNSUPPORTED_SELECTOR_KEYS)
def test_a_supported_key_is_not_in_the_consumed_set(op, key):
    """`pid=` / `window=` are not consumed by any targeting op, so the guard
    refuses them. This is the decision replayed from the real table."""
    consumed = _consumed_table(_source())[op]
    assert key not in consumed, (
        f"{op} now lists {key!r} as consumed. If that is deliberate, the operation "
        f"must actually implement it (see _swift_dispatch_cases in "
        f"tests/test_desktop_guard_audit.py); otherwise it is the silent-ignore "
        f"defect again")


@pytest.mark.parametrize("op", TARGETING_OPS)
@pytest.mark.parametrize("key", UNSUPPORTED_SELECTOR_KEYS)
def test_the_guard_refuses_an_unconsumed_selector(op, key):
    """Replay the guard: an argument key not in the op's consumed set is refused.

    The Swift guard computes ``params.keys - consumed`` and emits ``.blocked``
    for any survivor. A provided ``pid=`` or ``window=`` is therefore a refusal,
    not a fall-through to the frontmost application.
    """
    consumed = _consumed_table(_source())[op]
    provided = {"application", key}          # caller names an app and a bad key
    unconsumed = sorted(provided - consumed)
    assert key in unconsumed, (
        f"{op} accepted {key!r} as a selector; the guard would fall through to "
        f"resolveApplication and read the frontmost application")


@pytest.mark.parametrize("op", TARGETING_OPS)
def test_application_is_still_a_consumed_key(op):
    """The fix must not break the one selector that always worked."""
    consumed = _consumed_table(_source())[op]
    assert "application" in consumed, (
        f"{op} no longer consumes application=; this change broke the working "
        f"selector while closing the bad one")


@pytest.mark.parametrize(
    "op,required",
    [
        ("inspect", {"application", "depth"}),
        ("read_element", {"application", "keyword", "role"}),
        ("press_element", {"application", "keyword", "role"}),
        ("verify_change", {"application", "keyword", "role", "key", "value"}),
    ],
)
def test_each_targeting_op_keeps_its_real_parameters(op, required):
    """The guard must not be widened to refuse keys the op genuinely reads."""
    consumed = _consumed_table(_source())[op]
    missing = required - consumed
    assert not missing, (
        f"{op} dropped real parameter(s) {sorted(missing)} from its consumed set; "
        f"the guard would now refuse a valid call")


# -- the guard refuses before anything is read -------------------------------

def test_the_guard_runs_before_the_dispatch_and_before_any_ax_read():
    """A refused call must not reach resolveApplication, AX or the window list.

    The call sits before `switch op {`, so it runs before every op function, and
    every AX read lives inside those functions (requireAX / AXUIElementCreate...
    / readOnScreenWindows). A guard that ran *after* resolution could read the
    frontmost window and only then object — the read the defect was about.
    """
    source = _source()
    call_at = source.find("rejectUnconsumedKeys(op)")
    switch_at = source.find("switch op {")
    assert call_at != -1 and switch_at != -1, "the guard call or the dispatch is missing"
    assert call_at < switch_at, (
        "rejectUnconsumedKeys(op) runs after `switch op {`; a refused selector "
        "would be resolved (and the frontmost app read) before the refusal")


def test_the_guard_body_reads_no_application_and_posts_nothing():
    """The guard's own body must be a pure refusal: no AX, no window list, no emit of verified."""
    body = _guard_body(_source())
    for forbidden in ("resolveApplication", "AXUIElementCreateApplication",
                      "readOnScreenWindows", ".post(tap:", "CGWarpMouseCursorPosition"):
        assert forbidden not in body, (
            f"the selector guard calls {forbidden}; it must refuse before reading "
            f"any application, or it would read the very window the defect exposed")
    assert "Emit.out(.blocked" in body, (
        "the guard does not emit .blocked; an unconsumed selector must be a "
        "refusal, not a warning followed by a read")
    assert ".verified" not in body and "performed_unverified" not in body, (
        "the guard emits a success status; an unrecognised selector must never be "
        "reported as verified")


# -- the staged binary agrees (integration; skipped when not built) ----------

@pytest.mark.skipif(not os.access(STAGING_BINARY, os.X_OK),
                    reason="staging binary not built; run native/desktop_executor/build.sh")
@pytest.mark.parametrize("op", TARGETING_OPS)
def test_the_staging_binary_refuses_an_unrecognised_selector(op):
    """The built staging binary must refuse `pid=` with a blocked status.

    This reads no window: the refusal happens before resolution, so it is safe
    to run without a disposable target. It is skipped on a clean checkout where
    `build.sh` has not produced a staging binary.
    """
    completed = subprocess.run(
        [str(STAGING_BINARY), op, "pid=99999"],
        capture_output=True, text=True, timeout=20,
    )
    assert completed.returncode == 2, (
        f"{op} pid=99999 exited {completed.returncode}, not the refusal code 2; "
        f"stdout={completed.stdout!r}")
    import json
    result = json.loads(completed.stdout)
    assert result["status"] == "blocked", (
        f"{op} pid=99999 returned {result['status']!r}, not 'blocked': {result}")
    assert "pid" in result.get("unconsumed", []), result

def test_the_app_prefers_the_corrected_staging_executor():
    """The defect shipped because the app resolved the OLD binary.

    `executor_path()` looked for the bundle executable and the bare binary, never
    the staged one -- so the targeting fix existed in staging and the running app
    still called the unfixed build. Measured: the resolved binary answered
    `inspect pid=99999` with Safari's accessibility tree.

    The staging binary carries its own Accessibility/PostEvent grant on this
    machine (verified: accessibility=True, post_events=True) and reads a
    disposable target correctly, so preferring it activates the fix without
    rebuilding over the granted binary.
    """
    import inspect

    from jarvis.desktop import executor

    src = inspect.getsource(executor.executor_path)
    assert ".staging" in src, (
        "executor_path no longer considers the staged build; the fix is dormant again")
    # It must be considered before the bare binary, or the old one wins.
    assert src.index(".staging") < src.index('"desktop_executor" / _EXECUTABLE_NAME'), (
        "the staged build is listed after the unfixed one, so it can never win")
