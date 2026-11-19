"""Refuse to open the real profile while under test or diagnostic control.

The rule this enforces exists because it was broken. A one-off script constructed
``JarvisCore()`` without ``JARVIS_HOME`` set, so it opened ``~/.jarvis-forge``
and wrote 500 synthetic rows into the operator's real audit chain. A note in
CLAUDE.md saying "set JARVIS_HOME" did not prevent that, and a note will not
prevent the next one. So the check lives in code that runs at the moment the
database is opened, which is the only moment it can cost anything if missed.

Deliberately *not* a rule about the shipping application. The installed Vantage
app opens the real profile on purpose -- that is its job. The refusal applies
only when the process has declared itself a test or diagnostic run, and a person
starting Vantage normally has declared no such thing.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

#: Set by the test harness and by diagnostic launchers. Any truthy value means
#: "this process is not the product"; the value itself is only used in messages.
CONTROL_ENV = "JARVIS_TEST_CONTROL"

#: What the real profile is. Compared after full resolution (``resolve()``), so a
#: symlink or a ``..`` segment cannot walk around the check.
def _production_home() -> Path:
    return Path.home() / ".jarvis-forge"


class ProfileIsolationError(RuntimeError):
    """Raised before any write, when a controlled process points at the real profile."""


def _resolved(value: Path) -> Path:
    """Resolve ``value`` as far as the filesystem allows.

    ``Path.resolve()`` on a path that does not exist still resolves its parents
    and collapses ``..``; on macOS ``/tmp`` is itself a symlink to ``/private/tmp``,
    so resolving is what makes a later comparison meaningful.
    """
    try:
        return value.expanduser().resolve()
    except OSError:
        return value.expanduser().absolute()


def _is_inside(candidate: Path, parent: Path) -> bool:
    try:
        candidate.relative_to(parent)
        return True
    except ValueError:
        return False


def check_home(home: Optional[Path], *, database_path: Optional[Path] = None) -> None:
    """Refuse a controlled process whose data home resolves to the real profile.

    Called with the home the *caller* is about to use. Raises
    :class:`ProfileIsolationError` when this process has declared itself under
    test/diagnostic control and that home is, or lives inside, the real profile.
    """
    if not _is_controlled():
        return

    target = _resolved(Path(home) if home is not None else _production_home())
    production = _resolved(_production_home())

    if target == production or _is_inside(target, production):
        raise ProfileIsolationError(
            "refusing to open the real Vantage profile from a controlled "
            f"({os.environ.get(CONTROL_ENV, '')!r}) process: the data home resolves "
            f"to {target}, which is the live profile at {production}. "
            "Set JARVIS_HOME to a temporary directory (the test harness does this "
            "in conftest.py, and scripts/isolated_python.sh does it for one-off runs)."
        )

    if database_path is not None:
        db_target = _resolved(Path(database_path))
        if _is_inside(db_target, production):
            raise ProfileIsolationError(
                f"refusing to open a database inside the live profile: {db_target} "
                f"is under {production}. A controlled run must use an isolated home."
            )


def _is_controlled() -> bool:
    """Whether this process declared itself a test or diagnostic run."""
    raw = os.environ.get(CONTROL_ENV, "").strip().lower()
    return raw not in ("", "0", "false", "no", "off")


def is_controlled() -> bool:
    """Public read of the same fact, for code that wants to report it."""
    return _is_controlled()