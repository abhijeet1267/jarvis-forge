"""The packaged acceptance launcher must not contend with the production app.

`scripts/verify_packaged_app.sh` launches the packaged binary beside a running
production instance. The app's ``InstanceGuard`` takes an exclusive ``O_EXLOCK``
on ``~/Library/Application Support/Vantage/vantage-instance.lock`` and exits if
another process holds it — so a verification launch that does not redirect the
support directory dies with "another instance is already running" before the
backend ever starts. It also would write flows and captures into the owner's
real support directory.

``VANTAGE_SUPPORT_DIR`` exists exactly for this (InstanceGuard, FlowStore and
CaptureStore all honour it). This test pins that the script sets it, points it
inside the disposable profile, and passes it to the launched binary.

Mutation check: delete the ``VANTAGE_SUPPORT_DIR=`` assignment from the script
and ``test_the_script_exports_a_disposable_support_dir`` fails.
"""

from __future__ import annotations

import re
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[1]
          / "scripts" / "verify_packaged_app.sh")


def _text() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def test_the_script_exists_and_is_shell() -> None:
    assert SCRIPT.is_file()
    assert _text().lstrip().startswith("#!/bin/bash")


def test_the_script_exports_a_disposable_support_dir() -> None:
    text = _text()
    # It must be derived from HOME_DIR (the disposable profile), not hardcoded.
    match = re.search(
        r'SUPPORT_DIR="\$HOME_DIR/Library/Application Support"', text)
    assert match, (
        "verify_packaged_app.sh does not derive a support dir from the "
        "disposable profile; a second instance will hit the production lock"
    )
    assert 'mkdir -p "$SUPPORT_DIR"' in text


def test_the_launch_passes_the_support_dir_to_the_binary() -> None:
    text = _text()
    # The assignment must sit on the actual launch invocation, not merely exist.
    launch = re.search(
        r'JARVIS_HOME="\$HOME_DIR"[^\n]*\\\n(?:[^\n]*\\\n)*?[^\n]*"\$BIN"',
        text)
    assert launch, "could not find the packaged launch invocation"
    assert 'VANTAGE_SUPPORT_DIR="$SUPPORT_DIR"' in launch.group(0), (
        "the launch does not pass VANTAGE_SUPPORT_DIR; the guard will see the "
        "production lock"
    )


def test_the_support_dir_stays_inside_build_artifacts() -> None:
    text = _text()
    # The existing refusal must still guard the profile the support dir is under.
    assert 'refusing profile outside build/artifacts' in text
    # And the support dir must be beneath that same guarded HOME_DIR.
    assert 'SUPPORT_DIR="$HOME_DIR/' in text
