"""Helpers for tests that need a *running* backend, so they skip -- not fail --.

A handful of tests compare a Swift/Kotlin model (or a wire contract) against the
bytes the real server actually sends. That is a genuine value -- it catches
contract drift a unit test cannot -- but it needs a backend on ``:8765`` and the
real ``~/.jarvis-forge`` profile, neither of which exists in a hermetic run.
Without a guard they raise ``ConnectionRefusedError`` / ``FileNotFoundError``
and turn an ordinary ``pytest tests/`` into a wall of red that says nothing
about the code.

The policy is the one already written down for optional prerequisites
(``CLAUDE.md``): *a skip with a genuine missing prerequisite is honest; a
failure the environment cannot avoid is noise.* So these helpers probe once and
``pytest.skip`` with the exact command that would make the test run. They never
hide a failure of the code under test: when a backend *is* present, the test
runs exactly as before and any assertion failure is a real failure.

Not a ``conftest.py`` on purpose -- a ``conftest.py`` is auto-loaded and its
fixtures would be scoped to a directory. This module holds only plain helpers;
the test-facing ``live_backend`` fixture that calls them is declared in
``tests/conftest.py`` (a plain module's fixtures are not discovered by pytest),
and it is requested explicitly (not autouse), so a test that forgets to ask for
it does not silently get gated.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

import pytest

#: The port the backend's own launcher binds (``run.py``; ``JARVIS_PORT`` can
#: override it, so read it here rather than hard-coding the literal).
BACKEND_BASE = f"http://127.0.0.1:{os.environ.get('JARVIS_PORT', '8765')}"

#: What the hermetic suite pins its own run to -- see ``tests/conftest.py``.
#: A live test that resolved to these is reading the *test* profile, which would
#: make "compare against the real profile" a lie.
_PRIVATE_HOME = getattr(__import__("sys"), "_vantage_test_home", None)
_PRIVATE_TOKEN = "test-token-do-not-use-in-production"

_START_HINT = (
    "start one with `.venv/bin/python run.py` "
    "(backend + dashboard on 127.0.0.1:8765; see tests/README_TIERS.md)"
)


def _probe_identity(timeout: float = 1.0) -> bool:
    """True iff a Vantage backend answers ``/health/identity`` on the port.

    Short, token-free, and once -- identity is open by design (that
    ``/health/identity`` answers without a token is itself pinned by
    ``test_backend_lifecycle.py``), so this proves "a backend is up" without
    touching credentials. A different service on the port answers something
    that is not our JSON and is also treated as "no backend".
    """
    try:
        with urllib.request.urlopen(
                f"{BACKEND_BASE}/health/identity", timeout=timeout) as response:
            payload = json.loads(response.read())
        return payload.get("identity", {}).get("service") == "vantage-backend"
    except (urllib.error.URLError, OSError, ValueError, KeyError, AttributeError):
        return False


def require_live_backend() -> None:
    """Skip unless a real backend is answering on ``:8765``.

    Kept separate from :func:`require_owner_backend` so a future hermetic test
    that only needs *a* backend (and can say so with its own temp token) is not
    over-gated. Every current consumer is owner-dependent, though, so none use
    this directly yet.
    """
    if not _probe_identity():
        pytest.skip(f"needs a live backend on {BACKEND_BASE} (none answered); {_START_HINT}")


def _probe_owner_backend(token: str, timeout: float = 1.5) -> bool:
    """True iff the owner's real token authenticates to ``/health``.

    Identity being up is not enough: a backend started on a *temp* profile also
    answers ``/health/identity`` but rejects the real ``~/.jarvis-forge`` token
    with 401. These tests compare against the owner's live payloads, so a temp
    backend must make them skip, not fail with a 401 they cannot help.
    """
    request = urllib.request.Request(
        f"{BACKEND_BASE}/health", headers={"X-JARVIS-Token": token})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def require_owner_backend() -> str:
    """Gate on the owner's real backend and return its token, or skip.

    Order matters for a useful reason: report "no backend" before "wrong
    profile", so a developer who simply has not started one gets the single
    command to start it, and a developer who started one on a *scratch* home
    gets told the difference.
    """
    require_live_backend()
    token = raw_production_token()
    if not _probe_owner_backend(token):
        pytest.skip(
            f"a backend is up on {BACKEND_BASE} but the real ~/.jarvis-forge "
            "token was rejected; these compare against the owner's live "
            "payloads, so they need the owner's own backend (start it with "
            "`.venv/bin/python run.py` as your normal user), not a scratch-home one")
    return token


def raw_production_token() -> str:
    """The real ``~/.jarvis-forge/api_token``, or skip if absent/not the profile.

    These are *owner-dependent* tests: they compare the shipped iOS/Android/
    macOS models against the payloads from the developer's own running backend,
    which speaks the real profile. That is the point -- the payloads hold live
    state (mixed-type maps, the actual device rows) a blank test home does not
    reproduce -- so they are not switched to a temp profile. They skip when no
    token exists and when the token is the hermetic suite's own, so the test can
    never pass by reading the wrong profile.
    """
    path = Path(os.path.expanduser("~/.jarvis-forge")) / "api_token"
    try:
        token = path.read_text().strip()
    except OSError:
        pytest.skip(
            f"needs an owner-dependent profile: no {path}; {_START_HINT} "
            "(it writes the token on first run)")
    if not token or token == _PRIVATE_TOKEN:
        pytest.skip(
            f"{path} is the hermetic test token, not the real profile's; "
            "refusing to compare against the wrong profile")
    return token