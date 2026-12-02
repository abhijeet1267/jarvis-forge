"""Generative routes: project brain, generative canvas, and generated artifacts.

Three capabilities existed in the tree with **no HTTP surface at all**:
``jarvis/core/project_brain.py``, ``jarvis/core/generative_canvas.py`` and the
real writers behind ``jarvis/design/docs.py`` / ``jarvis/design/deck.py``. They
were reachable only from a Python shell, so the native app and the dashboard
could not use them. This router is the door.

The routes are thin on purpose, matching the sibling routers: they translate
HTTP into a call on the real implementation and translate the answer back. The
policy -- what a valid canvas is, which arithmetic is safe, what a citation
means -- stays in ``jarvis/core/`` where it can be tested without the wire.

Two rules the routes keep:

* **A generated artifact is never a placeholder.** ``/generative/document`` and
  ``/generative/presentation`` ask the configured model for real body text and
  write what it produced. When no model is reachable they say ``ok: false``
  with the reason and write *nothing* -- a ``.docx`` full of "to be written"
  is not a document, and shipping one under a success response would be a lie
  about what the system produced.
* **Every route is protected.** The auth dependency is passed in rather than
  imported: ``app.py`` imports this module, so importing back would be a cycle.
  These routes read local files and write to disk, so there is no unprotected
  surface here to opt into.
"""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

from ..core.generative_canvas import (
    CanvasError,
    run_calculator,
    validate_doc,
)
from ..core.project_brain import ProjectBrain


#: How many brains one process keeps before the oldest is dropped.
#:
#: An index holds the *text* of the files it was built from, so it is not free.
#: The bound keeps a long-lived backend from growing without limit, and it is
#: small on purpose: an index that outlives its usefulness is better dropped
#: than kept. Callers that need a brain back re-index -- the paths are cheap to
#: re-read and the answer is identical.
MAX_BRAINS = 8

#: How many chunks a single question returns.
ANSWER_LIMIT = 5


