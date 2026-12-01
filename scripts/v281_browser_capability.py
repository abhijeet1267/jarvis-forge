#!/usr/bin/env python3
"""Probe (and, on explicit request, repair) browser-automation capability.

Context
-------
The packaged macOS app stages the Python backend into
``Vantage.app/Contents/Resources`` and runs it under a bundled interpreter. The
packaging step (``macos/Vantage/assemble_app.sh``) has, until now, excluded the
``playwright`` Python package from the bundle (``--exclude 'playwright'``), so
inside the shipped ``.app`` every browser tool fails with "Playwright is not
installed" -- even though Playwright works in a development checkout.

Browser automation needs **two** independent things, and they live in different
places:

1. The Python package ``playwright`` (plus its runtime deps ``greenlet`` and
   ``typing_extensions``). It carries the driver: a bundled Node.js executable
   (per ``browsers.json``) and the driver's JS ``package/``.
2. A **Chromium browser build**. The driver does *not* ship the browser; it looks
   for one under ``PLAYWRIGHT_BROWSERS_PATH`` (default
   ``~/Library/Caches/ms-playwright`` on macOS) using the revision pinned in
   ``playwright/driver/package/browsers.json``.

So "browser automation cannot start" has two distinct causes that must be
reported separately: **the package is missing** vs **the browser build is
missing**. Telling a user to ``pip install`` when only the browser is missing is
wrong, and shipping the package without the browser is a bundle that still cannot
browse.

This script answers, for the *current* runtime:

    browser automation: AVAILABLE
    -- or --
    browser automation: UNAVAILABLE (reason)

and, with ``--repair``, offers an install path. Repair is **never silent**: it
prints the exact command and requires the caller to have passed ``--repair`` and
(unless ``--yes``) to confirm interactively. It never downloads on import, and it
never mutates ``~/Library/Caches/ms-playwright`` destructively -- Chromium builds
there are shared by every Playwright install on the machine, so the script will
not delete them; it only *adds* a missing build via Playwright's own pinned,
checksum-verified installer.

Usage
-----
    scripts/v281_browser_capability.py            # probe, human-readable
    scripts/v281_browser_capability.py --json     # probe, machine-readable
    scripts/v281_browser_capability.py --repair   # prompt, then install browser
    scripts/v281_browser_capability.py --repair --yes   # install without prompt

Exit codes: 0 = browser automation can start; 3 = unavailable (reason printed).

Standard library + the project's own Playwright only; no third-party imports.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

#: Runtime dependencies of the Playwright Python client, beyond the package
#: itself. Verified empirically: an isolated copy of ``playwright/`` alone fails
#: to import with ``ModuleNotFoundError: No module named 'greenlet'``; the bundle
#: stages the whole site-packages, so these arrive with it, but a probe that only
#: checked ``playwright`` would report AVAILABLE on a broken tree.
PLAYWRIGHT_RUNTIME_DEPS = ("greenlet", "typing_extensions")


@dataclass
class CapabilityReport:
    """The answer to "can browser automation start here, and if not, why?"."""

    available: bool
    reason: str
    #: True/false/None (unknown) for each of the two independent prerequisites.
    package_present: bool
    chromium_present: bool
    #: Where ``playwright`` was found (package directory), or None.
    package_path: Optional[str] = None
    #: The chromium revision pinned by the *installed* package, or None.
    chromium_revision: Optional[str] = None
    #: The directory the driver resolves browsers from, and the exact executable
    #: it expects there, so a caller can act on a missing-browser report.
    browsers_path: Optional[str] = None
    chromium_executable: Optional[str] = None
    #: Bundle detection: is this the packaged app rather than a checkout?
    running_from_bundle: bool = False
    #: Extra diagnostics that explain *which* prerequisite is short.
    details: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- #
# Path resolution (mirrors the driver, so the probe and the driver agree)
# --------------------------------------------------------------------------- #
def _short_platform() -> str:
    """The driver's ``shortPlatform``: ``mac-arm64``/``mac-x64``/``linux-*``."""
    system = platform.system()
    machine = platform.machine().lower()
    if system == "Darwin":
        return "mac-arm64" if machine in ("arm64", "aarch64") else "mac-x64"
    if system == "Windows":
        return "win-x64"
    return "linux-arm64" if machine in ("arm64", "aarch64") else "linux-x64"


