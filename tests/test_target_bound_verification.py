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
    """Case B: the mission's own document is empty, a neighbour has the text."""
    fake({1: "", 2: "Vantage connected mission"})
    obs = oa.observe_desktop_text("TextEdit", "", "Vantage connected mission",
                                  role="AXTextArea")
    # The other window genuinely holds it, so this is ambiguous -- not a pass
    # for the mission's document. Either way it must not be VERIFIED.
    assert obs.status != "verified", obs.detail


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