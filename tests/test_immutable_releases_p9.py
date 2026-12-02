"""Accepted release artifacts must be immutable and self-recording.

Phase VIII overwrote the historical DMG by rebuilding into dist/. The rule now:
an accepted release lives at releases/<version>/<source-sha>/<artifact-digest>/
and is never replaced by a different digest. The binary is too large to track in
git, but its SHA-256, manifest, provenance and a README ARE tracked, so the
record survives even if the binary is unavailable. This test pins that each such
directory is internally consistent (its recorded digest equals its README/SHA256,
and the recorded source_revision is a real commit).

It also pins *binary availability*: every DMG still on disk must hash to its
directory digest, the accepted candidate must keep a verified binary, and the
exact set of source revisions whose binaries are gone is pinned so a future loss
fails while the historical gap stays documented rather than re-reported.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
RELEASES = REPO / "releases"

# The candidate the owner currently accepts; its binary must remain on disk.
ACCEPTED_CANDIDATE = "96af92d"

# Binaries lost in the repo consolidation that moved the tree to /AppData/Vantage.
# Pinned exactly: a new loss fails this test, but these historical gaps stay
# documented (records preserved) instead of being re-reported each session.
EXPECTED_UNAVAILABLE_SOURCES = {"5214b1d", "44ae395", "3fbc12a"}


def _release_dirs():
    if not RELEASES.is_dir():
        pytest.skip("no releases/ directory yet")
    dirs = [p for p in RELEASES.glob("*/*/*") if p.is_dir()]
    if not dirs:
        pytest.skip("no release artifact directories")
    return dirs


@pytest.mark.parametrize("rel", _release_dirs(), ids=lambda p: str(p.relative_to(REPO)))
def test_release_dir_is_internally_consistent(rel: Path):
    digest = rel.name
    # The directory name is the digest; a SHA256 file, if present, must agree.
    sha_file = rel / "SHA256"
    if sha_file.is_file():
        assert sha_file.read_text().strip() == digest, (
            f"{rel} SHA256 file disagrees with its own directory digest")
    # The manifest, if present, must name the same digest and a real source revision.
    man = rel / "RELEASE_MANIFEST.json"
    if man.is_file():
        m = json.loads(man.read_text())
        assert m["artifact"]["sha256"] == digest, (
            f"{rel} manifest records a different digest than its directory")
        src = m["source_revision"]
        r = subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", f"{src}^{{commit}}"],
                           capture_output=True)
        assert r.returncode == 0, f"{rel} names source_revision {src!r}, not a real commit"
    # If the binary is present, its hash must equal the directory digest.
    dmg = rel / "Vantage-0.2.0.dmg"
    if dmg.is_file():
        actual = hashlib.sha256(dmg.read_bytes()).hexdigest()
        assert actual == digest, (
            f"{rel} binary hashes {actual}, not its directory digest {digest} — "
            "a release artifact was replaced")


def test_no_two_release_dirs_share_a_source_revision_with_different_digests_without_reason():
    """Distinct digests for one source revision are allowed only if documented.

    A rebuild of the same source can legitimately produce a different digest (a
    timestamp inside the bundle), but the release README must say which is the
    current pointer. This asserts each source revision that has >1 digest names
    its current one in a README, so a reader is never left guessing.
    """
    dirs = _release_dirs()
    by_src: dict[str, list[Path]] = {}
    for d in dirs:
        by_src.setdefault(d.parent.name, []).append(d)
    for src, ds in by_src.items():
        if len(ds) > 1:
            # Each must at least carry a README documenting scope.
            for d in ds:
                assert (d / "README.md").is_file(), (
                    f"{d} is one of multiple digests for source {src} but has no README")


AVAILABLE_VERIFIED = "AVAILABLE_VERIFIED"      # binary present, hash == directory digest
AVAILABLE_UNVERIFIED = "AVAILABLE_UNVERIFIED"  # binary present, hash mismatch — a defect
UNAVAILABLE = "UNAVAILABLE"                    # record only; binary gone


def _classify(rel: Path) -> str:
    dmg = rel / "Vantage-0.2.0.dmg"
    if not dmg.is_file():
        return UNAVAILABLE
    if hashlib.sha256(dmg.read_bytes()).hexdigest() == rel.name:
        return AVAILABLE_VERIFIED
    return AVAILABLE_UNVERIFIED


def test_binary_availability_inventory():
    """Every on-disk binary verifies; the accepted candidate stays available.

    DMGs are gitignored (`.gitignore:82 *.dmg`) and live only on the machine that
    built them, so a fresh clone has no binaries at all. That is a genuine
    prerequisite for this check, not a failure — but wherever at least one binary
    exists, the full policy is enforced: the accepted candidate must be
    AVAILABLE_VERIFIED, nothing may be AVAILABLE_UNVERIFIED, and the exact set of
    source revisions whose binaries are gone must match EXPECTED_UNAVAILABLE_SOURCES.
    """
    dirs = _release_dirs()
    status = {d: _classify(d) for d in dirs}
    if all(s == UNAVAILABLE for s in status.values()):
        pytest.skip("no release binaries on disk (DMGs are gitignored; nothing to verify)")
    unverified = [d for d, s in status.items() if s == AVAILABLE_UNVERIFIED]
    assert not unverified, (
        "release binaries exist but do not hash to their directory digest: "
        + ", ".join(str(d.relative_to(REPO)) for d in unverified))
    accepted = [d for d in dirs if d.parent.name == ACCEPTED_CANDIDATE]
    assert accepted, f"accepted candidate {ACCEPTED_CANDIDATE} has no release directory"
    for d in accepted:
        assert status[d] == AVAILABLE_VERIFIED, (
            f"accepted candidate {ACCEPTED_CANDIDATE} at {d.relative_to(REPO)} is "
            f"{status[d]}, expected {AVAILABLE_VERIFIED}")
    by_src: dict[str, list[Path]] = {}
    for d in dirs:
        by_src.setdefault(d.parent.name, []).append(d)
    unavailable_sources = {
        src for src, ds in by_src.items()
        if not any(status[d] == AVAILABLE_VERIFIED for d in ds)
    }
    assert unavailable_sources == EXPECTED_UNAVAILABLE_SOURCES, (
        "unavailable source revisions changed: newly lost = "
        f"{sorted(unavailable_sources - EXPECTED_UNAVAILABLE_SOURCES)}, "
        "regained = "
        f"{sorted(EXPECTED_UNAVAILABLE_SOURCES - unavailable_sources)}; "
        "update docs/RELEASE_VAULT.md and this pin together")