#: The leaf path of the headless Chromium build per short platform, from
#: ``playwright/driver/package/lib/coreBundle.js`` EXECUTABLE_PATHS. Product
#: launches are always headless (``create_session(headless=True)``), and headless
#: needs only the *headless shell* -- the full Chromium build is not required and
#: is ~171 MB larger. Verified empirically.
_HEADLESS_SHELL_LEAF = {
    "mac-arm64": ("chrome-headless-shell-mac-arm64", "chrome-headless-shell"),
    "mac-x64": ("chrome-headless-shell-mac-x64", "chrome-headless-shell"),
    "linux-x64": ("chrome-headless-shell-linux64", "chrome-headless-shell"),
    "linux-arm64": ("chrome-headless-shell-linux-arm64", "chrome-headless-shell"),
    "win-x64": ("chrome-headless-shell-win64", "chrome-headless-shell.exe"),
}


def default_browsers_path() -> Path:
    """Where the driver looks for browsers when ``PLAYWRIGHT_BROWSERS_PATH`` is
    unset, matching ``computeDefaultCacheDirectory()`` in the driver.

    The ``PLAYWRIGHT_BROWSERS_PATH=0`` case (browsers inside the package) needs
    the package location, so it is resolved in :func:`probe`, not here.
    """
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env and env != "0":
        return Path(env).expanduser()
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    if system == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ms-playwright"
    return Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "ms-playwright"


