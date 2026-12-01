"""Optional client for **ActionMesh** — trusted-device execution.

ActionMesh is a separate app that executes actions on trusted devices. This
module is a thin contract on top of it: it *discovers* what ActionMesh can do and
*requests* one scoped execution, which returns a receipt. It does not own
devices, run execution, or reimplement action dispatch — that is ActionMesh's
job, and duplicating it here would break the "no duplication" rule.

The wire envelope is shared and versioned (``vantage_contract``). The two
operations are::

    POST /vantage/v1/execute    → a receipt: {"receipt_id": ..., "state": ...}

Discovery is the read-only ``GET /vantage/v1/discover`` shared with AI Studio.

The crucial rule lives here: :meth:`ActionMeshClient.execute` is *consequential*.
If the request is sent and the outcome is ambiguous (timeout, dropped
connection, 5xx after the write), the result is reported with ``outcome_unknown``
and the request is **never retried automatically**. A receipt is only produced
when ActionMesh definitively answered.

These paths are the *declared contract shape*, not verified live endpoints: no
real ActionMesh was contacted. See the package docstring.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from ._base import ServiceClient, Status

class ActionMeshClient(ServiceClient):
    """Talks to ActionMesh. Construct with ``base_url`` and a scoped credential."""

    service_name = "actionmesh"
    capabilities = ("capabilities", "execute")

    _PATHS = {
        "discover": "/vantage/v1/discover",
        "capabilities": "/vantage/v1/discover",
        "execute": "/vantage/v1/execute",
    }

    def _endpoint(self, capability: str) -> str:
        try:
            return self._PATHS[capability]
        except KeyError:
            raise KeyError(f"ActionMesh has no capability called {capability!r}")

    # -- typed result dataclasses -----------------------------------------

    @dataclass(frozen=True)
    class CapabilitiesResult:
        status: Status
        capabilities: tuple = ()
        detail: str = ""

        @property
        def ok(self) -> bool:
            return self.status is Status.SUCCEEDED

    @dataclass(frozen=True)
    class Receipt:
        """What ActionMesh returns for an accepted execution.

        ``receipt_id`` is ActionMesh's own id and is the only thing that proves
        the execution was accepted. It is never synthesised by this client.
        """

        receipt_id: str
        state: str
        detail: str = ""
        output: Dict[str, Any] = field(default_factory=dict)

    @dataclass(frozen=True)
    class ExecutionResult:
        status: Status
        #: Present only when ActionMesh definitively accepted the execution.
        receipt: Optional["ActionMeshClient.Receipt"] = None
        #: True when the request may or may not have run. Never retried here.
        outcome_unknown: bool = False
        detail: str = ""

        @property
        def ok(self) -> bool:
            # A receipt is the only success. An accepted-but-unknown outcome is
            # explicitly not ``ok``.
            return self.status is Status.SUCCEEDED and self.receipt is not None

    # -- operations --------------------------------------------------------

    def capabilities(self) -> "ActionMeshClient.CapabilitiesResult":
        """What ActionMesh says it can do. Read-only."""
        status, envelope, detail = self.call("capabilities", {}, consequential=False)
        if status is not Status.SUCCEEDED:
            return self.CapabilitiesResult(status=status, detail=detail)
        caps = envelope.result.get("capabilities", [])
        if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
            return self.CapabilitiesResult(
                status=Status.REJECTED,
                detail="ActionMesh's capability list was not a list of strings; "
                       "it was refused.")
        return self.CapabilitiesResult(status=Status.SUCCEEDED,
                                       capabilities=tuple(caps), detail=detail)

    def execute(self, action: str, *, params: Optional[Dict[str, Any]] = None,
                confirmation_id: str = "") -> "ActionMeshClient.ExecutionResult":
        """Request one **consequential** execution.

        ``confirmation_id`` is forwarded so ActionMesh can tie the request to a
        confirmation that happened on this side. It is required: a consequential
        execution with no confirmation is refused before anything is sent.
        """
        if not isinstance(action, str) or not action.strip():
            return self.ExecutionResult(
                status=Status.REJECTED,
                detail="an execution needs a non-empty action name.")
        if not confirmation_id:
            return self.ExecutionResult(
                status=Status.REJECTED,
                detail="a consequential execution needs a confirmation id; "
                       "nothing was sent.")
        if params is not None and not isinstance(params, dict):
            return self.ExecutionResult(
                status=Status.REJECTED,
                detail="execution params must be a JSON object.")

        payload: Dict[str, Any] = {"action": action,
                                   "confirmation_id": confirmation_id}
        if params:
            payload["params"] = params

        status, envelope, detail = self.call("execute", payload, consequential=True)

        if status is not Status.SUCCEEDED:
            # TIMEOUT / DROPPED mean the execution may or may not have happened.
            unknown = status in (Status.TIMEOUT, Status.DROPPED)
            return self.ExecutionResult(status=status, outcome_unknown=unknown,
                                        detail=detail)

        receipt_id = envelope.result.get("receipt_id")
        state = envelope.result.get("state")
        if not isinstance(receipt_id, str) or not receipt_id:
            return self.ExecutionResult(
                status=Status.REJECTED,
                detail="ActionMesh accepted the request but returned no receipt id; "
                       "it was not treated as success.")
        if not isinstance(state, str) or not state:
            return self.ExecutionResult(
                status=Status.REJECTED,
                detail="ActionMesh's receipt had no state; it was refused.")
        output = envelope.result.get("output")
        if output is not None and not isinstance(output, dict):
            return self.ExecutionResult(
                status=Status.REJECTED,
                detail="ActionMesh's receipt output was not a JSON object; "
                       "it was refused.")
        receipt = self.Receipt(receipt_id=receipt_id, state=state,
                               detail=detail, output=output or {})
        return self.ExecutionResult(status=Status.SUCCEEDED, receipt=receipt,
                                    detail=detail)
