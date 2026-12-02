"""One authoritative answer to "which Vantage.app is the candidate?".

Campaign 7 found the bundle in two places with different revisions: the repo
root ``Vantage.app`` (what the packaged tests and release manifest read) and
``macos/Vantage/Vantage.app`` (what ``assemble_app.sh`` writes and
``build_dmg.sh`` packs). Copying one onto the other to satisfy a hardcoded test
path was the wrong fix -- it left two divergent bundles.

This module is the single resolution contract every consumer uses: the tests
that read a bundle, and (through the same env var) the release scripts. Order:

1. ``VANTAGE_FROZEN_BUNDLE`` when set to an existing ``.app`` directory -- an
   explicit, frozen candidate always wins, so acceptance can point at a vault
   copy without copying it.
2. ``macos/Vantage/Vantage.app`` -- the build output location ``assemble_app.sh``
   writes and ``build_dmg.sh`` packs. This is the primary source of truth.
3. ``<repo>/Vantage.app`` -- the historical root location, only if it exists.

``resolve_bundle`` returns the path (or None) and never copies or mutates. A
caller that needs the exact bytes should still verify the digest; this only
says which bundle to read.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

__all__ = ["FROZEN_ENV", "resolve_bundle", "require_bundle"]

#: The env var an owner or acceptance run sets to point at an exact candidate.
FROZEN_ENV = "VANTAGE_FROZEN_BUNDLE"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def resolve_bundle(repo: Optional[Path] = None) -> Optional[Path]:
    """The authoritative candidate bundle path, or None when none exists.

    ``repo`` defaults to this checkout; tests pass their own so a fixture can be
    pointed at a synthetic tree.
    """
    repo = Path(repo) if repo is not None else _repo_root()

    frozen = os.environ.get(FROZEN_ENV, "").strip()
    if frozen:
        candidate = Path(frozen)
        if candidate.is_dir():
            return candidate

    built = repo / "macos" / "Vantage" / "Vantage.app"
    if built.is_dir():
        return built

    root = repo / "Vantage.app"
    if root.is_dir():
        return root

    return None


def require_bundle(repo: Optional[Path] = None) -> Path:
    """Like :func:`resolve_bundle`, but raises when no bundle exists.

    A test that must verify a package should fail (or skip with a precise
    prerequisite) rather than silently select an older bundle.
    """
    bundle = resolve_bundle(repo)
    if bundle is None:
        raise FileNotFoundError(
            "no Vantage.app bundle found; build one with "
            "`make app` in macos/Vantage or set %s to an exact candidate"
            % FROZEN_ENV)
    return bundle
