"""The provenance stamp must describe what the build actually packages.

`BUILD_PROVENANCE.txt` is what `--check`, the release manifest and the packaged
tests all trust. Its `working_tree` line was computed two different ways: the
shell assembler already scoped to tracked files, the Python packager did not.

Measured 2026-12-05: a tree with **zero** tracked changes and two untracked
artifacts (a report and a release-vault record) was stamped
`working_tree=dirty` with `uncommitted_diff_sha256_16=e3b0c44298fc1c14` — the
SHA-256 of the *empty string*. The stamp said the build was irreproducible and
then fingerprinted the empty diff, which is the opposite of what it means.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PACKAGER = REPO / "scripts" / "build_native_bundle.py"
ASSEMBLER = REPO / "macos" / "Vantage" / "assemble_app.sh"


def _packager():
    if not PACKAGER.is_file():
        pytest.skip("no scripts/build_native_bundle.py in this checkout")
    spec = importlib.util.spec_from_file_location("_bnb_under_test", PACKAGER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """A throwaway git repo, so the test never inspects the real checkout."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"],
                   cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    (tmp_path / "tracked.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
    return tmp_path


def test_untracked_files_do_not_make_the_tree_dirty(repo: Path):
    """The defect: an untracked artifact must not stamp a clean source tree."""
    module = _packager()
    module.PROJECT_DIR = repo

    (repo / "PROJECT_AUDIT.md").write_text("# audit\n", encoding="utf-8")
    (repo / "releases" / "v33").mkdir(parents=True)
    (repo / "releases" / "v33" / "README.md").write_text("vault\n", encoding="utf-8")

    state, fingerprint = module.working_tree_state()
    assert state == "clean", (
        "untracked files are not packaged by this script, so they cannot make "
        f"the build irreproducible; got {state!r}")
    assert fingerprint == "", "a clean tree has no diff to fingerprint"


def test_a_modified_tracked_file_still_reports_dirty(repo: Path):
    """The fix must not weaken the check it exists for."""
    module = _packager()
    module.PROJECT_DIR = repo

    (repo / "tracked.py").write_text("x = 2\n", encoding="utf-8")

    state, fingerprint = module.working_tree_state()
    assert state == "dirty", "a tracked modification must still mark the build dirty"
    assert len(fingerprint) == 16, "the dirty stamp must carry a diff fingerprint"
    assert fingerprint != "e3b0c44298fc1c14", (
        "the fingerprint is the hash of the empty diff: a dirty stamp over a "
        "tree with no tracked changes is self-contradictory")


def test_both_bundle_paths_use_the_same_dirty_predicate():
    """Two writers must not disagree; the shell one documents the same fix."""
    if not ASSEMBLER.is_file():
        pytest.skip("no assemble_app.sh in this checkout")
    assembler = ASSEMBLER.read_text(encoding="utf-8")
    packager = PACKAGER.read_text(encoding="utf-8")
    assert "--untracked-files=no" in assembler
    assert "--untracked-files=no" in packager, (
        "build_native_bundle.py must scope its status to tracked files too, or "
        "the two bundle paths stamp the same tree differently")
