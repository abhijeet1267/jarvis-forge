"""Capability-state model for feature flags that a person can turn on.

Two flags exist today -- ``voice_operator_v2_enabled`` and ``command_mission_mode``
-- and both are off by default. A settings screen needs more than the raw booleans
the process holds: it needs to say whether a switch is actually in effect, whether
the environment has pinned it, and whether changing it will only take hold after a
restart. This module answers those questions from a single place so the UI and any
future caller agree on the rules instead of each re-deriving them.

The one rule that shapes everything here is precedence: an exported ``JARVIS_*``
environment variable outranks a stored preference, mirroring
``jarvis.config._overlay_ai_selection``. A person who exported a variable meant it,
and a toggle must not silently win over it. ``save_preference`` therefore refuses
to store a preference for a capability the environment already pins, rather than
writing a value that would silently never apply.

This module only *describes* state. It never writes the settings the running
process reads; applying a stored preference to those settings is the caller's job.
That keeps it a pure read of flags that already exist.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

#: Whether each capability's acceptance suite has passed. This is deliberately
#: separate from the runtime ``state``: a capability can be switched on and working
#: while its acceptance evidence is still outstanding, and the UI should render that
#: honestly instead of pretending the flag is unusable ("blocked") or fully blessed.
ACCEPTED: dict[str, bool] = {
    "voice_operator_v2": True,
    "command_mission": False,
}

#: The filename, under the data home, that holds the stored preferences. Kept as a
#: JSON object shaped ``{"voice_operator_v2": true, "command_mission": false}``.
_PREFERENCE_FILE = "feature_preferences.json"

#: The environment strings pydantic-settings treats as true for a ``bool`` field.
#: Parsed here rather than read from ``Settings`` because ``env_pinned`` must reflect
#: the raw environment, not the value a process happened to load at start-up.
_TRUE_TOKENS = frozenset({"1", "true", "t", "yes", "y", "on"})


@dataclass(frozen=True)
class _Capability:
    """A flag plus the strings a settings screen renders for it."""

    key: str
    label: str
    description: str
    attr: str  # the ``Settings`` field that drives runtime behaviour
    env: str  # the environment variable that pins it
    #: Set when the build cannot run the capability at all; empty means supported.
    unsupported_reason: str = ""


_CAPABILITIES: tuple[_Capability, ...] = (
    _Capability(
        key="voice_operator_v2",
        label="Voice Operator V2",
        description=(
            'Resolve follow-up references like "it" from what the previous '
            "mission actually verified."
        ),
        attr="voice_operator_v2_enabled",
        env="JARVIS_VOICE_OPERATOR_V2_ENABLED",
    ),
    _Capability(
        key="command_mission",
        label="Mission-Backed Commands",
        description=(
            "Run a command's actions through MissionRunner so each step and "
            "condition is recorded and checked."
        ),
        attr="command_mission_mode",
        env="JARVIS_COMMAND_MISSION_MODE",
    ),
)

_CAPABILITIES_BY_KEY: dict[str, _Capability] = {c.key: c for c in _CAPABILITIES}

#: The capability keys, in display order. Exported so a route can tell "no such
#: capability" (404) apart from "this capability is refused" (409) before it writes;
#: `save_preference` raises the same ValueError for both, and a caller that cannot
#: distinguish them reports the wrong status to a client.
KEYS: tuple[str, ...] = tuple(c.key for c in _CAPABILITIES)


def _resolve_home(settings: object, home: Optional[Path]) -> Path:
    """The data directory to read preferences from, in the documented order.

    An explicit ``home`` wins; otherwise the passed settings' ``home``; otherwise a
    fresh ``Settings`` only to locate the default directory. ``Settings`` is imported
    lazily so this module never joins a config import cycle at load time.
    """
    if home is not None:
        return Path(home).expanduser()
    if settings is not None:
        return Path(settings.home).expanduser()  # type: ignore[attr-defined]
    from jarvis.config import Settings

    return Path(Settings().home).expanduser()


def _load_preferences(home: Path) -> dict:
    """Read the stored preferences, treating anything unreadable as "none stored".

    A missing, malformed, or non-object file must read as an empty mapping: a
    corrupt preferences file must never raise in the settings screen or, worse,
    silently disable a feature the person relies on.
    """
    try:
        raw = (home / _PREFERENCE_FILE).read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _stored_bool(preferences: dict, key: str) -> Optional[bool]:
    """The stored preference for one key, or ``None`` when absent or not a bool."""
    value = preferences.get(key)
    return value if isinstance(value, bool) else None


def _env_flag(name: str) -> bool:
    """Interpret an exported variable as a boolean, matching pydantic-settings."""
    return os.environ.get(name, "").strip().lower() in _TRUE_TOKENS


def _describe_one(cap: _Capability, preferences: dict, loaded: Optional[bool]) -> dict:
    """Build the capability dict, applying the precedence and state rules in order."""
    env_pinned = cap.env in os.environ
    preference = _stored_bool(preferences, cap.key)
    blockers: list[str] = []

    # Which source decides what the backend will do next: environment first, then a
    # stored preference, then the compiled-in default.
    if env_pinned:
        effective = _env_flag(cap.env)
        source = "env"
    elif preference is not None:
        effective = preference
        source = "preference"
    else:
        effective = False
        source = "default"

    # A restart is only pending when no environment variable already pins the flag
    # (env always wins, so a stale preference cannot change anything) and the process
    # actually loaded a value that disagrees with the stored preference.
    restart_required = (
        not env_pinned
        and preference is not None
        and loaded is not None
        and preference != loaded
    )

    unsupported = bool(cap.unsupported_reason)
    if unsupported:
        state = "unsupported"
        reason = cap.unsupported_reason
    elif blockers:
        state = "blocked"
        reason = "; ".join(blockers)
    elif restart_required:
        state = "awaiting_restart"
        reason = "Saved preference differs from what this process loaded; restart to apply it."
    else:
        state = "enabled" if effective else "disabled"
        # A pinned environment variable is the one case a plain enabled/disabled
        # state still needs explaining: the toggle must not pretend it can override it.
        reason = (
            f"{cap.env} is set in the environment, which outranks the stored preference."
            if env_pinned
            else ""
        )

    return {
        "key": cap.key,
        "label": cap.label,
        "description": cap.description,
        "state": state,
        "effective": effective,
        "preference": preference,
        "source": source,
        "env_pinned": env_pinned,
        "restart_required": restart_required,
        "accepted": ACCEPTED[cap.key],
        "blockers": blockers,
        "reason": reason,
    }


def describe(settings=None, home=None) -> list[dict]:
    """Return one capability dict per flag, in the documented order.

    ``settings`` is the running process's settings object; when supplied it lets the
    model tell whether a stored preference has actually been loaded (and so whether a
    restart is pending). When omitted, the stored preference is taken as already in
    effect, which is what a settings screen outside the server process needs.
    ``home`` overrides where the preferences file lives.
    """
    base_home = _resolve_home(settings, home)
    preferences = _load_preferences(base_home)
    entries: list[dict] = []
    for cap in _CAPABILITIES:
        loaded = getattr(settings, cap.attr, None) if settings is not None else None
        entries.append(_describe_one(cap, preferences, loaded))
    return entries


def _write_preferences_atomically(path: Path, data: dict) -> None:
    """Replace ``path`` in one step so a reader never sees a half-written file.

    Writes a sibling temp file, restricts it to the owner, then ``os.replace``s it onto
    the target. A plain write would truncate the live file first, so a crash between
    truncate and write would lose every stored preference.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".feature_preferences.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            # A filesystem that refuses the mode is not a reason to lose the write.
            pass
        os.replace(tmp_name, path)
    except BaseException:
        # Never leave a stray temp file behind if anything above failed.
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def apply_preferences_to(settings, *, home=None) -> None:
    """Copy stored opt-ins onto ``settings`` for fields the environment did not pin.

    This is the bridge that makes the toggle real. ``describe()`` reports what a
    preference *would* do; this makes the running process do it. Per field: if the
    capability's ``JARVIS_*`` variable is present the preference is skipped, because
    the operator's environment outranks a stored choice -- the same rule
    ``_overlay_ai_selection`` applies to the provider screen.

    Mutates and returns nothing. A malformed preference file is "no preference"
    (``_stored_bool`` already resolves that), never an exception at start-up.
    """
    base_home = _resolve_home(settings, home)
    preferences = _load_preferences(base_home)
    for cap in _CAPABILITIES:
        if cap.env in os.environ:
            continue
        stored = _stored_bool(preferences, cap.key)
        if stored is None:
            continue
        try:
            setattr(settings, cap.attr, stored)
        except (AttributeError, ValueError):
            # A Settings model that cannot hold the field is not a reason to fail
            # start-up; the capability simply stays at its default.
            continue


def save_preference(key: str, value: bool, *, home=None) -> dict:
    """Store ``value`` for ``key`` and return the capability's updated description.
    Refuses an unknown key, a non-boolean value, or a capability the environment has
    pinned: a value stored there could never take effect, so silently accepting it
    would be a lie. Other stored preferences are preserved.
    """
    cap = _CAPABILITIES_BY_KEY.get(key)
    if cap is None:
        raise ValueError(f"unknown capability: {key!r}")
    if not isinstance(value, bool):
        raise ValueError(f"preference for {key!r} must be a bool, got {type(value).__name__}")
    if cap.env in os.environ:
        raise ValueError(
            f"{cap.env} is set in the environment and outranks the stored preference "
            f"for {key!r}; unset it before saving a preference."
        )

    base_home = _resolve_home(None, home)
    preferences = _load_preferences(base_home)
    # Preserve any other keys, including ones this build does not yet know about.
    preferences[key] = value
    _write_preferences_atomically(base_home / _PREFERENCE_FILE, preferences)

    entry = next(e for e in describe(home=base_home) if e["key"] == key)
    return entry
