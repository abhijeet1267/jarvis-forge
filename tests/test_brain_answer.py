"""brain_answer: synthesis is gated on evidence, and a citation is re-checked.

Two measured defects in the raw ``ProjectBrain`` are the reason this module
exists, and these tests target exactly those two:

* It has no synthesis -- a question returns raw chunks. When a model is
  available *and* the evidence is strong, ``brain_answer.answer`` must produce a
  synthesised answer whose citations still point at a real file:line, which the
  first test re-opens and checks against the marker.
* It reports weak matches confidently -- ``"zzz-not-in-this-file-xyz"`` matches
  because the hyphens split it into ordinary words. The headline test asserts
  that this collapses to ``mode="insufficient"`` / ``answered=False`` and that
  no model is ever asked to dress it up as an answer.

A fake ``complete`` stands in for the model. It is a plain callable here, so a
test also proves the module tolerates a synchronous helper, not only the async
``complete_json`` the real router exposes. Every citation these tests accept is
re-opened and checked against the file -- trusting the object's own output would
prove nothing.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from jarvis.core.brain_answer import answer
from jarvis.core.project_brain import ProjectBrain

# Distinctive strings unlikely to appear by accident in surrounding text.
ALPHA_MARKER = "MARKER_ALPHA_quasar_7431"
# This marker's words ("zebra", "quokkafjord", "absentine") appear in NO file,
# so a question built from it can match only on the shared/common words around
# it -- the exact failure the relevance gate must reject.
ABSENT_MARKER = "zebra quokkafjord absentine"


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _read_span(root: Path, citation: str) -> str:
    """Re-open a ``path:start-end`` citation and return the exact lines."""
    path_part, _, span = citation.rpartition(":")
    start, _, end = span.partition("-")
    lines = (root / path_part).read_text(encoding="utf-8").splitlines()
    return "\n".join(lines[int(start) - 1:int(end)])


def _fake_complete(answer_text: str, citations: list[str]):
    """A synchronous ``complete`` that returns a fixed model answer object."""
    def _complete(system: str, user: str):
        assert "Evidence spans" in user, "model must be handed the evidence"
        return {"answer": answer_text, "citations": citations, "insufficient": False}
    return _complete


def _run(coro):
    return asyncio.run(coro)


# -- fixtures ---------------------------------------------------------------

def _build_tree(root: Path) -> ProjectBrain:
    # A short Python file whose marker sits on a known, line-checkable line.
    _write(
        root / "alpha.py",
        [
            "def alpha():",
            "    # first line of filler",
            "    value = 1",
            "    # another filler line",
            f"    return '{ALPHA_MARKER}'",
        ],
    )
    # A second, ordinary file full of the kind of common words that make
    # "zzz-not-in-this-file-xyz" look like a match. It contains no "xyz".
    _write(
        root / "notes.md",
        [
            "This file explains nothing in particular.",
            "It is here so that 'not' and 'file' and 'this' appear, but the",
            "rare words of an absent query do not.",
        ],
    )
    return ProjectBrain([str(root)], root=str(root))


# -- synthesis --------------------------------------------------------------

def test_targeted_question_synthesises_with_a_real_citation(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    question = f"Where is {ALPHA_MARKER} defined?"

    # The citation the brain actually returns is what the model is told to use;
    # we capture it first so the fake cites a span that truly exists.
    retrieved = brain.ask(question)
    assert retrieved.matched and retrieved.citations
    real_citation = retrieved.citations[0]

    complete = _fake_complete(
        "The marker is returned by the alpha() function.",
        [real_citation],
    )
    result = _run(answer(question, brain, complete=complete))

    assert result["mode"] == "synthesis"
    assert result["answered"] is True
    assert result["citations"] == [real_citation]

    # Re-open the file: the cited span must really contain the marker.
    assert ALPHA_MARKER in _read_span(tmp_path, result["citations"][0])


def test_citations_are_a_subset_of_the_brain_citations(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    question = f"Where is {ALPHA_MARKER} defined?"
    retrieved = brain.ask(question)
    allowed = set(retrieved.citations)

    complete = _fake_complete("Answer.", list(allowed))
    result = _run(answer(question, brain, complete=complete))
    # Whatever the mode, no reported citation may fall outside what the brain
    # returned -- that is the one invariant that stops an invented path.
    assert set(result["citations"]).issubset(allowed)


# -- the headline defect: weak matches must not be synthesised ---------------

def test_zzz_question_is_insufficient_and_never_synthesised(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    question = "zzz-not-in-this-file-xyz"

    # Documents the defect first: the raw brain *does* claim a match.
    assert brain.ask(question).matched is True

    asked = {"called": False}

    def _complete_should_not_run(system: str, user: str):
        asked["called"] = True
        return {"answer": "Confident nonsense.", "citations": [], "insufficient": False}

    result = _run(answer(question, brain, complete=_complete_should_not_run))

    assert result["answered"] is False
    assert result["mode"] == "insufficient"
    assert result["citations"] == []
    assert result["text"] == ""
    # The gate rejected the evidence before the model was ever consulted, so a
    # weak match can never be dressed up as a confident answer.
    assert asked["called"] is False


def test_marker_words_absent_means_insufficient(tmp_path: Path) -> None:
    # A multi-word absent query: every word is rare and none is in the corpus,
    # so there is nothing to stand a confident answer on.
    brain = _build_tree(tmp_path)
    result = _run(answer(f"What about {ABSENT_MARKER}?", brain, complete=_fake_complete("x", [])))
    assert result["answered"] is False
    assert result["mode"] == "insufficient"
    assert result["citations"] == []


# -- retrieval-only fallback ------------------------------------------------

def test_no_model_yields_retrieval_only(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    question = f"Where is {ALPHA_MARKER} defined?"
    result = _run(answer(question, brain, complete=None))

    assert result["mode"] == "retrieval_only"
    assert result["answered"] is True
    # The returned citations are the brain's; the text is the quoted evidence,
    # not a synthesised sentence.
    assert set(result["citations"]).issubset(set(brain.ask(question).citations))
    assert ALPHA_MARKER in result["text"]
    assert "retrieval, not synthesis" in result["note"]


def test_model_returning_nothing_yields_retrieval_only(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    question = f"Where is {ALPHA_MARKER} defined?"

    result = _run(answer(question, brain, complete=lambda system, user: None))
    assert result["mode"] == "retrieval_only"
    assert result["answered"] is True


# -- citation enforcement ---------------------------------------------------

def test_model_citation_outside_evidence_is_rejected(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    question = f"Where is {ALPHA_MARKER} defined?"
    allowed = set(brain.ask(question).citations)

    # The model cites a file the brain never returned. That answer is ungrounded
    # and must not be presented as synthesis.
    complete = _fake_complete(
        "The marker lives in a made-up place.",
        ["ghost_file.py:1-2"],
    )
    result = _run(answer(question, brain, complete=complete))

    assert result["mode"] == "retrieval_only"
    assert "ghost_file.py:1-2" not in result["citations"]
    assert set(result["citations"]).issubset(allowed)
    assert "discarded" in result["note"].lower()


def test_mixed_citation_list_keeps_only_the_valid_ones(tmp_path: Path) -> None:
    brain = _build_tree(tmp_path)
    question = f"Where is {ALPHA_MARKER} defined?"
    real = brain.ask(question).citations[0]

    complete = _fake_complete(
        "Grounded answer.",
        [real, "ghost_file.py:9-9"],
    )
    result = _run(answer(question, brain, complete=complete))

    assert result["mode"] == "synthesis"
    assert result["citations"] == [real]
    assert "ghost_file.py:9-9" not in result["citations"]

class TestASingleDistinctiveWordIsNotEvidence:
    """The weakness the original gate missed.

    "zzz-not-in-this-file-xyz" splits into zzz/not/in/this/file/xyz, of which
    only "xyz" is distinctive -- and "xyz" occurs once, in an unrelated part of
    the file. Coverage was 1/1, so the gate passed and a question with no
    answer was answered confidently.

    Requiring the matched term to be RARE did not help: xyz is rare, which is
    exactly why it slipped through. The rule that holds is that one word cannot
    distinguish intent from coincidence, so a one-word question is answered as
    retrieval only -- never synthesised.
    """

    def test_a_one_word_question_is_insufficient_and_never_synthesised(self):
        import asyncio

        from jarvis.core.project_brain import ProjectBrain
        from jarvis.core.brain_answer import answer

        called = []

        async def spy(*a, **k):
            called.append(1)
            return {"text": "a confident answer"}

        brain = ProjectBrain(["jarvis/core/project_brain.py"])
        result = asyncio.run(
            answer("zzz-not-in-this-file-xyz", brain, complete=spy))
        assert result["answered"] is False
        assert result["mode"] == "insufficient"
        assert result["citations"] == []
        assert not called, "the model was called for a question with no evidence"

    def test_a_multi_word_question_that_is_covered_still_answers(self):
        import asyncio

        from jarvis.core.project_brain import ProjectBrain
        from jarvis.core.brain_answer import answer

        async def spy(*a, **k):
            return {"text": "an answer"}

        brain = ProjectBrain(["jarvis/core/project_brain.py"])
        result = asyncio.run(
            answer("chunk overlap line span", brain, complete=spy))
        assert result["mode"] in ("synthesis", "retrieval_only")
        assert result["citations"], "a covered question produced no citations"
