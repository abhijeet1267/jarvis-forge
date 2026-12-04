"""Routes for file transfers (listing, inspection, and cancellation).

Extracted from ``jarvis/api/app.py`` (Phase 4 modularization). Every route is
protected via ``require_auth`` injected by ``app.py``, and ``get_core_fn`` is
passed as a lazy resolver so there are no circular imports.
"""

from __future__ import annotations

from typing import Any, Callable, Dict

from fastapi import APIRouter, Depends, HTTPException

from ..core.models import utcnow
from ..transport.server import TransferServer


def build_router(get_core_fn: Callable[[], Any], require_auth) -> APIRouter:
    router = APIRouter(prefix="/transfers", tags=["transfers"],
                       dependencies=[Depends(require_auth)])

    @router.get("")
    async def transfers(limit: int = 20) -> Dict[str, Any]:
        server = TransferServer()
        return {"stats": server.stats(), "transfers": server.recent(limit=limit)}

    @router.get("/{transfer_id}")
    async def transfer_detail(transfer_id: str) -> Dict[str, Any]:
        record = TransferServer().get_transfer(transfer_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"no transfer {transfer_id!r}")
        return record

    @router.post("/{transfer_id}/cancel")
    async def transfer_cancel(transfer_id: str) -> Dict[str, Any]:
        """Cancel a transfer that has not finished."""
        from ..transport.protocol import TransferState, can_transition

        server = TransferServer()
        record = server.get_transfer(transfer_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"no transfer {transfer_id!r}")

        current = TransferState(record["state"])
        if not can_transition(current, TransferState.CANCELLED):
            raise HTTPException(
                status_code=400,
                detail=f"a transfer in state {current.value} can no longer be cancelled",
            )

        server.db.execute(
            "UPDATE transfers SET state = ?, completed_at = ? WHERE transfer_id = ?",
            (TransferState.CANCELLED.value, utcnow().isoformat(), transfer_id),
        )
        server._record(transfer_id, TransferState.CANCELLED, "cancelled via API")
        get_core_fn().audit.record(
            intent="transfer.cancel",
            tool="cancel_transfer",
            target=transfer_id,
            risk="low",
            result="success",
        )
        return {"transfer_id": transfer_id, "state": "cancelled"}

    return router
