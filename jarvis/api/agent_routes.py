"""The Agent Control Tower's HTTP surface.

Reads and controls only: it reports what the workers are doing and sets the
gate they consult. It never dispatches a tool itself -- execution stays on the
mission and chat paths, so the tower cannot become a second way to run things
that skips the permission engine.

The read endpoint is ``GET /control-tower`` rather than ``GET /agents`` because
``app.py`` already serves ``/agents`` (the capability listing) and a duplicate
route would silently shadow it. The controls hang off ``/agents/{name}/...``
because that namespace is the same subject -- one agent -- even though the
listing lives elsewhere.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException


def build_router(require_auth) -> APIRouter:
    router = APIRouter(tags=["agents"],
                       dependencies=[Depends(require_auth)])

    def _tower():
        from ..core.control_tower import ControlTower

        return ControlTower.get()

    def _ensure_registered() -> None:
        """Populate the tower from the live agent set if it has not been yet.

        The orchestrator registers on construction, but a caller reaching this
        router before any chat has run would otherwise see an empty tower and
        read it as "no agents" rather than "not registered yet".
        """
        from .app import get_core

        tower = _tower()
        if tower.workers():
            return
        try:
            core = get_core()
        except Exception:
            return
        tower.register_from_registry(core.tools)

    @router.get("/control-tower")
    async def list_workers() -> Dict[str, Any]:
        """Every worker, its state, its counters, and the boundary note."""
        _ensure_registered()
        return _tower().snapshot()

    @router.post("/agents/{name}/pause")
    async def pause_worker(name: str,
                           body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Stop the worker accepting new calls until it is resumed."""
        from ..core.control_tower import WorkerRefusal

        _ensure_registered()
        try:
            worker = _tower().pause(
                name, by="user",
                reason=str((body or {}).get("reason") or ""))
        except WorkerRefusal as exc:
            raise HTTPException(status_code=409, detail=exc.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'"))
        return worker.to_dict()

    @router.post("/agents/{name}/resume")
    async def resume_worker(name: str) -> Dict[str, Any]:
        from ..core.control_tower import WorkerRefusal

        _ensure_registered()
        try:
            worker = _tower().resume(name)
        except WorkerRefusal as exc:
            raise HTTPException(status_code=409, detail=exc.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'"))
        return worker.to_dict()

    @router.post("/agents/{name}/cancel")
    async def cancel_worker(name: str,
                            body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Stop the worker for the rest of this process.

        Deliberately not the same as pause: a cancelled worker does not come
        back on its own, so a person is not surprised by an agent returning.
        """
        from ..core.control_tower import WorkerRefusal

        _ensure_registered()
        try:
            worker = _tower().cancel(
                name, by="user",
                reason=str((body or {}).get("reason") or ""))
        except WorkerRefusal as exc:
            raise HTTPException(status_code=409, detail=exc.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'"))
        return worker.to_dict()

    @router.post("/agents/{name}/budget")
    async def set_budget(name: str,
                         body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Set how many more calls the worker may make. ``null`` lifts the bound."""
        _ensure_registered()
        body = body or {}
        raw = body.get("budget")
        budget = None if raw is None else int(raw)
        try:
            worker = _tower().set_budget(name, budget)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'"))
        return worker.to_dict()

    @router.post("/agents/dag/plan")
    async def plan_agent_dag(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Validate a multi-agent DAG and return its parallel execution waves (read-only)."""
        from ..agents.dag_orchestrator import DAGNode, DAGValidationError, validate_dag

        payload = body or {}
        raw_nodes = payload.get("nodes")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            raise HTTPException(status_code=422, detail="nodes must be a non-empty list")
        nodes = [
            DAGNode(
                node_id=str(n.get("node_id") or "").strip(),
                agent=str(n.get("agent") or "laptop").strip(),
                tool=str(n.get("tool") or "").strip(),
                params=n.get("params") if isinstance(n.get("params"), dict) else {},
                depends_on=tuple(str(d) for d in (n.get("depends_on") or ())),
            )
            for n in raw_nodes
            if isinstance(n, dict)
        ]
        try:
            waves = validate_dag(nodes)
        except DAGValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return {
            "ok": True,
            "node_count": len(nodes),
            "wave_count": len(waves),
            "max_parallel_width": max(len(w) for w in waves),
            "waves": waves,
        }

    @router.post("/agents/feedback")
    async def record_explicit_feedback(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Record an explicit user rating or correction (never covert telemetry)."""
        from ..core.feedback_learning import ExplicitFeedbackStore

        payload = body or {}
        try:
            saved = ExplicitFeedbackStore().record(
                rating=str(payload.get("rating") or ""),
                provider=str(payload.get("provider") or ""),
                model=str(payload.get("model") or ""),
                role=str(payload.get("role") or ""),
                intent=str(payload.get("intent") or ""),
                tool=str(payload.get("tool") or ""),
                prompt_summary=str(payload.get("prompt_summary") or ""),
                response_summary=str(payload.get("response_summary") or ""),
                correction_text=str(payload.get("correction_text") or ""),
                session_id=str(payload.get("session_id") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return {"ok": True, "feedback": saved}

    @router.get("/agents/feedback/summary")
    async def feedback_summary(provider: str = "") -> Dict[str, Any]:
        """Aggregated explicit feedback metrics and bounded routing adjustments."""
        from ..core.feedback_learning import ExplicitFeedbackStore

        store = ExplicitFeedbackStore()
        summary = store.summarize(provider=provider)
        adjustments = store.routing_adjustments(provider) if provider else {}
        return {**summary, "routing_adjustments": adjustments}

    @router.get("/hardware/readiness")
    async def hardware_readiness() -> Dict[str, Any]:
        """Unified honest pairing/connection readiness for Home Assistant, ROS 2, and Android."""
        import asyncio
        from .app import get_core
        from ..core.proactive_engine import hardware_pairing_readiness

        paired = 0
        try:
            paired = len(get_core().devices.paired())
        except Exception:
            paired = 0
        return await asyncio.to_thread(hardware_pairing_readiness, paired_devices=paired)

    @router.get("/proactive/brief")
    async def proactive_brief(lookahead_minutes: int = 30) -> Dict[str, Any]:
        """Read-only prioritized proactive intelligence brief (never auto-executes)."""
        import asyncio
        from .app import get_core
        from ..core.proactive_engine import hardware_pairing_readiness, synthesize_proactive_brief
        from ..gateway.system_pressure import read_system_pressure

        pressure = await asyncio.to_thread(read_system_pressure)
        paired = 0
        try:
            paired = len(get_core().devices.paired())
        except Exception:
            paired = 0
        hw = await asyncio.to_thread(hardware_pairing_readiness, paired_devices=paired)
        return synthesize_proactive_brief(
            pressure=pressure,
            hardware_readiness=hw,
            lookahead_minutes=max(5, min(int(lookahead_minutes), 240)),
        )

    return router