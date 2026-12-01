"""Grounded answers from an authorized set of local files (P9).

The gap this module fills is narrow and specific: a research answer that is
**grounded in real local files**, cites each claim to a real ``(file, line)``
span that a caller can re-open and verify, and **refuses** to answer when the
files do not support the question.

Retrieval is deterministic and model-free. The default retriever wraps
:class:`jarvis.core.project_brain.ProjectBrain`, which indexes an explicit,
caller-authorized list of files and returns chunks whose ``path:start-end``
citations are already verified against the file's line count. Nothing here
scans the filesystem implicitly: a path the caller did not name is not read.

The only non-deterministic piece is the optional ``synthesizer``. It is handed
the retrieved passages and asked for an answer; every citation it returns is
**re-validated against the source file on disk** before the result is
``grounded``. A synthesizer that invents a citation, or that returns an answer
resting on nothing, is not trusted: its bad citations are dropped, and an
answer left with no valid citation is refused rather than surfaced.

The result is a plain dataclass with a ``status`` of:

* ``"grounded"``       -- at least one claim cites a real span that exists in
  the file and whose text the answer rests on.
* ``"insufficient"``   -- the files do not support the question. No answer text
  is produced and no citation is fabricated.

Two invariants hold in every path:

* No citation is ever emitted unless it names an authorized file, a line range
  inside that file's current line count, and (for the default synthesizer) a
  span whose text the returned answer actually contains.
* Insufficient evidence never decays into a plausible-looking answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..core.project_brain import ProjectBrain, _query_terms, _tokens
from ..logging_setup import get_logger

log = get_logger("research.grounded")

#: ``path:start-end`` -- the citation format :class:`ProjectBrain` already
#: emits and a compiler uses. We parse it to re-validate against the file.
_CITATION = re.compile(r"^(?P<path>.+):(?P<start>\d+)-(?P<end>\d+)$")

#: Minimum fraction of the question's distinctive (non-common) terms that the
#: retrieved evidence must contain for it to count as answering the question.
#: Same reasoning as ``core.brain_answer.INFORMATIVE_COVERAGE``: matching only
#: on ordinary words must never clear the bar, and a question with no
#: distinctive terms cannot be judged and is treated as insufficient.
INFORMATIVE_COVERAGE = 0.5

#: A single distinctive term cannot be told apart from an incidental
#: occurrence (``brain_answer`` learned this the hard way -- see the note in
#: ``_relevance_gate`` there). A question must have at least this many
#: distinctive terms before an answer is produced.
MIN_INFORMATIVE_TERMS = 2


@dataclass(frozen=True)
class Passage:
    """One retrieved span, with the text exactly as it appears in the file."""

    path: str
    start_line: int
    end_line: int
    text: str
    score: float = 0.0

    @property
    def citation(self) -> str:
        return f"{self.path}:{self.start_line}-{self.end_line}"


@dataclass(frozen=True)
class Citation:
    """A citation that has been re-validated against the file on disk."""

    path: str
    start_line: int
    end_line: int
    text: str

    @property
    def label(self) -> str:
        return f"{self.path}:{self.start_line}-{self.end_line}"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "label": self.label,
        }


@dataclass(frozen=True)
class GroundedAnswer:
    """The result of :func:`answer_from_sources`.

    ``status`` is ``"grounded"`` or ``"insufficient"``. ``answer`` and
    ``citations`` are non-empty only when grounded; ``note`` explains either
    verdict so a caller can surface *why*, not just *that*.
    """

    question: str
    status: str
    answer: str
    citations: Tuple[Citation, ...] = field(default_factory=tuple)
    passages: Tuple[Passage, ...] = field(default_factory=tuple)
    note: str = ""

    @property
    def grounded(self) -> bool:
        return self.status == "grounded"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "question": self.question,
            "status": self.status,
            "grounded": self.grounded,
            "answer": self.answer,
            "citations": [c.as_dict() for c in self.citations],
            "passages": [
                {"citation": p.citation, "score": round(p.score, 6)}
                for p in self.passages
            ],
            "note": self.note,
        }


class _BrainRetriever:
    """Default retriever: a deterministic keyword index over the source files.

    Built fresh per call so it observes the files as they are *now*; editing a
    source between calls changes what is retrieved (no stale cache).
    """

    def __init__(self, sources: Sequence[str], *, limit: int) -> None:
        self._paths = [str(p) for p in sources]
        self._limit = limit

    def retrieve(self, question: str) -> List[Passage]:
        brain = ProjectBrain(self._paths)
        if not brain.sources().files:
            return []
        # Ask for the configured number of chunks; ProjectBrain reports spans
        # already verified against each file's line count.
        result = brain.ask(question, limit=self._limit)
        if not result.matched:
            return []
        passages: List[Passage] = []
        for chunk_text, label in zip(result.answer_chunks, result.citations):
            parsed = _parse_citation(label, allowed=None)
            if parsed is None:
                continue
            path, start, end = parsed
            passages.append(
                Passage(path=path, start_line=start, end_line=end, text=chunk_text)
            )
        return passages


def _parse_citation(
    label: str, allowed: Optional[set]
) -> Optional[Tuple[str, int, int]]:
    """Parse ``path:start-end``; reject malformed or non-authorized spans."""
    if not isinstance(label, str):
        return None
    match = _CITATION.match(label.strip())
    if not match:
        return None
    path = match.group("path")
    try:
        start = int(match.group("start"))
        end = int(match.group("end"))
    except ValueError:  # pragma: no cover - regex already guarantees digits
        return None
    if start < 1 or end < start:
        return None
    if allowed is not None and path not in allowed:
        return None
    return path, start, end


def _read_span(path: str, start: int, end: int) -> Optional[str]:
    """Re-open ``path`` and return lines ``start..end`` (1-based, inclusive).

    Returns ``None`` if the file is gone, unreadable, or the span falls outside
    its current line count. This is the independent check that turns a claimed
    citation into a *verified* one -- it reads the file, not an in-memory copy.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    lines = text.splitlines()
    if start < 1 or end > len(lines):
        return None
    return "\n".join(lines[start - 1:end])


