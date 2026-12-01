"""ProjectBrain: a citation is only a citation if the file agrees with it.

The point of ``ProjectBrain`` is that every answer is quoted from a real file
with a real line span. A test that trusts the object's own output proves
nothing -- if the indexer stored the wrong line number, the object would
report the wrong line number and the assertion would still pass. So every
citation these tests accept is *re-opened* and checked against the file: the
path must exist under the tree, the line range must be within it, and the
quoted text must be found inside exactly that range. A fake indexer that
returned ``path:1-1`` for every query fails the marker check; one that
summarized instead of quoting fails the equality check.

The corpus is three files with distinctive marker strings, built in a temp
directory so the tests never read the repository they live in.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.core.project_brain import (
    MAX_FILE_BYTES,
    Answer,
    ProjectBrain,
    SourceSummary,
)

# Distinctive strings that cannot appear by accident in the surrounding text.
ALPHA_MARKER = "MARKER_ALPHA_quasar_7431"
BETA_MARKER = "MARKER_BETA_velvet_2918"
GAMMA_MARKER = "MARKER_GAMMA_onyx_5560"
# Deliberately shares *no* word with the corpus. The other markers all contain
# "marker", so a keyword query for any of them would match all three files by
# that shared term -- which is correct OR retrieval, but proves nothing about
# absence. This marker's words appear nowhere, so its query must return zero
# citations; a test that used a shared word would pass whether or not the
# indexer was honest.
ABSENT_MARKER = "zebra quokkafjord absentine"

def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

@pytest.fixture()
def tree(tmp_path: Path) -> Path:
    """Three text files, each carrying one marker at a known line."""
    # alpha.py: marker on line 5 of a short file.
    _write(
        tmp_path / "alpha.py",
        [
            "def alpha():",
            "    # first line of filler",
            "    value = 1",
            "    # another filler line",
            f"    return '{ALPHA_MARKER}'",
            "",
        ],
    )
    # beta.md: enough lines to force more than one chunk, marker late in the
    # file, so the citation span exercises chunking rather than always
    # returning the whole file.
    beta_lines = [f"beta filler line {i}" for i in range(1, 120)]
    beta_lines[99] = f"the beta section discusses {BETA_MARKER} in detail"
    _write(tmp_path / "notes" / "beta.md", beta_lines)
    # gamma.txt: marker on the very first line.
    _write(
        tmp_path / "data" / "gamma.txt",
        [f"{GAMMA_MARKER} leads this file", "second line", "third line"],
    )
    return tmp_path

def _read_span(tree: Path, citation: str) -> tuple[Path, list[str]]:
    """Parse ``path:start-end``, read that file back, return the lines in span.

    Lines are 1-indexed and inclusive, matching the citation convention. The
    span bounds are asserted here so a bad span fails before it can be
    compared to text.
    """
    path_text, _, span = citation.rpartition(":")
    assert path_text, f"citation has no path: {citation!r}"
    start_text, _, end_text = span.partition("-")
    start, end = int(start_text), int(end_text)
    assert start >= 1, f"start line must be >= 1: {citation}"
    assert end >= start, f"end before start: {citation}"

    file_path = tree / path_text
    assert file_path.is_file(), f"citation names a file that does not exist: {citation}"
    lines = file_path.read_text(encoding="utf-8").splitlines()
    assert end <= len(lines), f"citation ends past EOF ({len(lines)} lines): {citation}"
    return file_path, lines[start - 1 : end]

def _assert_citation_contains(tree: Path, answer: Answer, marker: str) -> None:
    """Assert some citation really spans the marker, reading it back.

    Also assert the quoted chunk is the file's own text for that span -- not
    a summary -- so the "answer" is provably retrieval.
    """
    assert answer.matched, f"expected a match for {marker}, got: {answer.note}"
    assert answer.citations, f"a matched answer must carry citations: {answer.note}"
    assert len(answer.answer_chunks) == len(answer.citations)

    for citation, chunk_text in zip(answer.citations, answer.answer_chunks):
        file_path, span_lines = _read_span(tree, citation)
        if marker in "\n".join(span_lines):
            # The quoted text must equal the file's text for exactly that span.
            assert chunk_text == "\n".join(span_lines), (
                f"chunk text for {citation} is not the file's own lines"
            )
            assert marker in chunk_text
            return
    pytest.fail(f"no citation spans {marker!r}; citations were {answer.citations}")

# -- the marker query is answered with a verifiable citation -----------------

def test_marker_query_cites_the_line_that_holds_it(tree: Path) -> None:
    brain = ProjectBrain([str(tree)], root=str(tree))
    answer = brain.ask("what does alpha return")

    _assert_citation_contains(tree, answer, ALPHA_MARKER)

def test_late_marker_in_a_chunked_file_cites_the_right_span(tree: Path) -> None:
    brain = ProjectBrain([str(tree)], root=str(tree))
    answer = brain.ask("beta section velvet detail")

    _assert_citation_contains(tree, answer, BETA_MARKER)
    # The span must actually be late in the file, proving chunking produced a
    # narrow window and not "every line from 1 to EOF".
    path_text, _, span = answer.citations[0].rpartition(":")
    start, _, _ = span.partition("-")
    assert int(start) > 1, f"expected a late span for a late marker, got {answer.citations[0]}"

def test_first_line_marker_cites_line_one(tree: Path) -> None:
    brain = ProjectBrain([str(tree)], root=str(tree))
    answer = brain.ask("onyx leads")

    _assert_citation_contains(tree, answer, GAMMA_MARKER)
    assert answer.citations[0].endswith(":1-3"), (
        f"a three-line file should cite lines 1-3, got {answer.citations[0]}"
    )

def test_answer_is_retrieval_not_a_summary(tree: Path) -> None:
    """The chunk text must be byte-for-byte the file's lines for its span."""
    brain = ProjectBrain([str(tree)], root=str(tree))
    answer = brain.ask("quasar 7431")
    _assert_citation_contains(tree, answer, ALPHA_MARKER)

    # Independent of the helper: read the cited file directly and require the
    # marker text to be present in the raw bytes of that span.
    citation = answer.citations[0]
    path_text, _, span = citation.rpartition(":")
    start, _, end = span.partition("-")
    raw = (tree / path_text).read_text(encoding="utf-8").splitlines()
    assert ALPHA_MARKER in "\n".join(raw[int(start) - 1 : int(end)])

