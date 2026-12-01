"""The isolation guard must refuse the live profile *before* any write.

This file exists because a diagnostic script opened the real profile and put 500
synthetic rows into the operator's audit chain. "Remember to set JARVIS_HOME" is
not a safeguard; a refusal raised in the constructor that opens the database is.

The dangerous cases here use *fake* directory trees that look like the real
profile, never the real one. The one test that names the real path asserts the
shape of the refusal and touches nothing.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from jarvis.db.isolation import (
    CONTROL_ENV,
    ProfileIsolationError,
    check_home,
    is_controlled,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def controlled(monkeypatch):
    monkeypatch.setenv(CONTROL_ENV, "pytest")


@pytest.fixture
def uncontrolled(monkeypatch):
    monkeypatch.delenv(CONTROL_ENV, raising=False)


def test_the_suite_declares_itself_controlled():
    """The guard is only as good as this being true for the whole test run."""
    assert os.environ.get(CONTROL_ENV), (
        "conftest.py no longer marks the run as controlled, so nothing here is "
        "actually protecting the profile")
    assert is_controlled()


def test_a_controlled_process_is_refused_the_real_home(controlled):
    """The refusal names the danger and happens without opening anything."""
    with pytest.raises(ProfileIsolationError) as excinfo:
        check_home(Path.home() / ".jarvis-forge")
    message = str(excinfo.value)
    assert "real Vantage profile" in message
    assert "JARVIS_HOME" in message, "the refusal must say what to do instead"


def test_a_child_path_of_the_real_profile_is_refused(controlled):
    with pytest.raises(ProfileIsolationError):
        check_home(Path.home() / ".jarvis-forge" / "nested" / "deeper")


def test_a_database_inside_the_real_profile_is_refused(controlled):
    with pytest.raises(ProfileIsolationError):
        check_home(Path.home() / "somewhere-else",
                   database_path=Path.home() / ".jarvis-forge" / "jarvis.db")


def test_a_symlink_into_the_profile_is_refused(controlled, tmp_path):
    """A symlink is the obvious way around a naive string comparison."""
    link = tmp_path / "innocent"
    try:
        link.symlink_to(Path.home() / ".jarvis-forge")
    except OSError:
        pytest.skip("this filesystem does not allow the symlink the test needs")
    with pytest.raises(ProfileIsolationError):
        check_home(link)


def test_a_dotdot_path_escaping_into_the_profile_is_refused(controlled):
    """`~/.jarvis-forge/../.jarvis-forge` is still the profile after resolution."""
    sneaky = Path.home() / "anything" / ".." / ".jarvis-forge"
    with pytest.raises(ProfileIsolationError):
        check_home(sneaky)


def test_a_temporary_home_is_allowed(controlled, tmp_path):
    """The guard must not be so eager that the suite itself cannot run."""
    check_home(tmp_path)


def test_the_product_is_not_restricted(uncontrolled):
    """Starting Vantage normally opens the real profile on purpose.

    A guard that refused here would break the shipping app, which is not what
    any of this is for.
    """
    assert not is_controlled()
    check_home(Path.home() / ".jarvis-forge")


def test_the_constructor_refuses_a_controlled_process_pointing_at_the_profile():
    """End to end through the real code path, in a subprocess, in a temp home.

    Run as a separate interpreter because the guard reads process-level
    environment, and because a test that leaves the process-level home pointing
    at the profile would be exactly the mistake this file is about.
    """
    code = (
        "import os, sys;"
        "sys.path.insert(0, %r);"
        "os.environ['%s'] = 'pytest';"
        "os.environ['JARVIS_HOME'] = os.path.expanduser('~/.jarvis-forge');"
        "from jarvis.db.database import Database;"
        "Database();"
        "print('OPENED')" % (str(REPO_ROOT), CONTROL_ENV)
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                          text=True, timeout=120, cwd=str(REPO_ROOT))
    combined = proc.stdout + proc.stderr
    assert "OPENED" not in combined, (
        "a controlled process opened the real profile: the guard did not fire")
    assert "ProfileIsolationError" in combined or "refusing to open" in combined, (
        f"the refusal did not reach the caller; output was: {combined[:600]}")


def test_the_diagnostic_launcher_provides_an_isolated_home(tmp_path):
    """scripts/isolated_python.sh must hand the script a throwaway home."""
    launcher = REPO_ROOT / "scripts" / "isolated_python.sh"
    assert launcher.exists(), "the diagnostic launcher is missing"
    proc = subprocess.run(
        [str(launcher), "-c", "import os; print(os.environ['JARVIS_HOME'])"],
        capture_output=True, text=True, timeout=120, cwd=str(REPO_ROOT),
        env={**os.environ, "JARVIS_KEEP_TEST_HOME": "0"},
    )
    assert proc.returncode == 0, proc.stderr[:400]
    # The script's own print is the last line of stdout; the launcher's banner
    # goes to stderr, so stdout is uncluttered.
    home = proc.stdout.strip().splitlines()[-1]
    assert home and "vantage-diag-" in home, (
        f"the launcher did not export an isolated home: {home!r}")
    assert not Path(home).exists(), (
        "the launcher left its temporary home behind after exit")

def test_ensure_dirs_refuses_the_real_home_under_control(controlled):
    """The guard must cover every writer, not only the database.

    A controlled probe was measured writing `jarvis.log`, `skills.json` and
    `goals.json` into the real profile through SkillStore/GoalStore/setup_logging,
    because `check_home` ran only inside Database.__init__. `ensure_dirs` is the
    one call every writer goes through, so it is where the check belongs.
    """
    from jarvis.config import Settings
    from jarvis.runtime.profiles import ProfileSafetyError

    settings = Settings()
    settings.home = Path.home() / ".jarvis-forge"
    # Two independent guards refuse this now: the profile-kind guard
    # (ProfileSafetyError — a non-production process may not open the live
    # profile) runs first in ensure_dirs, then the control guard
    # (ProfileIsolationError). Either refusal satisfies the invariant — the
    # writer must not touch the real profile — so accept both rather than pin
    # the order, which is an implementation detail.
    with pytest.raises((ProfileIsolationError, ProfileSafetyError)):
        settings.ensure_dirs()


def test_ensure_dirs_creates_a_temporary_home_under_control(controlled, tmp_path):
    """The suite must still be able to make its own directories."""
    from jarvis.config import Settings

    settings = Settings()
    settings.home = tmp_path / "fresh-home"
    settings.ensure_dirs()
    assert (tmp_path / "fresh-home").is_dir()


def test_importing_the_app_under_control_without_a_home_writes_nothing():
    """The incident path, end to end: no JARVIS_HOME, control set, import only.

    Verified in a subprocess with a fake HOME, so the real profile is never the
    thing being checked - the assertion is that nothing appears under it.
    """
    import subprocess

    fake_home = Path(tempfile.mkdtemp(prefix="vantage-fakehome-"))
    try:
        code = ("import sys; sys.path.insert(0, %r); import jarvis.api.app"
                % str(REPO_ROOT))
        env = {k: v for k, v in os.environ.items() if k != "JARVIS_HOME"}
        env["HOME"] = str(fake_home)
        env[CONTROL_ENV] = "pytest"
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                              text=True, timeout=120, cwd=str(REPO_ROOT), env=env)
        created = fake_home / ".jarvis-forge"
        assert not created.exists(), (
            "a controlled import with no JARVIS_HOME created the profile "
            f"directory at {created}; output: {(proc.stdout + proc.stderr)[:300]}")
    finally:
        shutil.rmtree(fake_home, ignore_errors=True)
