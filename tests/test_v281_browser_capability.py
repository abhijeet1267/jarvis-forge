"""Browser-automation capability probe (v2.81 packaging decision).

The packaged macOS app runs its backend from ``Vantage.app/Contents/Resources``.
Whether the browser tools work there depends on two independent things:

* the ``playwright`` Python package (with ``greenlet``/``typing_extensions``),
  which the packaging step excludes today (``assemble_app.sh
  --exclude 'playwright'``); and
* a Chromium build under ``PLAYWRIGHT_BROWSERS_PATH`` (default
  ``~/Library/Caches/ms-playwright`` on macOS), which the app has never stashed
  inside itself.

``scripts/v281_browser_capability.py`` must report *which* of the two is short,
because the two failure modes need different fixes and a single "unavailable"
message sends the user to the wrong one.

What is proven here, all by executing the script rather than reading it:

* AVAILABLE in this development runtime (package + Chromium really present);
* UNAVAILABLE with the *package* reason when Playwright is not importable
  (a subprocess run under ``-S -E``, so the venv on ``sys.path`` is removed but
  genuine user-site installs are too -- the cleanest simulated-missing);
* UNAVAILABLE with the *browser* reason when the browsers directory is empty
  (``PLAYWRIGHT_BROWSERS_PATH`` pointed at a fresh temp dir);
* a "bundled-copy layout" -- Playwright (with ``greenlet``/``typing_extensions``)
  copied to a temp directory alone, launched under ``-S`` and an isolated
  ``PYTHONPATH`` -- starts a page and reads it back, using the machine's existing
  ``~/Library/Caches/ms-playwright`` Chromium. That is the evidence for the
  reuse-the-cache option: the app needs the Python package bundled, but not the
  browser.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "v281_browser_capability.py"
SITE = REPO / ".venv" / "lib" / "python3.11" / "site-packages"


def _run_probe(env_extra: dict | None = None, isolated: bool = False) -> tuple[int, dict]:
    """Run the probe and return (exit code, parsed JSON).

    ``isolated=True`` runs under ``-S -E``: no ``site`` module (so the venv's
    site-packages are not on ``sys.path``) and no ``PYTHON*`` environment
    variables (so a ``PYTHONPATH`` cannot smuggle Playwright back in). This is
    the simulated "package is not installed" runtime.
    """
    cmd = [sys.executable]
    if isolated:
        cmd += ["-S", "-E"]
    cmd += [str(SCRIPT), "--json"]
    env = dict(os.environ)
    # A caller's PLAYWRIGHT_BROWSERS_PATH must not leak into a probe that means
    # to test the default resolution; callers set it explicitly when they want it.
    env.pop("PLAYWRIGHT_BROWSERS_PATH", None)
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(REPO))
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        pytest.fail(
            f"probe did not emit JSON\nexit={proc.returncode}\n"
            f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}"
        )
    return proc.returncode, data


# --------------------------------------------------------------------------- #
# 1. Available in the development runtime
# --------------------------------------------------------------------------- #
def test_probe_reports_available_in_dev_runtime():
    """This venv has Playwright and the pinned Chromium, so it must say AVAILABLE.

    Conditioned on the machine actually having both -- a skip with a genuine
    prerequisite is honest; a fake failure here would not be.
    """
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright is not installed in this venv")
    code, data = _run_probe()
    if not data.get("available") and not data.get("chromium_present"):
        pytest.skip("Playwright is installed but no Chromium build is cached here")
    assert code == 0
    assert data["available"] is True
    assert data["package_present"] is True
    assert data["chromium_present"] is True
    # The report must name the concrete executable it expects, so a
    # missing-browser report elsewhere can be acted on.
    assert data["chromium_executable"], "probe did not name the browser executable"
    assert Path(data["chromium_executable"]).is_file()


# --------------------------------------------------------------------------- #
# 2. Simulated-missing PACKAGE  (the acceptance case)
# --------------------------------------------------------------------------- #
def test_probe_reports_package_missing_when_playwright_absent():
    """Run without Playwright importable; the probe must blame the *package*.

    Under ``-S -E`` the probe cannot import Playwright, so it must report
    ``package_present: False`` and a reason about the package -- *not* about the
    browser. This is the assertion that keeps the two failure modes distinct.
    """
    code, data = _run_probe(isolated=True)
    assert code == 3, "a runtime without Playwright must exit non-zero"
    assert data["available"] is False
    assert data["package_present"] is False
    assert data["chromium_present"] is False
    assert data["package_path"] is None
    reason = data["reason"].lower()
    assert "playwright" in reason and "package" in reason, reason
    # It must not claim the browser is the problem when the package is gone.
    assert "chromium" not in reason, f"wrong failure mode blamed: {reason}"


# --------------------------------------------------------------------------- #
# 3. Simulated-missing BROWSER (package present, cache empty)
# --------------------------------------------------------------------------- #
def test_probe_reports_browser_missing_when_cache_empty(tmp_path):
    """Package present, browsers dir empty: the probe must blame the *browser*.

    ``PLAYWRIGHT_BROWSERS_PATH`` is pointed at an empty temp directory. The
    probe must then report ``package_present: True`` but ``chromium_present:
    False`` and a reason about Chromium -- the opposite of case 2.
    """
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright is not installed in this venv")
    code, data = _run_probe(env_extra={"PLAYWRIGHT_BROWSERS_PATH": str(tmp_path)})
    assert code == 3
    assert data["available"] is False
    assert data["package_present"] is True
    assert data["chromium_present"] is False
    reason = data["reason"].lower()
    assert "chromium" in reason or "browser" in reason, reason
    # The expected executable must be under the temp dir it was told to use.
    if data.get("chromium_executable"):
        assert str(tmp_path) in data["chromium_executable"]
    # And it must not tell a checkout user the package is missing.
    assert data["package_path"], "package path should still be reported"


# --------------------------------------------------------------------------- #
# 4. Reuse-the-cache: bundled-copy layout launches a page in a temp dir
# --------------------------------------------------------------------------- #
def _stage_playwright(dest: Path) -> None:
    """Copy the pieces the bundle must ship: playwright + greenlet +
    typing_extensions. Hardlinks keep it cheap; real files keep it honest."""
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("playwright", "greenlet"):
        src = SITE / name
        if not src.exists():
            pytest.skip(f"{name} is not present in this venv's site-packages")
        subprocess.run(["cp", "-al", str(src), str(dest / name)], check=True)
    te = SITE / "typing_extensions.py"
    if te.exists():
        subprocess.run(["cp", "-l", str(te), str(dest / "typing_extensions.py")], check=True)


def test_bundled_copy_layout_browses_with_machine_cache(tmp_path):
    """The evidence for "ship the package, reuse the machine's Chromium".

    Playwright (+deps) is copied to an isolated temp directory and run there
    under ``-S`` with ``PYTHONPATH`` set to only that directory -- which is the
    same shape as a bundle's staged ``site-packages``. With no
    ``PLAYWRIGHT_BROWSERS_PATH`` override, the driver finds the machine's
    ``~/Library/Caches/ms-playwright`` Chromium. If it launches and reads the
    page, the browser does not have to be bundled.
    """
    if importlib.util.find_spec("playwright") is None:
        pytest.skip("Playwright is not installed in this venv")
    cache = Path.home() / "Library" / "Caches" / "ms-playwright"
    if not cache.is_dir():
        pytest.skip("no ms-playwright cache on this machine")

    stage = tmp_path / "staged-site-packages"
    _stage_playwright(stage)

    page_script = tmp_path / "launch.py"
    page_script.write_text(textwrap.dedent(
        """
        import asyncio
        from playwright.async_api import async_playwright

        async def main():
            pw = await async_playwright().start()
            b = await pw.chromium.launch(headless=True)
            ctx = await b.new_context()
            p = await ctx.new_page()
            await p.set_content(
                "<html><body><h1>VANTAGE_BUNDLED_COPY_OK</h1></body></html>")
            print("TEXT=" + (await p.inner_text("body")).strip())
            print("VERSION=" + b.version)
            await p.close(); await ctx.close(); await b.close(); await pw.stop()

        asyncio.run(main())
        """
    ))

    env = dict(os.environ)
    env["PYTHONPATH"] = str(stage)
    env["PYTHONNOUSERSITE"] = "1"
    env.pop("PLAYWRIGHT_BROWSERS_PATH", None)  # use the real default cache
    # -S: do not add this venv's site-packages; PYTHONPATH carries the staged copy.
    # (Not -I: isolated mode ignores PYTHONPATH, which is the mechanism here.)
    proc = subprocess.run(
        [sys.executable, "-S", str(page_script)],
        capture_output=True, text=True, env=env, cwd=str(tmp_path), timeout=120,
    )
    assert proc.returncode == 0, (
        f"bundled-copy launch failed\nstdout={proc.stdout}\nstderr={proc.stderr}")
    assert "TEXT=VANTAGE_BUNDLED_COPY_OK" in proc.stdout, proc.stdout
    assert "VERSION=" in proc.stdout


# --------------------------------------------------------------------------- #
# 5. Repair is not silent and refuses when the package is gone
# --------------------------------------------------------------------------- #
def test_repair_refuses_when_package_missing():
    """``--repair`` in a runtime with no Playwright must NOT try to install.

    Inside a bundle there is nothing to run the installer with, and printing a
    ``pip install`` a bundle user cannot act on is the wrong-instruction defect.
    The script must say so and change nothing. (No network, no download.)
    """
    proc = subprocess.run(
        [sys.executable, "-S", "-E", str(SCRIPT), "--repair"],
        capture_output=True, text=True, cwd=str(REPO),
    )
    out = (proc.stdout + proc.stderr).lower()
    assert proc.returncode == 3, out
    # It must explain the *package* is missing and must not claim to start a
    # download (the installer prints "Downloading ..." / a URL when it runs).
    assert "playwright" in out and "missing" in out, out
    assert "downloading via" not in out, f"repair tried to download: {out}"
    assert "http" not in out, f"repair printed a download URL: {out}"