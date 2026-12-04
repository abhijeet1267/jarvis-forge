"""Routes for opt-in clipboard history capture and search.

Extracted from ``jarvis/api/app.py`` (Phase 4 modularization). Every route is
protected via ``require_auth`` injected by ``app.py`` so there are no circular
imports and auth posture is enforced by construction.
"""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Query

from .schemas import ClipboardCaptureBody


def build_router(require_auth) -> APIRouter:
    router = APIRouter(prefix="/clipboard", tags=["clipboard"],
                       dependencies=[Depends(require_auth)])

    @router.post("/capture")
    async def clipboard_capture(body: ClipboardCaptureBody) -> Dict[str, Any]:
        """Record text the Mac's pasteboard observer saw."""
        from ..core.clipboard_history import get_clipboard_history

        text = str(body.text or "")
        change_count = int(body.change_count) if body.change_count is not None else 0
        history = get_clipboard_history()
        result = history.capture_if_changed(text, change_count)
        return {"stored": bool(result.get("stored")), "reason": result.get("reason", ""),
                **history.status()}

    @router.get("/status")
    async def clipboard_status() -> Dict[str, Any]:
        """Whether capture is on, and how many entries exist. Never any content."""
        from ..core.clipboard_history import get_clipboard_history

        return get_clipboard_history().status()

    @router.post("/enable")
    async def clipboard_enable(enabled: bool = Query(...)) -> Dict[str, Any]:
        """Turn history capture on or off."""
        from ..core.clipboard_history import get_clipboard_history

        history = get_clipboard_history()
        history.set_enabled(bool(enabled))
        if not enabled:
            history.set_paused(False)
        return history.status()

    @router.post("/pause")
    async def clipboard_pause(paused: bool = Query(...)) -> Dict[str, Any]:
        """Stop (or resume) capture without turning the feature off."""
        from ..core.clipboard_history import get_clipboard_history

        history = get_clipboard_history()
        history.set_paused(bool(paused))
        return history.status()

    @router.get("/items")
    async def clipboard_items(query: str = Query(""), kind: str = Query(""),
                              limit: int = Query(50)) -> List[Dict[str, Any]]:
        """Recent entries, newest first. Deterministic search, no model call."""
        from ..core.clipboard_history import get_clipboard_history

        history = get_clipboard_history()
        if not history.enabled():
            raise HTTPException(status_code=409,
                                detail="Clipboard history is off. Enable it first.")
        return [{"entry_id": e.entry_id, "kind": e.kind,
                 "created_at": e.created_at, "pinned": e.pinned,
                 "preview": e.preview(), "content": e.content}
                for e in history.items(query=query, kind=kind, limit=max(1, min(limit, 200)))]

    @router.post("/{entry_id}/pin")
    async def clipboard_pin(entry_id: int, pinned: bool = Query(True)) -> Dict[str, Any]:
        from ..core.clipboard_history import get_clipboard_history

        history = get_clipboard_history()
        if history.get(entry_id) is None:
            raise HTTPException(status_code=404, detail="no such clipboard entry")
        history.pin(entry_id, pinned)
        return history.status()

    @router.delete("/{entry_id}")
    async def clipboard_delete(entry_id: int) -> Dict[str, Any]:
        from ..core.clipboard_history import get_clipboard_history

        history = get_clipboard_history()
        if not history.delete(entry_id):
            raise HTTPException(status_code=404, detail="no such clipboard entry")
        return history.status()

    @router.post("/clear")
    async def clipboard_clear(keep_pinned: bool = Query(True)) -> Dict[str, Any]:
        from ..core.clipboard_history import get_clipboard_history

        history = get_clipboard_history()
        removed = history.clear(keep_pinned=keep_pinned)
        return {"removed": removed, **history.status()}

    return router
