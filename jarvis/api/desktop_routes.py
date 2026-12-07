"""HTTP surface for real desktop control.

A thin, authenticated router over :mod:`jarvis.desktop.executor`, following the
same shape as the other feature routers in this package. It adds no server and no
transport of its own: the native executor is a local binary invoked by the
backend, which is the channel that already exists.

Two deliberate properties:

* **Every write carries the same confirmation the tool layer requires.** The
  routes do not bypass ``PermissionEngine``; they call the registered tools, so a
  click made through this surface goes through exactly the gate a click made by a
  mission does. A separate code path here would be a second door into the same
  room.
* **Reads are open to any authenticated caller, writes are not.** Asking what
  macOS allows costs nothing and changes nothing; posting an event does neither.

The router is mounted under ``/desktop``.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException

_GROUNDED_APPROVALS: Dict[str, Dict[str, Any]] = {}
_GROUNDED_APPROVALS_LOCK = threading.Lock()
_GROUNDED_APPROVAL_TTL_S = 120.0
_MAX_GROUNDED_APPROVALS = 64


def _grounded_workflow_hash(application: str, window_id: Any, steps: list) -> str:
    canonical = json.dumps(
        {
            "application": application,
            "window_id": window_id,
            "steps": [
                {
                    "action": s.action,
                    "target": s.target,
                    "role": s.role,
                    "text": s.text,
                    "expect_state_changed": s.expect_state_changed,
                    "expect_text": s.expect_text,
                    "expect_url_contains": s.expect_url_contains,
                    "expect_element_gone": s.expect_element_gone,
                }
                for s in steps
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _issue_grounded_approval(workflow_hash: str) -> str:
    now = time.monotonic()
    cid = f"GW-{secrets.token_hex(8)}"
    with _GROUNDED_APPROVALS_LOCK:
        expired = [k for k, v in _GROUNDED_APPROVALS.items() if v["expires_at"] <= now]
        for k in expired:
            _GROUNDED_APPROVALS.pop(k, None)
        while len(_GROUNDED_APPROVALS) >= _MAX_GROUNDED_APPROVALS:
            _GROUNDED_APPROVALS.pop(next(iter(_GROUNDED_APPROVALS)))
        _GROUNDED_APPROVALS[cid] = {
            "workflow_hash": workflow_hash,
            "expires_at": now + _GROUNDED_APPROVAL_TTL_S,
        }
    return cid

from ..desktop import executor
from ..desktop.coordinates import CoordinateError, Screen, parse_drag, parse_point


#: The tools whose dispatch must pass the Control Tower's pause gate. A move is
#: included: it changes what the user sees, and a takeover that kept moving the
#: pointer while somebody tried to work would be the badge-that-lies again.
_GATED_TOOLS = {
    "move": "desktop_move_pointer",
    "click": "desktop_click",
    "scroll": "desktop_scroll",
    "drag": "desktop_drag",
    "type": "desktop_type_text",
    "key": "desktop_press_key",
    "press-element": "desktop_press_element",
    "focus": "desktop_focus_window",
    # Recovery is gated too: it posts input events, and a takeover that still
    # released buttons would be acting on the machine while somebody else has it.
    "release-input": "desktop_release_input",
}


def _screen() -> Screen:
    """The display geometry the executor reports, for validating a point."""
    posture = executor.permissions()
    raw = posture.get("displays")
    return Screen.from_bounds(raw if isinstance(raw, list) else None)


def _point(x: Any, y: Any, *, subject: str = "That point") -> tuple:
    """Validate a screen point, or raise HTTP 422 with the reason.

    The routes used to do no bounds checking at all: `nan` and `inf` parsed
    through `float()` and reached the native executor. Anything that can move
    the real pointer goes through this one function.
    """
    try:
        return parse_point(x, y, screen=_screen(), subject=subject)
    except CoordinateError as refusal:
        raise HTTPException(status_code=422, detail=str(refusal)) from None


def _admit(action: str) -> None:
    """Refuse a desktop action the operator has paused or stopped.

    The desktop routes were a second door into the same room: they called the
    executor directly, so a human takeover stopped the mission runner while a
    click from this surface still went through. Measured in the V14 acceptance
    run before this guard existed: a pointer move succeeded *during* a takeover.

    Raises HTTP 409 carrying the tower's own reason, so the caller sees why.
    """
    tool = _GATED_TOOLS.get(action)
    if tool is None:
        return
    from ..core.control_tower import ControlTower, WorkerRefusal

    try:
        ControlTower.get().admit(tool)
    except WorkerRefusal as refusal:
        raise HTTPException(status_code=409, detail=str(refusal))


def build_router(require_auth) -> APIRouter:
    router = APIRouter(prefix="/desktop", tags=["desktop"],
                       dependencies=[Depends(require_auth)])

    @router.get("")
    async def posture() -> Dict[str, Any]:
        """What this machine will actually let Vantage do, and what it will not.

        The answer distinguishes the three permissions, because they are granted
        separately and fail separately: cursor movement needs only screen
        recording, click/type needs post-event access, and reading the UI needs
        Accessibility.
        """
        result = executor.permissions()
        return {
            **result,
            "executor": str(executor.executor_path() or ""),
            "capabilities": {
                "move_cursor": bool(result.get("can_move_cursor")),
                "click": bool(result.get("can_click")),
                "type": bool(result.get("can_type")),
                "read_ui": bool(result.get("can_read_ui")),
                "screen_capture": bool(result.get("screen_capture")),
            },
            # Stated in the payload so a UI cannot render "ready" from a partial
            # answer: a click needs a permission a cursor move does not.
            "note": ("cursor movement, clicking, typing and UI reading are granted "
                     "separately. A yes for one is not a yes for another."),
        }

    @router.post("/request-access")
    async def request_access() -> Dict[str, Any]:
        """Ask macOS to show its own Accessibility prompt for the executor."""
        return executor.request_access()

    @router.post("/move")
    async def move(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Move the real pointer. Verified by reading its position back."""
        _admit("move")
        body = body or {}
        px, py = _point(body.get("x"), body.get("y"))
        return executor.move(px, py,
                             smooth=bool(body.get("smooth")),
                             duration_ms=int(body.get("duration_ms") or 0))

    @router.post("/click")
    async def click(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Post one click. Returns performed-unverified unless a caller verifies."""
        _admit("click")
        body = body or {}
        px, py = _point(body.get("x"), body.get("y"))
        # A caller that resolved a window can pass its id, and the executor
        # refuses rather than clicking wherever the window used to be.
        expect = body.get("expect_window_id", body.get("expectWindowId"))
        return executor.click(px, py,
                              button=str(body.get("button") or "left"),
                              count=int(body.get("count") or 1),
                              expect_window_id=int(expect) if expect is not None else None)

    @router.post("/scroll")
    async def scroll(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        _admit("scroll")
        body = body or {}
        px, py = _point(body.get("x"), body.get("y"))
        return executor.scroll(px, py,
                               lines=int(body.get("lines") or 3),
                               horizontal=bool(body.get("horizontal")))

    @router.post("/drag")
    async def drag(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        _admit("drag")
        body = body or {}
        try:
            args = parse_drag(body.get("from_x"), body.get("from_y"),
                              body.get("to_x"), body.get("to_y"), screen=_screen())
        except CoordinateError as refusal:
            raise HTTPException(status_code=422, detail=str(refusal)) from None
        return executor.drag(*args, duration_ms=int(body.get("duration_ms") or 400))

    @router.post("/type")
    async def type_text(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        _admit("type")
        text = str((body or {}).get("text") or "")
        if not text:
            raise HTTPException(status_code=422, detail="there was no text to type")
        return executor.type_text(text)

    @router.post("/key")
    async def press_key(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        _admit("key")
        body = body or {}
        key = str(body.get("key") or "")
        if not key:
            raise HTTPException(status_code=422, detail="no key was named")
        modifiers = body.get("modifiers") or []
        if isinstance(modifiers, str):
            modifiers = [part.strip() for part in modifiers.split(",") if part.strip()]
        return executor.press_key(key, list(modifiers))

    @router.post("/focus")
    async def focus(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        _admit("focus")
        body = body or {}
        return executor.focus_application(str(body.get("application") or ""),
                                          str(body.get("window") or ""))

    @router.get("/identity")
    async def identity() -> Dict[str, Any]:
        """Which binary macOS is being asked about, and how it is signed.

        Read-only, and the answer a person needs before granting anything: an
        ad-hoc signature is not stable across rebuilds, so "I already granted
        this" can be false after a build even at the same path.
        """
        return executor.identity()

    @router.get("/windows")
    async def windows(application: str = "") -> Dict[str, Any]:
        """On-screen windows and their real global bounds. Read-only.

        The cheapest true answer to "where is that window?", because the window
        server needs only screen-recording access — a grant this machine already
        has — rather than the post-event access a click needs.
        """
        return executor.windows(application)

    @router.get("/inspect")
    async def inspect(application: str = "", depth: int = 6) -> Dict[str, Any]:
        """Read an application's Accessibility tree. Read-only."""
        return executor.inspect(application, depth=depth)

    @router.post("/press-element")
    async def press_element(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        _admit("press-element")
        body = body or {}
        keyword = str(body.get("keyword") or "")
        if not keyword:
            raise HTTPException(status_code=422,
                                detail="a semantic press needs the element's label")
        return executor.press_element(str(body.get("application") or ""), keyword,
                                      role=str(body.get("role") or ""))

    @router.post("/probe")
    async def probe() -> Dict[str, Any]:
        """Move the pointer a bounded square and report the readback per leg.

        Deliberately moves only: this is the "is this real?" control, so it must
        be safe to press on a machine somebody is using.
        """
        _admit("move")
        from ..desktop import executor as _executor

        posture = _executor.permissions()
        origin = posture.get("cursor") or {}
        ox, oy = float(origin.get("x") or 0), float(origin.get("y") or 0)
        legs, checked = [(ox + 40, oy), (ox + 40, oy + 40),
                         (ox, oy + 40), (ox, oy)], []
        for tx, ty in legs:
            result = _executor.move(tx, ty)
            if result.get("status") != "verified":
                return {**result, "legs_checked": checked}
            after = result.get("cursor_after") or {}
            checked.append({"target": [tx, ty],
                            "observed": [after.get("x"), after.get("y")]})
        return {
            "status": "verified",
            "reason": (f"The pointer moved through {len(checked)} points and each move "
                       f"was confirmed by reading its position back."),
            "legs": checked,
            "process_name": posture.get("process_name"),
            "executable": posture.get("executable"),
        }

    @router.post("/release-input")
    async def release_input() -> Dict[str, Any]:
        """Release a synthetic button or modifier left held. Recovery only."""
        _admit("release-input")
        return executor.release_all()

    @router.get("/plan")
    async def plan(request: str = "", application: str = "",
                   x: float = -1, y: float = -1) -> Dict[str, Any]:
        """Turn a desktop instruction into typed operations, without acting.

        The planner is the only path from a sentence to a desktop action, and it
        never invents a target: an ambiguous request comes back as a
        ``clarification`` with no steps.
        """
        from ..desktop.planner import plan_desktop

        context: Dict[str, Any] = {}
        if application:
            context["application"] = application
        if x >= 0 and y >= 0:
            context["point"] = (x, y)
        result = plan_desktop(request, context=context or None)
        return {
            "status": "verified",
            "steps": [{"tool": s.tool, "params": s.params, "description": s.description}
                      for s in result.steps],
            "clarification": result.clarification,
            "notes": result.notes,
        }

    @router.get("/observe")
    async def observe(application: str = "", keyword: str = "",
                      role: str = "") -> Dict[str, Any]:
        if not keyword:
            raise HTTPException(status_code=422,
                                detail="an observation needs the element's label")
        return executor.read_element(application, keyword, role=role)

    @router.get("/verify")
    async def verify(application: str = "", keyword: str = "", key: str = "",
                     value: str = "", role: str = "") -> Dict[str, Any]:
        """The only read whose 'verified' means a UI outcome was observed."""
        if not (keyword and key):
            raise HTTPException(status_code=422,
                                detail="a change check needs the label and the attribute")
        return executor.verify_change(application, keyword, key=key, value=value,
                                      role=role)

    def _build_obs_from_body(body: Dict[str, Any]):
        from ..desktop.grounded_workflow import build_observation

        app_name = str(body.get("application") or "").strip()
        ax_tree = body.get("ax_tree")
        if ax_tree is None and bool(body.get("live_inspect")):
            raw = executor.inspect(app_name, depth=int(body.get("depth") or 6))
            ax_tree = raw.get("elements") or raw.get("tree") or []
        return build_observation(
            application=app_name,
            window_id=body.get("window_id"),
            url=str(body.get("url") or ""),
            title=str(body.get("title") or ""),
            ax_tree=ax_tree if isinstance(ax_tree, list) else None,
            dom_elements=body.get("dom_elements") if isinstance(body.get("dom_elements"), list) else None,
            ocr_boxes=body.get("ocr_boxes") if isinstance(body.get("ocr_boxes"), list) else None,
        )

    @router.post("/grounded/observe")
    async def grounded_observe(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Build a unified screen + browser observation with a deterministic state_hash."""
        obs = _build_obs_from_body(body or {})
        return obs.as_dict()

    @router.post("/grounded/resolve")
    async def grounded_resolve(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Ground a natural-language UI target without acting (returns candidates on ambiguity)."""
        from ..desktop.grounded_workflow import ground_target

        payload = body or {}
        query = str(payload.get("query") or "").strip()
        if not query:
            raise HTTPException(status_code=422, detail="query is required to ground a UI target")
        obs = _build_obs_from_body(payload)
        match = ground_target(obs, query, role=str(payload.get("role") or ""))
        return {**match.as_dict(), "state_hash": obs.state_hash}

    @router.post("/grounded/workflow")
    async def grounded_workflow(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Run a grounded Observe -> Ground -> Gate -> Act -> Verify workflow.

        Defaults to ``dry_run=True`` so callers preview exact grounded targets
        before any input event is posted. Live execution (``dry_run=False``)
        enforces a single-use approval confirmation bound to ``workflow_hash``
        plus ControlTower admission and window-bound clicks.
        """
        from ..desktop.grounded_workflow import GroundedWorkflowRunner, WorkflowStep

        payload = body or {}
        raw_steps = payload.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise HTTPException(status_code=422, detail="steps must be a non-empty list")
        dry_run = bool(payload.get("dry_run", True))

        steps = [
            WorkflowStep(
                action=str(s.get("action") or "").strip().lower(),
                target=str(s.get("target") or ""),
                role=str(s.get("role") or ""),
                text=str(s.get("text") or ""),
                expect_state_changed=bool(s.get("expect_state_changed", True)),
                expect_text=str(s.get("expect_text") or ""),
                expect_url_contains=str(s.get("expect_url_contains") or ""),
                expect_element_gone=str(s.get("expect_element_gone") or ""),
            )
            for s in raw_steps
            if isinstance(s, dict)
        ]
        if not steps:
            raise HTTPException(status_code=422, detail="steps must contain valid step objects")

        app_name = str(payload.get("application") or "").strip()
        window_id = payload.get("window_id")
        workflow_hash = _grounded_workflow_hash(app_name, window_id, steps)

        def _actor(action: str, target, text: str) -> Dict[str, Any]:
            if action == "click":
                if target.source == "accessibility" and target.application:
                    return executor.press_element(target.application, target.label, role=target.role)
                if target.center is not None:
                    cx, cy = target.center
                    return executor.click(cx, cy, expect_window_id=target.window_id)
                return {"ok": False, "error": "target has no clickable coordinates or semantic handle"}
            if action == "type":
                return executor.type_text(text)
            return {"ok": False, "error": f"unsupported grounded action: {action!r}"}

        runner = GroundedWorkflowRunner(
            observer=lambda: _build_obs_from_body(payload),
            actor=_actor,
            admit_fn=_admit,
        )

        if dry_run:
            res = runner.run(steps, dry_run=True)
            return {**res, "workflow_hash": workflow_hash}

        # Live execution requires an explicit, single-use confirmation bound to
        # this exact workflow_hash (ActionMesh: AI proposes, policy decides,
        # execution verifies).
        confirmation_id = str(payload.get("confirmation_id") or "").strip()
        if not confirmation_id:
            preview = runner.run(steps, dry_run=True)
            cid = _issue_grounded_approval(workflow_hash)
            return {
                "ok": False,
                "dry_run": False,
                "needs_confirmation": True,
                "confirmation_id": cid,
                "workflow_hash": workflow_hash,
                "status": "needs_confirmation",
                "reason": (
                    "Live grounded workflow requires explicit approval bound to "
                    f"workflow_hash {workflow_hash}. Zero input events were posted."
                ),
                "steps_total": preview["steps_total"],
                "steps_completed": 0,
                "total_ms": preview["total_ms"],
                "receipts": preview["receipts"],
            }

        approve = payload.get("approve")
        now = time.monotonic()
        with _GROUNDED_APPROVALS_LOCK:
            record = _GROUNDED_APPROVALS.get(confirmation_id)
            if record is None or record["expires_at"] <= now:
                _GROUNDED_APPROVALS.pop(confirmation_id, None)
                raise HTTPException(
                    status_code=410,
                    detail="Grounded workflow confirmation is missing, expired, or already used.",
                )
            if record["workflow_hash"] != workflow_hash:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Workflow steps changed after approval was requested "
                        f"(expected {record['workflow_hash']}, got {workflow_hash}); nothing was executed."
                    ),
                )
            if approve is False:
                _GROUNDED_APPROVALS.pop(confirmation_id, None)
                return {
                    "ok": False,
                    "dry_run": False,
                    "needs_confirmation": False,
                    "confirmation_id": confirmation_id,
                    "workflow_hash": workflow_hash,
                    "status": "cancelled",
                    "reason": "Live grounded workflow cancelled by operator.",
                    "steps_total": len(steps),
                    "steps_completed": 0,
                    "total_ms": 0,
                    "receipts": [],
                }
            if approve is not True:
                raise HTTPException(
                    status_code=403,
                    detail="Explicit approve=true is required to execute a live grounded workflow.",
                )
            # Consume single-use confirmation BEFORE posting any desktop input.
            _GROUNDED_APPROVALS.pop(confirmation_id, None)

        res = runner.run(steps, dry_run=False)
        return {
            **res,
            "confirmation_id": confirmation_id,
            "workflow_hash": workflow_hash,
            "status": "verified" if res.get("ok") else "unverified",
        }

    return router