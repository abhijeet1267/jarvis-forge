"""The candidate must be refused *before* the production token is touched.

The database guard in ``Database.__init__`` fires when the database opens, but
the FastAPI lifespan materialises ``$JARVIS_HOME/api_token`` first. Measured
order in ``jarvis/api/app.py`` lifespan:

    get_settings()            -> home resolved
    get_token_store().token() -> reads or CREATES <home>/api_token   <-- secret
    get_core()                -> Database()  -> assert_profile_safe  <-- guard

So a candidate build pointed at the live profile would read — or, on a fresh
profile, generate and persist — the production token, and only *then* be
refused the database. These tests pin the guard before the token step, and they
are built to fail if that ordering is broken (remove the ``assert_profile_safe``
call in the lifespan and ``test_candidate_is_refused_before_the_token_store``
fails with the spy reporting the token was reached).

Every production tree here is a *fake*: the assertion that names the real path
only checks the shape of the refusal and opens nothing under it.
"""

from __future__ import annotations

import asyncio
import importlib
from pathlib import Path

import pytest

from jarvis.runtime.profiles import ProfileSafetyError

# ``jarvis.api.app`` the *package* attribute is the FastAPI instance, so the
# module itself must be imported by path to reach its module-level functions.
app_module = importlib.import_module("jarvis.api.app")


def _fake_production(tmp_path: Path, monkeypatch) -> Path:
    """Make ``tmp_path`` *be* the production home for the duration of a test.

    ``assert_profile_safe`` resolves the live profile as ``Path.home() /
    ".jarvis-forge"``. To exercise the real comparison without ever touching the
    operator's actual profile, ``Path.home`` is redirected so that "the live
    profile" resolves inside the test's own temporary directory. The guard then
    runs its genuine comparison -- production code path, real resolution, real
    symlink handling -- against a disposable tree.
    """
    real_home = tmp_path / "operator-home"
    real_home.mkdir()
    live = real_home / ".jarvis-forge"
    live.mkdir()
    (live / "api_token").write_text("PRODUCTION-TOKEN-MUST-NOT-BE-READ\n", encoding="utf-8")
    (live / "jarvis.db").write_bytes(b"")  # presence is enough for the guard
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: real_home))
    return live


def _drive_lifespan(home: Path, monkeypatch, *, mode: str | None):
    """Run the real lifespan against ``home``; return what the token store saw.

    The spy records whether ``TokenStore.token()`` was entered at all. A refused
    candidate must leave it False.
    """
    reached = {"token_called": False, "token_text": None}

    real_get_store = app_module.get_token_store

    def spying_get_store():
        store = real_get_store()

        class _Spy:
            def __getattr__(self, name):
                if name == "token":
                    def _token():
                        reached["token_called"] = True
                        reached["token_text"] = store.token()
                        return reached["token_text"]
                    return _token
                return getattr(store, name)

        return _Spy()

    monkeypatch.setattr(app_module, "get_token_store", spying_get_store)
    # Point the process at the fake home without touching real config objects.
    monkeypatch.setenv("JARVIS_HOME", str(home))
    if mode is None:
        monkeypatch.delenv("VANTAGE_RUNTIME_MODE", raising=False)
    else:
        monkeypatch.setenv("VANTAGE_RUNTIME_MODE", mode)

    # Rebuild settings from the patched environment; the module-level singleton
    # was frozen at import time (that is the production code's real behaviour).
    monkeypatch.setattr(app_module, "get_settings", lambda: _settings_for(home))

    async def _run():
        async with app_module.lifespan(None):
            return "started"

    try:
        asyncio.run(_run())
        outcome = "started"
    except ProfileSafetyError as exc:
        outcome = ("refused", str(exc))
    except Exception as exc:  # any other startup failure is not the point here
        outcome = ("other", repr(exc))
    return reached, outcome


def _settings_for(home: Path):
    """A minimal real Settings bound to ``home`` and an explicit token."""
    from jarvis.config import Settings

    return Settings(home=str(home), api_token="", auth_enabled=False, scheduler_enabled=False)


def test_candidate_is_refused_before_the_token_store(tmp_path, monkeypatch):
    """A candidate process aimed at production never reaches the token store."""
    home = _fake_production(tmp_path, monkeypatch)
    reached, outcome = _drive_lifespan(home, monkeypatch, mode="candidate")
    assert outcome[0] == "refused", f"candidate was not refused: {outcome}"
    assert reached["token_called"] is False, (
        "the token store was read before the profile guard refused the candidate — "
        "the production token was exposed to a candidate build")
    # And the fake token file is untouched (not re-read, not rewritten).
    assert (home / "api_token").read_text(encoding="utf-8").startswith(
        "PRODUCTION-TOKEN-MUST-NOT-BE-READ")


def test_undeclared_packaged_process_is_treated_as_candidate(tmp_path, monkeypatch):
    """With no VANTAGE_RUNTIME_MODE a packaged build resolves to candidate and is refused."""
    home = _fake_production(tmp_path, monkeypatch)
    # Simulate "packaged" via provenance detection without a real bundle: the
    # resolver reads BUILD_PROVENANCE.txt beside the package.
    monkeypatch.setattr("jarvis.runtime.profiles.is_packaged", lambda: True)
    reached, outcome = _drive_lifespan(home, monkeypatch, mode=None)
    assert outcome[0] == "refused", f"undeclared packaged process was not refused: {outcome}"
    assert reached["token_called"] is False


def test_production_declared_process_is_allowed_to_open_the_profile(tmp_path, monkeypatch):
    """A process that declares itself production may open the profile (installed app).

    Run as a focused guard check rather than the whole lifespan: the point is
    that the *profile* guard does not refuse a production process. Driving the
    full lifespan here would bind the companion gateway port and start
    background services, which is covered elsewhere and is not this test's
    concern.
    """
    from jarvis.runtime.profiles import assert_profile_safe, resolve_profile

    live = _fake_production(tmp_path, monkeypatch)
    monkeypatch.setenv("JARVIS_HOME", str(live))
    monkeypatch.setenv("VANTAGE_RUNTIME_MODE", "production")
    assert resolve_profile() == "production"
    # Must not raise for the installed app.
    assert_profile_safe(live, resolve_profile())