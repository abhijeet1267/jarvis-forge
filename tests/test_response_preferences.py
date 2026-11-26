"""Response preferences must be a real control, not a stored label.

The failure this file guards is the one the campaign names explicitly: a setting
that persists a value, reports it as enabled, and changes nothing. These tests
drive the store directly and check the three things that make it real —
validation, persistence, and that the running settings object is actually
mutated.
"""

from __future__ import annotations

import json
import os

import pytest

from jarvis.core import response_preferences as rp


@pytest.fixture()
def home(tmp_path):
    return tmp_path


def test_defaults_match_the_policy_defaults(home):
    assert rp.current(home=home) == {
        "response_depth": "balanced",
        "memory_recall_mode": "balanced",
    }


def test_save_persists_and_reports(home):
    entry = rp.save("response_depth", "deep", home=home)
    assert entry["value"] == "deep"
    assert entry["stored"] == "deep"
    assert entry["awaiting_restart"] is False
    assert rp.current(home=home)["response_depth"] == "deep"

    raw = json.loads((home / "response_preferences.json").read_text())
    assert raw["response_depth"] == "deep"


def test_every_allowed_value_is_accepted(home):
    for value in rp.DEPTHS:
        assert rp.save("response_depth", value, home=home)["value"] == value
    for value in rp.MEMORY_MODES:
        assert rp.save("memory_recall_mode", value, home=home)["value"] == value


def test_out_of_vocabulary_is_refused_with_the_allowed_list(home):
    with pytest.raises(ValueError) as exc:
        rp.save("response_depth", "enormous", home=home)
    message = str(exc.value)
    assert "must be one of" in message
    for value in rp.DEPTHS:
        assert value in message


def test_unknown_key_is_refused(home):
    with pytest.raises(ValueError) as exc:
        rp.save("verbose_mode", "yes", home=home)
    assert "unknown response setting" in str(exc.value)


def test_environment_pin_wins_and_the_write_is_refused(home, monkeypatch):
    monkeypatch.setenv("JARVIS_MEMORY_RECALL_MODE", "light")
    with pytest.raises(ValueError) as exc:
        rp.save("memory_recall_mode", "deep", home=home)
    # A stored value could never take effect while the variable is set, so
    # accepting the write would make the settings screen lie.
    assert "pinned by" in str(exc.value)


def test_a_malformed_file_is_no_preference_not_a_crash(home):
    (home / "response_preferences.json").write_text("{ this is not json")
    assert rp.current(home=home)["response_depth"] == "balanced"
    # And a write still works afterwards.
    assert rp.save("response_depth", "concise", home=home)["value"] == "concise"


def test_an_out_of_vocabulary_stored_value_is_ignored(home):
    (home / "response_preferences.json").write_text(
        json.dumps({"response_depth": "enormous"}))
    assert rp.current(home=home)["response_depth"] == "balanced"


def test_save_mutates_the_live_settings_object(home):
    """The point of the control: the running process must see the new value."""

    class Settings:
        response_depth = "balanced"
        memory_recall_mode = "balanced"

    settings = Settings()
    rp.save("response_depth", "detailed", settings=settings, home=home)
    assert settings.response_depth == "detailed", (
        "a saved preference that does not reach the object the orchestrator reads "
        "is the toggle-only-a-label failure")


def test_the_two_depths_build_different_instructions():
    """A depth that produces identical text is decorative."""
    from jarvis.core import response_policy

    built = {d: response_policy.build(d) for d in rp.DEPTHS}
    assert len(set(built.values())) == len(rp.DEPTHS)
    assert "fewest words" in built["concise"]
    assert "thorough treatment" in built["deep"]