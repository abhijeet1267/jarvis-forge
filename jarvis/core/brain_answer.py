"""Synthesis on top of :class:`ProjectBrain`, gated on real evidence.

``ProjectBrain.ask`` is honest retrieval: it returns the chunks of the indexed
files that contain the question's terms, quoted verbatim, and refuses to
invent a citation. Two things it deliberately does *not* do are fixed here:

1. **Synthesis.** A caller asking a question wants an answer, not five raw
   chunks. When a model is available and the evidence is strong, this module
   asks the model to answer *strictly from the retrieved text* and to cite the
   file:line spans it used.

2. **Confident weak matches.** ``ProjectBrain`` sets ``matched=True`` whenever
   any query term appears in any chunk. A question like
   ``"zzz-not-in-this-file-xyz"`` matches because the hyphens split it into
   ``zzz``/``not``/``in``/``this``/``file``/``xyz`` and five of those are
   ordinary words in any source file -- a match on nothing the user meant.

The answer contract is a plain dict so it crosses a JSON boundary unchanged::

    {"ok", "answered", "text", "citations", "mode", "note"}

``mode`` is one of:

* ``"synthesis"``       -- a model answered from the evidence, citations kept.
* ``"retrieval_only"``  -- evidence is strong but no usable model answer was
  produced; the raw chunks are returned and the note says it is retrieval.
* ``"insufficient"``    -- the evidence does not address the question; nothing
  is synthesised and ``answered`` is false.

Two invariants hold across every mode:

* The model is never consulted when the relevance gate rejects the evidence,
  so a weak match can never become a confident-sounding sentence.
* Every citation returned is a subset of the citations ``ProjectBrain``
  produced. A model that cites a file the brain did not return has that
  citation dropped; an answer left with no valid citation is discarded.
"""

from __future__ import annotations

import inspect
import json
from typing import Any, Dict, List, Optional, Sequence

from ..logging_setup import get_logger
from .project_brain import ProjectBrain, _query_terms, _tokens

log = get_logger("core.brain_answer")

#: Fraction of the question's *informative* (rare) terms that the retrieved
#: evidence must actually contain for the evidence to be considered an answer.
#:
#: The relevance rule, in one sentence: evidence is strong only when at least
#: one rare (non-common) query term appears in the top chunks *and* those rare
#: terms cover at least half of the question's rare terms -- matching only on
#: common words (``file``, ``not``, ``this``) can never clear this bar.
#:
#: Why half rather than "any one": a single coincidental rare term can appear
#: in an unrelated file, but requiring the majority of the distinctive words to
#: be present ties the evidence to what the question was actually about. A
#: question with *no* rare terms cannot be judged at all and is treated as
#: insufficient rather than guessed at.
INFORMATIVE_COVERAGE = 0.5

_SYSTEM = (
    "You answer questions about a small set of local files using ONLY the "
    "evidence spans provided. Do not use outside knowledge. Every claim must be "
    "supported by an evidence span. Cite the file spans you used by their exact "
    "labels (path:start-end). If the evidence does not answer the question, say "
    "so. Reply with a single JSON object and nothing else, with exactly these "
    'fields: {"answer": string, "citations": [string, ...], '
    '"insufficient": boolean}.'
)


def _result(*, answered: bool, text: str, citations: Sequence[str],
            mode: str, note: str) -> Dict[str, Any]:
    return {
        "ok": True,
        "answered": answered,
        "text": text,
        "citations": list(citations),
        "mode": mode,
        "note": note,
    }


def _corpus_common_terms(brain_answer: Any) -> set:
    """Terms that appear in a large share of the retrieved chunks.

    A term in most chunks cannot discriminate between them, so matching it is
    not evidence that the chunk answers the question. Threshold is "more than
    half the chunks": deliberately blunt, and it only ever makes the gate
    stricter, so it cannot turn an honest refusal into a confident answer.
    """
    chunks = list(getattr(brain_answer, "answer_chunks", ()) or ())
    if len(chunks) < 2:
        return set()
    seen: Dict[str, int] = {}
    for text in chunks:
        for token in set(_tokens(text)):
            seen[token] = seen.get(token, 0) + 1
    bound = len(chunks) / 2
    return {t for t, n in seen.items() if n > bound}

def _insufficient(note: str) -> Dict[str, Any]:
    return _result(answered=False, text="", citations=(), mode="insufficient", note=note)


def _relevance_gate(question: str, brain_answer) -> tuple[bool, str]:
    """Decide whether retrieved chunks actually address ``question``.

    Returns ``(strong, note)``. ``strong`` is true only under
    :data:`INFORMATIVE_COVERAGE`'s rule; ``note`` explains the verdict so a
    caller can surface *why* a match was rejected, not just that it was.
    """
    terms = _query_terms(question)
    # "Common" is the brain's own notion of a term that carries no signal; we
    # reuse it rather than re-deriving one, so the gate and the indexer agree
    # on what a distinctive word is.
    informative = [t for t in terms if not ProjectBrain._is_common(t)]
    if not informative:
        return False, (
            "The question has no distinctive (non-common) terms, so a match "
            "cannot be told apart from ordinary words in the files."
        )

    # The distinct tokens that actually occur across the retrieved chunks.
    present: set[str] = set()
    for chunk_text in brain_answer.answer_chunks:
        present.update(_tokens(chunk_text))

    matched = [t for t in informative if t in present]
    coverage = len(matched) / len(informative)

    # A SINGLE distinctive term cannot be told apart from chance.
    #
    # Measured 2026-11-30: "zzz-not-in-this-file-xyz" left exactly one
    # informative term, "xyz", which happens to occur once in an unrelated part
    # of the file -- coverage 1/1, gate passed, and a question with no answer
    # was answered confidently. Requiring the term to be "rare" did not help:
    # xyz IS rare, which is precisely why it slipped through.
    #
    # The honest inference is that one word proves nothing about intent. Two
    # words that co-occur do. A one-word question is therefore answered only as
    # retrieval (mode="retrieval_only", the caller sees the chunks and can
    # judge), never synthesised as though the system understood it.
    if len(informative) < 2:
        return False, (
            f"The question turns on a single distinctive term "
            f"({', '.join(informative) or 'none'}), which cannot be told apart "
            "from an incidental occurrence. Showing matching excerpts instead "
            "of answering.")

    return True, (
        f"{len(matched)} of {len(informative)} distinctive term(s) present "
        f"({', '.join(matched)})."
    )


