"""Freshness: an index-time citation stops being true when the file changes.

``ProjectBrain`` quotes a file's own lines with a ``path:start-end`` citation
and never re-reads the disk. These tests prove the freshness layer closes that
gap using *real* files and *real* SHA-256 hashes -- no mocks -- because the
whole point is detecting a change to bytes on disk.

Every scenario builds its own tree under ``tmp_path``: a fresh index, an edit
that must be flagged stale, a deletion that must be flagged deleted, and -- the
acceptance case -- index, ask to get a citation, modify the file, and confirm
that exact answer is now reported stale and its citation no longer verifies.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from jarvis.core import brain_freshness
from jarvis.core.project_brain import ProjectBrain

ALPHA_MARKER = "MARKER_ALPHA_quasar_7431"
BETA_MARKER = "MARKER_BETA_velvet_2918"


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_tree(root: Path) -> ProjectBrain:
    """Two small text files with distinctive markers, indexed with a root."""
    _write(
        root / "alpha.py",
        [
            "def alpha():",
            "    # a filler line",
            f"    return '{ALPHA_MARKER}'",
            "",
        ],
    )
    _write(
        root / "notes" / "beta.md",
        [
            "beta introduction",
            f"the beta section discusses {BETA_MARKER} in detail",
            "closing remark",
        ],
    )
    return ProjectBrain([str(root)], root=str(root))


def _disk_hash(path: Path) -> str:
    """SHA-256 of a file's decoded text -- computed independently of the module."""
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


# -- snapshot ---------------------------------------------------------------

