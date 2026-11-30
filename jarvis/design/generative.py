"""Generative content layer for documents and decks.

This module is deliberately separate from the *formatting* layer
(:mod:`jarvis.design.docs` and :mod:`jarvis.design.deck`). Those two take
structure -- section names, slide titles -- and emit a valid ``.docx`` or
``.pptx``; when a caller supplies only names they honestly fill the body with a
labelled placeholder. That is correct for a formatter, but it is not content.

The gap this module closes: turning a natural-language request into the *actual
prose* that belongs under each heading (or the real bullets on each slide). It
asks the configured model, validates the answer strictly, and is honest about
failure:

* If the model cannot be reached, :func:`generate_document_content` and
  :func:`generate_slide_content` return ``ok: False`` with the reason. They do
  **not** fall back to placeholder text.
* If the model answers but the answer is the wrong shape, or a body is a
  placeholder ("To be written", "Key point one"), the result is ``ok: False``
  naming the problem. A malformed answer is never repaired into a plausible one.

The output of this layer is shaped to be handed straight to the formatters:
document sections as ``{"heading", "body"}`` and slides as
``{"title", "bullets", "notes"}``.

The model call is injectable (``complete=``) so this module can be tested with
no network and no provider. When ``complete`` is omitted the real helper is
resolved lazily: the gateway router's ``complete_json(system, user, *,
task_type, timeout)`` -- the same call the goal interpreter and model planner
use. The model id is never hardcoded here; it comes from the configured
provider through that router.
"""

from __future__ import annotations

import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple, Union

#: A completion callable matching ``ModelRouter.complete_json``: it takes a
#: system prompt and a user prompt and returns a parsed JSON object, or
#: ``None`` when the model could not be reached or its answer was not JSON.
CompleteFn = Callable[..., Awaitable[Optional[Dict[str, Any]]]]

#: Phrases that mark text as a placeholder rather than content. A body that
#: contains any of these is refused, because a valid file full of placeholders
#: is the exact defect this layer exists to prevent.
#:
#: These are the *specific* strings the formatters emit when they have no
#: content (``_To be written._``, ``Key point one``, ``...has not been written
#: yet``). They are deliberately not the bare word "placeholder": a legitimate
#: sentence may discuss placeholders ("refuse placeholder text") and refusing it
#: would be a false positive. Detection is on the placeholder *phrases*, not on
#: the vocabulary used to talk about them.
PLACEHOLDER_MARKERS = (
    "to be written",
    "to be filled in",
    "key point one",
    "key point two",
    "key point three",
    "lorem ipsum",
    "fill this in",
    "fill in the blank",
    "has not been written",
    "not been written yet",
    "tbd",
    "todo:",
)

#: Minimum bullet count per slide, per the deck contract this feeds.
MIN_BULLETS = 3
MAX_BULLETS = 5

#: Reasonable per-call ceiling. Writing a handful of sections is not a
#: long-running request, and a hung provider must not block forever. Measured
#: against a local reasoning model on 2026-11-30: one slide deck (two slides,
#: notes and bullets) took 4.8s; a document body took under 20s. 60s leaves
#: room for a slow machine without hanging a caller indefinitely.
DEFAULT_TIMEOUT = 60.0

#: The router task type this layer asks for. ``research`` routes to the
#: *configured* model (``llm_model``) rather than to the reasoning role, whose
#: default name (``o4-mini``) most local servers do not serve -- that choice
#: would spend a doomed round trip on every call and then rely on the router's
#: fallback retry. The model id is never written here; it comes from the
#: operator's configuration.
TASK_TYPE = "research"

#: A model that returns fewer sentences than this for a section has not written
#: "several sentences of prose", which is what the contract promises.
_MIN_SENTENCES = 2


class ContentError(Exception):
    """Raised internally to carry a precise reason up to the public result."""


# ---------------------------------------------------------------------------
# Requested-name normalisation
# ---------------------------------------------------------------------------
SectionInput = Union[str, Dict[str, Any]]


def _requested_names(items: Union[str, Sequence[SectionInput], None], *, title_key: str) -> List[str]:
    """Turn the accepted name shapes into a clean, de-duplicated list.

    Accepts the same shapes the formatters accept: a comma-separated string, a
    sequence of names, or a sequence of mappings carrying ``heading``/``title``.
    Empty names are dropped; order is preserved; duplicates collapse to the
    first occurrence (a repeated heading is not a second generation slot).
    """
    if not items:
        return []
    if isinstance(items, str):
        raw: List[Any] = [part.strip() for part in items.split(",")]
    else:
        raw = list(items)

    out: List[str] = []
    seen: set = set()
    for item in raw:
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            name = str(item.get(title_key) or item.get("heading") or item.get("title") or "").strip()
        else:
            name = ""
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def _is_placeholder(text: str) -> bool:
    lowered = text.casefold()
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def _count_sentences(text: str) -> int:
    return len(re.findall(r"[.!?](?:\s|$)", text.strip()))


