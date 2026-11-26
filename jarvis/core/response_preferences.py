"""Stored choices that shape a conversational answer.

Distinct from :mod:`jarvis.core.feature_policy`, which stores **booleans** that
switch a code path on or off. These are enumerated choices — how much structure an
answer should have, how much memory to retrieve — and each one is validated
against a fixed vocabulary before it is written, because an unrecognised value
must be refused at the boundary rather than silently ignored by the reader.

Rules this module inherits from `feature_policy`, deliberately:

* **The environment outranks the store.** If the operator pinned
  ``JARVIS_MEMORY_RECALL_MODE`` or ``JARVIS_RESPONSE_DEPTH``, a stored value could
  never take effect, so accepting the write would be a lie.
* **A saved value and an active value are different facts.** These settings are
  read at request time by the orchestrator, so a write takes effect on the next
  turn — but the caller is still told both, because the UI must not claim more
  than the process is doing.
* **A malformed file is "no preference", never a crash.** Text before the
  Thursday review is not worth failing a conversation over.

Storage is ``<home>/response_preferences.json``. It is separate from
``preferences.json`` so a reader of one file never has to understand the other's
shape.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

#: Enumerated values, exported so the API can reject a bad value with the list
#: of acceptable ones instead of a bare "invalid".
DEPTHS: tuple[str, ...] = ("concise", "balanced", "detailed", "deep")
MEMORY_MODES: tuple[str, ...] = ("off", "light", "balanced", "deep", "project")

#: The two choices, with the settings attribute each maps to and the environment
#: variable that pins it.
_CHOICES: Dict[str, Dict[str, Any]] = {
    "response_depth": {
        "attr": "response_depth",
        "env": "JARVIS_RESPONSE_DEPTH",
        "values": DEPTHS,
        "default": "balanced",
    },
    "memory_recall_mode": {
        "attr": "memory_recall_mode",
        "env": "JARVIS_MEMORY_RECALL_MODE",
        "values": MEMORY_MODES,
        "default": "balanced",
    },
}

KEYS: tuple[str, ...] = tuple(_CHOICES.keys())

_FILENAME = "response_preferences.json"


def _home(base: Optional[Path] = None) -> Path:
    if base is not None:
        return Path(base)
    return Path(os.environ.get("JARVIS_HOME") or (Path.home() / ".jarvis-forge"))


def _path(base: Optional[Path] = None) -> Path:
    return _home(base) / _FILENAME


def _load(base: Optional[Path] = None) -> Dict[str, str]:
    """Stored choices. Anything unreadable or malformed is simply absent."""
    try:
        raw = json.loads(_path(base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, str] = {}
    for key, spec in _CHOICES.items():
        value = raw.get(key)
        if isinstance(value, str) and value in spec["values"]:
            out[key] = value
    return out


def _pinned(key: str) -> bool:
    return bool(os.environ.get(_CHOICES[key]["env"]))


def current(settings=None, home: Optional[Path] = None) -> Dict[str, str]:
    """What each choice is right now, as the running process reads it."""
    stored = _load(home)
    out: Dict[str, str] = {}
    for key, spec in _CHOICES.items():
        if settings is not None:
            out[key] = str(getattr(settings, spec["attr"], spec["default"]))
        else:
            out[key] = stored.get(key, spec["default"])
    return out


def describe(settings=None, home: Optional[Path] = None) -> Dict[str, Any]:
    """Every choice with its value, allowed values, and whether it is pinned."""
    running = current(settings, home)
    stored = _load(home)
    choices = []
    for key, spec in _CHOICES.items():
        pinned = _pinned(key)
        stored_value = stored.get(key)
        choices.append({
            "key": key,
            "value": running[key],
            "stored": stored_value,
            "default": spec["default"],
            "values": list(spec["values"]),
            # A stored value that differs from the running one is pending only
            # when this process has not picked it up. For these settings the
            # orchestrator reads the live Settings object each turn, so a save
            # applies at once -- but the flag is computed rather than asserted,
            # so the claim stays true if that ever changes.
            "awaiting_restart": bool(stored_value and stored_value != running[key]),
            "pinned_by_environment": pinned,
            "pinned_by": spec["env"] if pinned else "",
        })
    return {"choices": choices, "restart_supported": False}


def save(key: str, value: str, settings=None, home: Optional[Path] = None) -> Dict[str, Any]:
    """Store one choice and apply it to *this* process immediately.

    Raises ``ValueError`` for an unknown key, a value outside the vocabulary, or a
    key the environment pins. The caller turns each into its own status code, so a
    client can tell "no such setting" from "not allowed to change it".
    """
    spec = _CHOICES.get(key)
    if spec is None:
        raise ValueError(f"unknown response setting: {key!r}")
    if value not in spec["values"]:
        raise ValueError(
            f"value for {key!r} must be one of {', '.join(spec['values'])}; got {value!r}")
    if _pinned(key):
        raise ValueError(
            f"{key!r} is pinned by {spec['env']} and cannot be changed here")

    base = _home(home)
    data = _load(home)
    data[key] = value
    try:
        base.mkdir(parents=True, exist_ok=True)
        tmp = _path(home).with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        # Atomic replace: a half-written preferences file would be read as "no
        # preference" and silently reset both choices.
        os.replace(tmp, _path(home))
    except OSError as exc:
        raise ValueError(f"could not store the preference: {exc}") from exc

    # Apply now. The orchestrator reads these off the live settings object each
    # turn, so this is what makes the change take effect on the next message
    # rather than the next restart.
    if settings is not None:
        try:
            setattr(settings, spec["attr"], value)
        except (AttributeError, ValueError):
            # A settings model that cannot hold the field is not a reason to
            # fail the write; the value is stored and applies on reload.
            pass

    return next(c for c in describe(settings, home)["choices"] if c["key"] == key)