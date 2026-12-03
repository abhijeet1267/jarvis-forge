"""The frozen-release contract: an artifact is judged against its manifest.

``test_provenance_revision_matches_head`` requires the bundle's stamped revision
to equal the live ``git rev-parse HEAD``. That is the right protection for a
working build — a bundle whose source is not the checkout cannot be trusted —
but it made release recording circular: ``BUILD_PROVENANCE.txt`` embeds the
commit, so every documentation-only commit *after* the build changed the digest
and forced a rebuild. Phase VII rebuilt the DMG four times for exactly this.

This module makes the release contract explicit without weakening the stale
check. When a frozen release manifest exists at
``build/artifacts/release-candidate/RELEASE_MANIFEST.json`` naming the artifact
and its source revision, the artifact is judged against **that** revision:

* The bundle's stamped revision must equal the manifest's ``source_revision`` —
  the artifact is exactly the source the manifest says it is.
* Every commit between the manifest's ``source_revision`` and live HEAD must
  touch **only** non-code paths (documentation, ``docs/``, ``build/``,
  ``*.md``). If any commit changes code, the artifact is stale relative to the
  checkout and this fails — a documentation-only doc commit cannot hide a real
  code change, and a genuinely old artifact is still caught.

If no manifest exists, the module skips (the live-HEAD gate in
``test_package_integrity.py`` still applies). This never weakens that gate; it
adds a second, frozen-release-aware path beside it.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
from jarvis.release_bundle import resolve_bundle  # noqa: E402
APP = resolve_bundle(REPO) or (REPO / "Vantage.app")
RESOURCES = APP / "Contents" / "Resources"
MANIFEST = REPO / "build" / "artifacts" / "release-candidate" / "RELEASE_MANIFEST.json"

#: Paths that may change between a frozen artifact and a later HEAD without
#: invalidating the artifact: documentation, evidence, release records, the
#: durable task queue (``.autodev/tasks.json`` is release bookkeeping, not
#: shipped code), tests, and the gitignore. ``releases/`` is the immutable
#: release vault -- its README, SHA256 and manifest files RECORD an artifact that
#: already exists; they are never part of the bundle, so recording a candidate
#: after its build cannot make that build stale. ``tests/`` is likewise not
#: shipped in the app bundle (which carries ``jarvis/``), so a later test change
#: does not stale the artifact; ``.gitignore`` is repository bookkeeping.
_DOC_PREFIXES = ("docs/", "build/", "audit/", "benchmarks/", ".autodev/",
                 "releases/", "tests/")
_DOC_SUFFIXES = (".md", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".svg")

#: Shipped roots, matching the `for item in ...` list in
#: macos/Vantage/assemble_app.sh. Inside these the suffix allowance must NOT
#: apply: `dashboard/icon-512.png` and `requirements.txt` ship in the bundle, so
#: a change to either after the freeze DOES stale the artifact. Measured
#: 2026-12-04: the suffix rule was global and classified both as documentation.
_SHIPPED_FILES = ("run.py", "pyproject.toml", "requirements.txt")
_SHIPPED_DIRS = ("jarvis/", "dashboard/", "scripts/", "native/")


def _require_bundle_and_manifest():
    if not APP.is_dir():
        pytest.skip("no built bundle at %s — nothing to verify" % APP)
    if not MANIFEST.is_file():
        pytest.skip(
            "no frozen release manifest at %s — the live-HEAD gate in "
            "test_package_integrity.py applies instead" % MANIFEST)


def _git(*args: str) -> str:
    r = subprocess.run(["git", "-C", str(REPO), *args],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, f"git {' '.join(args)} failed: {r.stderr.strip()}"
    return r.stdout.strip()


def _provenance() -> dict[str, str]:
    path = RESOURCES / "BUILD_PROVENANCE.txt"
    assert path.is_file(), f"no {path} — the bundle carries no build stamp"
    fields: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            fields[k.strip()] = v.strip()
    return fields


def _is_doc_path(path: str) -> bool:
    # Normalise before the prefix check so a path like
    # ``releases/../jarvis/api/app.py`` cannot pass as release bookkeeping: the
    # raw string starts with ``releases/`` but resolves into shipped code. git
    # normalises its output today, but the guard must not depend on that.
    import os
    normalised = os.path.normpath(path)
    if normalised.startswith(".." + os.sep) or normalised == "..":
        return False
    if normalised == ".gitignore":
        return True
    if normalised in _SHIPPED_FILES or normalised.startswith(_SHIPPED_DIRS):
        # Shipped into the bundle: only a doc prefix can excuse a change here,
        # never a file extension — a shipped .png/.txt/.md is still shipped.
        return normalised.startswith(_DOC_PREFIXES)
    return normalised.startswith(_DOC_PREFIXES) or normalised.endswith(_DOC_SUFFIXES)


def test_manifest_names_a_source_revision_that_exists():
    _require_bundle_and_manifest()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    src = manifest.get("source_revision")
    assert src, "RELEASE_MANIFEST.json has no source_revision"
    # The named revision must be a real commit in this repo.
    _git("cat-file", "-e", f"{src}^{{commit}}")


def test_bundle_stamp_matches_the_manifest_source_revision():
    """The artifact is exactly the source the manifest says it is.

    This is the provenance protection kept intact: the bundle must not be
    stamped with a different commit than the manifest declares.
    """
    _require_bundle_and_manifest()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    stamped = _provenance().get("revision")
    assert stamped, "BUILD_PROVENANCE.txt has no revision= line"
    assert stamped == manifest["source_revision"], (
        f"bundle is stamped {stamped!r} but the manifest names "
        f"{manifest['source_revision']!r}; the artifact is not the source it "
        "claims to be")


def test_no_code_changed_between_the_manifest_and_head():
    """Every commit after the frozen source must be documentation/evidence only.

    A documentation-only commit after the build does not make the artifact
    stale (that is the circularity this module removes). A *code* commit does —
    the artifact would then predate a real change, which is exactly the stale
    bundle the live-HEAD gate exists to catch.
    """
    _require_bundle_and_manifest()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    src = manifest["source_revision"]
    # If the manifest names the current HEAD there is nothing after it.
    if _git("rev-parse", "--short", "HEAD") == src:
        return
    # Commits in src..HEAD, and the files each touched.
    changed = _git("diff", "--name-only", f"{src}..HEAD")
    offending = [p for p in changed.splitlines() if p.strip() and not _is_doc_path(p)]
    assert not offending, (
        "code changed after the frozen source %r, so the artifact is stale:\n"
        "  %s\nRebuild the candidate from current HEAD." % (src, "\n  ".join(sorted(offending))))


def test_manifest_digest_matches_the_on_disk_dmg_if_present():
    """When the manifest records a digest and the DMG is present, they must agree."""
    _require_bundle_and_manifest()
    import hashlib

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    recorded = manifest.get("artifact", {}).get("sha256")
    rel = manifest.get("artifact", {}).get("path")
    if not recorded or not rel:
        pytest.skip("manifest records no artifact digest/path")
    dmg = REPO / rel
    if not dmg.is_file():
        pytest.skip("the DMG named by the manifest is not present to hash")
    h = hashlib.sha256(dmg.read_bytes()).hexdigest()
    assert h == recorded, (
        f"the DMG on disk hashes {h}, but the manifest records {recorded}; "
        "the artifact was rebuilt or replaced after it was recorded")
def test_shipped_assets_are_not_excused_by_their_extension():
    """A shipped .png/.txt/.md changing after the freeze must stale the artifact.

    Measured 2026-12-04: the suffix allowance was global, so `dashboard/icon-512.png`
    and `requirements.txt` — both staged into the bundle by assemble_app.sh —
    classified as documentation. A change to either would have passed the live-HEAD
    gate while the shipped app differed from its manifest.
    """
    for shipped in ("dashboard/icon-512.png", "requirements.txt",
                    "run.py", "pyproject.toml", "scripts/install.sh",
                    "native/helper.md", "jarvis/data/words.txt"):
        assert not _is_doc_path(shipped), (
            f"{shipped!r} ships in the bundle; a change after the freeze must be "
            "caught, but the classifier called it documentation")
    # The genuinely-excusable paths must still pass, or the gate can never be green.
    for ok in ("docs/REPORT.md", "build/artifacts/x.json", ".autodev/tasks.json",
               "releases/v33/x/SHA256", "tests/test_x.py", "README.md", ".gitignore"):
        assert _is_doc_path(ok), f"{ok!r} should be excusable after the freeze"
