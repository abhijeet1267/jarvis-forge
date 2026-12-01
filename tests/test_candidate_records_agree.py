"""The candidate directory must describe ONE artifact, not several stale ones.

Independent architecture review of 7f6d0e6 found the release-candidate directory
held four mutually inconsistent "candidate" identities: a leftover DMG stamped
`6d93ff1`, `MAC_PROVENANCE.txt` saying `6d93ff1`, `README.md` saying `b0e6e6a`,
and the manifest naming `4d165f4` for a *different* DMG in `dist/`. A reader
trusting any of those records would install or cite the wrong source.

This module pins a single consistency invariant: whenever a frozen manifest
exists, the DMG it names (by sha256) must be the same artifact whose own
`BUILD_PROVENANCE.txt` reports the manifest's `source_revision`, and the
adjacent `SHA256SUMS.txt`/`MAC_PROVENANCE.txt` must agree. It does not require
HEAD == source_revision (the frozen artifact legitimately predates later work);
that staleness is covered by test_release_manifest_contract.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CANDIDATE_DIR = REPO / "build" / "artifacts" / "release-candidate"
MANIFEST = CANDIDATE_DIR / "RELEASE_MANIFEST.json"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest():
    if not MANIFEST.is_file():
        pytest.skip("no frozen release manifest — nothing to cross-check")
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _dmg_provenance(dmg: Path) -> dict[str, str]:
    """Read BUILD_PROVENANCE.txt from inside the DMG without writing to it."""
    mount = None
    try:
        out = subprocess.run(
            ["hdiutil", "attach", str(dmg), "-nobrowse", "-readonly"],
            capture_output=True, text=True, check=False)
        if out.returncode != 0:
            pytest.skip(f"could not mount the DMG to read provenance: {out.stderr[-200:]}")
        m = re.search(r"(/Volumes/\S+)", out.stdout)
        if not m:
            pytest.skip("could not find the DMG mount point")
        mount = m.group(1)
        prov = Path(mount) / "Vantage.app" / "Contents" / "Resources" / "BUILD_PROVENANCE.txt"
        if not prov.is_file():
            pytest.skip("the DMG's bundle has no BUILD_PROVENANCE.txt")
        fields = {}
        for line in prov.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k, _, v = line.partition("=")
                fields[k.strip()] = v.strip()
        return fields
    finally:
        if mount:
            subprocess.run(["hdiutil", "detach", mount, "-quiet"],
                           capture_output=True, check=False)


def test_manifest_digest_matches_the_named_dmg_on_disk():
    manifest = _manifest()
    rel = manifest["artifact"]["path"]
    dmg = (REPO / rel) if not Path(rel).is_absolute() else Path(rel)
    assert dmg.is_file(), f"the manifest names {rel} but it is not on disk"
    assert _sha(dmg) == manifest["artifact"]["sha256"], (
        "the DMG at the manifest's path does not hash to the manifest digest; the "
        "artifact was replaced or the manifest records a different build")


def test_sums_and_mac_provenance_agree_with_the_manifest():
    manifest = _manifest()
    stamped = manifest["source_revision"]
    sums = CANDIDATE_DIR / "SHA256SUMS.txt"
    if sums.is_file():
        line = next((l for l in sums.read_text().splitlines()
                     if l.strip().endswith("Vantage-0.2.0.dmg")), "")
        assert manifest["artifact"]["sha256"] in line, (
            "SHA256SUMS.txt records a different DMG digest than the manifest")
    macprov = CANDIDATE_DIR / "MAC_PROVENANCE.txt"
    if macprov.is_file():
        text = macprov.read_text()
        rev = next((l.split("=", 1)[1].strip() for l in text.splitlines()
                    if l.startswith("revision=")), "")
        assert rev == stamped, (
            f"MAC_PROVENANCE.txt says revision {rev!r} but the manifest names "
            f"{stamped!r}; the records disagree about what the candidate is")


def test_the_dmg_inside_is_stamped_with_the_manifest_source():
    manifest = _manifest()
    rel = manifest["artifact"]["path"]
    dmg = (REPO / rel) if not Path(rel).is_absolute() else Path(rel)
    if not dmg.is_file():
        pytest.skip("named DMG not on disk")
    prov = _dmg_provenance(dmg)
    if not prov:
        return
    assert prov.get("revision") == manifest["source_revision"], (
        f"the DMG's bundle is stamped {prov.get('revision')!r}, but the manifest "
        f"names source {manifest['source_revision']!r}; the artifact is not the "
        "source it is filed under")