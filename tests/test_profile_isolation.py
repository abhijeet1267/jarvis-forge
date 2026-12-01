"""A candidate build must never reach the live profile, even by forgetting a var.

The defect: a built-but-not-installed app launched with no ``JARVIS_HOME`` fell
back to ``~/.jarvis-forge`` -- the operator's live profile -- and its backend did
the same. "Remember to export JARVIS_HOME" is not a safeguard; a refusal in code
that runs before the database is opened is.

The dangerous trees here are *fake* copies that look like the live profile; the
one assertion that names the real path only checks the shape of the refusal and
opens nothing under it. Every end-to-end case drives ``Database`` with a fake
production home so the real profile is never the thing being touched.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis.runtime.profiles import (
    ACCEPTANCE,
    CANDIDATE,
    DEVELOPMENT,
    MIGRATION,
    PRODUCTION,
    PROFILE_KINDS,
    RUNTIME_MODE_ENV,
    ProfileSafetyError,
    assert_profile_safe,
    is_packaged,
    production_home,
    resolve_profile,
)


# ---------------------------------------------------------------------------
# resolve_profile: kind from trustworthy identity, not "is JARVIS_HOME set"
# ---------------------------------------------------------------------------

def test_no_declaration_in_a_plain_checkout_is_development(monkeypatch):
    """A source checkout (no shipped stamp at its root) is development."""
    monkeypatch.delenv(RUNTIME_MODE_ENV, raising=False)
    assert is_packaged() is False, (
        "this checkout carries a BUILD_PROVENANCE.txt at the package root, so it "
        "is not a plain checkout; the test's premise is wrong")
    assert resolve_profile() == DEVELOPMENT


def test_an_explicit_declaration_is_authoritative(monkeypatch):
    for kind in sorted(PROFILE_KINDS):
        monkeypatch.setenv(RUNTIME_MODE_ENV, kind)
        assert resolve_profile() == kind


def test_an_unknown_declaration_is_refused_not_guessed(monkeypatch):
    monkeypatch.setenv(RUNTIME_MODE_ENV, "prod")  # a plausible typo
    with pytest.raises(ProfileSafetyError) as excinfo:
        resolve_profile()
    assert "prod" in str(excinfo.value)


def test_a_packaged_build_with_no_declaration_is_a_candidate(monkeypatch):
    """Bundle provenance alone makes a process a candidate, not development.

    Simulated by pointing the provenance probe at a tmp stamp, so the test does
    not depend on a real bundle being present.
    """
    import jarvis.runtime.profiles as profiles

    monkeypatch.setattr(profiles, "is_packaged", lambda: True)
    monkeypatch.delenv(RUNTIME_MODE_ENV, raising=False)
    assert resolve_profile() == CANDIDATE


# ---------------------------------------------------------------------------
# assert_profile_safe: the live profile is protected for every other kind
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_production(tmp_path):
    """A directory that *is* the production home for this test, never the real one."""
    live = tmp_path / "prod-home" / ".jarvis-forge"
    live.mkdir(parents=True)
    return live


def test_candidate_pointing_at_production_is_refused(fake_production):
    with pytest.raises(ProfileSafetyError) as excinfo:
        assert_profile_safe(fake_production, CANDIDATE, production=fake_production)
    message = str(excinfo.value)
    assert CANDIDATE in message and str(fake_production.resolve()) in message


def test_the_refusal_names_the_intended_kind_and_the_live_path():
    """Against the *real* production path: assert the shape, touch nothing."""
    live = production_home()
    with pytest.raises(ProfileSafetyError) as excinfo:
        assert_profile_safe(live, CANDIDATE)
    message = str(excinfo.value)
    assert CANDIDATE in message
    assert str(live.resolve()) in message
    assert RUNTIME_MODE_ENV in message, "the refusal must say how to declare production"


@pytest.mark.parametrize("kind", [DEVELOPMENT, CANDIDATE, ACCEPTANCE, MIGRATION])
def test_every_non_production_kind_is_refused_at_production(kind, fake_production):
    with pytest.raises(ProfileSafetyError):
        assert_profile_safe(fake_production, kind, production=fake_production)


def test_a_nested_path_inside_production_is_refused(fake_production):
    with pytest.raises(ProfileSafetyError):
        assert_profile_safe(fake_production / "nested" / "deeper", CANDIDATE,
                            production=fake_production)


def test_a_symlink_into_production_is_refused(fake_production, tmp_path):
    """A symlink is the obvious way around a string comparison."""
    link = tmp_path / "innocent"
    try:
        link.symlink_to(fake_production)
    except OSError:
        pytest.skip("this filesystem does not allow the symlink the test needs")
    with pytest.raises(ProfileSafetyError):
        assert_profile_safe(link, CANDIDATE, production=fake_production)


def test_a_dotdot_path_into_production_is_refused(fake_production):
    sneaky = fake_production.parent / "anything" / ".." / fake_production.name
    with pytest.raises(ProfileSafetyError):
        assert_profile_safe(sneaky, CANDIDATE, production=fake_production)


def test_development_with_a_temporary_home_is_allowed(tmp_path, fake_production):
    """The suite and every ad-hoc script do exactly this; it must keep working."""
    assert_profile_safe(tmp_path / "scratch-home", DEVELOPMENT, production=fake_production)


def test_production_with_the_production_path_is_a_no_op(fake_production):
    """The installed app opens the live profile on purpose -- never refuse it."""
    assert_profile_safe(fake_production, PRODUCTION, production=fake_production)


def test_an_unknown_kind_is_refused(fake_production):
    with pytest.raises(ProfileSafetyError):
        assert_profile_safe(fake_production, "prod", production=fake_production)


# ---------------------------------------------------------------------------
# End to end through Database: the guard runs before any DDL or file creation
# ---------------------------------------------------------------------------

def _database_pointing_at(monkeypatch, home: Path):
    """Construct ``Database`` against ``home`` without touching real settings."""
    import jarvis.db.database as database

    fake = SimpleNamespace(home=home, db_path=home / "jarvis.db")
    monkeypatch.setattr(database, "get_settings", lambda: fake)
    return database.Database


def test_candidate_database_at_production_creates_no_file(monkeypatch, tmp_path):
    """The incident path: a candidate whose home resolves to production.

    Before any mkdir, connect or DDL the constructor must raise, and no database
    file or directory may appear -- the guard is upstream of every write.
    """
    live = tmp_path / "prod-home" / ".jarvis-forge"  # deliberately NOT created
    import jarvis.runtime.profiles as profiles

    monkeypatch.setattr(profiles, "production_home", lambda: live)
    monkeypatch.setenv(RUNTIME_MODE_ENV, CANDIDATE)
    Database = _database_pointing_at(monkeypatch, live)

    with pytest.raises(ProfileSafetyError):
        Database()

    assert not (live / "jarvis.db").exists(), "the guard let a DB file be created"
    assert not live.exists(), "the guard created the production directory before refusing"


def test_candidate_through_a_symlink_creates_no_file(monkeypatch, tmp_path):
    live = tmp_path / "prod-home" / ".jarvis-forge"
    live.mkdir(parents=True)
    link = tmp_path / "innocent-home"
    try:
        link.symlink_to(live)
    except OSError:
        pytest.skip("this filesystem does not allow the symlink the test needs")

    import jarvis.runtime.profiles as profiles

    monkeypatch.setattr(profiles, "production_home", lambda: live)
    monkeypatch.setenv(RUNTIME_MODE_ENV, CANDIDATE)
    Database = _database_pointing_at(monkeypatch, link)

    with pytest.raises(ProfileSafetyError):
        Database()
    assert not (live / "jarvis.db").exists(), "a symlinked home reached production"


def test_development_database_in_a_tmp_home_works(monkeypatch, tmp_path):
    """The 2700-test suite runs exactly this path; it must not regress."""
    monkeypatch.delenv(RUNTIME_MODE_ENV, raising=False)
    import jarvis.runtime.profiles as profiles

    monkeypatch.setattr(profiles, "production_home", lambda: tmp_path / "prod-home")
    home = tmp_path / "scratch-home"
    Database = _database_pointing_at(monkeypatch, home)

    db = Database()
    try:
        assert db.path == home / "jarvis.db"
        assert db.path.exists()
        # DDL ran: a known table is present.
        rows = db.query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
        assert rows
    finally:
        db.close()


def test_production_database_at_the_declared_production_home_works(monkeypatch, tmp_path):
    """An installed app declares production and must open its own home."""
    live = tmp_path / "prod-home" / ".jarvis-forge"
    import jarvis.runtime.profiles as profiles

    monkeypatch.setattr(profiles, "production_home", lambda: live)
    monkeypatch.setenv(RUNTIME_MODE_ENV, PRODUCTION)
    Database = _database_pointing_at(monkeypatch, live)

    db = Database()
    try:
        assert db.path == live / "jarvis.db"
        assert db.path.exists()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Identity reports the mode and keeps every earlier key
# ---------------------------------------------------------------------------

#: The keys ``identity()`` reported before ``runtime_mode`` was added. A client
#: or test pins these; adding a key must never remove one.
_PREVIOUS_IDENTITY_KEYS = {
    "service",
    "instance_id",
    "pid",
    "started_at",
    "app_version",
    "revision",
    "branch",
    "source_root",
    "python",
}


def test_identity_keeps_every_previous_key_and_adds_runtime_mode(monkeypatch):
    from jarvis.runtime import identity

    info = identity.identity()
    assert _PREVIOUS_IDENTITY_KEYS.issubset(info.keys()), (
        f"identity dropped keys: {_PREVIOUS_IDENTITY_KEYS - info.keys()}")
    assert "runtime_mode" in info
    assert info["runtime_mode"] in PROFILE_KINDS


def test_identity_runtime_mode_follows_the_declaration(monkeypatch):
    from jarvis.runtime import identity

    monkeypatch.setenv(RUNTIME_MODE_ENV, ACCEPTANCE)
    assert identity.identity()["runtime_mode"] == ACCEPTANCE


def test_identity_runtime_mode_is_unknown_rather_than_failing_on_a_bad_declaration(monkeypatch):
    """A typo must not make the health route raise; the DB guard still refuses."""
    from jarvis.runtime import identity

    monkeypatch.setenv(RUNTIME_MODE_ENV, "bogus")
    assert identity.identity()["runtime_mode"] == "unknown"