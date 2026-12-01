"""Grounded research answers (P9): real citations, honest refusal, freshness.

The module under test (``jarvis.research.grounded``) claims each answer is
grounded in a real local file at a real line span. A test that trusted the
module's own citation object would prove nothing -- if the citation carried the
wrong line number, the assertion would still pass. So every citation these
tests accept is **independently re-read from the file** and the quoted text is
compared against what is actually there.

No network and no model are involved: retrieval is the deterministic
``ProjectBrain`` keyword index, and the default synthesizer concatenates the
retrieved spans verbatim.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from jarvis.research.grounded import (
    Citation,
    GroundedAnswer,
    Passage,
    answer_from_sources,
    validate_citation,
)

_CITE_LABEL = re.compile(r"(?P<path>.+):(?P<start>\d+)-(?P<end>\d+)")

#: MARKER fragments: distinctive words that cannot appear by accident, kept out
#: of ProjectBrain's ``_COMMON`` set so the relevance gate treats them as signal.
QUASAR_MARKER = "quasar calibration"
ZEPHYR_MARKER = "zephyr neutrino"
MARMALADE_MARKER = "marmalade galaxy"
#: Shares no word with any file, so its query must retrieve nothing.
ABSENT_QUERY = "quantum blockchain entanglement"


def _span_text(path: str, label: str) -> str:
    """Independently re-open ``path`` and return the text at ``label``'s span.

    Parses the label, slices the file's real lines, and rejoins them -- the
    exact opposite direction from how the module produced the citation. If the
    module reports a line the file does not have, this raises.
    """
    match = _CITE_LABEL.match(label)
    assert match is not None, f"not a citation label: {label!r}"
    start = int(match.group("start"))
    end = int(match.group("end"))
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    assert 1 <= start <= end <= len(lines), (
        f"span {start}-{end} outside file of {len(lines)} lines: {label!r}"
    )
    return "\n".join(lines[start - 1:end])


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture()
def alpha(tmp_path: Path) -> Path:
    """One file with a distinctive claim on a known line."""
    return _write(
        tmp_path / "notes" / "alpha.md",
        "# Calibration notes\n"
        "\n"
        "The quasar calibration records pulsar drift on channel seven.\n"
        "This is the authoritative nightly survey record.\n",
    )


# ---------------------------------------------------------------------------
# (a) An answerable question cites the real file+line holding the answer
# ---------------------------------------------------------------------------
def test_answerable_question_cites_real_line(alpha: Path) -> None:
    result = answer_from_sources("quasar calibration pulsar drift", [str(alpha)])

    assert isinstance(result, GroundedAnswer)
    assert result.status == "grounded"
    assert result.citations, "a grounded answer must carry at least one citation"

    citation = result.citations[0]
    assert isinstance(citation, Citation)

    # The cited file is the file we authorized, and it exists.
    assert Path(citation.path) == alpha
    assert alpha.exists()

    # Independent re-read: the span the module reported really contains the
    # supporting text. This is the load-bearing assertion -- it fails a wrong
    # line number, a wrong path, or an invented span.
    real_text = _span_text(citation.path, citation.label)
    assert QUASAR_MARKER in real_text
    # The citation's own text field must equal what re-reading the file yields.
    assert citation.text == real_text

    # And the answer shown to the caller actually quotes the supporting text.
    assert QUASAR_MARKER in result.answer
    assert citation.label in result.answer


def test_default_answer_is_verbatim_not_summary(alpha: Path) -> None:
    result = answer_from_sources("quasar calibration", [str(alpha)])
    assert result.grounded
    # Every citation's real text appears verbatim inside the answer.
    for citation in result.citations:
        assert citation.text in result.answer


# ---------------------------------------------------------------------------
# (b) An unrelated question returns insufficient evidence, no fabrication
# ---------------------------------------------------------------------------
def test_unrelated_question_is_insufficient(alpha: Path) -> None:
    result = answer_from_sources(ABSENT_QUERY, [str(alpha)])

    assert result.status == "insufficient"
    assert result.grounded is False
    assert result.citations == (), "an insufficient answer must cite nothing"
    assert result.answer == "", "an insufficient answer must not produce text"
    # The note explains the refusal rather than pretending to answer.
    assert result.note


def test_single_shared_word_is_not_enough(tmp_path: Path) -> None:
    """A question matching only a common word is refused, not answered."""
    alpha = _write(
        tmp_path / "alpha.md",
        "The quasar calibration records pulsar drift.\n",
    )
    # "the" and "records" are ordinary; only one distinctive term survives and
    # it is genuinely absent, so nothing distinctive matches -> insufficient.
    result = answer_from_sources("the file line value", [str(alpha)])
    assert result.status == "insufficient"
    assert result.citations == ()


# ---------------------------------------------------------------------------
# (c) Freshness: rewriting a file changes what retrieval returns
# ---------------------------------------------------------------------------
def test_rewriting_a_file_changes_retrieval(tmp_path: Path) -> None:
    beta = _write(
        tmp_path / "beta.txt",
        "The telescope array tracks zephyr neutrino signatures.\n",
    )

    before = answer_from_sources("zephyr neutrino signatures", [str(beta)])
    assert before.grounded
    assert ZEPHYR_MARKER in _span_text(before.citations[0].path, before.citations[0].label)

    # Rewrite the file with entirely different content.
    beta.write_text(
        "The telescope array tracks marmalade galaxy signatures.\n",
        encoding="utf-8",
    )

    # The old question no longer has evidence: only the shared "signatures"
    # remains, below the coverage bar, so the answer is honestly refused.
    stale = answer_from_sources("zephyr neutrino signatures", [str(beta)])
    assert stale.status == "insufficient"
    assert stale.citations == ()

    # The new question is answerable and cites the new content.
    fresh = answer_from_sources("marmalade galaxy signatures", [str(beta)])
    assert fresh.grounded
    fresh_text = _span_text(fresh.citations[0].path, fresh.citations[0].label)
    assert MARMALADE_MARKER in fresh_text
    assert ZEPHYR_MARKER not in fresh_text


# ---------------------------------------------------------------------------
# (d) Citations are validated against the file on disk
# ---------------------------------------------------------------------------
def test_validate_citation_rejects_missing_spans(alpha: Path) -> None:
    label = f"{alpha}:1-1"
    assert isinstance(validate_citation(label), Citation)

    # A line past the end of the file does not exist.
    assert validate_citation(f"{alpha}:9999-9999") is None
    # A backwards span is not a span.
    assert validate_citation(f"{alpha}:2-1") is None
    # A path that does not exist.
    assert validate_citation("/no/such/file.md:1-2") is None
    # Not a citation at all.
    assert validate_citation("just some text") is None


def test_synthesizer_citation_to_nonexistent_line_is_rejected(alpha: Path) -> None:
    def fabricating_synth(question, passages):
        # A confident-looking answer resting on a span that does not exist.
        return "The answer is forty-two.", [f"{alpha}:9999-9999"]

    result = answer_from_sources(
        "quasar calibration pulsar drift",
        [str(alpha)],
        synthesizer=fabricating_synth,
    )
    assert result.status == "insufficient"
    assert result.citations == ()
    assert result.answer == ""
    assert "rejected" in result.note


def test_synthesizer_citation_to_unauthorized_file_is_rejected(
    alpha: Path, tmp_path: Path
) -> None:
    other = _write(tmp_path / "other.md", "quasar calibration pulsar drift here.\n")

    def cross_file_synth(question, passages):
        # Cites a real file that the caller did NOT authorize.
        return "Answer.", [f"{other}:1-1"]

    result = answer_from_sources(
        "quasar calibration pulsar drift",
        [str(alpha)],
        synthesizer=cross_file_synth,
    )
    assert result.status == "insufficient"
    assert result.citations == ()


def test_synthesizer_real_citation_is_kept_and_bad_one_dropped(alpha: Path) -> None:
    captured: dict = {}

    def mixed_synth(question, passages):
        captured["passages"] = list(passages)
        good = passages[0].citation  # a span that genuinely exists
        return "Answer resting on the real span.", [good, "/fake/path.md:1-1"]

    result = answer_from_sources(
        "quasar calibration pulsar drift",
        [str(alpha)],
        synthesizer=mixed_synth,
    )
    assert result.status == "grounded"
    assert len(result.citations) == 1
    kept = result.citations[0]
    assert kept.label == captured["passages"][0].citation
    # Independently confirm the kept citation is real.
    assert QUASAR_MARKER in _span_text(kept.path, kept.label)
    # The dropped citation is accounted for in the note.
    assert "could not be verified" in result.note or "dropped" in result.note


def test_injected_retriever_cannot_smuggle_unauthorized_path(
    alpha: Path, tmp_path: Path
) -> None:
    other = _write(tmp_path / "secret.md", "quasar calibration pulsar drift.\n")

    def smuggling_retriever(question):
        # Returns a passage for a file the caller never authorized.
        return [
            Passage(path=str(other), start_line=1, end_line=1, text="quasar calibration")
        ]

    result = answer_from_sources(
        "quasar calibration pulsar drift",
        [str(alpha)],
        retriever=smuggling_retriever,
    )
    assert result.status == "insufficient"
    assert result.citations == ()