def _pinned_chromium_revision(package_dir: Path) -> Optional[str]:
    """The chromium-headless-shell revision from the package's ``browsers.json``.

    The directory the driver looks for is ``chromium_headless_shell-<rev>``, so
    the revision must come from the ``chromium-headless-shell`` entry, not the
    full ``chromium`` one (they happen to match today, but they are independent
    in ``browsers.json`` and may diverge). Falls back to the ``chromium`` entry.

    Read from the package, not hardcoded: the revision changes with the
    Playwright version, and a probe that assumed one would report a present
    browser as missing after an upgrade.
    """
    browsers_json = package_dir / "driver" / "package" / "browsers.json"
    try:
        data = json.loads(browsers_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    entries = {e.get("name"): e for e in data.get("browsers", [])}
    for name in ("chromium-headless-shell", "chromium"):
        rev = entries.get(name, {}).get("revision")
        if rev is not None:
            return str(rev)
    return None


def _headless_shell_executable(browsers_path: Path, revision: Optional[str]) -> Optional[Path]:
    """The path the driver would launch for a headless Chromium session."""
    if not revision:
        return None
    leaf = _HEADLESS_SHELL_LEAF.get(_short_platform())
    if not leaf:
        return None
    return browsers_path / f"chromium_headless_shell-{revision}" / leaf[0] / leaf[1]


def _running_from_bundle() -> bool:
    """True when this interpreter is the packaged app.

    Mirrors ``browser_controller._running_from_bundle``: a bundle has
    ``Contents/Resources/python_path.txt`` beside the ``jarvis`` package, and its
    interpreter path contains ``.app/Contents/Resources``.
    """
    try:
        if ".app/Contents/Resources" in sys.executable:
            return True
        # The script may be run from a checkout while probing a bundle layout;
        # look for the marker beside this repo's package tree as a secondary hint.
        here = Path(__file__).resolve()
        for parent in here.parents:
            if (parent / "python_path.txt").exists():
                return True
            if parent.name == "Resources" and parent.parent.name == "Contents":
                return True
    except (OSError, ValueError):
        return False
    return False


def _find_package() -> Optional[Path]:
    """Locate the installed ``playwright`` package directory, or None."""
    spec = importlib.util.find_spec("playwright")
    if spec is None or not spec.origin:
        return None
    return Path(spec.origin).parent


def _missing_runtime_deps(package_dir: Path) -> list:
    """Runtime deps of the Playwright client that are not importable.

    Only meaningful when the package is present; a bare ``playwright`` directory
    without these cannot start (``import playwright`` fails on ``greenlet``).
    """
    missing = []
    for dep in PLAYWRIGHT_RUNTIME_DEPS:
        if importlib.util.find_spec(dep) is None:
            missing.append(dep)
    return missing


# --------------------------------------------------------------------------- #
# The probe
# --------------------------------------------------------------------------- #
def probe() -> CapabilityReport:
    """Report whether browser automation can start in the current runtime."""
    from_bundle = _running_from_bundle()
    package_dir = _find_package()
    details: list = []

    if package_dir is None:
        return CapabilityReport(
            available=False,
            reason=(
                "The playwright Python package is not installed in this runtime. "
                + ("This packaged app was built without it; Playwright is not "
                   "bundled." if from_bundle else
                   "Install it with: pip install playwright")
            ),
            package_present=False,
            chromium_present=False,
            running_from_bundle=from_bundle,
            details=["playwright package: NOT FOUND on sys.path"],
        )

    missing_deps = _missing_runtime_deps(package_dir)
    if missing_deps:
        return CapabilityReport(
            available=False,
            reason=(
                "The playwright package is present but its runtime dependencies "
                f"are missing ({', '.join(missing_deps)}), so it cannot start."
            ),
            package_present=False,  # not usable as installed
            chromium_present=False,
            package_path=str(package_dir),
            running_from_bundle=from_bundle,
            details=[f"playwright found at {package_dir}",
                     f"missing runtime deps: {', '.join(missing_deps)}"],
        )

    revision = _pinned_chromium_revision(package_dir)
    details.append(f"playwright found at {package_dir}")
    details.append(f"pinned chromium revision: {revision or 'unknown'}")

    # Resolve the browsers directory exactly as the driver would.
    env_bp = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env_bp == "0":
        browsers_path = package_dir / "driver" / "package" / ".local-browsers"
    else:
        browsers_path = default_browsers_path()

    exe = _headless_shell_executable(browsers_path, revision)
    chromium_present = bool(exe and exe.is_file())
    details.append(f"browsers path: {browsers_path}")
    if exe is not None:
        details.append(f"expected headless chromium: {exe} "
                       f"({'present' if chromium_present else 'MISSING'})")

    if not chromium_present:
        return CapabilityReport(
            available=False,
            reason=(
                "The playwright package is installed, but no matching Chromium "
                f"build (revision {revision}) was found under {browsers_path}. "
                "The driver needs a browser; the package alone cannot browse."
            ),
            package_present=True,
            chromium_present=False,
            package_path=str(package_dir),
            chromium_revision=revision,
            browsers_path=str(browsers_path),
            chromium_executable=str(exe) if exe else None,
            running_from_bundle=from_bundle,
            details=details,
        )

    return CapabilityReport(
        available=True,
        reason="Browser automation can start: package and Chromium both present.",
        package_present=True,
        chromium_present=True,
        package_path=str(package_dir),
        chromium_revision=revision,
        browsers_path=str(browsers_path),
        chromium_executable=str(exe) if exe else None,
        running_from_bundle=from_bundle,
        details=details,
    )


# --------------------------------------------------------------------------- #
# Repair / install (explicit, verified, never silent)
# --------------------------------------------------------------------------- #
def _install_command(package_dir: Path) -> list:
    """The command that installs the pinned headless Chromium build.

    Uses the *installed package's own* pinned installer, which verifies the
    download against the revision hashes in its registry -- so the bytes that
    land in the cache are checked against what this exact Playwright version
    expects, rather than against a hash this script would have to re-pin by hand
    on every upgrade. ``--only-shell`` installs just the headless shell (~206 MB)
    that the product actually launches, not the full Chromium build.
    """
    return [sys.executable, "-m", "playwright", "install", "chromium", "--only-shell"]


def repair(assume_yes: bool = False) -> int:
    """Install the browser if the package is present and the browser is missing.

    Never runs silently: prints the command, and (unless ``assume_yes``) asks for
    confirmation on stdin. Refuses when the package itself is absent, because
    there is nothing to run the installer with, and printing a pip command inside
    a bundle the user cannot modify is the exact wrong-instruction defect this
    work fixes -- there it must say the capability is absent from the build.

    Returns an exit code compatible with ``main``: 0 on success/no-op, 3 if the
    capability still cannot start, 2 on a refused/failed install.
    """
    report = probe()
    if report.available:
        print("Browser automation is already available; nothing to install.")
        return 0

    if not report.package_present:
        # Either the package is missing or its deps are. In a bundle that is a
        # product gap (fix assemble_app.sh), not something the user installs.
        if report.running_from_bundle:
            print("This build of the app does not include Playwright. Repair is not "
                  "possible at runtime; the packaging step must bundle it.")
        else:
            print("The playwright package is missing. Install it first:\n"
                  "    pip install playwright\n"
                  "then re-run this probe. (This script does not install the "
                  "package itself.)")
        return 3

    # Package present, browser missing: this is the one case repair handles.
    package_dir = Path(report.package_path) if report.package_path else _find_package()
    if package_dir is None:  # defensive; probe said present
        print("Internal error: package path lost.", file=sys.stderr)
        return 2
    cmd = _install_command(package_dir)
    rendered = " ".join(cmd)
    print(f"To install the pinned headless Chromium (~206 MB) run:\n    {rendered}")
    if not assume_yes:
        try:
            ans = input("Proceed with this download now? [y/N] ").strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes"):
            print("Not installing. Re-run with --repair --yes to install unattended.")
            return 2

    print("Downloading via the pinned, checksum-verified installer ...")
    try:
        proc = subprocess.run(cmd, check=False)
    except OSError as exc:
        print(f"Could not run the installer: {exc}", file=sys.stderr)
        return 2
    if proc.returncode != 0:
        print(f"Installer exited {proc.returncode}; capability may still be missing.",
              file=sys.stderr)
        return 3

    after = probe()
    if after.available:
        print("Browser automation is now available.")
        return 0
    print(f"Installed, but the probe still reports unavailable: {after.reason}",
          file=sys.stderr)
    return 3


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _print_human(report: CapabilityReport) -> None:
    status = "AVAILABLE" if report.available else "UNAVAILABLE"
    print(f"browser automation: {status}")
    print(f"  reason: {report.reason}")
    print(f"  package present:  {report.package_present}")
    print(f"  chromium present: {report.chromium_present}")
    if report.chromium_revision:
        print(f"  pinned chromium:  {report.chromium_revision}")
    if report.chromium_executable:
        print(f"  expected browser: {report.chromium_executable}")
    if report.browsers_path:
        print(f"  browsers path:    {report.browsers_path}")
    if report.running_from_bundle:
        print("  context:          packaged app (Contents/Resources)")
    for d in report.details:
        print(f"  - {d}")


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Probe whether browser automation can start in this runtime.")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--repair", action="store_true",
                        help="offer to install a missing Chromium build (never silent)")
    parser.add_argument("--yes", action="store_true",
                        help="with --repair, install without the confirmation prompt")
    args = parser.parse_args(argv)

    if args.repair:
        return repair(assume_yes=args.yes)

    report = probe()
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        _print_human(report)
    return 0 if report.available else 3


if __name__ == "__main__":
    sys.exit(main())