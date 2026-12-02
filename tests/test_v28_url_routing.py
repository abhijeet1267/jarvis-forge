"""An explicit URL goes to the controlled browser, not to the installed app.

Observed on a live backend before this was fixed:
"open http://127.0.0.1:PORT/ in the browser" routed to `open_app`, launched Google
Chrome, and answered "Google Chrome is open on your macos machine." The automated
session the sentence asked for was never created, so the follow-up "read this page"
correctly answered "There is no page open in this conversation."

Two routing rules claimed the sentence and both were wrong for it: the document
rule read the URL as a path opened with an app named "browser" (which does not
resolve and fell through), and the app rule matched the literal word "browser".

The fix keeps "open my browser" an app request -- a bare app name is not a page --
and takes over only when an explicit http(s) scheme is present.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def planner(tmp_path, monkeypatch):
    from jarvis.config import get_settings
    from jarvis.core.orchestrator import JarvisCore

    # Point the shared settings at a scratch workspace and let monkeypatch
    # restore it. The original assigned without restoring, leaking the workspace
    # into every later test that resolves a bare path against `file_workspace`.
    monkeypatch.setattr(get_settings(), "file_workspace", str(tmp_path))
    return JarvisCore().planner


def _intent(planner, sentence):
    return planner.parse(sentence)


def _first_params(plan):
    return (plan.actions[0].params if plan.actions else {}) or {}


def test_an_explicit_url_with_browser_wording_opens_a_session(planner):
    got = _intent(planner, "open http://127.0.0.1:8080/ in the browser")
    assert got.intent == "browser_open", f"routed to {got.intent!r} instead"
    assert _first_params(got).get("url")


def test_a_loopback_url_is_recognised_without_a_tld(planner):
    """127.0.0.1 has no TLD, so the domain pattern alone never saw it."""
    got = _intent(planner, "open https://localhost:3000/ in the browser")
    assert got.intent == "browser_open"
    assert "localhost" in _first_params(got).get("url", "")


def test_opening_a_browser_by_name_is_still_an_app_request(planner):
    """No scheme means no page. This must not become a browser navigation."""
    got = _intent(planner, "open the browser")
    assert got.intent != "browser_open", (
        "a bare 'open the browser' names an application, not a page")


def test_a_url_inside_a_read_sentence_also_reaches_the_browser(planner):
    got = _intent(planner, "read http://127.0.0.1:9000/ for me")
    # Whatever route it takes, it must not be a file read of a URL-shaped name.
    assert got.intent in {"browser_open", "browser_read"}, got.intent
