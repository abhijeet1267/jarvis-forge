"""The durable release mirror (C8-32).

The in-repo vault keeps records in git but the DMG binaries only on disk, so a
re-clone or repository consolidation can lose them (it did once). The mirror
script copies every AVAILABLE binary to a digest-addressed location OUTSIDE any
checkout, verifies each copy, and refuses to overwrite a different artifact.

These tests exercise the script against a scratch mirror dir; they do not need
the owner's real durable location.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "mirror_release_vault.sh"
RELEASES = REPO / "releases"

pytestmark = pytest.mark.skipif(
    not SCRIPT.is_file(), reason="mirror script not present")


def _run(mirror: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ, VANTAGE_RELEASE_MIRROR=str(mirror))
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True,
                          env=env, cwd=str(REPO))


def test_mirror_copies_and_verifies_available_binaries(tmp_path):
    # Only run meaningfully when at least one binary is present on disk.
    any_dmg = any(RELEASES.glob("*/*/*/Vantage-0.2.0.dmg"))
    if not any_dmg:
        pytest.skip("no release binary on disk to mirror")
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    mirrored = list(tmp_path.glob("**/Vantage-0.2.0.dmg"))
    assert mirrored, "the mirror produced no binary"


def test_mirror_is_idempotent(tmp_path):
    if not any(RELEASES.glob("*/*/*/Vantage-0.2.0.dmg")):
        pytest.skip("no release binary on disk")
    _run(tmp_path)
    second = _run(tmp_path)
    assert second.returncode == 0, second.stderr
    assert "copied=0" in second.stdout, second.stdout


def test_mirror_refuses_to_overwrite_a_different_artifact(tmp_path):
    if not any(RELEASES.glob("*/*/*/Vantage-0.2.0.dmg")):
        pytest.skip("no release binary on disk")
    _run(tmp_path)
    # Corrupt one mirrored DMG; a re-run must refuse (non-zero) rather than
    # silently overwrite a different artifact under an existing digest.
    dmg = next(iter(tmp_path.glob("**/Vantage-0.2.0.dmg")))
    dmg.write_text("not the real artifact")
    result = _run(tmp_path)
    assert result.returncode != 0
    assert "refusing to overwrite" in result.stderr
