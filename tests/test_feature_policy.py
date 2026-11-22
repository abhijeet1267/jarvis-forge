"""Capability-state rules for the two feature flags.

These pin the contract the settings screen depends on: environment outranks a
stored preference, a malformed preferences file reads as "no preference" rather
than raising, saving is atomic and preserves other keys, and the described order
and shape are stable. They use a ``tmp_path`` home and monkeypatched environment
so they never touch the developer's real profile.
"""

from __future__ import annotations

import json

import pytest

from jarvis.core import feature_policy


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Start every test with neither flag pinned by the environment."""
    monkeypatch.delenv("JARVIS_VOICE_OPERATOR_V2_ENABLED", raising=False)
    monkeypatch.delenv("JARVIS_COMMAND_MISSION_MODE", raising=False)


def _voice(entries):
    return next(e for e in entries if e["key"] == "voice_operator_v2")


def test_no_preference_no_env_is_disabled_default(tmp_path):
    entries = feature_policy.describe(home=tmp_path)
    voice = _voice(entries)
    assert voice["state"] == "disabled"
    assert voice["source"] == "default"
    assert voice["effective"] is False
    assert voice["preference"] is None
    assert voice["env_pinned"] is False


def test_preference_true_is_enabled_from_preference(tmp_path):
    (tmp_path / "feature_preferences.json").write_text(
        json.dumps({"voice_operator_v2": True}), encoding="utf-8"
    )
    voice = _voice(feature_policy.describe(home=tmp_path))
    assert voice["state"] == "enabled"
    assert voice["source"] == "preference"
    assert voice["effective"] is True
    assert voice["preference"] is True


def test_env_overrides_false_preference(tmp_path, monkeypatch):
    (tmp_path / "feature_preferences.json").write_text(
        json.dumps({"voice_operator_v2": False}), encoding="utf-8"
    )
    monkeypatch.setenv("JARVIS_VOICE_OPERATOR_V2_ENABLED", "true")
    voice = _voice(feature_policy.describe(home=tmp_path))
    assert voice["effective"] is True
    assert voice["source"] == "env"
    assert voice["env_pinned"] is True


def test_save_preference_refuses_when_env_pinned(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_VOICE_OPERATOR_V2_ENABLED", "1")
    with pytest.raises(ValueError, match="environment"):
        feature_policy.save_preference("voice_operator_v2", True, home=tmp_path)


def test_save_preference_is_atomic_and_preserves_other_keys(tmp_path):
    path = tmp_path / "feature_preferences.json"
    path.write_text(json.dumps({"command_mission": False, "future": 1}), encoding="utf-8")

    entry = feature_policy.save_preference("voice_operator_v2", True, home=tmp_path)

    # The returned entry reflects what describe() now says for that key.
    assert entry["key"] == "voice_operator_v2"
    assert entry["effective"] is True

    # The file parses as valid JSON and every prior key survived.
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"command_mission": False, "future": 1, "voice_operator_v2": True}

    # No temp files were left behind next to the target.
    assert sorted(p.name for p in tmp_path.iterdir()) == [path.name]


def test_malformed_json_reads_as_none(tmp_path):
    (tmp_path / "feature_preferences.json").write_text("{not valid json", encoding="utf-8")
    voice = _voice(feature_policy.describe(home=tmp_path))
    assert voice["preference"] is None
    assert voice["state"] == "disabled"
    assert voice["source"] == "default"


def test_describe_returns_both_keys_in_order(tmp_path):
    entries = feature_policy.describe(home=tmp_path)
    assert [e["key"] for e in entries] == ["voice_operator_v2", "command_mission"]
    # Every documented key is present on every entry.
    expected = {
        "key", "label", "description", "state", "effective", "preference",
        "source", "env_pinned", "restart_required", "accepted", "blockers", "reason",
    }
    for entry in entries:
        assert expected <= set(entry)


def test_save_preference_unknown_key_raises(tmp_path):
    with pytest.raises(ValueError):
        feature_policy.save_preference("does_not_exist", True, home=tmp_path)


# ---------------------------------------------------------------------------
# The preference must actually reach the running settings
# ---------------------------------------------------------------------------

def test_a_stored_preference_changes_the_settings_it_names(tmp_path):
    """A toggle that only persists a file is a lie; this is the bridge.

    `describe()` can report `effective: true` from the preference file while the
    process keeps running the old code path, because the only thing that ever read
    these fields was pydantic at construction time. `apply_preferences_to` is what
    closes that gap, so this test drives a real Settings object and asserts the
    attribute moved.
    """
    import json

    from jarvis.config import Settings
    from jarvis.core import feature_policy as fp

    (tmp_path / "feature_preferences.json").write_text(
        json.dumps({"voice_operator_v2": True, "command_mission": True}))

    settings = Settings(home=tmp_path)
    fp.apply_preferences_to(settings)

    assert settings.voice_operator_v2_enabled is True
    assert settings.command_mission_mode is True


def test_an_environment_variable_still_outranks_a_preference(tmp_path, monkeypatch):
    """Pinned per field: the pinned one is skipped, the free one is applied."""
    import json

    from jarvis.config import Settings
    from jarvis.core import feature_policy as fp

    (tmp_path / "feature_preferences.json").write_text(
        json.dumps({"voice_operator_v2": True, "command_mission": True}))
    monkeypatch.setenv("JARVIS_VOICE_OPERATOR_V2_ENABLED", "0")

    settings = Settings(home=tmp_path)
    fp.apply_preferences_to(settings)

    assert settings.voice_operator_v2_enabled is False, "the env var must win"
    assert settings.command_mission_mode is True, "an unpinned field still applies"


def test_a_malformed_preference_file_does_not_break_startup(tmp_path):
    from jarvis.config import Settings
    from jarvis.core import feature_policy as fp

    (tmp_path / "feature_preferences.json").write_text("{ this is not json")
    settings = Settings(home=tmp_path)
    fp.apply_preferences_to(settings)  # must not raise

    assert settings.voice_operator_v2_enabled is False