class _BrainRegistry:
    """The live project brains, keyed by the id the caller was given.

    Module-level rather than per-app so a brain survives for the life of the
    process, which is what "index this, then ask about it" means across two
    HTTP calls. The lock is what makes concurrent requests safe: two callers
    indexing at once would otherwise race on the dict and could interleave a
    brain into the registry twice.
    """

    def __init__(self, capacity: int = MAX_BRAINS) -> None:
        self._lock = threading.Lock()
        self._brains: "Dict[str, ProjectBrain]" = {}
        #: The index-time freshness snapshot, keyed like ``_brains``. Taken when
        #: the index is built, NOT when a question is asked: a snapshot taken at
        #: ask time would always report "fresh" while the index still quotes
        #: pre-edit bytes. Kept beside the brain so a cache eviction drops both.
        self._snapshots: "Dict[str, Dict[str, Any]]" = {}
        self._capacity = max(1, capacity)

    def put(self, index_id: str, brain: ProjectBrain,
            snapshot: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            self._brains[index_id] = brain
            if snapshot is not None:
                self._snapshots[index_id] = snapshot
            while len(self._brains) > self._capacity:
                # Dict preserves insertion order, so the first key is the oldest.
                oldest = next(iter(self._brains))
                self._brains.pop(oldest)
                self._snapshots.pop(oldest, None)

    def get(self, index_id: str) -> Optional[ProjectBrain]:
        with self._lock:
            return self._brains.get(index_id)

    def snapshot(self, index_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._snapshots.get(index_id)

    def clear(self) -> None:
        with self._lock:
            self._brains.clear()
            self._snapshots.clear()


#: The process-wide registry of live project brains.
_BRAINS = _BrainRegistry()


def build_router(require_auth, get_core=None) -> APIRouter:
    """The generative router, with the app's own auth attached to every route.

    ``get_core`` is passed in so the router can reach the model router through
    the same core instance the rest of the app uses, and so a test can supply
    a stub without building a whole ``JarvisCore``. It is resolved lazily
    (inside the route) for the same reason the sibling routers do: importing
    ``app.py`` at module scope would be a cycle.
    """
    router = APIRouter(tags=["generative"], dependencies=[Depends(require_auth)])

    def _core():
        if get_core is not None:
            return get_core()
        from .app import get_core as _app_get_core

        return _app_get_core()

    # ---------------------------------------------------------------- brain

    @router.post("/brain/index")
    async def index_paths(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Index an explicit list of files and/or directories.

        The selection is the caller's: nothing is discovered implicitly and no
        home directory is walked, so indexing a directory cannot quietly pull
        in a file nobody chose. A path that does not exist is reported under
        ``skipped`` rather than aborting the rest of the index.
        """
        paths = body.get("paths")
        if not isinstance(paths, list) or not paths:
            raise HTTPException(status_code=422, detail="'paths' must be a non-empty list")

        selected: List[str] = []
        for entry in paths:
            if not isinstance(entry, str) or not entry.strip():
                raise HTTPException(status_code=422, detail="every path must be a non-empty string")
            selected.append(entry)

        brain = ProjectBrain(selected)
        index_id = _new_index_id()

        summary = brain.sources()
        # Snapshot the files' hashes NOW, while the index is what we just read.
        # Asking later can only compare against this moment; taking it at ask
        # time would report every stale quote as fresh.
        try:
            from ..core import brain_freshness
            snap = brain_freshness.snapshot(brain)
        except Exception:  # noqa: BLE001 - freshness is best-effort evidence
            snap = None
        _BRAINS.put(index_id, brain, snapshot=snap)

        return {
            "index_id": index_id,
            "files": [source.as_dict() for source in summary.files],
            # ``ProjectBrain`` exposes no public chunk count, and adding one
            # would mean editing a core module this change does not own. The
            # attribute is read defensively: if a future refactor renames it,
            # the count is 0 rather than an AttributeError on a live route.
            "chunks": len(getattr(brain, "_chunks", ()) or ()),
            "skipped": [{"path": path, "reason": reason} for path, reason in summary.skipped],
        }

    @router.post("/brain/ask")
    async def ask_brain(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Answer a question from an index built earlier.

        The answer is retrieval: the chunks of the indexed files that match the
        question's terms, quoted verbatim with their exact line span. When
        nothing matches, ``matched`` is false and both lists are empty -- there
        is no fallback that returns a plausible-looking chunk.
        """
        index_id = str(body.get("index_id") or "").strip()
        question = str(body.get("question") or "").strip()
        if not index_id:
            raise HTTPException(status_code=422, detail="'index_id' is required")
        if not question:
            raise HTTPException(status_code=422, detail="'question' is required")

        brain = _BRAINS.get(index_id)
        if brain is None:
            raise HTTPException(status_code=404, detail=f"no index {index_id!r}")

        retrieved = brain.ask(question, limit=ANSWER_LIMIT).as_dict()

        # A grounded answer, with a model only if one is actually reachable. No
        # model -> retrieval_only with the same real chunks, never a fabricated
        # synthesis. This is the seam the three research modules were built for
        # and had no caller of.
        from ..core import brain_answer, brain_freshness
        complete = None
        try:
            complete = await _research_complete(_core())
        except Exception:  # noqa: BLE001 - no model is a normal state
            complete = None
        grounded = await brain_answer.answer(question, brain, complete=complete)

        snap = _BRAINS.snapshot(index_id)
        freshness: Dict[str, Any] = {"ok": True, "problems": []}
        try:
            ok, problems = brain_freshness.citations_are_fresh(
                grounded, snap, str(getattr(brain, "_root", None) or ""))
            freshness = {"ok": bool(ok), "problems": list(problems or [])}
        except Exception as exc:  # noqa: BLE001 - freshness failure is reported, not fatal
            freshness = {"ok": False, "problems": [f"freshness check failed: {exc}"]}

        # Legacy fields first (the Swift decoder and old callers read them), then
        # the grounded shape. ``matched`` keeps meaning "the index had a term".
        return {
            **retrieved,
            "mode": grounded.get("mode", "retrieval_only"),
            "answered": grounded.get("answered", retrieved.get("matched", False)),
            "text": grounded.get("text", ""),
            "citations": grounded.get("citations", []),
            "note": grounded.get("note", retrieved.get("note", "")),
            "freshness": freshness,
        }

    # --------------------------------------------------------------- canvas

    @router.post("/canvas/validate")
    async def validate_canvas(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Report every problem with a canvas document.

        The validator never raises on malformed input: a document that is not
        an object, a node that is a string, a prop of the wrong type -- all
        become problems. Returning all of them (rather than the first) is what
        lets a model be told exactly what to fix.
        """
        document = body.get("document")
        problems = validate_doc(document)
        return {"valid": not problems, "problems": problems}

    @router.post("/canvas/run")
    async def run_canvas_calculator(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Run a canvas calculator against supplied input values.

        The expression is interpreted from an AST allowlist -- calls,
        attributes and ``_``-prefixed names are refused before any arithmetic
        runs, and nothing is passed to ``eval``. The values returned are the
        *computed* ones, not the expression echoed back.

        ``node_id`` selects the calculator. It may be omitted when the document
        holds exactly one: the common single-calculator canvas then needs no id,
        and a document with several is asked to name one rather than guessing.
        """
        document = body.get("document")
        node_id = str(body.get("node_id") or "").strip()
        raw_inputs = body.get("inputs")

        if raw_inputs is None:
            raw_inputs = {}
        if not isinstance(raw_inputs, dict):
            raise HTTPException(status_code=422, detail="'inputs' must be an object")

        problems = validate_doc(document)
        if problems:
            raise HTTPException(status_code=422, detail={
                "error": "invalid_canvas",
                "problems": problems,
            })

        if not node_id:
            calculators = _calculator_node_ids(document)
            if len(calculators) == 1:
                node_id = calculators[0]
            elif not calculators:
                raise HTTPException(status_code=422,
                                    detail="the document has no calculator node to run")
            else:
                raise HTTPException(
                    status_code=422,
                    detail={"error": "ambiguous_calculator",
                            "message": "the document has several calculators; "
                                       "pass 'node_id' to choose one",
                            "node_ids": calculators})

        values: Dict[str, Any] = {}
        for name, value in raw_inputs.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise HTTPException(
                    status_code=422,
                    detail=f"input {name!r} must be a number, got {type(value).__name__}")
            values[name] = value

        try:
            result = run_calculator(document, node_id, values)
        except CanvasError as exc:
            # The document is well-formed but the calculator refused: an unknown
            # node id, a non-calculator node, or an expression the allowlist
            # rejected. That is a client-side problem with the document.
            raise HTTPException(status_code=422, detail={
                "error": "canvas_error",
                "message": str(exc),
            })

        return {
            "node_id": node_id,
            "value": result,
            "inputs": values,
        }

    # ----------------------------------------------------------- generative

    @router.post("/generative/document")
    async def generate_document(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Write a real Word document whose body text came from the model.

        The model is asked for one paragraph per section; only what it returns
        is written. When no model is reachable the route says so and writes
        nothing -- ``write_document`` would happily produce a file full of
        "This section is a placeholder", and that file is not a document.
        """
        title = str(body.get("title") or "").strip()
        prompt = str(body.get("prompt") or "").strip()
        sections = body.get("sections")

        if not title:
            raise HTTPException(status_code=422, detail="'title' is required")
        if not isinstance(sections, list) or not sections:
            raise HTTPException(status_code=422, detail="'sections' must be a non-empty list")

        headings: List[str] = []
        for entry in sections:
            if isinstance(entry, str):
                name = entry.strip()
            elif isinstance(entry, dict):
                name = str(entry.get("heading") or entry.get("title") or "").strip()
            else:
                raise HTTPException(status_code=422,
                                    detail="each section must be a string or an object")
            if not name:
                raise HTTPException(status_code=422, detail="every section needs a name")
            headings.append(name)

        generated = await _generate_section_texts(
            _core(), title, prompt, headings, kind="document")
        if not generated.get("ok"):
            return {"ok": False, "path": "", "reason": generated.get("reason", "")}

        from ..design.docs import write_document
        from ..design.assets import DesignAssetStore, safe_filename

        store = DesignAssetStore()
        out = store.directory / safe_filename(title, "docx")
        written = write_document(
            title,
            [{"heading": heading, "paragraphs": generated["bodies"][heading]}
             for heading in headings],
            path=out,
        )
        return {
            "ok": True,
            "path": written.get("path", str(out)),
            "bytes": written.get("bytes", 0),
            "sections": headings,
            "problems": written.get("problems", []),
        }

    @router.post("/generative/presentation")
    async def generate_presentation(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Write a real PowerPoint deck whose bullets came from the model.

        Same rule as the document route: no model, no file. A deck of
        placeholder bullets is written only when the caller asks for one
        explicitly -- never as the result of a successful generation.
        """
        title = str(body.get("title") or "").strip()
        prompt = str(body.get("prompt") or "").strip()
        slides = body.get("slides")

        if not title:
            raise HTTPException(status_code=422, detail="'title' is required")
        if not isinstance(slides, list) or not slides:
            raise HTTPException(status_code=422, detail="'slides' must be a non-empty list")

        headings: List[str] = []
        for entry in slides:
            if isinstance(entry, str):
                name = entry.strip()
            elif isinstance(entry, dict):
                name = str(entry.get("title") or entry.get("heading") or "").strip()
            else:
                raise HTTPException(status_code=422,
                                    detail="each slide must be a string or an object")
            if not name:
                raise HTTPException(status_code=422, detail="every slide needs a title")
            headings.append(name)

        generated = await _generate_slide_bullets(_core(), title, prompt, headings)
        if not generated.get("ok"):
            return {"ok": False, "path": "", "reason": generated.get("reason", "")}

        from ..design.deck import write_presentation
        from ..design.assets import DesignAssetStore, safe_filename

        store = DesignAssetStore()
        out = store.directory / safe_filename(title, "pptx")
        written = write_presentation(
            title,
            [{"title": heading, "bullets": generated["bullets"][heading]}
             for heading in headings],
            path=out,
        )
        return {
            "ok": True,
            "path": written.get("path", str(out)),
            "bytes": written.get("bytes", 0),
            "slides": headings,
            "problems": written.get("problems", []),
        }

    return router


# -- helpers ----------------------------------------------------------------

def _new_index_id() -> str:
    """A fresh id for a brain, unique within the process."""
    import uuid

    return f"brain-{uuid.uuid4().hex[:12]}"


async def _research_complete(core: Any):
    """A model helper for a grounded answer, or ``None`` when none is reachable.

    Returning ``None`` is the honest state: ``brain_answer`` then answers from
    the retrieved chunks only (``retrieval_only``). It never invents a synthesis
    to fill the gap. A configured-but-unreachable provider also yields ``None``,
    because the check here is "will a call actually work", answered by the
    router's own routing.
    """
    try:
        router = getattr(core, "router", None)
        if router is None:
            return None
        choice = router.route("research")
        if str(getattr(choice, "provider", "")) in ("rules", "refused"):
            return None
    except Exception:  # noqa: BLE001 - a routing failure means "no model"
        return None

    async def complete(system: str, user: str):
        return await _complete_json(core, system, user, task_type="research")

    return complete


def _calculator_node_ids(document: Any) -> List[str]:
    """Every calculator node id in ``document``, containers included.

    Used only to resolve the case where the caller omitted ``node_id``: one
    calculator means "run it", several means "say which". A document that has
    not validated will not reach here, so the shapes read are the ones
    ``validate_doc`` admitted.
    """
    found: List[str] = []

    def walk(nodes: Any) -> None:
        if not isinstance(nodes, list):
            return
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if node.get("type") == "calculator":
                node_id = node.get("id")
                if isinstance(node_id, str):
                    found.append(node_id)
            elif node.get("type") == "container":
                props = node.get("props")
                if isinstance(props, dict):
                    walk(props.get("children"))

    if isinstance(document, dict):
        walk(document.get("nodes"))
    return found


async def _complete_json(core: Any, system: str, user: str, task_type: str) -> Optional[Dict[str, Any]]:
    """Ask the configured model for a JSON object, or ``None``.

    The model call goes through the core's own router (``JarvisCore.router``),
    which is the same :class:`~jarvis.gateway.router.ModelRouter` the chat path
    uses -- so this route inherits the configured provider, the role models and
    the one-retry-on-a-refused-model rule instead of inventing a second way to
    reach a model.
    """
    router = getattr(core, "router", None)
    if router is None:
        return None
    try:
        return await router.complete_json(system, user, task_type=task_type, timeout=60.0)
    except Exception:
        # A transport failure is a fact about transport, not a crash of the
        # route: the caller gets the honest "no model" answer.
        return None


async def _generate_section_texts(core: Any, title: str, prompt: str,
                                  headings: List[str], kind: str = "document") -> Dict[str, Any]:
    """Ask the model for one body per section.

    Returns ``{"ok": True, "bodies": {heading: [paragraphs]}}`` or
    ``{"ok": False, "reason": ...}``. The reason names the real cause: no model
    configured, or the model did not return usable text.
    """
    if not _model_available(core):
        return {"ok": False, "reason": _no_model_reason(core)}

    wanted = "\n".join(f"- {heading}" for heading in headings)
    system = (
        "You write the body text of a work document. "
        "Reply with a JSON object of the form "
        '{"sections": {"<section heading>": ["<paragraph>", ...]}}. '
        "Every requested section must have at least one non-empty paragraph. "
        "Write only the body: no headings, no numbering, no preamble."
    )
    user = (
        f"Document title: {title}\n"
        f"Instructions: {prompt or 'Write an informative, factual body.'}\n"
        f"Write a body for each of these sections:\n{wanted}"
    )

    data = await _complete_json(core, system, user, task_type="general")
    if not isinstance(data, dict):
        return {"ok": False, "reason": "the model returned no usable JSON"}

    sections = data.get("sections")
    if not isinstance(sections, dict):
        return {"ok": False, "reason": "the model returned no 'sections' object"}

    bodies: Dict[str, List[str]] = {}
    for heading in headings:
        paragraphs = sections.get(heading)
        if isinstance(paragraphs, str):
            paragraphs = [paragraphs]
        if not isinstance(paragraphs, list):
            return {"ok": False,
                    "reason": f"the model wrote no body for section {heading!r}"}
        cleaned = [str(line).strip() for line in paragraphs if str(line).strip()]
        if not cleaned:
            return {"ok": False,
                    "reason": f"the model wrote an empty body for section {heading!r}"}
        bodies[heading] = cleaned

    return {"ok": True, "bodies": bodies}


async def _generate_slide_bullets(core: Any, title: str, prompt: str,
                                   headings: List[str]) -> Dict[str, Any]:
    """Ask the model for the bullets of each slide.

    Same contract as :func:`_generate_section_texts`: real text or an honest
    refusal, never a placeholder written in place of a model's answer.
    """
    if not _model_available(core):
        return {"ok": False, "reason": _no_model_reason(core)}

    wanted = "\n".join(f"- {heading}" for heading in headings)
    system = (
        "You write the bullet points of a slide deck. "
        "Reply with a JSON object of the form "
        '{"slides": {"<slide title>": ["<bullet>", ...]}}. '
        "Every slide must have at least one short, concrete bullet. "
        "Write only the bullets: no titles, no commentary."
    )
    user = (
        f"Deck title: {title}\n"
        f"Instructions: {prompt or 'Write a clear, factual narrative.'}\n"
        f"Write bullets for each of these slides:\n{wanted}"
    )

    data = await _complete_json(core, system, user, task_type="general")
    if not isinstance(data, dict):
        return {"ok": False, "reason": "the model returned no usable JSON"}

    slides = data.get("slides")
    if not isinstance(slides, dict):
        return {"ok": False, "reason": "the model returned no 'slides' object"}

    bullets: Dict[str, List[str]] = {}
    for heading in headings:
        lines = slides.get(heading)
        if isinstance(lines, str):
            lines = [lines]
        if not isinstance(lines, list):
            return {"ok": False, "reason": f"the model wrote no bullets for slide {heading!r}"}
        cleaned = [str(line).strip() for line in lines if str(line).strip()]
        if not cleaned:
            return {"ok": False, "reason": f"the model wrote empty bullets for slide {heading!r}"}
        bullets[heading] = cleaned

    return {"ok": True, "bullets": bullets}


def _model_available(core: Any) -> bool:
    """Whether the core's router names a model this build can actually call.

    ``ModelRouter.route`` returns the ``local``/``refused`` provider when no
    model endpoint is configured, and ``complete`` returns ``None`` for both.
    Checking here lets the route say *why* it cannot generate, instead of
    reporting a generic failure after a call that was never going to happen.
    """
    router = getattr(core, "router", None)
    if router is None:
        return False
    try:
        choice = router.route("general")
    except Exception:
        return False
    return str(getattr(choice, "provider", "")) not in ("local", "refused")


def _no_model_reason(core: Any) -> str:
    """The honest reason there is no model to ask."""
    router = getattr(core, "router", None)
    if router is None:
        return "this backend has no model router, so no text could be generated"
    try:
        choice = router.route("general")
    except Exception as exc:
        return f"the model router could not be resolved: {exc}"
    reason = str(getattr(choice, "reason", "") or "")
    if str(getattr(choice, "provider", "")) == "local":
        return ("no model endpoint is configured, so no body text could be "
                "generated and nothing was written"
                + (f" ({reason})" if reason else ""))
    return f"the configured model is not available ({reason or choice.provider}), " \
           "so no body text could be generated and nothing was written"