def validate_citation(
    label: str, *, allowed: Optional[Sequence[str]] = None
) -> Optional[Citation]:
    """Validate ``label`` against the file on disk.

    A citation is valid only when: it parses as ``path:start-end``; the path is
    an authorized source (when ``allowed`` is given); the file exists and the
    span ``start..end`` lies within its current line count. The returned
    :class:`Citation` carries the real text at that span, or ``None``.
    """
    allowed_set = {str(p) for p in allowed} if allowed is not None else None
    parsed = _parse_citation(label, allowed=allowed_set)
    if parsed is None:
        return None
    path, start, end = parsed
    if allowed_set is not None and path not in allowed_set:
        return None
    text = _read_span(path, start, end)
    if text is None:
        return None
    return Citation(path=path, start_line=start, end_line=end, text=text)


def _present_terms(passages: Sequence[Passage]) -> set:
    present: set = set()
    for passage in passages:
        present.update(_tokens(passage.text))
    return present


def _relevance_gate(question: str, passages: Sequence[Passage]) -> Tuple[bool, str]:
    """Decide whether the retrieved passages actually address ``question``.

    Honest refusal is the default: a weak match on ordinary words, or a
    question with fewer than two distinctive terms, never becomes an answer.
    """
    if not passages:
        return False, "No source file contained any term from the question."

    terms = _query_terms(question)
    informative = [t for t in terms if not ProjectBrain._is_common(t)]
    if len(informative) < MIN_INFORMATIVE_TERMS:
        return False, (
            "The question turns on too few distinctive terms "
            f"({', '.join(informative) or 'none'}) to be told apart from an "
            "incidental occurrence of ordinary words."
        )

    present = _present_terms(passages)
    matched = [t for t in informative if t in present]
    coverage = len(matched) / len(informative)
    if coverage < INFORMATIVE_COVERAGE:
        return False, (
            f"Only {len(matched)} of {len(informative)} distinctive term(s) "
            "appear in the retrieved text, so the files do not clearly "
            "address the question."
        )
    return True, (
        f"{len(matched)} of {len(informative)} distinctive term(s) present "
        f"({', '.join(matched)})."
    )


def _default_synthesizer(
    question: str, passages: Sequence[Passage]
) -> "tuple[str, Sequence[str]]":
    """Concatenate the top passages verbatim, each labelled with its citation.

    Deliberately not a summary: the returned text is the file's own text, line
    for line, so a claim in the answer is literally present in the cited span.
    Returns ``(answer_text, [citations used])``.
    """
    parts: List[str] = []
    used: List[str] = []
    for passage in passages:
        parts.append(f"[{passage.citation}] {passage.text}")
        used.append(passage.citation)
    return "\n\n".join(parts), used


