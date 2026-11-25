"""Conversation management routes for the Command Centre sidebar.

The chat routes in ``app.py`` cover create/list/get/delete and message
read/write. What a history sidebar needs beyond those is managing a conversation
as an object: naming it, pinning it, archiving it, searching across the whole
retained corpus, and exporting one. Those live here so the existing handlers stay
untouched.

Every route resolves through ``ConversationService`` rather than issuing its own
SQL, so the two-store merge (``ai_chats``/``ai_messages`` and the pipeline's
``messages``) is decided in one place. A route that queried only one store would
see half the history and report it as all of it.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import Body, Depends, HTTPException, Query

from ..logging_setup import get_logger

log = get_logger("api.conversations")

def build_router(get_core, require_auth) -> Any:
    """Routes over the conversation service. ``get_core`` is resolved lazily.

    ``require_auth`` is passed in rather than imported, matching the other
    routers: ``app.py`` imports this module, so importing back would be a cycle.
    Every route here reads or destroys retained personal history, so every route
    is protected -- there is no unprotected surface to opt into. A conversation
    record is among the most private things this application stores.
    """
    from fastapi import APIRouter

    router = APIRouter(prefix="/conversations", tags=["conversations"],
                       dependencies=[Depends(require_auth)])

    def _service():
        return get_core().conversations

    @router.get("")
    async def list_conversations(
        limit: int = Query(100),
        include_archived: bool = Query(False),
        project_id: str = Query(""),
        query: str = Query(""),
    ) -> List[Dict[str, Any]]:
        """Conversations for the sidebar, newest activity first.

        ``query`` narrows by title and message content in the same call, because
        the sidebar's search box is one control -- a separate endpoint would mean
        two round trips for one keystroke.
        """
        return _service().list_conversations(
            limit=limit,
            include_archived=include_archived,
            project_id=project_id,
            query=query,
        )

    @router.get("/search")
    async def search_conversations(
        q: str = Query(...),
        limit: int = Query(30),
        project_id: str = Query(""),
    ) -> Dict[str, Any]:
        """Search retained message content, returning the matching messages.

        A result names the conversation it came from so the interface can open
        it at that point. When nothing matches this says so plainly -- inventing
        a plausible past conversation would be worse than an empty list.
        """
        hits = _service().search(q, limit=limit, project_id=project_id)
        return {
            "query": q,
            "count": len(hits),
            "results": hits,
            "message": "" if hits else "No retained conversation mentions that.",
        }

    @router.get("/{conversation_id}")
    async def get_conversation(
        conversation_id: str,
        limit: int = Query(200),
        before: Optional[str] = Query(None),
    ) -> Dict[str, Any]:
        """One conversation and its messages, with paging.

        ``before`` is an ISO timestamp cursor: the sidebar opens a conversation
        at its end, and scrolling back fetches older messages rather than loading
        an unbounded history into the window.
        """
        payload = _service().conversation(conversation_id, limit=limit, before=before)
        if payload is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return payload

    @router.patch("/{conversation_id}")
    async def update_conversation(
        conversation_id: str,
        body: Dict[str, Any] = Body(...),
    ) -> Dict[str, Any]:
        """Rename, pin, unpin, archive, unarchive or assign to a project."""
        service = _service()
        changed: Dict[str, Any] = {}
        if "title" in body:
            changed["title"] = service.rename(conversation_id, str(body["title"] or ""))
        if "pinned" in body:
            changed["pinned"] = service.set_pinned(conversation_id, bool(body["pinned"]))
        if "archived" in body:
            changed["archived"] = service.set_archived(
                conversation_id, bool(body["archived"]))
        if "project_id" in body:
            changed["project_id"] = service.set_project(
                conversation_id, str(body["project_id"] or ""))
        if not changed:
            raise HTTPException(
                status_code=422,
                detail="Nothing to change. Send title, pinned, archived or project_id.")
        return {"conversation_id": conversation_id, **changed}

    @router.delete("/{conversation_id}")
    async def delete_conversation(
        conversation_id: str,
        mode: str = Query("record"),
    ) -> Dict[str, Any]:
        """Delete a conversation.

        ``mode=record`` removes the conversation itself and keeps its stored
        turns; ``mode=all`` removes the turns as well. The distinction is
        deliberate: a person clearing a sidebar entry has not necessarily asked
        to destroy the record of what was said, and a delete that silently took
        both would be the more destructive of the two answers to an ambiguous
        request.
        """
        if mode not in ("record", "all"):
            raise HTTPException(status_code=422, detail="mode must be 'record' or 'all'")
        removed = _service().delete(conversation_id, mode=mode)
        if not removed:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return {"conversation_id": conversation_id, "deleted": True, "mode": mode}

    @router.get("/{conversation_id}/export")
    async def export_conversation(
        conversation_id: str,
        format: str = Query("json"),
    ) -> Dict[str, Any]:
        """Export one conversation as portable JSON or Markdown.

        The export carries timestamps and roles and never includes provider
        credentials -- ``provider_meta`` is filtered on the way out by the
        service, because a chat record is not a place secrets should travel from.
        """
        payload = _service().export(conversation_id, format=format)
        if payload is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return payload

    return router