# -- absence is reported honestly -------------------------------------------

def test_absent_marker_returns_no_citations(tree: Path) -> None:
    brain = ProjectBrain([str(tree)], root=str(tree))
    answer = brain.ask(f"where is {ABSENT_MARKER}")

    assert answer.matched is False
    assert answer.citations == ()
    assert answer.answer_chunks == ()
    assert "no indexed file" in answer.note.lower()

def test_stopword_only_question_returns_no_citations(tree: Path) -> None:
    brain = ProjectBrain([str(tree)], root=str(tree))
    answer = brain.ask("what is the")

    assert answer.matched is False
    assert answer.citations == ()
    assert answer.answer_chunks == ()

def test_empty_index_answers_nothing(tree: Path) -> None:
    empty = tree / "empty_dir"
    empty.mkdir()
    brain = ProjectBrain([str(empty)], root=str(tree))
    answer = brain.ask("anything at all")

    assert answer.matched is False
    assert answer.citations == ()
    assert brain.sources().file_count == 0

# -- selection skips what it was told to skip -------------------------------

def test_binary_and_oversized_files_are_skipped(tree: Path) -> None:
    # A NUL byte under a text extension: extension says text, content says no.
    binary = tree / "sneaky.txt"
    binary.write_bytes(b"not really text\x00\x00more")
    # Oversized by one byte over the documented ceiling -- and given a *text*
    # extension, so it is the size check and not the extension filter that
    # rejects it.
    oversized = tree / "huge.txt"
    oversized.write_bytes(b"x" * (MAX_FILE_BYTES + 1))
    # A non-text extension that would otherwise look indexable.
    (tree / "image.png").write_bytes(b"pretend png")

    brain = ProjectBrain([str(tree)], root=str(tree))
    summary = brain.sources()

    indexed_paths = {source.path for source in summary.files}
    skipped = dict(summary.skipped)
    # Three real files from the fixture, and nothing else.
    assert summary.file_count == 3
    assert indexed_paths == {"alpha.py", "notes/beta.md", "data/gamma.txt"}
    assert "binary content" in skipped.get("sneaky.txt", "")
    assert "larger than" in skipped.get("huge.txt", ""), (
        f"huge.txt must be skipped for size, got reason {skipped.get('huge.txt')!r}"
    )
    assert "not a text extension" in skipped.get("image.png", "")

    # A query for words the binary "contains" must not cite it -- and, since it
    # is not indexed at all, must not cite anything.
    answer = brain.ask("really text more")
    assert all(not citation.startswith("sneaky.txt") for citation in answer.citations)
    assert answer.citations == ()

def test_sources_reports_file_count_and_total_size(tree: Path) -> None:
    brain = ProjectBrain([str(tree)], root=str(tree))
    summary = brain.sources()

    assert isinstance(summary, SourceSummary)
    assert summary.file_count == 3
    expected_size = sum(
        (tree / name).stat().st_size
        for name in ("alpha.py", "notes/beta.md", "data/gamma.txt")
    )
    assert summary.total_size == expected_size
    # Every reported line count matches the file as read from disk.
    for source in summary.files:
        actual = len((tree / source.path).read_text(encoding="utf-8").splitlines())
        assert source.line_count == actual

def test_missing_path_is_recorded_not_raised(tree: Path) -> None:
    brain = ProjectBrain([str(tree / "does_not_exist")], root=str(tree))
    summary = brain.sources()

    assert summary.file_count == 0
    assert any(path == "does_not_exist" for path, _ in summary.skipped)

def test_selection_is_explicit_only(tree: Path) -> None:
    """Only the named file is indexed, even though its siblings are text."""
    brain = ProjectBrain([str(tree / "alpha.py")], root=str(tree))
    summary = brain.sources()

    assert summary.file_count == 1
    assert summary.files[0].path == "alpha.py"
    # "velvet" appears only in the unselected sibling beta.md, so a query for
    # it must return nothing. (Querying the full BETA_MARKER would also match
    # alpha.py on the shared word "marker" -- not because alpha was wrongly
    # indexed, but because both files genuinely contain "marker".)
    answer = brain.ask("velvet")
    assert answer.citations == ()