def test_snapshot_records_size_mtime_and_hash_for_every_file(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    snap = brain_freshness.snapshot(brain)

    assert set(snap["files"]) == {"alpha.py", "notes/beta.md"}
    alpha = snap["files"]["alpha.py"]
    assert alpha["path"] == "alpha.py"
    assert alpha["size"] == (tmp_path / "alpha.py").stat().st_size
    assert alpha["line_count"] == 4
    # The hash is the real one for the file's text, verifiable independently.
    assert alpha["sha256"] == _disk_hash(tmp_path / "alpha.py")


# -- check: fresh -----------------------------------------------------------

def test_untouched_index_reports_everything_fresh(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    snap = brain_freshness.snapshot(brain)

    verdict = brain_freshness.check(brain, snap)

    assert verdict["stale"] == []
    assert verdict["deleted"] == []
    assert set(verdict["fresh"]) == {"alpha.py", "notes/beta.md"}
    assert "fres" in verdict["note"].lower() or "fresh" in verdict["note"]


# -- check: stale -----------------------------------------------------------

def test_edited_file_is_reported_stale_and_its_hash_differs(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    snap = brain_freshness.snapshot(brain)
    before = snap["files"]["alpha.py"]["sha256"]

    # Edit in place, keeping the marker so the file still "looks" indexed.
    (tmp_path / "alpha.py").write_text(
        "def alpha():\n    # a CHANGED filler line\n"
        f"    return '{ALPHA_MARKER}'\n    extra = 1\n",
        encoding="utf-8",
    )
    after = _disk_hash(tmp_path / "alpha.py")
    assert after != before, "the test's own edit must change the content hash"

    verdict = brain_freshness.check(brain, snap)

    assert "alpha.py" in verdict["stale"]
    assert "alpha.py" not in verdict["fresh"]
    assert "notes/beta.md" in verdict["fresh"]


# -- check: deleted ---------------------------------------------------------

def test_deleted_file_is_reported_deleted(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    snap = brain_freshness.snapshot(brain)

    (tmp_path / "notes" / "beta.md").unlink()

    verdict = brain_freshness.check(brain, snap)

    assert "notes/beta.md" in verdict["deleted"]
    assert "notes/beta.md" not in verdict["fresh"]
    assert verdict["stale"] == []
    assert "alpha.py" in verdict["fresh"]


# -- check over an answer's citations only ----------------------------------

def test_check_over_an_answer_classifies_only_cited_files(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    snap = brain_freshness.snapshot(brain)
    answer = brain.ask("beta velvet section detail")

    assert answer.matched and answer.citations
    # Change the *uncited* file; a check scoped to the answer must ignore it.
    (tmp_path / "alpha.py").write_text("def alpha():\n    return 'changed'\n", encoding="utf-8")

    scoped = brain_freshness.check(brain, answer, snapshot=snap)

    assert "alpha.py" not in scoped["stale"]
    assert "notes/beta.md" in scoped["fresh"]


# -- citations_are_fresh ----------------------------------------------------

def test_citations_fresh_true_when_file_unchanged(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    snap = brain_freshness.snapshot(brain)
    answer = brain.ask("alpha quasar 7431")

    ok, problems = brain_freshness.citations_are_fresh(answer, snap, str(tmp_path))

    assert ok is True
    assert problems == []


def test_citations_fresh_false_when_cited_file_changed(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    snap = brain_freshness.snapshot(brain)
    answer = brain.ask("alpha quasar 7431")
    assert answer.matched and answer.citations

    # Rewrite the file the answer cites, same length, different bytes.
    (tmp_path / "alpha.py").write_text(
        "def alpha():\n    # a filler line\n"
        f"    return '{ALPHA_MARKER}X'\n\n",
        encoding="utf-8",
    )

    ok, problems = brain_freshness.citations_are_fresh(answer, snap, str(tmp_path))

    assert ok is False
    assert any("changed" in p for p in problems), problems


def test_citation_past_eof_after_shrink_is_a_problem(tmp_path: Path) -> None:
    # A file long enough that a query cites a late chunk, then shrink it so the
    # cited range no longer exists.
    lines = [f"filler line number {i}" for i in range(1, 90)]
    lines[79] = f"deep in the file we keep {BETA_MARKER} here"
    _write(tmp_path / "long.md", lines)
    brain = ProjectBrain([str(tmp_path)], root=str(tmp_path))
    snap = brain_freshness.snapshot(brain)

    answer = brain.ask("beta velvet deep keep")
    assert answer.matched and answer.citations
    # The citation must actually point late in the file for the shrink to bite.
    _, _, span = answer.citations[0].rpartition(":")
    start = int(span.partition("-")[0])
    assert start > 40, f"expected a late citation, got {answer.citations[0]}"

    # Shrink well below the cited start so the cited range is beyond EOF.
    (tmp_path / "long.md").write_text("now only two\nshort lines\n", encoding="utf-8")

    ok, problems = brain_freshness.citations_are_fresh(answer, snap, str(tmp_path))

    assert ok is False
    assert any("shrank" in p for p in problems), problems


# -- acceptance: index -> ask -> modify -> stale ---------------------------

def test_index_ask_modify_then_check_flags_the_answer_stale(tmp_path: Path) -> None:
    """The whole point, end to end, with real files and real hashing."""
    brain = _build_tree(tmp_path)
    snap = brain_freshness.snapshot(brain)

    answer = brain.ask("alpha quasar 7431")
    assert answer.matched and answer.citations
    cited_file = answer.citations[0].rpartition(":")[0]
    assert cited_file == "alpha.py"

    # Before the edit, both views agree the answer is fresh.
    before = brain_freshness.check(brain, snap)
    assert "alpha.py" in before["fresh"]
    ok_before, _ = brain_freshness.citations_are_fresh(answer, snap, str(tmp_path))
    assert ok_before is True

    # Modify the cited file on disk.
    (tmp_path / "alpha.py").write_text(
        "def alpha():\n    # edited after indexing\n"
        f"    return '{ALPHA_MARKER}'\n    extra = True\n",
        encoding="utf-8",
    )

    # The same snapshot now reports the file stale, and the same answer no
    # longer verifies against the file it cites.
    after = brain_freshness.check(brain, snap)
    assert "alpha.py" in after["stale"]
    ok_after, problems = brain_freshness.citations_are_fresh(answer, snap, str(tmp_path))
    assert ok_after is False
    assert problems