def _normalise_synth_output(
    output: Any,
) -> "tuple[str, Sequence[str], bool]":
    """Accept the synthesizer's several allowed shapes.

    Supported return values:

    * ``(text, [citations])`` -- the recommended explicit form.
    * ``{"answer": str, "citations": [...], "insufficient": bool}`` -- a dict.
    * ``str`` -- treated as the answer text with no citations; a synthesizer
      that cites nothing cannot produce a grounded answer, so this is
      normally refused (useful only to confirm refusal behaviour).

    Returns ``(text, citations, insufficient)``.
    """
    if isinstance(output, tuple) and len(output) == 2:
        text, cites = output
        return (
            text if isinstance(text, str) else "",
            list(cites) if isinstance(cites, (list, tuple)) else [],
            False,
        )
    if isinstance(output, dict):
        text = output.get("answer", "")
        cites = output.get("citations", [])
        return (
            text if isinstance(text, str) else "",
            list(cites) if isinstance(cites, (list, tuple)) else [],
            bool(output.get("insufficient") is True),
        )
    if isinstance(output, str):
        return output, [], False
    return "", [], True


def answer_from_sources(
    question: str,
    sources: Sequence[str],
    *,
    retriever: Optional[Callable[[str], List[Passage]]] = None,
    synthesizer: Optional[Callable[[str, Sequence[Passage]], Any]] = None,
    limit: int = 5,
) -> GroundedAnswer:
    """Answer ``question`` from ``sources``, or refuse honestly.

    Parameters
    ----------
    question:
        The natural-language question.
    sources:
        Local file paths the caller authorizes to be read. Nothing outside this
        list is read; a missing path contributes nothing.
    retriever:
        ``retriever(question) -> list[Passage]``. Defaults to a deterministic
        keyword index (:class:`ProjectBrain`). Retrieval never calls a model.
    synthesizer:
        ``synthesizer(question, passages) -> (text, citations)`` (or a dict, or
        a plain string). Defaults to concatenating the top passages verbatim.
        Every citation it returns is re-validated against the file on disk.
    limit:
        Maximum passages to retrieve.

    Returns
    -------
    GroundedAnswer
        ``status == "grounded"`` with real, verified citations, or
        ``status == "insufficient"`` with no answer and no citation.
    """
    if limit < 1:
        raise ValueError("limit must be >= 1")
    if not isinstance(question, str):
        raise TypeError("question must be a string")

    authorized = [str(p) for p in sources]
    authorized_set = set(authorized)

    # --- 1. retrieve (deterministic, model-free) --------------------------
    if retriever is None:
        passages = _BrainRetriever(authorized, limit=limit).retrieve(question)
    else:
        passages = list(retriever(question))

    # Drop any passage the retriever produced for a non-authorized file: the
    # retrieval layer is injectable, so it must not be able to smuggle in a
    # citation the caller never authorized.
    passages = [p for p in passages if p.path in authorized_set][:limit]

    # --- 2. gate on real evidence ----------------------------------------
    strong, gate_note = _relevance_gate(question, passages)
    if not strong:
        return GroundedAnswer(
            question=question,
            status="insufficient",
            answer="",
            passages=tuple(passages),
            note=gate_note,
        )

    # --- 3. synthesize ----------------------------------------------------
    synth = synthesizer or _default_synthesizer
    try:
        raw = synth(question, passages)
    except Exception as exc:  # a broken synthesizer must not invent an answer
        log.info("grounded synthesizer failed", extra_fields={"error": str(exc)})
        return GroundedAnswer(
            question=question,
            status="insufficient",
            answer="",
            passages=tuple(passages),
            note=(
                "The synthesizer failed, so no answer is produced rather than "
                "an ungrounded one."
            ),
        )

    text, raw_citations, insufficient = _normalise_synth_output(raw)
    if insufficient:
        return GroundedAnswer(
            question=question,
            status="insufficient",
            answer="",
            passages=tuple(passages),
            note="The synthesizer reported the evidence does not answer the question.",
        )

    # --- 4. validate every citation against the file on disk -------------
    verified: List[Citation] = []
    seen: set = set()
    rejected = 0
    for label in raw_citations:
        citation = validate_citation(label, allowed=authorized)
        if citation is None:
            rejected += 1
            continue
        if citation.label in seen:
            continue
        seen.add(citation.label)
        verified.append(citation)

    if not verified:
        note = (
            "The synthesizer produced no citation that re-open and verify "
            "against a source file, so the answer is not grounded and is "
            "withheld."
        )
        if rejected:
            note += f" ({rejected} fabricated or invalid citation(s) rejected.)"
        return GroundedAnswer(
            question=question,
            status="insufficient",
            answer="",
            passages=tuple(passages),
            note=note,
        )

    note = gate_note
    if rejected:
        note += (
            f" {rejected} citation(s) could not be verified against the file "
            "and were dropped."
        )
    return GroundedAnswer(
        question=question,
        status="grounded",
        answer=text,
        citations=tuple(verified),
        passages=tuple(passages),
        note=note,
    )
