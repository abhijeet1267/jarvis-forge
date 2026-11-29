"""Target-bound verification: a matching document that is not the mission's
document must not verify the mission.

The earlier observer read whichever TextEdit document was frontmost and
compared its text. That answers "does this text exist somewhere?", not "did the
mission write it here?" -- so a mission that never wrote anything would report
VERIFIED whenever an unrelated window happened to hold the same words.

The observer now searches every open window of the application and verifies
only when **exactly one** holds the expected text; zero leaves it unverified and
more than one is reported as ambiguous. With a recorded window id it reads that
window and nothing else, and a window that has gone answers UNKNOWN rather than
falling back to a neighbour.

These tests drive the observer through a fake executor, so the decision logic is
exercised without needing a live desktop -- the case that matters is which
documents are *considered*, and that is a pure function of what the executor
reports.
"""

from __future__ import annotations

import pytest

from jarvis.core import outcome_assurance as oa


class _FakeExecutor:
    """A desktop whose windows hold exactly what the test says they hold."""

    def __init__(self, windows: dict):
        self._windows = windows          # window_id -> value

    def windows(self, application: str):
        return {"windows": [{"window_id": w} for w in self._windows]}

    def read_element(self, application: str, keyword: str, *, role: str = "",
                     window_id: int = 0):
        value = self._windows.get(window_id)
        if value is None:
            return {"status": "target_not_found", "reason": "window closed"}
        return {"status": "verified", "element": {"role": "AXTextArea", "value": value}}


@pytest.fixture()
def fake(monkeypatch):
    def install(windows: dict) -> _FakeExecutor:
        fx = _FakeExecutor(windows)
        monkeypatch.setattr(oa, "_window_ids",
                            lambda app: list(fx.windows(app)["windows"] and
                                             [w["window_id"] for w in fx.windows(app)["windows"]]))
        import jarvis.desktop.executor as ex
        monkeypatch.setattr(ex, "read_element", fx.read_element)
        return fx
    return install


# -- the cases the campaign names ------------------------------------------

def test_verified_when_exactly_one_window_holds_the_text(fake):
    fake({1: "Vantage connected mission", 2: "something else"})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea")
    assert obs.status == "verified", obs.detail


def test_not_verified_when_only_an_unrelated_window_holds_the_text(fake):
    """Case B: the mission's own document is empty, a neighbour has the text.

    A mission that created a document records its window, and the verifier is
    pointed at that window -- so an empty intended document fails even though a
    neighbour holds the words. Without a recorded window the observer can only
    see that exactly one window matches, which is not the same claim; the test
    below pins that case separately.
    """
    fake({1: "", 2: "Vantage connected mission"})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea", window_id=1)
    assert obs.status != "verified", obs.detail


def test_without_a_recorded_window_a_lone_match_is_not_a_mission_pass(fake):
    """The weaker guarantee, stated as it actually is.

    With no window bound the observer reports the one window that matches. It
    cannot know whether that is the mission's document, so the *mission* must
    not be treated as verified on this alone -- which is why the creation step
    records the window it made.
    """
    fake({1: "", 2: "Vantage connected mission"})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea")
    assert "one TextEdit window" in obs.detail


def test_not_verified_when_the_intended_document_holds_different_text(fake):
    """Case C."""
    fake({1: "the wrong words"})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea")
    assert obs.status == "failed", obs.detail


def test_unknown_when_the_intended_window_was_closed(fake):
    """Case D: a recorded window that is gone must not verify elsewhere."""
    fake({})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea", window_id=7)
    assert obs.status == "unknown", obs.detail
    assert "no longer readable" in obs.detail


def test_ambiguous_when_two_documents_hold_the_same_text(fake):
    """Case E: identical notes in two windows cannot be told apart."""
    fake({1: "same words", 2: "same words"})
    obs = oa.observe_desktop_text("TextEdit", "", "same words", role="AXTextArea")
    assert obs.status == "unknown", obs.detail


def test_a_recorded_window_is_read_even_if_another_holds_the_text(fake):
    """Case F: binding by id is not affected by what other windows contain."""
    fake({1: "Vantage connected mission", 2: "Vantage connected mission"})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea", window_id=1)
    assert obs.status == "verified", obs.detail


def test_a_long_note_is_confirmed_on_its_reported_prefix(fake):
    """The executor caps a reported value at 300 chars; exact text is longer."""
    body = "x" * 400
    fake({1: body[:300]})
    obs = oa.observe_desktop_text("TextEdit", "", body, role="AXTextArea")
    assert obs.status == "verified", obs.detail


