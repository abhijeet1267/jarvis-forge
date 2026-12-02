"""Packaging invariants for a built ``Vantage.app``.

These tests guard the *artifact*, not the source. A bundle can pass every
source-level test and still be unshippable: it can be stamped from the wrong
commit, ship without the libraries it imports, run a launcher that cannot find
them, or — the failure that motivated this file — contain a source snapshot that
predates a security fix the checkout already has.

The whole module is gated on a built bundle existing. The bundle is resolved by
``jarvis.release_bundle.resolve_bundle`` (the one contract: ``VANTAGE_FROZEN_BUNDLE``,
then ``macos/Vantage/Vantage.app``, then ``<repo>/Vantage.app``), so a frozen
candidate selected for acceptance is the bundle verified here, and no test
silently picks an older copy. In a checkout that was never packaged (CI, most
developer sessions) every test **skips with a stated reason** rather than
failing: there is nothing to verify, and a red suite for a missing artifact
trains people to ignore the suite. The lead owns the actual build; this file is
the checklist they run against it.

Run against a bundle:   .venv/bin/python -m pytest tests/test_package_integrity.py -q
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
from jarvis.release_bundle import resolve_bundle, FROZEN_ENV  # noqa: E402
APP = resolve_bundle(REPO) or (REPO / "Vantage.app")
RESOURCES = APP / "Contents" / "Resources"

#: Why we cannot verify anything when the bundle is absent. Named once so every
#: skip reads the same and points at how to make the tests run.
_NO_BUNDLE = (
    "no built bundle at %s — build it (see docs/PACKAGE_VERIFICATION_P6.md) or "
    "ignore this module; a source checkout has nothing to package-verify" % APP
)


def _require_bundle() -> Path:
    """Skip cleanly when there is no artifact; return the app path otherwise."""
    if not APP.is_dir():
        pytest.skip(_NO_BUNDLE)
    return APP


def _provenance() -> dict[str, str]:
    """Parse ``Contents/Resources/BUILD_PROVENANCE.txt`` into a key/value map.

    Written by both packaging paths (``assemble_app.sh`` and
    ``scripts/build_native_bundle.py``) as simple ``key=value`` lines. If the
    file is missing the bundle cannot be identified at all, which is itself a
    packaging defect, so that is a hard failure — not a skip.
    """
    path = RESOURCES / "BUILD_PROVENANCE.txt"
    assert path.is_file(), (
        f"no {path} — the bundle carries no record of the commit it was built "
        "from, so it cannot be shown to match the checkout")
    fields: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            fields[key.strip()] = value.strip()
    return fields


def _git_head() -> str:
    """The checkout's current short revision, the only truth a bundle is judged against."""
    result = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, (
        f"git rev-parse failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout.strip()


def test_provenance_revision_matches_head():
    """The bundle must be stamped with the commit it was actually built from.

    A stamp that disagrees with HEAD means the artifact and the checkout
    describe different code. This is the cheap first gate: if it is stale, no
    other assertion in this module can be trusted, because the source inside may
    be from any earlier commit.

    Frozen-release exception (Phase VIII): a release artifact is built at a
    frozen source ``R`` and then only documentation commits land, which change
    HEAD but not the code. ``BUILD_PROVENANCE.txt`` embeds the commit, so
    requiring live-HEAD equality forced a rebuild after every doc commit — the
    circularity that made release recording never converge. When a frozen
    manifest exists (``tests/test_release_manifest_contract.py``), the artifact
    is judged against the manifest's ``source_revision`` instead, AND that
    module separately fails if any *code* changed between ``R`` and HEAD. The
    stale-bundle protection is therefore preserved, not weakened; the check is
    only relaxed for documentation-only drift. Without a manifest this gate
    stays exactly as before.
    """
    _require_bundle()
    stamped = _provenance().get("revision")
    head = _git_head()
    assert stamped, "BUILD_PROVENANCE.txt has no revision= line"

    manifest_path = REPO / "build" / "artifacts" / "release-candidate" / "RELEASE_MANIFEST.json"
    if manifest_path.is_file():
        import json as _json
        try:
            manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))
            source = manifest.get("source_revision")
        except Exception as exc:  # a broken manifest must not silently pass
            pytest.fail(f"RELEASE_MANIFEST.json is unreadable ({exc}); the frozen "
                        "release contract cannot be evaluated")
        if source:
            assert stamped == source, (
                f"bundle is stamped {stamped!r} but the frozen manifest names "
                f"{source!r}; the artifact is not the source it claims to be")
            return

    assert stamped == head, (
        f"bundle is stamped {stamped!r} but HEAD is {head!r}; the artifact does "
        "not match the checkout it claims to be — rebuild before releasing")


