"""The clipboard observer's invariants, pinned as cheap greps on the Swift.

The GUI cannot run in this environment, so the properties that are easy to
lose in a later edit are asserted against the source instead. Each test names
the failure it exists to prevent:

* Detection must use `changeCount`, not a tight poll of the string contents.
* Password-manager markers must be honored before content is read.
* `stop()` must exist and invalidate the timer, or capture can never be
  turned off without quitting.
* The observer itself must not talk to the network. Sending is the view's
  decision; an observer that POSTs is a privacy bug waiting to happen.
* No event tap or global keyboard monitor: observing keystrokes to detect a
  copy is both the wrong mechanism and a much larger permission ask.

These are structural assertions, not behavioural proof. The behaviour is
verified by review and by `swift build`; the tests stop a regression that
would silently re-introduce polling, a leak, or an upload.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OBSERVER = ROOT / "macos" / "Vantage" / "Sources" / "Services" / "ClipboardObserver.swift"
VIEW = ROOT / "macos" / "Vantage" / "Sources" / "Views" / "ClipboardView.swift"


def _observer_source() -> str:
    assert OBSERVER.exists(), f"missing {OBSERVER}"
    return OBSERVER.read_text(encoding="utf-8")


def test_detects_changes_with_the_pasteboard_change_count():
    src = _observer_source()
    assert "changeCount" in src, "the observer must detect writes via changeCount"
    # The count is compared before any content is read: the guard returns
    # without touching the string when nothing changed.
    assert "guard count != lastChangeCount else { return }" in src, \
        "an unchanged clipboard must cost nothing and read no content"


def test_honors_concealed_and_transient_pasteboard_markers():
    src = _observer_source()
    assert "org.nspasteboard.ConcealedType" in src, \
        "password managers mark secrets ConcealedType; ignoring it records them"
    assert "org.nspasteboard.TransientType" in src, \
        "TransientType is scratch content and must not be recorded"


def test_stop_invalidates_the_timer():
    src = _observer_source()
    assert "func stop()" in src, "the observer needs an explicit stop()"
    assert "timer?.invalidate()" in src, "stop() must invalidate the timer"


def test_observer_makes_no_network_calls():
    src = _observer_source()
    for forbidden in ("URLSession", "http://", "https://", "URLRequest"):
        assert forbidden not in src, \
            f"the observer must not perform network I/O (found {forbidden!r}); " \
            "sending is a separate concern owned by the view"


def test_observer_does_not_monitor_events_or_keys():
    src = _observer_source()
    for forbidden in ("CGEventTap", "addGlobalMonitorForEvents",
                      "addLocalMonitorForEvents", "CGEvent("):
        assert forbidden not in src, \
            f"the observer must not tap events or keyboard input (found {forbidden!r})"


def test_view_runs_the_observer_only_while_capture_is_on_and_unpaused():
    src = VIEW.read_text(encoding="utf-8")
    assert "ClipboardObserver.shared.start()" in src, "the view never starts the observer"
    assert "ClipboardObserver.shared.stop()" in src, "the view never stops the observer"
    assert ".enabled == true && status?.paused == false" in src, \
        "the observer must run only when history is enabled and not paused"


def test_view_hands_captures_to_the_backend_and_ignores_refusals():
    src = VIEW.read_text(encoding="utf-8")
    assert "onCaptured" in src, "the view must install the capture callback"
    assert "/clipboard/capture" in src, "captured text must be posted to the store"
    # A 4xx is a refusal (credential filter, capture off), not a UI error.
    assert "(400..<500).contains(code)" in src, \
        "a refused capture must be ignored, not shown as an error"


def test_view_does_not_log_clipboard_content():
    src = VIEW.read_text(encoding="utf-8")
    # The captured text is posted, never printed or logged.
    for forbidden in ("print(text", "NSLog(text", "os_log", "Logger("):
        assert forbidden not in src, \
            f"clipboard content must never be logged (found {forbidden!r})"
