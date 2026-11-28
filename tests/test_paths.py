"""Tests for filesystem safety policy."""

from __future__ import annotations

import pytest

from jarvis.security.paths import is_protected, iter_string_values, protection_reason


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/etc/hosts",
        "/usr/bin/python3",
        "/System/Library",
        "/Applications",
        "~",
        "~/.ssh/id_rsa",
        "~/.aws/credentials",
        "~/.gnupg/secring.gpg",
    ],
)
def test_protected_paths_are_refused(path: str) -> None:
    assert is_protected(path), f"{path} should be protected"
    assert protection_reason(path)


@pytest.mark.parametrize(
    "path",
    ["/tmp", "/tmp/scratch.txt", "~/Desktop/report.pdf", "~/Documents", "/Volumes/USB/file.txt"],
)
def test_safe_paths_are_allowed(path: str) -> None:
    assert not is_protected(path), f"{path} should be allowed"


def test_tmp_symlink_is_not_treated_as_private() -> None:
    """On macOS /tmp resolves to /private/tmp and must still be writable."""
    assert not is_protected("/tmp/jarvis-forge-check")


@pytest.mark.parametrize(
    "path",
    [
        "~/Documents/LaunchAgents_backup.txt",
        "~/notes/ssh-config-notes.md",
        "~/projects/github-token-tutorial.txt",
        "~/my.sshrc",
        "~/config/ghb/hosts.yml",
    ],
)
def test_lookalike_names_are_not_protected(path: str) -> None:
    """A name that merely contains a protected name is not inside it.

    Matching protected entries as substrings refused ordinary files whose names
    happened to begin like a guarded directory, which pushed users toward
    disabling the guard rather than trusting it.
    """
    assert not is_protected(path), f"{path} should be allowed"


@pytest.mark.parametrize(
    "path",
    [
        "~/Library/LaunchAgents/com.example.agent.plist",
        "~/.config/gh/hosts.yml",
        "~/.ssh/keys/id_ed25519",
    ],
)
def test_protected_subpath_matching_is_component_wise(path: str) -> None:
    assert is_protected(path), f"{path} should be protected"


def test_iter_string_values_reaches_every_nested_string() -> None:
    """The guard sees values, so the walker must not miss a depth."""
    found = iter_string_values(
        {
            "command": "find",
            "args": ["~/Library/LaunchAgents", "*.plist", {"nested": "~/.ssh/id"}],
            "meta": {"keys": ["/etc/hosts"]},
        }
    )

    assert "~/Library/LaunchAgents" in found
    assert "~/.ssh/id" in found
    assert "/etc/hosts" in found
    assert "*.plist" in found


# ---------------------------------------------------------------------------
# The verdict must not depend on the process's working directory
# ---------------------------------------------------------------------------
#: The directory the installed backend actually runs from. Measured 2026-11-28:
#: ``lsof -a -p <backend> -d cwd`` reported
#: ``/Applications/Vantage.app/Contents/Resources``.
BUNDLE_CWD = "/Applications/Vantage.app/Contents/Resources"


@pytest.mark.parametrize("cwd", ["/", "/Applications", BUNDLE_CWD, "/tmp"])
def test_a_bare_app_name_is_not_a_path_from_any_cwd(cwd: str) -> None:
    """R9.4: an application name must not become a protected path.

    ``_path_guard`` runs over *every* string in a tool's parameters, so
    ``open_application(app="calculator")`` is checked. ``resolve_path`` used to
    apply the process CWD to a relative value, so the answer depended on where
    the backend was started: from the app bundle, ``"calculator"`` resolved to
    ``/Applications/Vantage.app/Contents/Resources/calculator`` and was refused
    as a protected system location -- every launch was blocked -- while the same
    code started from home allowed it. A security verdict decided by the
    process's launch directory is not a verdict.
    """
    import os

    from jarvis.security.paths import protection_reason

    original = os.getcwd()
    try:
        os.chdir(cwd)
        for name in ("calculator", "Calculator", "textedit", "Google Chrome"):
            assert protection_reason(name) is None, (
                f"{name!r} was treated as a protected path with cwd={cwd!r}")
    finally:
        os.chdir(original)


@pytest.mark.parametrize("cwd", ["/", "/Applications", BUNDLE_CWD, "/tmp"])
def test_real_protected_paths_are_refused_from_any_cwd(cwd: str) -> None:
    """The other direction: anchoring to home must not widen the guard.

    Absolute protected paths and protected subpaths of the home directory are
    still refused wherever the process happens to run.
    """
    import os

    from jarvis.security.paths import protection_reason

    original = os.getcwd()
    try:
        os.chdir(cwd)
        for path in ("/etc/passwd", "/Applications/Calculator.app",
                     "/usr/bin/python3", "/System/Library",
                     "~/Library/Keychains", "~/.ssh/id_rsa"):
            assert protection_reason(path) is not None, (
                f"{path!r} was allowed with cwd={cwd!r}")
    finally:
        os.chdir(original)


def test_a_relative_value_resolves_against_home_not_the_cwd() -> None:
    """The anchor is stated, not inherited.

    ``files.py`` already reads a relative path as relative to the home
    directory. The guard has to agree with it, or it judges a different path
    than the tool will act on.
    """
    import os
    from pathlib import Path

    from jarvis.security.paths import resolve_path

    original = os.getcwd()
    try:
        os.chdir("/tmp")
        assert resolve_path("some/notes.txt") == str(
            (Path.home() / "some" / "notes.txt").resolve())
    finally:
        os.chdir(original)
