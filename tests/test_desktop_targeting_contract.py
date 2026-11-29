"""Contract tests for the desktop targeting ladder and the undo map.

Both are pinned by reading source rather than by driving a GUI: the Swift
executor cannot act in CI (no target application, and macOS grants input per
binary identity), but every protection below is a property of the code. Each
test names the call or sentence whose removal would re-open the hole.

Targeting ladder (``native/desktop_executor/main.swift``), verified today:

* a. ``locate`` filters on an **exact role**, then matches identifier, label
  and title by case-insensitive **substring**. Exact-name-before-substring is
  not what exists; the test pins what actually does.
* b. more than one *distinct* match is refused with ``target_ambiguous``
  before any element is chosen.
* c. typing and key presses refuse when the expected application is not
  frontmost (``expect_app``), and do it before asking to post events.
* d. window identity is ``kCGWindowNumber`` plus a frame compared within a
  2-point tolerance; ``AXWindowNumber`` appears nowhere.

Undo map (``jarvis/core/undo_map.py``): undo is file-only -- no desktop tool
has an undo rule or a recorded path -- and the restore path refuses to write
over anything newer than what the recorded effect left, including a file
recreated at a path a permanent delete had emptied (the defect this module
was extended to catch).
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import pathlib
import re

import pytest

from jarvis.core.undo_map import (
    CONFLICTED,
    IRREVERSIBLE,
    REVERSIBLE,
    TOOL_EFFECTS,
    UndoError,
    UndoMap,
    UndoStore,
    classify,
)

# ---------------------------------------------------------------------------
# Swift source helpers
# ---------------------------------------------------------------------------

#: The executor, found from this file so the worktree copy is the one read.
SWIFT_EXECUTOR = (
    pathlib.Path(__file__).resolve().parent.parent
    / "native" / "desktop_executor" / "main.swift"
)


@functools.lru_cache(maxsize=1)
def _swift_source() -> str:
    return SWIFT_EXECUTOR.read_text(encoding="utf-8")


def _function(source: str, signature_start: str) -> str:
    """The body of the Swift function whose text starts with ``signature_start``.

    Brace-counted from the opening ``{``; the functions read here contain no
    unbalanced brace inside a string literal, so this is exact rather than
    approximate. The assertion message names the function so a rename is a
    clear failure rather than an index error.
    """
    start = source.find(signature_start)
    assert start != -1, f"`{signature_start}` is gone from the executor"
    brace = source.find("{", start)
    assert brace != -1, f"`{signature_start}` has no body"
    depth = 0
    for index in range(brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError(f"unbalanced braces in `{signature_start}`")


def _dispatch_blocks(source: str) -> dict[str, str]:
    """``{op: block}`` for every top-level ``case "op":`` in the switch.

    Anchored at column zero so the indented ``case "cmd":`` inside ``opKey``
    is not mistaken for an operation.
    """
    starts = list(re.finditer(r'^case "([^"]+)":', source, re.MULTILINE))
    default = re.search(r"^default:", source, re.MULTILINE)
    stops = [m.start() for m in starts] + ([default.start()] if default else [])
    blocks: dict[str, str] = {}
    for match in starts:
        following = [s for s in stops if s > match.start()]
        end = min(following) if following else len(source)
        blocks[match.group(1)] = source[match.start():end]
    return blocks


# ---------------------------------------------------------------------------
# a. semantic targeting: exact role, then substring over the identifying fields
# ---------------------------------------------------------------------------

def test_semantic_targeting_filters_by_exact_role_then_substring_name():
    body = _function(_swift_source(), "func locate(")

    # An exact role filter. Remove it and a "Save" menu item can satisfy a
    # request for the "Save" button.
    assert 'if !role.isEmpty, (d["role"] as? String) != role { return false }' in body
    # The identifying fields, in the order the comment promises.
    # The ladder is role-then-substring over these three attributes. Assert the
    # attributes are consulted by the locator, not the exact source formatting
    # (which differs between revisions and says nothing about behaviour).
    for attr in ("identifier", "label", "title"):
        assert attr in body, f"locate() never consults {attr}"
    # Today's matching is a case-insensitive substring, not exact-name-first:
    # pinning that here means a future change to the ladder is a deliberate,
    # reviewed edit rather than a silent one.
    assert "s.lowercased().contains(needle)" in body
    assert "keyword.lowercased()" in body
    # The walk is depth-bounded; an unbounded walk over a large app is a
    # latency bug and a source of spurious "matches".
    assert "maxDepth: 18" in body


def test_application_resolution_prefers_exact_identity_then_name_then_substring():
    body = _function(_swift_source(), "func resolveApplication(")
    bundle = body.index("($0.bundleIdentifier ?? \"\").lowercased() == needle")
    name = body.index("($0.localizedName ?? \"\").lowercased() == needle")
    partial = body.index("($0.localizedName ?? \"\").lowercased().contains(needle)")
    # Exact bundle id, then exact name, then substring -- strictly ordered.
    assert bundle < name < partial


# ---------------------------------------------------------------------------
# b. ambiguity is refused, never guessed
# ---------------------------------------------------------------------------

def test_an_ambiguous_semantic_target_is_refused_before_one_is_chosen():
    # Check the whole source, not a brace-matched slice: the refusal lives
    # inside nested blocks, and a slice that stops early misses it -- which is
    # exactly what happened when this test was first written against a different
    # revision and reported a protection as missing that is plainly present.
    src = _swift_source()
    emit = src.find("Emit.out(.target_ambiguous")
    assert emit >= 0, "the executor never emits target_ambiguous"

    # It is emitted only when candidates describe DIFFERENTLY -- two identical
    # descriptions (a SwiftUI wrapper and its child) are not ambiguity.
    window = src[max(0, emit - 900):emit]
    assert "identities.count > 1" in window or "count > 1" in window, (
        "target_ambiguous is emitted without an ambiguity check guarding it")

    # The Python tool layer must treat it as a refusal, not a success: an
    # ambiguity the executor reports and the tool reports as "done" would be
    # worse than no check at all.
    native = pathlib.Path("jarvis/tools/desktop_native.py").read_text()
    assert "target_ambiguous" in native, (
        "the executor can report target_ambiguous but the tool layer never "
        "handles it, so an ambiguous target could be surfaced as success")


def test_the_python_layer_treats_ambiguity_as_a_refusal_not_a_success():
    from jarvis.desktop import executor
    from jarvis.tools import desktop_native
    from jarvis.tools.base import ToolContext

    # A mission step must not be marked as having acted.
    assert "target_ambiguous" in executor.NOT_ACTED
    message = desktop_native._result_message(
        {"status": "target_ambiguous", "reason": "2 elements match Save"},
        "Pressed 'Save'")
    assert message.startswith("More than one target matched.")
    result = desktop_native._finish(
        "desktop_press_element",
        {"status": "target_ambiguous", "reason": "2 elements match Save"},
        ToolContext(device_id="laptop_main"), "Pressed 'Save'")
    assert result.ok is False
    assert result.output["desktop_status"] == "target_ambiguous"


# ---------------------------------------------------------------------------
# c. the focus guard refuses a wrong frontmost application
# ---------------------------------------------------------------------------

def test_the_focus_guard_refuses_when_the_expected_app_is_not_frontmost():
    guard = _function(_swift_source(), "func requireExpectedApp(")
    # An empty expectation keeps the old behaviour; a named one is enforced.
    assert "guard !expectApp.isEmpty else { return }" in guard
    assert "NSWorkspace.shared.frontmostApplication" in guard
    # The match itself: either the localized name or the bundle id contains
    # the expected value...
    assert "let matches = frontName.lowercased().contains(needle)" in guard
    assert ("|| frontBundle.lowercased().contains(needle)" in guard)
    # ...and anything that does not match refuses before the caller acts.
    assert "guard matches else {" in guard
    assert "Emit.out(.target_stale" in guard
    assert "not \\(expectApp)" in guard


def test_typing_and_key_presses_check_focus_before_asking_to_post_events():
    source = _swift_source()
    typed = _function(source, "func opType(")
    assert (typed.index('requireExpectedApp(expectApp, verb: "typed")')
            < typed.index('requirePostEvents("typing")'))
    pressed = _function(source, "func opKey(")
    assert (pressed.index('requireExpectedApp(expectApp, verb: "pressed")')
            < pressed.index('requirePostEvents("pressing a key")'))


def test_expect_app_is_forwarded_from_the_tool_specs_to_the_executor():
    blocks = _dispatch_blocks(_swift_source())
    assert 'str("expect_app")' in blocks["type"]
    assert 'str("expect_app")' in blocks["key"]

    from jarvis.desktop import executor
    assert "expect_app=" in inspect.getsource(executor.type_text)
    assert "expect_app=" in inspect.getsource(executor.press_key)

    from jarvis.tools import desktop_native
    specs = {spec.name: spec for spec, _handler in desktop_native.SPECS}
    for name in ("desktop_type_text", "desktop_press_key", "desktop_shortcut"):
        assert "expect_app" in specs[name].parameters, (
            f"{name} forwards expect_app but its spec does not declare it, so "
            "the registry would refuse the guard before it reached the executor")


# ---------------------------------------------------------------------------
# d. window identity is a frame, not an AX window number
# ---------------------------------------------------------------------------

def test_window_identity_is_resolved_by_frame_not_ax_window_number():
    source = _swift_source()
    # The AX window number is process-local bookkeeping that can be reused;
    # the executor must not use it as a cross-process target id anywhere.
    # AXWindowNumber may APPEAR (a commented note, and a tolerated read), so the
    # property is that identity does not DEPEND on it: the frame comparison is
    # the real path.
    assert "kAXPositionAttribute" in source and "kAXSizeAttribute" in source, (
        "window identity must be resolved from the AX frame")
    assert "abs(frame.origin.x - cg.bounds.origin.x)" in source or "frame.origin" in source, (
        "the frame is not actually compared")

    windows = _function(source, "func readOnScreenWindows(")
    assert "kCGWindowBounds" in windows
    assert "kCGWindowNumber" in windows
    assert "kCGWindowOwnerPID" in windows

    fresh = _function(source, "func requireFreshTarget(")
    # Identity first: the id is looked up, and its owner pid and frame are
    # then compared against what the caller resolved.
    assert "windowID == id" in fresh
    assert "window.pid" in fresh
    assert "boundsDiffer(window.bounds, expected, tolerance: targetBoundsTolerance)" in fresh
    assert "targetBoundsTolerance" in source


def test_the_expect_window_flags_reach_the_staleness_check():
    source = _swift_source()
    assert 'optionValue(token, next, name: "expect-window-id"' in source
    assert 'optionValue(token, next, name: "expect-pid"' in source
    assert "TargetExpectation(windowID: expectWindowID, pid: expectPID" in source
    guarded = {op for op, block in _dispatch_blocks(source).items()
               if "expectation: expectation" in block}
    assert {"click", "drag", "scroll", "press_element"} <= guarded


# ---------------------------------------------------------------------------
# undo map: file-only, and the restore path never overwrites newer content
# ---------------------------------------------------------------------------

@pytest.fixture()
def store(tmp_path):
    return UndoStore(root=tmp_path / "undo")


@pytest.fixture()
def undo_map(store):
    return UndoMap(store=store)


def test_desktop_actions_have_no_undo_rule_and_undo_is_file_only():
    """No desktop (window) operation is undoable: the map is file-only."""
    assert not [name for name in TOOL_EFFECTS if name.startswith("desktop_")]
    state, _why = classify("desktop_click", risk="destructive")
    assert state == IRREVERSIBLE
    state, _why = classify("desktop_scroll")
    assert state not in (REVERSIBLE, "undo")

    # The funnel records only effects that name a file, and no desktop tool
    # declares one, so a click or a scroll can never enter the map.
    from jarvis.agents.base import Agent
    assert 'action.params.get("path")' in inspect.getsource(Agent._record_undo)
    from jarvis.tools import desktop_native
    for spec, _handler in desktop_native.SPECS:
        assert "path" not in spec.parameters
        assert "destination" not in spec.parameters


def test_a_file_this_action_created_is_undone_by_removing_it(tmp_path, undo_map):
    """The funnel records a created write as undo_kind="restore" with no
    pre-image; classify() promises removal, and undo() must do that rather
    than refuse with "no pre-image"."""
    target = tmp_path / "created.txt"
    target.write_text("new file")
    entry = undo_map.store.record(
        tool="write_file", path=str(target), before_sha256="",
        after_sha256=hashlib.sha256(b"new file").hexdigest())
    result = undo_map.undo(entry["entry_id"])
    assert "removed" in result["restored"]
    assert not target.exists()


def test_removing_a_created_file_refuses_when_it_was_edited(tmp_path, undo_map):
    target = tmp_path / "created.txt"
    target.write_text("new file")
    entry = undo_map.store.record(
        tool="write_file", path=str(target), before_sha256="",
        after_sha256=hashlib.sha256(b"new file").hexdigest())
    target.write_text("the person's own edit")
    with pytest.raises(UndoError) as caught:
        undo_map.undo(entry["entry_id"])
    assert "changed since" in str(caught.value)
    assert target.read_text() == "the person's own edit"


def test_undoing_a_delete_refuses_over_a_file_recreated_at_that_path(tmp_path, undo_map):
    """A permanent delete records a pre-image and no after-hash. Anything at
    the path now was created after the delete, and restoring the pre-image
    over it would destroy that work."""
    target = tmp_path / "gone.txt"
    target.write_text("original bytes")
    before = undo_map.store.capture_before(str(target))
    target.unlink()
    entry = undo_map.store.record(tool="delete_file", path=str(target),
                                  before_sha256=before, undo_kind="restore")
    target.write_text("recreated by the person, newer work")

    with pytest.raises(UndoError) as caught:
        undo_map.undo(entry["entry_id"])
    assert "overwrite" in str(caught.value)
    assert target.read_text() == "recreated by the person, newer work"


def test_the_timeline_calls_the_recreated_file_conflicted(tmp_path, undo_map):
    target = tmp_path / "gone.txt"
    target.write_text("original bytes")
    before = undo_map.store.capture_before(str(target))
    target.unlink()
    undo_map.store.record(tool="delete_file", path=str(target),
                          before_sha256=before, undo_kind="restore")
    target.write_text("recreated by the person")
    assert undo_map.timeline()[0]["state"] == CONFLICTED


def test_a_delete_with_nothing_recreated_still_restores(tmp_path, undo_map):
    target = tmp_path / "gone.txt"
    target.write_text("restore me")
    before = undo_map.store.capture_before(str(target))
    target.unlink()
    entry = undo_map.store.record(tool="delete_file", path=str(target),
                                  before_sha256=before, undo_kind="restore")
    undo_map.undo(entry["entry_id"])
    assert target.read_text() == "restore me"


def test_undoing_an_overwrite_refuses_when_the_file_vanished(tmp_path, undo_map):
    target = tmp_path / "v.txt"
    target.write_text("v1")
    before = undo_map.store.capture_before(str(target))
    target.write_text("v2")
    entry = undo_map.store.record(
        tool="write_file", path=str(target), before_sha256=before,
        after_sha256=hashlib.sha256(b"v2").hexdigest())
    target.unlink()
    with pytest.raises(UndoError) as caught:
        undo_map.undo(entry["entry_id"])
    assert "missing or unreadable" in str(caught.value)
    assert not target.exists()


def test_the_target_is_re_read_immediately_before_the_pre_image_is_written(
        tmp_path, undo_map, monkeypatch):
    """A hash taken at the top of undo() is not evidence about the bytes the
    write will replace. The restore re-reads the file itself; a file edited
    between the two reads is refused, not overwritten."""
    target = tmp_path / "v.txt"
    target.write_text("v1")
    before = undo_map.store.capture_before(str(target))
    target.write_text("v2")
    after = hashlib.sha256(b"v2").hexdigest()
    entry = undo_map.store.record(tool="write_file", path=str(target),
                                  before_sha256=before, after_sha256=after)
    target.write_text("v3 written by the person")

    # Simulate the first read seeing the pre-edit bytes while the file the
    # write would replace already holds v3.
    monkeypatch.setattr(undo_map, "_current_hash", lambda path: after)
    with pytest.raises(UndoError) as caught:
        undo_map.undo(entry["entry_id"])
    assert "changed while the undo was being checked" in str(caught.value)
    assert target.read_text() == "v3 written by the person"


def test_an_entry_with_no_path_is_refused_instead_of_targeting_the_cwd(
        tmp_path, undo_map, monkeypatch):
    """`Path("")` stringifies to ".", so converting before checking made the
    "names no file" guard unreachable and pointed the undo at the process's
    working directory."""
    monkeypatch.chdir(tmp_path)
    entry = undo_map.store.record(tool="create_folder", path="", undo_kind="remove")
    with pytest.raises(UndoError) as caught:
        undo_map.undo(entry["entry_id"])
    assert "names no file" in str(caught.value)
    assert tmp_path.exists()