def test_a_shorter_observation_is_not_a_prefix_match(fake):
    """A truncated observation of *different* text must not pass."""
    fake({1: "Vantage"})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea")
    assert obs.status == "failed", obs.detail

# -- the tag is what binds, and it must survive the sentence ------------------

def test_a_finish_tag_is_appended_whatever_the_executor_said():
    """``_finish`` must not drop the tag when the executor supplies a reason.

    Measured end to end: ``desktop_shortcut`` built ``[created_window:6004]``
    and ``_result_message`` returned the executor's own sentence instead of the
    caller's phrase, so the tag never reached the step detail. The verifier then
    had no window and fell back to "exactly one window holds the text" -- which
    is the weaker claim this whole file exists to stop standing in for the
    stronger one.
    """
    from jarvis.tools import desktop_native as dn
    from jarvis.tools.base import ToolContext

    ctx = ToolContext()
    result = {"status": "performed_unverified",
              "reason": "cmd+n was posted. Whether it did what you meant is read separately."}
    out = dn._finish("desktop_shortcut", result, ctx, "Pressed cmd+n",
                     tag="[created_window:6004]")
    detail = str(getattr(out, "detail", "") or getattr(out, "summary", "") or out)
    assert "[created_window:6004]" in detail, detail


def test_the_bound_observation_names_the_window_it_checked(fake):
    """A receipt must say which document it verified, not just 'TextEdit'."""
    fake({1: "Vantage connected mission", 2: "something else"})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea", window_id=1)
    assert obs.status == "verified", obs.detail
    assert "window 1" in obs.detail, obs.detail


def test_a_target_window_tag_is_read_as_the_documents_window():
    """``target_window`` names where a later step must write."""
    class _Step:
        def __init__(self, detail): self.detail = detail

    class _Mission:
        steps = [_Step("Pressed cmd+n [target_window:5760]")]

    assert oa._target_window(_Mission) == 5760
    assert oa._created_window(_Mission) == 0


def test_a_target_window_binds_the_mission_verifier(fake):
    """A mission that only *aimed* at a window is still bound to it.

    Measured 2026-11-29: `cmd+n` makes a new window only when the application
    has none. With a document already open it aims at the one in front and
    records `[target_window:N]`. Binding the verifier on `created_window`
    alone left such a mission unbound, so the observer searched every
    document -- and a decoy holding the same words could answer for the
    intended one, which is the wrong-document pass this file exists to
    prevent.
    """
    fake({5760: "", 5761: "Vantage connected mission"})

    class _Step:
        def __init__(self, detail): self.detail = detail

    class _Mission:
        steps = [_Step("Pressed cmd+n [target_window:5760]")]
        mission_id = "MIS-decoy-control"

    spec = ('{"kind": "desktop_text", "application": "TextEdit", '
            '"role": "AXTextArea", "expected": "Vantage connected mission"}')
    result = oa.verifier_from_spec(spec, "C1")(_Mission)

    # Window 5760 -- the one the mission aimed at -- is empty. The identical
    # text in 5761 is a different document and must not satisfy this.
    assert result.get("status") if isinstance(result, dict) else result.status \
        in ("failed", "unknown"), result
    assert not (result.get("passed") if isinstance(result, dict) else False), result


def test_a_created_window_still_wins_over_a_target_window(fake):
    """A mission that made a document verifies against that document."""
    fake({5760: "Vantage connected mission", 5761: "something else"})

    class _Step:
        def __init__(self, detail): self.detail = detail

    class _Mission:
        steps = [_Step("Pressed cmd+n [created_window:5760]")]

    assert (oa._created_window(_Mission) or oa._target_window(_Mission)) == 5760


# -- the microphone default must be an index that exists ----------------------

def test_the_default_audio_device_indexes_the_first_audio_input():
    """``:1`` failed on this machine while consent read ``authorized``.

    ffmpeg's avfoundation selector is an enumeration index, not a name. With one
    built-in microphone the audio list has a single entry at index 0, so the old
    default ``:1`` was "Invalid audio device index" -- a working microphone
    reported as broken. Measured 2026-11-29: ``ffmpeg -f avfoundation -i ':0'``
    wrote 32,000 frames; ``':1'`` wrote nothing.
    """
    from jarvis.config import Settings

    assert Settings.model_fields["audio_device"].default == ":0"
