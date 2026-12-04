"""Phase 95: Release Integrity Verification Tests.

Verifies the actual packaged macOS application:
- Version metadata accuracy
- Bundle structure integrity
- Source-to-artifact correspondence
- Basic launch/shutdown behavior
"""

import pytest
import plistlib
from pathlib import Path
from typing import Dict, Any


@pytest.fixture
def vantage_bundle() -> Path:
    """The bundle the release actually ships.

    This used to look only in ``dist/Vantage.app`` — the Tk launcher's output.
    The product is the native SwiftUI app, assembled at
    ``macos/Vantage/Vantage.app`` (with ``VANTAGE_FROZEN_BUNDLE`` winning), so
    that stale path made every test here skip while a real bundle sat one
    directory away. Resolve it the same way the rest of the suite does.
    """
    from jarvis.release_bundle import resolve_bundle

    bundle = resolve_bundle()
    if not bundle:
        pytest.skip("no Vantage.app bundle (assembled or frozen) to verify")
    return Path(bundle)


class TestBundleStructure:
    """Verify macOS bundle has required structure."""
    
    def test_bundle_exists(self, vantage_bundle):
        """Vantage.app bundle exists in dist directory."""
        assert vantage_bundle.exists(), "Vantage.app not found in dist/"
        assert vantage_bundle.is_dir(), "Must be a directory"
    
    def test_contents_exists(self, vantage_bundle):
        """Bundle has Contents directory."""
        contents = vantage_bundle / "Contents"
        assert contents.exists(), "Contents/ directory missing from bundle"
    
    def test_macos_directory_exists(self, vantage_bundle):
        """Bundle has MacOS subdirectory."""
        macos = vantage_bundle / "Contents" / "MacOS"
        assert macos.exists(), "MacOS/ directory missing from bundle"
    
    def test_executable_exists(self, vantage_bundle):
        """Bundle has an executable launcher that macOS can attribute to the app.

        This used to require a `#!/bin/sh` script. That was wrong, and measurably
        so: macOS cannot attach a TCC identity to a shell script, so it attributed
        the native executor's Accessibility request to the Homebrew python the
        script exec'd. A grant to Vantage.app therefore never applied, and the
        installed app could not post input while the same binary launched from a
        terminal could.

        The launcher is now a compiled Mach-O inside the signed bundle. What this
        test guards is unchanged -- the launcher exists, is executable, and is a
        real binary rather than a placeholder -- and the Mach-O check is what makes
        the TCC fix stick instead of silently regressing to a script.
        """
        launcher = vantage_bundle / "Contents" / "MacOS" / "Vantage"
        assert launcher.exists(), "Executable Vantage not found"
        assert launcher.stat().st_mode & 0o111, "Launcher must be executable"
        magic = launcher.read_bytes()[:4]
        assert magic == b"\xcf\xfa\xed\xfe", (
            "Launcher must be a Mach-O binary, not a script: a shell script has no "
            f"code identity for macOS to grant (got {magic!r})")
    
    def test_resources_exists(self, vantage_bundle):
        """Bundle has Resources directory with app files."""
        resources = vantage_bundle / "Contents" / "Resources"
        assert resources.exists(), "Resources/ directory missing from bundle"
        
        # Check for key resource files. The native bundle ships the backend at
        # Resources/run.py (+ jarvis/, dashboard/) rather than the Tk launcher's
        # Resources/app/ wrapper.
        python_launcher = resources / "run.py"
        assert python_launcher.exists(), "Backend run.py not found"

        dashboard_dir = resources / "dashboard"
        assert dashboard_dir.exists(), "Dashboard not bundled"


class TestVersionInformation:
    """Verify version metadata consistency."""
    
    def test_bundle_version_present(self, vantage_bundle):
        """CFBundleShortVersionString is set in Info.plist."""
        info_plist = vantage_bundle / "Contents" / "Info.plist"
        assert info_plist.exists(), "Info.plist not found"
        
        with open(info_plist, "rb") as f:
            plist_data = plistlib.load(f)
        
        assert "CFBundleShortVersionString" in plist_data, \
            "CFBundleShortVersionString missing from Info.plist"
    
    def test_bundle_version_format(self, vantage_bundle):
        """Version follows semantic versioning pattern."""
        info_plist = vantage_bundle / "Contents" / "Info.plist"
        
        with open(info_plist, "rb") as f:
            plist_data = plistlib.load(f)
        
        version = plist_data.get("CFBundleShortVersionString", "")
        assert isinstance(version, str), "Version must be string"
        assert len(version) > 0, "Version cannot be empty"
        parts = version.split(".")
        assert len(parts) >= 2, f"Version should be X.Y format, got {version}"
    
    def test_source_version_matches_bundle(self, vantage_bundle):
        """Source pyproject.toml version matches bundle."""
        try:
            import tomllib as _toml  # stdlib on Python 3.11+
        except ModuleNotFoundError:  # pragma: no cover - pre-3.11 fallback
            import tomli as _toml  # type: ignore
        
        repo = Path(__file__).resolve().parent.parent
        with open(repo / "pyproject.toml", "rb") as f:
            source_config = _toml.load(f)
        
        source_version = source_config["project"]["version"]
        
        info_plist = vantage_bundle / "Contents" / "Info.plist"
        with open(info_plist, "rb") as f:
            plist_data = plistlib.load(f)
        
        bundle_version = plist_data.get("CFBundleShortVersionString", "")
        
        assert source_version == bundle_version, \
            f"Source version {source_version} != Bundle version {bundle_version}"
    
    def test_bundle_identifier_present(self, vantage_bundle):
        """CFBundleIdentifier is set."""
        info_plist = vantage_bundle / "Contents" / "Info.plist"
        
        with open(info_plist, "rb") as f:
            plist_data = plistlib.load(f)
        
        assert "CFBundleIdentifier" in plist_data, \
            "CFBundleIdentifier missing from Info.plist"
        assert plist_data["CFBundleIdentifier"] == "com.jarvisforge.vantage", \
            f"Wrong bundle identifier: {plist_data['CFBundleIdentifier']}"