def test_bundle_ships_the_libraries_it_imports():
    """The runtime packages ``run.py`` imports must physically be in the bundle.

    ``assemble_app.sh`` rsyncs the venv's ``site-packages`` into
    ``Contents/Resources/site-packages``. If that step is skipped the bundle
    looks complete and dies on the first ``import`` — measured 2026-11-30: the
    packaged app failed at ``import uvicorn`` with uvicorn sitting right there,
    unreachable until ``run.py`` added the directory to ``sys.path``.
    ``uvicorn`` is the server itself; ``docx`` and ``pptx`` are the real-writer
    dependencies, so their presence also proves the writers can run in-app.
    """
    _require_bundle()
    site = RESOURCES / "site-packages"
    for module in ("uvicorn", "docx", "pptx"):
        assert (site / module).is_dir(), (
            f"site-packages/{module} is missing from the bundle; the app cannot "
            "import it even when the module is listed in requirements.txt")


def test_packaged_launcher_adds_site_packages_to_sys_path():
    """The **packaged** run.py must put site-packages on ``sys.path``.

    Presence of the libraries (above) is not enough: they are inert unless the
    launcher adds their directory to the import path. This checks the bundle's
    own ``run.py`` — not the checkout's — for the ``site-packages`` path logic,
    because a bundle staged from an older ``run.py`` can ship the fix's absence
    while the checkout already has it.
    """
    _require_bundle()
    run_py = RESOURCES / "run.py"
    assert run_py.is_file(), "the bundle has no staged run.py; nothing to launch"
    text = run_py.read_text(encoding="utf-8")
    assert "site-packages" in text and "sys.path" in text, (
        "the packaged run.py never adds site-packages to sys.path; imports of "
        "the bundled libraries will fail inside the app")


def test_bundle_binary_exists_and_signature_verifies():
    """A shippable bundle has its executable and a signature that verifies.

    ``codesign --verify --strict`` is what Gatekeeper and ``install_app.sh``
    check; a bundle that fails it will be refused or silently stripped of
    quarantine trust on the target Mac. Skips (rather than fails) only when
    ``codesign`` is unavailable, e.g. off macOS.
    """
    app = _require_bundle()
    binary = app / "Contents" / "MacOS" / "Vantage"
    assert binary.is_file(), f"no executable at {binary}; this is not a runnable app"
    if shutil.which("codesign") is None:
        pytest.skip("codesign not available on this host — signature not verifiable here")
    result = subprocess.run(
        ["codesign", "--verify", "--strict", str(app)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, (
        "codesign --verify --strict failed:\n"
        f"{result.stdout.strip()}\n{result.stderr.strip()}")


def test_critical_security_fix_is_in_the_packaged_source():
    """The packaged source must contain the fix that stops the model editing its own tests.

    ``fea429a`` added ``_looks_like_test`` to ``jarvis/tools/local_coder.py``;
    the coding agent uses it to refuse edits to the tests it is graded against.
    A bundle stamped before that commit is missing the guard even though the
    checkout has it — **exactly the stale candidate found on disk**: the
    on-disk ``Vantage.app`` is stamped ``bfb3489`` and its packaged
    ``local_coder.py`` has zero occurrences of ``_looks_like_test``. This is the
    check that would have caught it, so it is asserted on the *bundled* file,
    not the repo's.
    """
    _require_bundle()
    bundled = RESOURCES / "jarvis" / "tools" / "local_coder.py"
    assert bundled.is_file(), (
        "the bundle does not contain jarvis/tools/local_coder.py; the coding "
        "agent's test-edit guard cannot exist in a bundle without it")
    count = len(re.findall(r"_looks_like_test", bundled.read_text(encoding="utf-8")))
    assert count > 0, (
        "the packaged local_coder.py has no _looks_like_test guard — this bundle "
        "predates fea429a and lets the coding model edit its graded tests; "
        "rebuild from current HEAD before shipping")