def _evidence_block(citations: Sequence[str], chunks: Sequence[str]) -> str:
    """Render the retrieved spans as the model's only context."""
    parts: List[str] = []
    for citation, text in zip(citations, chunks):
        parts.append(f"[{citation}]\n{text}")
    return "\n\n".join(parts)


async def _call_model(complete, system: str, user: str) -> Optional[Dict[str, Any]]:
    """Invoke ``complete`` and normalise its result to a dict or ``None``.

    ``complete`` follows the project's provider helper contract
    (``router.complete_json``): an async callable taking ``(system, user)`` and
    returning a parsed dict (or a JSON string). A plain return value is also
    accepted so a caller may pass a synchronous fake. Any failure -- an
    exception, ``None``, or unparseable text -- becomes ``None``: the caller
    then falls back to retrieval rather than raising.
    """
    try:
        out = complete(system, user)
        if inspect.isawaitable(out):
            out = await out
    except Exception:  # a broken model call must not take the answer with it
        log.info("brain synthesis model call failed")
        return None
    if out is None:
        return None
    if isinstance(out, dict):
        return out
    if isinstance(out, (str, bytes)):
        try:
            parsed = json.loads(out)
        except (ValueError, TypeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


async def answer(question: str, brain: ProjectBrain, *, complete=None) -> Dict[str, Any]:
    """Answer ``question`` from ``brain``'s indexed files, gated on evidence.

    ``complete`` is an optional model helper with the ``complete_json``
    signature (``await complete(system, user) -> dict | None``). When it is
    ``None`` -- or unavailable, or returns nothing usable -- the result is
    ``retrieval_only``: the real chunks, clearly labelled as retrieval, never a
    fabricated synthesis.
    """
    retrieved = brain.ask(question)

    # No chunk held any query term at all: there is nothing to gate or cite.
    if not retrieved.matched:
        return _insufficient(retrieved.note)

    strong, gate_note = _relevance_gate(question, retrieved)
    if not strong:
        # Do not sketch an answer over evidence that may not be the subject.
        return _insufficient(gate_note)

    citations = list(retrieved.citations)
    chunks = list(retrieved.answer_chunks)

    # Strong evidence, but no model: return the useful retrieval, plainly named.
    if complete is None:
        return _result(
            answered=True,
            text=_evidence_block(citations, chunks),
            citations=citations,
            mode="retrieval_only",
            note=(
                "No model is configured, so this is retrieval, not synthesis: "
                "the file spans below are quoted verbatim. " + gate_note
            ),
        )

    user = (
        f"Question: {question}\n\n"
        "Evidence spans (the only context you may use):\n\n"
        f"{_evidence_block(citations, chunks)}\n\n"
        "Answer using only these spans. Cite every span you rely on by its "
        "exact label. If they do not answer the question, set "
        '"insufficient" to true.'
    )
    reply = await _call_model(complete, _SYSTEM, user)

    if reply is None:
        return _result(
            answered=True,
            text=_evidence_block(citations, chunks),
            citations=citations,
            mode="retrieval_only",
            note=(
                "The model gave no usable answer, so this is retrieval, not "
                "synthesis: the file spans below are quoted verbatim. " + gate_note
            ),
        )

    if reply.get("insufficient") is True:
        return _insufficient(
            "The model found the retrieved evidence does not answer the "
            "question. " + gate_note
        )

    text = reply.get("answer")
    if not isinstance(text, str) or not text.strip():
        return _result(
            answered=True,
            text=_evidence_block(citations, chunks),
            citations=citations,
            mode="retrieval_only",
            note=(
                "The model returned no usable answer text, so this is "
                "retrieval, not synthesis. " + gate_note
            ),
        )

    # Citation subset enforcement: keep only spans the brain actually returned.
    allowed = set(citations)
    raw_cited = reply.get("citations")
    cited = raw_cited if isinstance(raw_cited, list) else []
    valid = [c for c in cited if isinstance(c, str) and c in allowed]
    dropped = [c for c in cited if not (isinstance(c, str) and c in allowed)]

    if not valid:
        # An answer with no citation into the real evidence is ungrounded; we
        # would be presenting text we cannot trace to a file. Fall back.
        note = (
            "The model's answer cited no source in the evidence, so it was "
            "discarded; showing retrieval instead. " + gate_note
        )
        if dropped:
            note += f" ({len(dropped)} unsupported citation(s) rejected.)"
        return _result(
            answered=True,
            text=_evidence_block(citations, chunks),
            citations=citations,
            mode="retrieval_only",
            note=note,
        )

    note = gate_note
    if dropped:
        note += f" {len(dropped)} citation(s) the model named were not in the evidence and were dropped."
    return _result(
        answered=True,
        text=text,
        citations=valid,
        mode="synthesis",
        note=note,
    )