def _clean_body(value: Any, heading: str) -> str:
    """Validate one section body or raise :class:`ContentError`."""
    if not isinstance(value, str):
        raise ContentError(f"the body for section {heading!r} was not text")
    body = value.strip()
    if not body:
        raise ContentError(f"the body for section {heading!r} was empty")
    if _is_placeholder(body):
        raise ContentError(
            f"the body for section {heading!r} was a placeholder, not real content"
        )
    if _count_sentences(body) < _MIN_SENTENCES:
        raise ContentError(
            f"the body for section {heading!r} was not several sentences of prose"
        )
    return body


def _clean_bullets(value: Any, title: str) -> List[str]:
    if not isinstance(value, list):
        raise ContentError(f"the bullets for slide {title!r} were not a list")
    bullets: List[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ContentError(f"a bullet on slide {title!r} was not text")
        bullet = item.strip()
        if not bullet:
            raise ContentError(f"a bullet on slide {title!r} was empty")
        if _is_placeholder(bullet):
            raise ContentError(
                f"a bullet on slide {title!r} was a placeholder, not a real point"
            )
        bullets.append(bullet)
    if len(bullets) < MIN_BULLETS or len(bullets) > MAX_BULLETS:
        raise ContentError(
            f"slide {title!r} had {len(bullets)} bullets; expected {MIN_BULLETS}-{MAX_BULLETS}"
        )
    return bullets


def _clean_notes(value: Any, title: str) -> str:
    if not isinstance(value, str):
        raise ContentError(f"the notes for slide {title!r} were not text")
    notes = value.strip()
    if not notes:
        raise ContentError(f"the notes for slide {title!r} were empty")
    if _is_placeholder(notes):
        raise ContentError(
            f"the notes for slide {title!r} were a placeholder, not real guidance"
        )
    return notes


def _index_by_heading(entries: Any, key: str, kind: str) -> Dict[str, Any]:
    """Return ``{casefolded heading: entry}``, rejecting a non-list or empties."""
    if not isinstance(entries, list):
        raise ContentError(f"the model's {kind} were not a list")
    indexed: Dict[str, Any] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ContentError(f"one of the model's {kind} was not a JSON object")
        heading = str(entry.get(key) or "").strip()
        if not heading:
            raise ContentError(f"one of the model's {kind} had no {key!r}")
        folded = heading.casefold()
        if folded in indexed:
            raise ContentError(f"the model repeated the {key} {heading!r}")
        indexed[folded] = entry
    return indexed


# ---------------------------------------------------------------------------
# The model call
# ---------------------------------------------------------------------------
def _resolve_complete(complete: Optional[CompleteFn]) -> Optional[CompleteFn]:
    """Return the caller's callable, or the real router helper.

    The import is local so this module stays importable (and testable) without
    a configured provider or the gateway's dependencies.
    """
    if complete is not None:
        return complete
    from ..gateway.router import ModelRouter

    return ModelRouter().complete_json


async def _ask(
    complete: Optional[CompleteFn],
    system: str,
    user: str,
    timeout: float,
) -> Optional[Dict[str, Any]]:
    if complete is None:
        raise ContentError("no model is configured")
    try:
        return await complete(system, user, task_type=TASK_TYPE, timeout=timeout)
    except ContentError:
        raise
    except Exception as exc:  # a provider/transport error is a failure, reported honestly
        raise ContentError(f"the model call failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Prompt building
# ---------------------------------------------------------------------------
_DOC_SYSTEM = (
    "You write the actual body text for a document. Reply with JSON only, no "
    "prose and no code fences.\n"
    "Allowed shape:\n"
    '  {"sections": [{"heading": "<exact section heading>", "body": "<prose>"}]}\n'
    "Rules:\n"
    "- Return exactly one object per requested heading, using that heading "
    "verbatim as `heading`.\n"
    "- `body` is three to six sentences of real, specific prose that belongs "
    "under that heading. It is never a placeholder, never the heading repeated, "
    "and never a bullet list.\n"
    "- Do not invent facts the request does not support. When the request gives "
    "no specific facts, write substantive general exposition appropriate to the "
    "heading.\n"
    "- Never add fields of your own.\n"
)

_SLIDE_SYSTEM = (
    "You write the talking points for presentation slides. Reply with JSON only, "
    "no prose and no code fences.\n"
    "Allowed shape:\n"
    '  {"slides": [{"title": "<exact slide title>", "bullets": ["...", "..."], '
    '"notes": "<speaker notes>"}]}\n'
    "Rules:\n"
    "- Return exactly one object per requested slide, using that title verbatim "
    "as `title`.\n"
    "- Provide 3 to 5 `bullets`. Each is a real, specific point -- never \"Key "
    "point one\", never a placeholder.\n"
    "- `notes` is one or two sentences of real speaker guidance.\n"
    "- Never add fields of your own.\n"
)


def _doc_user_prompt(title: str, prompt: str, headings: List[str]) -> str:
    lines = [f"Document title: {title.strip()}"]
    if prompt.strip():
        lines.append(f"What the document is about: {prompt.strip()}")
    lines.append("Write a body for each of these sections, in this order:")
    lines.extend(f"- {h}" for h in headings)
    return "\n".join(lines)


def _slide_user_prompt(title: str, prompt: str, titles: List[str]) -> str:
    lines = [f"Deck title: {title.strip()}"]
    if prompt.strip():
        lines.append(f"What the deck is about: {prompt.strip()}")
    lines.append("Write bullets and speaker notes for each of these slides, in this order:")
    lines.extend(f"- {t}" for t in titles)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
async def generate_document_content(
    title: str,
    prompt: str,
    sections: Union[str, Sequence[SectionInput], None],
    *,
    complete: Optional[CompleteFn] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Generate real body prose for each named section.

    Returns ``{"ok": bool, "sections": [{"heading", "body"}], "error": str}``.

    On success every requested heading has a body of several real sentences. On
    any failure -- no model, unreachable model, wrong shape, placeholder text --
    ``ok`` is ``False``, ``sections`` is ``[]`` (nothing is fabricated), and
    ``error`` names what went wrong.
    """
    headings = _requested_names(sections, title_key="heading")
    if not headings:
        return {"ok": False, "sections": [], "error": "no sections were requested"}

    try:
        payload = await _ask(
            _resolve_complete(complete),
            _DOC_SYSTEM,
            _doc_user_prompt(title, prompt, headings),
            timeout,
        )
    except ContentError as exc:
        return {"ok": False, "sections": [], "error": str(exc)}

    if payload is None:
        return {
            "ok": False,
            "sections": [],
            "error": "the model did not answer (it is unreachable or no model is configured)",
        }
    if not isinstance(payload, dict):
        return {"ok": False, "sections": [], "error": "the model returned text, not a JSON object"}

    try:
        indexed = _index_by_heading(payload.get("sections"), "heading", "sections")
        result: List[Dict[str, str]] = []
        for heading in headings:
            entry = indexed.get(heading.casefold())
            if entry is None:
                raise ContentError(f"the model skipped the section {heading!r}")
            result.append({"heading": heading, "body": _clean_body(entry.get("body"), heading)})
    except ContentError as exc:
        return {"ok": False, "sections": [], "error": str(exc)}

    return {"ok": True, "sections": result, "error": ""}


async def generate_slide_content(
    title: str,
    prompt: str,
    slides: Union[str, Sequence[SectionInput], None],
    *,
    complete: Optional[CompleteFn] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Generate real bullets and speaker notes for each named slide.

    Returns ``{"ok": bool, "slides": [{"title", "bullets", "notes"}], "error": str}``.

    On success every requested slide has 3-5 real bullets and real notes. On any
    failure ``ok`` is ``False``, ``slides`` is ``[]`` and ``error`` names why.
    """
    titles = _requested_names(slides, title_key="title")
    if not titles:
        return {"ok": False, "slides": [], "error": "no slides were requested"}

    try:
        payload = await _ask(
            _resolve_complete(complete),
            _SLIDE_SYSTEM,
            _slide_user_prompt(title, prompt, titles),
            timeout,
        )
    except ContentError as exc:
        return {"ok": False, "slides": [], "error": str(exc)}

    if payload is None:
        return {
            "ok": False,
            "slides": [],
            "error": "the model did not answer (it is unreachable or no model is configured)",
        }
    if not isinstance(payload, dict):
        return {"ok": False, "slides": [], "error": "the model returned text, not a JSON object"}

    try:
        indexed = _index_by_heading(payload.get("slides"), "title", "slides")
        result: List[Dict[str, Any]] = []
        for slide_title in titles:
            entry = indexed.get(slide_title.casefold())
            if entry is None:
                raise ContentError(f"the model skipped the slide {slide_title!r}")
            result.append(
                {
                    "title": slide_title,
                    "bullets": _clean_bullets(entry.get("bullets"), slide_title),
                    "notes": _clean_notes(entry.get("notes"), slide_title),
                }
            )
    except ContentError as exc:
        return {"ok": False, "slides": [], "error": str(exc)}

    return {"ok": True, "slides": result, "error": ""}


__all__ = [
    "generate_document_content",
    "generate_slide_content",
    "PLACEHOLDER_MARKERS",
    "MIN_BULLETS",
    "MAX_BULLETS",
]