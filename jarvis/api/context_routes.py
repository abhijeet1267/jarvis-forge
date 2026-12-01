"""Selected-text transform routes: the backend door for the Anywhere panel.

``jarvis.context.selected.transform_selection`` is a real, permission-routed
transform -- explain, summarize, rewrite, translate, extract a passage the
person explicitly selected. It existed with **no HTTP surface**: measured
2026-12-01, zero references to it under ``jarvis/api``. The native Anywhere
panel therefore had no endpoint to call, so the capability was reachable only
from a Python shell.

This router is the door. It is deliberately thin, matching the sibling routers:
it translates HTTP into a call on the real implementation and the answer back.
The policy -- which actions exist, how the passage is fenced as untrusted data,
how large a selection may be, what "no model" returns -- stays in
``jarvis/context/selected.py`` where it is already tested without the wire.

Two rules this route keeps, because the module it calls is built around them:

* **The caller supplies the selection.** This route never reads the clipboard,
  the focused window, the accessibility tree or a screenshot. The text arrives
  in the request body; that is the privacy boundary, and nothing here crosses
  it. Text is *data*: ``transform_selection`` fences it with a per-call nonce
  and the model is told to ignore instructions inside it.
* **The router is injectable.** The route resolves a ``ModelRouter`` only when
  the app has not been handed a fake one (``app.state.selection_router``), so
  the endpoint is exercisable with no network and no provider, the same seam the
  module itself offers.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from ..context.selected import MAX_SELECTION_CHARS, SelectionError, transform_selection

def build_router(require_auth) -> APIRouter:
    router = APIRouter(prefix="/context", tags=["context"],
                       dependencies=[Depends(require_auth)])

    @router.post("/transform")
    async def transform(body: Dict[str, Any] = Body(None),
                        request: Request = None) -> Dict[str, Any]:
        """Transform an explicitly-selected passage. The text is supplied by the caller.

        Body: ``{ "text": <str>, "action": <str>,
        "target_language": <str, optional> }``. ``action`` is one of
        ``explain`` / ``summarize`` / ``rewrite`` / ``translate`` / ``extract``.
        An unknown action or an empty selection is refused with ``422`` and the
        model is never called; an oversized passage is refused with ``413``
        before it is sent anywhere. This route does not touch the clipboard.
        """
        body = body or {}
        text = body.get("text")
        action = body.get("action")
        # ``text`` must be a string; anything else is a caller error, not text.
        if not isinstance(text, str):
            raise HTTPException(status_code=422, detail="text must be a string")
        if len(text) > MAX_SELECTION_CHARS:
            # Reject, do not silently truncate: a caller that sent a whole
            # document should be told, not handed a partial transform under a
            # success response.
            raise HTTPException(
                status_code=413,
                detail=f"selection is too large; the limit is {MAX_SELECTION_CHARS} characters")
        # The router is injectable so tests (and the app, if it wires one) do
        # not need a live provider. Absent one, transform_selection builds it.
        fake_router = getattr(getattr(request, "app", None), "state", None)
        injected = getattr(fake_router, "selection_router", None)
        try:
            return await transform_selection(
                text, action, router=injected,
                target_language=str(body.get("target_language") or "English"))
        except SelectionError as exc:
            # An unknown action or an empty selection. ``_normalise_action``
            # raises before any model call, so the router is never touched.
            raise HTTPException(status_code=422, detail=str(exc))

    return router
