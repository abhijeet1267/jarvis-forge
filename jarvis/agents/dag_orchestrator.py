"""Parallel multi-agent DAG orchestrator (Milestone M4).

Validates a directed acyclic graph of agent/tool tasks with Kahn's topological
sort, executes independent nodes concurrently up to ``max_concurrency``, passes
verified upstream results to dependent nodes, and isolates branch failures so
independent work completes cleanly.

Safety & trust invariants:
* Cycles, duplicate node IDs, and unknown dependencies are refused before any
  node executes (:class:`DAGValidationError`).
* Every node checks optional ``admit_fn`` (ControlTower pause/takeover) and
  ``policy_fn`` (PermissionEngine gate) before dispatch.
* Failure in one branch skips only its transitive dependents; independent
  branches still run and report their own receipts.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Set, Tuple


class DAGValidationError(ValueError):
    """Raised when a multi-agent DAG has cycles, duplicates, or missing dependencies."""


@dataclass(frozen=True)
class DAGNode:
    """One unit of work in a multi-agent DAG."""

    node_id: str
    agent: str
    tool: str
    params: Dict[str, Any] = field(default_factory=dict)
    depends_on: Tuple[str, ...] = ()
    timeout_s: float = 30.0
    max_retries: int = 0


@dataclass
class NodeReceipt:
    """Measured execution record for one DAG node."""

    node_id: str
    agent: str
    tool: str
    status: str  # "succeeded" | "failed" | "blocked" | "skipped_upstream_failed" | "timeout"
    output: Any = None
    error: str = ""
    attempts: int = 0
    duration_ms: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "node_id": self.node_id,
            "agent": self.agent,
            "tool": self.tool,
            "status": self.status,
            "output": self.output,
            "error": self.error,
            "attempts": self.attempts,
            "duration_ms": self.duration_ms,
        }


def validate_dag(nodes: Sequence[DAGNode]) -> List[List[str]]:
    """Validate ``nodes`` and return deterministic parallel execution waves.

    Raises :class:`DAGValidationError` on empty graph, duplicate IDs, missing
    dependencies, or cycles.
    """
    if not nodes:
        raise DAGValidationError("DAG must contain at least one node.")

    by_id: Dict[str, DAGNode] = {}
    for node in nodes:
        nid = (node.node_id or "").strip()
        if not nid:
            raise DAGValidationError("Every DAG node must have a non-empty node_id.")
        if nid in by_id:
            raise DAGValidationError(f"Duplicate node_id in DAG: {nid!r}")
        by_id[nid] = node

    in_degree: Dict[str, int] = {nid: 0 for nid in by_id}
    dependents: Dict[str, List[str]] = {nid: [] for nid in by_id}

    for nid, node in by_id.items():
        seen_deps: Set[str] = set()
        for dep in node.depends_on:
            if dep == nid:
                raise DAGValidationError(f"Node {nid!r} cannot depend on itself.")
            if dep not in by_id:
                raise DAGValidationError(f"Node {nid!r} depends on unknown node {dep!r}.")
            if dep in seen_deps:
                continue
            seen_deps.add(dep)
            in_degree[nid] += 1
            dependents[dep].append(nid)

    waves: List[List[str]] = []
    ready = sorted(nid for nid, deg in in_degree.items() if deg == 0)
    visited = 0

    while ready:
        waves.append(list(ready))
        next_ready: List[str] = []
        for nid in ready:
            visited += 1
            for child in dependents[nid]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    next_ready.append(child)
        ready = sorted(next_ready)

    if visited != len(by_id):
        stuck = sorted(nid for nid, deg in in_degree.items() if deg > 0)
        raise DAGValidationError(f"Cycle detected in DAG involving nodes: {', '.join(stuck)}")

    return waves


class ParallelDAGOrchestrator:
    """Executes validated multi-agent DAGs with bounded concurrency and failure isolation."""

    def __init__(
        self,
        *,
        executor: Callable[[DAGNode, Dict[str, Any]], Awaitable[Dict[str, Any]]],
        admit_fn: Optional[Callable[[str, str], None]] = None,
        policy_fn: Optional[Callable[[DAGNode], Tuple[bool, str]]] = None,
        max_concurrency: int = 4,
    ) -> None:
        self.executor = executor
        self.admit_fn = admit_fn
        self.policy_fn = policy_fn
        self.max_concurrency = max(1, int(max_concurrency))

    async def run(self, nodes: Sequence[DAGNode]) -> Dict[str, Any]:
        started_all = time.perf_counter()
        waves = validate_dag(nodes)
        by_id = {n.node_id: n for n in nodes}

        receipts: Dict[str, NodeReceipt] = {}
        outputs: Dict[str, Any] = {}
        sem = asyncio.Semaphore(self.max_concurrency)

        in_flight = 0
        max_parallel_observed = 0

        async def _run_one(node: DAGNode) -> NodeReceipt:
            nonlocal in_flight, max_parallel_observed
            t0 = time.perf_counter()

            # Check upstream failures first.
            failed_deps = [
                dep for dep in node.depends_on
                if dep in receipts and receipts[dep].status != "succeeded"
            ]
            if failed_deps:
                return NodeReceipt(
                    node_id=node.node_id,
                    agent=node.agent,
                    tool=node.tool,
                    status="skipped_upstream_failed",
                    error=f"Skipped because upstream node(s) failed: {', '.join(failed_deps)}",
                    attempts=0,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )

            # ControlTower admission gate.
            if self.admit_fn is not None:
                try:
                    self.admit_fn(node.agent, node.tool)
                except Exception as exc:
                    return NodeReceipt(
                        node_id=node.node_id,
                        agent=node.agent,
                        tool=node.tool,
                        status="blocked",
                        error=f"Blocked by ControlTower: {exc}",
                        attempts=0,
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )

            # Policy gate.
            if self.policy_fn is not None:
                allowed, reason = self.policy_fn(node)
                if not allowed:
                    return NodeReceipt(
                        node_id=node.node_id,
                        agent=node.agent,
                        tool=node.tool,
                        status="blocked",
                        error=reason or "Blocked by policy gate",
                        attempts=0,
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )

            upstream = {dep: outputs.get(dep) for dep in node.depends_on}
            attempts = 0
            last_err = ""
            max_attempts = max(1, int(node.max_retries) + 1)

            async with sem:
                in_flight += 1
                if in_flight > max_parallel_observed:
                    max_parallel_observed = in_flight
                try:
                    while attempts < max_attempts:
                        attempts += 1
                        try:
                            res = await asyncio.wait_for(
                                self.executor(node, upstream),
                                timeout=max(0.05, float(node.timeout_s)),
                            )
                            if isinstance(res, dict) and res.get("ok") is False:
                                last_err = str(res.get("error") or "node returned ok=False")
                                continue
                            return NodeReceipt(
                                node_id=node.node_id,
                                agent=node.agent,
                                tool=node.tool,
                                status="succeeded",
                                output=res,
                                attempts=attempts,
                                duration_ms=int((time.perf_counter() - t0) * 1000),
                            )
                        except asyncio.TimeoutError:
                            last_err = f"timed out after {node.timeout_s}s"
                            if attempts >= max_attempts:
                                return NodeReceipt(
                                    node_id=node.node_id,
                                    agent=node.agent,
                                    tool=node.tool,
                                    status="timeout",
                                    error=last_err,
                                    attempts=attempts,
                                    duration_ms=int((time.perf_counter() - t0) * 1000),
                                )
                        except Exception as exc:
                            last_err = f"{type(exc).__name__}: {exc}"
                finally:
                    in_flight -= 1

            return NodeReceipt(
                node_id=node.node_id,
                agent=node.agent,
                tool=node.tool,
                status="failed",
                error=last_err or "execution failed",
                attempts=attempts,
                duration_ms=int((time.perf_counter() - t0) * 1000),
            )

        for wave in waves:
            wave_results = await asyncio.gather(*(_run_one(by_id[nid]) for nid in wave))
            for rcpt in wave_results:
                receipts[rcpt.node_id] = rcpt
                if rcpt.status == "succeeded":
                    outputs[rcpt.node_id] = rcpt.output

        ordered_receipts = [receipts[n.node_id].as_dict() for n in nodes]
        succeeded = sum(1 for r in receipts.values() if r.status == "succeeded")
        return {
            "ok": succeeded == len(nodes),
            "waves": waves,
            "max_parallel_observed": max_parallel_observed,
            "nodes_total": len(nodes),
            "nodes_succeeded": succeeded,
            "nodes_failed": len(nodes) - succeeded,
            "total_ms": int((time.perf_counter() - started_all) * 1000),
            "receipts": ordered_receipts,
        }


__all__ = [
    "DAGValidationError",
    "DAGNode",
    "NodeReceipt",
    "validate_dag",
    "ParallelDAGOrchestrator",
]
