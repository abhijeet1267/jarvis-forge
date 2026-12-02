"""Phase 89 — Packaged App Acceptance Tests."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

# The release target is the native SwiftUI app (bundle id com.jarvisforge.vantage),
# built by `make app` in macos/Vantage. The obsolete Tk launcher (build_app.py ->
# dist/Vantage.app, com.jarvisforge.app) was retired, so these checks now verify the
# current reproducible build rather than the removed one.
#
# The bundle is resolved by the one contract shared with the other package tests
# and the release scripts (``jarvis.release_bundle.resolve_bundle``):
# VANTAGE_FROZEN_BUNDLE, then macos/Vantage/Vantage.app (what assemble_app.sh
# writes and build_dmg.sh packs), then the historical repo-root Vantage.app. No
# test picks an older bundle by accident.
REPO = Path(__file__).resolve().parents[1]
from jarvis.release_bundle import resolve_bundle  # noqa: E402
APP_PATH = resolve_bundle(REPO) or (REPO / "Vantage.app")


class TestCleanBuildVerification:
    """Tests verifying clean build before acceptance."""

    def test_bundle_exists(self):
        """Packaged app bundle exists."""
        assert APP_PATH.exists(), (
            f"Vantage.app not found at {APP_PATH} -- run `make app` in macos/Vantage first")

    def test_signature_valid(self):
        """App has valid code signature."""
        assert APP_PATH.exists(), f"Vantage.app not found at {APP_PATH}"
        result = subprocess.run(
            ["codesign", "--verify", "--strict", str(APP_PATH)],
            capture_output=True,
            text=True
        )

        assert result.returncode == 0, f"Signature invalid: {result.stderr}"


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
