"""Routes for privacy posture, export, deletion preview, and scoped deletion.

Extracted from ``jarvis/api/app.py`` (Phase 4 modularization). Every route is
protected via ``require_auth`` injected by ``app.py``.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ..config import get_settings
from ..security.privacy import PrivacyManager, describe_privacy


class DeleteBody(BaseModel):
    scope: str
    confirm: bool = False


def build_router(require_auth) -> APIRouter:
    router = APIRouter(prefix="/privacy", tags=["privacy"],
                       dependencies=[Depends(require_auth)])

    @router.get("")
    async def privacy_status() -> Dict[str, Any]:
        return describe_privacy()

    @router.post("/mode")
    async def privacy_mode(enabled: bool = Query(...)) -> Dict[str, Any]:
        """Turn privacy mode on or off for this process."""
        get_settings().privacy_mode = bool(enabled)
        return {"privacy_mode": get_settings().privacy_mode}

    @router.get("/export")
    async def privacy_export(redact_output: bool = Query(True)) -> Dict[str, Any]:
        """Export everything Vantage stores. Redacted unless you opt out."""
        return PrivacyManager().export(redact_output=redact_output)

    @router.post("/preview")
    async def privacy_preview(body: DeleteBody) -> Dict[str, Any]:
        """Show what a deletion would remove, without removing anything."""
        try:
            return {"scope": body.scope, "would_remove": PrivacyManager().preview_delete(body.scope)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.post("/delete")
    async def privacy_delete(body: DeleteBody) -> Dict[str, Any]:
        """Delete user data for a scope. Requires confirm=true -- it is irreversible."""
        try:
            return PrivacyManager().delete(body.scope, confirm=body.confirm)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    return router
