"""Routes for email search/read, email drafts, and contact registration.

Extracted from ``jarvis/api/app.py`` (Phase 4 modularization). Every route is
protected via ``require_auth`` injected by ``app.py``, and ``get_core_fn`` is
passed as a lazy resolver so there are no circular imports.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel

from ..db.database import get_db
from ..integrations import get_email_provider


class ContactBody(BaseModel):
    name: str
    address: str
    aliases: List[str] = []


def build_router(get_core_fn: Callable[[], Any], require_auth) -> APIRouter:
    router = APIRouter(tags=["email"], dependencies=[Depends(require_auth)])

    @router.get("/email/search")
    async def email_search(
        query: str = Query(""),
        unread_only: bool = Query(False),
        limit: int = Query(10),
    ) -> Dict[str, Any]:
        provider = get_email_provider()
        messages = provider.search(
            query=query, limit=max(1, min(limit, 50)), unread_only=unread_only
        )
        return {
            "provider": provider.name,
            "count": len(messages),
            "results": [m.as_dict() for m in messages],
        }

    @router.get("/email/{uid}")
    async def email_read(uid: str) -> Dict[str, Any]:
        provider = get_email_provider()
        message = provider.read(uid)
        if message is None:
            raise HTTPException(status_code=404, detail=f"no message {uid!r}")
        return {"provider": provider.name, "message": message}

    @router.get("/email-drafts")
    async def email_drafts() -> List[Dict[str, Any]]:
        """Unsent drafts. Sending one still requires an explicit confirmation."""
        rows = get_db().query(
            "SELECT draft_id, to_addresses, subject, state, created_at FROM email_drafts "
            "ORDER BY created_at DESC LIMIT 25"
        )
        return [dict(r) for r in rows]

    @router.post("/email/{uid}/task")
    async def task_from_email_route(uid: str, body: dict = Body(None)) -> Dict[str, Any]:
        """Turn a message into a planner task linked back to it."""
        from ..tools.base import ToolContext
        from ..tools.email import task_from_email

        body = body or {}
        result = await task_from_email(
            ToolContext(), uid=uid, title=str(body.get("title") or ""),
            due=str(body.get("due") or ""), priority=str(body.get("priority") or "normal"))
        ok_flag = bool(getattr(result, "ok", False))
        if not ok_flag:
            raise HTTPException(
                status_code=422,
                detail=getattr(result, "error", "") or "The task could not be created.")
        output = getattr(result, "output", {}) or {}
        return {"ok": True, "task": output.get("task"), "email": output.get("email"),
                "message": getattr(result, "message", "")}

    @router.post("/email-drafts")
    async def create_email_draft(body: dict = Body(None)) -> Dict[str, Any]:
        """Compose and store a draft. Sends nothing."""
        from ..tools.base import ToolContext
        from ..tools.email import draft_email

        body = body or {}
        to = str(body.get("to") or "").strip()
        if not to:
            raise HTTPException(status_code=422, detail="Who should the email go to?")

        result = await draft_email(
            ToolContext(), to=to,
            subject=str(body.get("subject") or ""),
            body=str(body.get("body") or ""),
            attachments=str(body.get("attachments") or ""),
        )
        if not getattr(result, "ok", False):
            raise HTTPException(
                status_code=422,
                detail=getattr(result, "error", "") or "The draft could not be saved.")
        output = getattr(result, "output", {}) or {}
        return {"ok": True, "draft": output, "message": getattr(result, "message", "")}

    @router.post("/email-drafts/{draft_id}/send")
    async def send_email_draft(draft_id: str, body: dict = Body(None)) -> Dict[str, Any]:
        """Send a stored draft. Sending is irreversible, so it needs `confirm: true`."""
        from ..tools.base import ToolContext
        from ..tools.email import send_email

        body = body or {}
        if not body.get("confirm"):
            raise HTTPException(
                status_code=409,
                detail="Sending an email needs explicit confirmation (confirm: true).")

        result = await send_email(ToolContext(), draft_id=draft_id)
        sent = bool(getattr(result, "ok", False))
        return {
            "ok": sent,
            "draft_id": draft_id,
            "message": (getattr(result, "message", "") or getattr(result, "error", "")
                        or ("Sent." if sent else "The provider did not accept the message.")),
            "verified": bool(getattr(result, "verified", False)),
        }

    @router.post("/contacts")
    async def add_contact_endpoint(body: ContactBody) -> Dict[str, Any]:
        """Register a contact so a name can be resolved to an address."""
        from ..tools.email import add_contact

        contact_id = add_contact(body.name, body.address, body.aliases)
        get_core_fn().audit.record(
            intent="contact.add",
            tool="add_contact",
            target=body.address,
            risk="low",
            result="success",
        )
        return {"contact_id": contact_id, "name": body.name, "address": body.address}

    return router
