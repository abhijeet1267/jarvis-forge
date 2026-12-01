"""A packaged bundle must report its own stamp, not the checkout around it.

Measured 2026-11-30: `Vantage.app/Contents/Resources` carries
``BUILD_PROVENANCE.txt`` saying ``revision=485d605``, but the running backend
reported ``84896aa`` -- a revision that belongs to the source tree the bundle
happened to be built inside. The cause is that ``identity._git`` runs
``git -C <bundle>/Contents/Resources`` and git resolves the enclosing repository
*upward*, through directories that are not part of the shipped app.

That is the exact class of error the identity module exists to prevent: a client
(or a person reading a log) comparing a shipped build's revision against a
checkout is told they match when the bundle contains different code.

These tests read the source and drive the helpers directly; they do not need a
real bundle on disk, because the defect is a property of the resolution order.
"""

from __future__ import annotations

import inspect
import pathlib

from jarvis.runtime import identity

IDENTITY_SOURCE = pathlib.Path(identity.__file__).read_text(encoding="utf-8")


def test_revision_prefers_the_bundle_stamp_over_git():
    """Remove the stamp read and a bundle reports the outer checkout again."""
    body = inspect.getsource(identity._capture_revision)
    stamp_read = body.index("_read_provenance()")
    git_read = body.index('_git("rev-parse"')
    assert stamp_read < git_read, (
        "_capture_revision consults git before the bundle's own stamp, so a "
        "bundle inside a checkout reports the checkout's HEAD")


def test_the_stamp_is_read_from_the_packaged_root_not_anywhere_else():
    assert '_REPO_ROOT / "BUILD_PROVENANCE.txt"' in IDENTITY_SOURCE, (
        "the provenance file must be looked for beside the shipped code")


def test_a_dirty_stamp_is_reported_dirty():
    """A bundle is dirty by its stamp's ``working_tree`` line, not by a fresh
    `git status` against a tree that is not the bundle."""
    stamp = {"revision": "485d605", "working_tree": "dirty"}
    original = identity._read_provenance
    identity._read_provenance = lambda: stamp
    try:
        assert identity._capture_revision() == "485d605+dirty"
    finally:
        identity._read_provenance = original


def test_a_clean_stamp_reports_just_the_revision():
    stamp = {"revision": "485d605", "working_tree": "clean"}
    original = identity._read_provenance
    identity._read_provenance = lambda: stamp
    try:
        assert identity._capture_revision() == "485d605"
    finally:
        identity._read_provenance = original


def test_an_unknown_stamp_revision_is_reported_as_unknown_not_invented():
    stamp = {"revision": "unknown", "working_tree": "clean"}
    original = identity._read_provenance
    identity._read_provenance = lambda: stamp
    try:
        assert identity._capture_revision() is None
    finally:
        identity._read_provenance = original


def test_a_bundle_reports_no_branch():
    """The checkout's branch does not describe the code a bundle runs."""
    original = identity._read_provenance
    identity._read_provenance = lambda: {"revision": "485d605", "working_tree": "clean"}
    try:
        assert identity._capture_branch() is None
    finally:
        identity._read_provenance = original


def test_a_checkout_with_no_stamp_still_uses_git():
    """The fix must not blind a normal checkout: no stamp -> git as before."""
    original = identity._read_provenance
    identity._read_provenance = lambda: None
    try:
        rev = identity._capture_revision()
        branch = identity._capture_branch()
    finally:
        identity._read_provenance = original
    assert rev is not None and len(rev.split("+")[0]) >= 7
    assert branch is not None