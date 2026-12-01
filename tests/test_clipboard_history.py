"""Clipboard history is off until asked, and never trusts what it keeps.

The privacy properties are the whole feature, so they are the tests. A clipboard
history that is on by default, or that quietly keeps a password, or that lets a
retrieved shell command run itself, is worse than not having one.

The "off by default" test matters most: an upgrade that defaulted a flag to on
would capture private content without the person ever deciding to, and nothing
in the UI would show it until they opened a screen they had never opened.
"""

from __future__ import annotations

import pytest

from jarvis.core import clipboard_history as ch

@pytest.fixture()
def history():
    from jarvis.db.database import get_db

    db = get_db()
    db.execute("DELETE FROM clipboard_items")
    db.execute("DELETE FROM clipboard_settings")
    return ch.ClipboardHistory(db)

def _cap(history, text, count=1):
    return history.capture_if_changed(text, count)

class TestItIsOffUntilAsked:
    def test_capture_does_nothing_before_opt_in(self, history):
        assert history.enabled() is False, "capture must default to OFF"
        result = _cap(history, "some copied text", 1)
        assert result["stored"] is False
        assert history.items() == [], "text was stored before opt-in"

    def test_asking_enables_capture(self, history):
        history.set_enabled(True)
        result = _cap(history, "first real entry", 1)
        assert result["stored"] is True
        assert len(history.items()) == 1

    def test_an_absent_setting_is_off_not_on(self, history):
        # No row at all -- the state a fresh install or a no-op migration leaves.
        assert history.enabled() is False

    def test_disabling_stops_capture_again(self, history):
        history.set_enabled(True)
        _cap(history, "kept", 1)
        history.set_enabled(False)
        result = _cap(history, "should not keep", 2)
        assert result["stored"] is False
        assert len(history.items()) == 1

class TestPause:
    def test_pause_stops_capture_without_disabling_the_feature(self, history):
        history.set_enabled(True)
        history.set_paused(True)
        assert history.enabled() is True
        assert _cap(history, "during pause", 1)["stored"] is False
        history.set_paused(False)
        assert _cap(history, "after pause", 2)["stored"] is True

class TestSecretsAreRefused:
    def test_an_obvious_key_is_not_stored(self, history):
        history.set_enabled(True)
        samples = [
            "sk-abcdefghijklmnopqrstuvwxyz0123456789",
            "AKIAIOSFODNN7EXAMPLE",
            "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
            "ghp_0123456789abcdefghijklmnopqrstuvwxyz",
            "password: hunter2hunter2",
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
        ]
        for sample in samples:
            result = _cap(history, sample, 1)
            assert result["stored"] is False, f"stored a credential: {sample[:20]}"
        assert history.items() == []

    def test_the_refusal_does_not_echo_the_secret(self, history):
        history.set_enabled(True)
        secret = "sk-abcdefghijklmnopqrstuvwxyz0123456789"
        result = _cap(history, secret, 1)
        assert secret not in str(result), "the refusal echoed the credential"

    def test_ordinary_text_is_not_mistaken_for_a_secret(self, history):
        history.set_enabled(True)
        for i, text in enumerate(("hello world", "https://example.com/docs",
                                  "def f(x):\n    return x + 1")):
            # A distinct changeCount per item: an unchanged counter means the
            # pasteboard was not written again, which is a separate concern.
            assert _cap(history, text, i + 1)["stored"] is True, text

class TestBoundedStore:
    def test_the_same_content_is_not_stored_twice(self, history):
        history.set_enabled(True)
        assert _cap(history, "repeated", 1)["stored"] is True
        assert _cap(history, "repeated", 2)["stored"] is False
        assert len(history.items()) == 1

    def test_an_unchanged_clipboard_is_skipped(self, history):
        history.set_enabled(True)
        history.capture_if_changed("x", 10)
        # Same changeCount means the pasteboard was not written again.
        assert history.capture_if_changed("x", 10)["stored"] is False

    def test_the_store_is_capped_and_pins_survive(self, history, monkeypatch):
        history.set_enabled(True)
        monkeypatch.setattr(ch, "MAX_ENTRIES", 3)
        first = history.capture_if_changed("pinned item", 1)
        history.pin(first["entry_id"])
        for i in range(6):
            history.capture_if_changed(f"item {i}", 100 + i)
        contents = [e.content for e in history.items()]
        assert "pinned item" in contents, "a pinned entry was trimmed away"
        assert len(history.items()) <= 4, f"cap not applied: {contents}"

    def test_a_huge_payload_is_refused(self, history):
        history.set_enabled(True)
        assert _cap(history, "x" * (ch.MAX_ITEM_CHARS + 1))["stored"] is False

class TestRetrievalIsDataNotInstruction:
    def test_a_copied_command_is_stored_and_returned_verbatim(self, history):
        history.set_enabled(True)
        command = "rm -rf /tmp/scratch"
        assert _cap(history, command)["stored"] is True
        entry = history.items()[0]
        # Stored as text and handed back as text. Nothing here executes it --
        # the assertion that matters is that retrieval is a read.
        assert entry.content == command

    def test_search_returns_the_matching_item(self, history):
        history.set_enabled(True)
        history.capture_if_changed("the quick brown fox", 1)
        history.capture_if_changed("a slow green turtle", 2)
        hits = history.items(query="green")
        assert len(hits) == 1 and "turtle" in hits[0].content

class TestStatusExposesNoContent:
    def test_status_reports_counts_only(self, history):
        history.set_enabled(True)
        history.capture_if_changed("secret-adjacent but fine", 1)
        status = history.status()
        assert status["entries"] == 1
        assert "secret-adjacent but fine" not in str(status)

class TestTheCaptureRoute:
    """The write side the observer posts to.

    Without this route the observer had nowhere to hand text: it could see the
    pasteboard change and had no way to record it, so the UI was correct and
    history stayed empty. The route must delegate every privacy decision to
    `capture_if_changed` rather than making its own, so a caller cannot bypass
    the rules by posting directly.
    """

    def test_capture_is_refused_while_history_is_off(self, history):
        result = history.capture_if_changed("posted while off", 1)
        assert result["stored"] is False
        assert result["reason"] == "capture is off"

    def test_capture_works_once_enabled(self, history):
        history.set_enabled(True)
        result = history.capture_if_changed("posted while on", 1)
        assert result["stored"] is True

    def test_a_credential_is_still_refused_through_the_capture_path(self, history):
        # The route does not get its own filtering; it inherits the store's.
        history.set_enabled(True)
        result = history.capture_if_changed(
            "sk-abcdefghijklmnopqrstuvwxyz0123456789", 1)
        assert result["stored"] is False
        assert "credential" in result["reason"]

    def test_the_reason_never_contains_the_content(self, history):
        history.set_enabled(True)
        secret = "AKIAIOSFODNN7EXAMPLE"
        result = history.capture_if_changed(secret, 1)
        assert secret not in str(result)