class TestPackagingIntegrity:
    """Verify package contains expected files."""
    
    def test_dashboard_files_present(self, vantage_bundle):
        """Dashboard UI files are bundled."""
        dashboard = vantage_bundle / "Contents" / "Resources" / "dashboard"
        index = dashboard / "index.html"
        phone = dashboard / "phone.html"
        
        assert index.exists(), "Dashboard index.html missing"
        assert phone.exists(), "Phone client missing"
    
    def test_requirements_present(self, vantage_bundle):
        """requirements.txt is included."""
        req_file = vantage_bundle / "Contents" / "Resources" / "requirements.txt"
        assert req_file.exists(), "requirements.txt missing from bundle"
        
        content = req_file.read_text()
        assert "fastapi" in content.lower(), "FastAPI not listed"
        assert "pydantic" in content.lower(), "Pydantic not listed"
    
    def test_pyproject_present(self, vantage_bundle):
        """pyproject.toml is included."""
        pyproject = vantage_bundle / "Contents" / "Resources" / "pyproject.toml"
        assert pyproject.exists(), "pyproject.toml missing from bundle"
    
    def test_signatures_present(self, vantage_bundle):
        """Code signature files exist (ad-hoc signing)."""
        code_dir = vantage_bundle / "Contents" / "_CodeSignature"
        assert code_dir.exists(), "Code signature directory missing"
        
        code_resources = code_dir / "CodeResources"
        assert code_resources.exists(), "CodeResources file missing"


class TestLaunchBehavior:
    """Verify app can start and shutdown properly."""
    
    @pytest.mark.skip(reason="Requires interactive desktop environment")
    def test_app_starts_without_crash(self, vantage_bundle):
        """Application launches without immediate segfault/crash."""
        import subprocess
        import signal
        import time
        
        launcher = vantage_bundle / "Contents" / "MacOS" / "JarvisForge"
        
        # Start app in background
        proc = subprocess.Popen(
            [str(launcher)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "DISPLAY": ""},  # Headless mode
            timeout=5
        )
        
        try:
            # Give it a moment to initialize
            time.sleep(2)
            
            # Check if still running (not crashed immediately)
            assert proc.poll() is None, "App crashed during startup"
            
            # Terminate cleanly
            proc.terminate()
            proc.wait(timeout=5)
            
        except subprocess.TimeoutExpired:
            proc.kill()
            raise
    

class TestSourceToArtifactCorrespondence:
    """Verify artifact reflects current source."""
    
    def test_run_py_includes_recent_changes(self, vantage_bundle):
        """Latest run.py is packaged."""
        source_run = Path("run.py")
        bundle_run = vantage_bundle / "Contents" / "Resources" / "run.py"
        
        source_mtime = source_run.stat().st_mtime
        bundle_mtime = bundle_run.stat().st_mtime
        
        assert source_mtime <= bundle_mtime + 60, \
            f"Bundle predates source by more than minute: source={source_mtime}, bundle={bundle_mtime}"
    
    def test_cli_py_is_newest(self, vantage_bundle):
        """CLI file is included and up-to-date."""
        source_cli = Path("jarvis/cli.py")
        bundle_cli = vantage_bundle / "Contents" / "Resources" / "jarvis" / "cli.py"
        
        assert bundle_cli.exists(), "cli.py missing from bundle"
        
        source_mtime = source_cli.stat().st_mtime
        bundle_mtime = bundle_cli.stat().st_mtime
        
        assert source_mtime <= bundle_mtime + 60, \
            f"Bundle predates cli.py by more than minute"


# Red-first tests
@pytest.mark.skip(reason="Live verification requires interactive environment")
def test_live_launch_and_shutdown(vantage_bundle):
    """RED-FIRST TEST: Real app launch verified against observed state."""
    # Actual live verification would require:
    # 1. Launch app via double-click or terminal
    # 2. Observe successful startup (no crash dialogs)
    # 3. Confirm backend health endpoint responds
    # 4. Perform harmless command (e.g., "what is my battery")
    # 5. Verify response received
    # 6. Clean shutdown
    pass


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
