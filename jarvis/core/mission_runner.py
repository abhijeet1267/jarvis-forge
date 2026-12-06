"""Run a mission: gate each step, execute it, then have something else check it.

The runner is deliberately small. It does not plan, it does not decide policy,
and it does not judge its own work. Its job is the sequence that the mission
contract exists to make safe:

1. **Gate** -- every step goes through the same `PermissionEngine` a chat action
   goes through. A mission is not a permission; naming an action in a plan does
   not authorize it.
2. **Execute** -- through the owning agent, exactly as the pipeline does, so a
   mission gains no capabilities a person could not get by asking directly.
3. **Verify** -- through `verify`, which observes the world *after* the step,
   with a different mechanism than the step used. A file write is verified by
   reading the file back and hashing it, not by the write returning OK.
4. **Record** -- the outcome is written to the mission and to the hash-chained
   audit log, so the evidence survives the process.

What the runner refuses to do is as important as what it does:

* It will not run a step the gate blocks. The mission stops in BLOCKED with the
  gate's own reason, so the person is told what policy objected to.
* It will not retry a failed step automatically. One approval buys one attempt;
  retry is a recovery decision (P4), made explicitly and bounded.
* It will not mark a condition VERIFIED on a step's success message. Conditions
  are set only by the verifier, and a verifier that cannot observe the world
  reports UNKNOWN rather than optimistically passing.
"""

from __future__ import annotations

import asyncio
import contextvars
import dis
import hashlib
import inspect
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..logging_setup import get_logger
from .missions import (ConditionStatus, Mission, MissionService, MissionState,
                       MissionTransitionError, TRANSITIONS)

log = get_logger("core.mission_runner")


@dataclass
class Verification:
    """What an independent observer concluded about one acceptance condition."""

    condition_id: str
    status: ConditionStatus
    observation: str
    #: Stable reference to the evidence (an audit log id, once recorded).
    evidence_id: str = ""


@dataclass
class StepOutcome:
    step_id: str
    ran: bool
    ok: bool
    detail: str = ""
    verification: Optional[Verification] = None


@dataclass
class MissionBudget:
    """Execution budget caps for autonomous missions (Stage 4).

    When any configured bound is reached while pending steps remain, the runner
    cleanly pauses the mission (``MissionState.PAUSED``) at a resumable
    checkpoint rather than running unboundedly or marking work failed.
    """

    max_steps: Optional[int] = None
    max_waves: Optional[int] = None
    max_wall_seconds: Optional[float] = None

    def exceeded_reason(self, *, steps_run: int, waves_run: int, elapsed_s: float) -> str:
        if self.max_steps is not None and steps_run >= int(self.max_steps):
            return f"step budget reached ({steps_run}/{int(self.max_steps)} steps)"
        if self.max_waves is not None and waves_run >= int(self.max_waves):
            return f"wave budget reached ({waves_run}/{int(self.max_waves)} waves)"
        if self.max_wall_seconds is not None and elapsed_s >= float(self.max_wall_seconds):
            return f"wall-clock budget reached ({elapsed_s:.2f}s/{float(self.max_wall_seconds):.2f}s)"
        return ""


@dataclass
class _GuardedOutcome:
    """What the concurrent path's per-step guard concluded.

    ``kind`` distinguishes the things that are *not* the same verdict:
    ``ok`` (ran and succeeded), ``failed`` (ran and the tool failed), and
    ``refused`` (policy or lease stopped it). The sequential ``run`` keeps these
    apart -- a refusal BLOCKS, a failure FAILS -- and the concurrent path must
    agree, so it cannot collapse every non-empty reason into "blocked".

    ``outcome`` is the finer :class:`StepOutcomeKind` value that the step's
    receipt records (e.g. ``gate-exception`` vs ``refused-before-execution``).
    """

    step: Any
    kind: str        # "ok" | "failed" | "refused"
    detail: str = ""
    outcome: str = ""


#: Returned by ``_run_step_guarded`` when the mission stopped being ``running``
#: (a cancel landed) before the step could be recorded. The caller treats it as
#: "this step contributed no verdict" and leaves the mission to settle as it is.
_SKIP_ALREADY_TERMINAL = object()

#: A mission in one of these states will not run another step.
_TERMINAL_STATES = (MissionState.CANCELLED, MissionState.COMPLETED,
                    MissionState.FAILED, MissionState.PARTIALLY_COMPLETED)


#: The distinct things that can happen to a step. Collapsing them into a single
#: "not ok" was the defect the runner's docstring warns about: a refusal is a
#: policy decision, a failure is a tool that ran, a timeout is an unfinished
#: attempt, a cancellation is a person pressing Stop. The receipt must say which.
#:
#: A step's *status* still collapses to the five values the mission row already
#: stores (pending|running|done|failed|skipped) because ``MissionState`` /
#: ``mission_diagnosis`` read only those -- the finer outcome rides in the step's
#: ``detail`` as a ``[outcome: <value>]`` tag, so the record is richer without
#: changing a schema other code depends on. "executed-but-unverifiable" is a
#: whole-mission verdict (PARTIALLY_COMPLETED), not a step kind: a single step's
#: effect is verified or not by the mission verifier, not by the step itself.
class StepOutcomeKind:
    SUCCEEDED = "succeeded"
    REFUSED = "refused-before-execution"                  # policy / lease / intent refused it
    FAILED = "executed-and-failed"                        # the tool ran and failed
    GATE_EXCEPTION = "gate-exception"                     # the gate itself raised (a defect)
    CANCELLED = "cancelled-before-execution"              # stop landed before the step began
    TIMEOUT = "timeout"                                   # did not finish within its bound
    SKIPPED = "skipped-idempotent"                        # effect already applied, not repeated
    NOT_ATTACHED = "not-executed-no-executor"            # nothing to run the step


#: Prefix that carries the outcome kind into a step's ``detail``.
_OUTCOME_TAG = "[outcome: "


#: Bytecode that exists only in a coroutine that can suspend: an ``await``, an
#: ``async with`` header, or an ``async for`` header. A coroutine with none of
#: these runs straight through, so awaiting it on the loop holds the loop for
#: its whole duration. Read from the executor's code object -- a fact about what
#: it will do, not a guess about its name.
_SUSPENDING_OPCODES = frozenset({
    "GET_AWAITABLE", "GET_AITER", "GET_ANEXT", "BEFORE_ASYNC_WITH", "SEND",
})


def _never_suspends(fn: Any) -> bool:
    """Whether ``fn`` is a coroutine that cannot yield to the loop.

    True only for an ``async def`` whose own bytecode has no suspension point --
    the shape that blocks the event loop. A sync callable is False (it is not a
    coroutine; the sequential path runs it inline as before). A coroutine whose
    code cannot be read is False (leave it on the loop rather than move an
    opaque executor to a thread on a guess).
    """
    if not inspect.iscoroutinefunction(fn):
        return False
    code = getattr(inspect.unwrap(fn), "__code__", None)
    if code is None:
        return False
    try:
        return not any(i.opname in _SUSPENDING_OPCODES
                       for i in dis.get_instructions(code))
    except Exception:  # pragma: no cover - readable code always disassembles
        return False


def _drive(coro: Any) -> Any:
    """Run a never-suspending coroutine to completion on the calling thread.

    On a worker thread there is no live loop to disturb, so a private loop drives
    it without yielding. Used by the off-loop dispatch for executors that cannot
    suspend (see ``MissionRunner._dispatch_executor``).
    """
    return asyncio.run(coro)


#: Whether the current step is inside a ``run_parallel`` wave, in which a
#: never-suspending executor may be moved to a worker thread. A context variable
#: rather than a shared attribute: each step runs in its own task (``asyncio``
#: tasks copy the context), so one step finishing can never flip the flag out
#: from under a sibling that has not dispatched yet. ``asyncio.to_thread`` copies
#: the context to its thread too, but the decision is read on the loop before
#: dispatch, so only the loop-side value matters.
_PARALLEL_DISPATCH: "contextvars.ContextVar[bool]" = contextvars.ContextVar(
    "mission_parallel_dispatch", default=False)


def _detail_with_outcome(kind: str, detail: str) -> str:
    """Tag a step's recorded ``detail`` with its outcome kind.

    Idempotent: if the text already carries a tag it is returned unchanged, so a
    detail is never double-tagged.
    """
    text = str(detail or "")
    if _OUTCOME_TAG in text:
        return text
    body = text.strip() or kind
    return f"{_OUTCOME_TAG}{kind}] {body}"


def _already_applied(mission: Mission, step) -> bool:
    """Whether a *different* step already produced this step's effect.

    A step whose ``idempotency_key`` matches one that has already run (status
    ``done``) describes the same side effect. Re-applying it is the duplicate
    write the retry contract forbids. A step sharing a key with a step that only
    ran-and-failed is NOT counted as applied: no effect exists to preserve, so
    the step may still be attempted.
    """
    key = str(getattr(step, "idempotency_key", "") or "")
    if not key:
        return False
    for other in mission.steps:
        if other.step_id == step.step_id:
            continue
        if str(getattr(other, "idempotency_key", "") or "") != key:
            continue
        if str(getattr(other, "status", "")) == "done":
            return True
    return False


def _annotate_unstarted_as_cancelled(service, mission_id: str, *, actor: str) -> None:
    """Mark steps that never began because the mission was cancelled.

    A step left ``pending`` on a terminal mission reads as "will run later",
    which is false once the mission is cancelled -- nothing will move it. This
    marks each still-``pending`` step ``skipped`` with an explicit
    ``[outcome: cancelled-before-execution]`` detail, so the receipt says exactly
    why it did not run. A step that already ran keeps its own recorded outcome;
    only never-started steps are touched. Idempotent: a step already carrying a
    cancelled tag is left as-is.
    """
    current = service.get(mission_id)
    if current is None:
        return
    for step in current.steps:
        if str(getattr(step, "status", "")) != "pending":
            continue
        service.mark_step(
            mission_id, step.step_id, status="skipped",
            detail=_detail_with_outcome(
                StepOutcomeKind.CANCELLED,
                "never started: the mission was cancelled before this step began"),
            actor=actor)


#: A verifier receives the mission and its scope and returns a Verification.
#: It must observe the world; it must not take a step's own message as input.
Verifier = Callable[[Mission], Verification]


class Verifiers:
    """Independent observers for the acceptance conditions this project can check.

    Each one answers a question about *state after the fact*. None of them reads
    the executor's result, which is what keeps "the tool said OK" from becoming
    "it worked".
    """

    @staticmethod
    def file_contains(path: str, needle: str, condition_id: str) -> Verifier:
        """The file exists and contains `needle`, re-read from disk."""

        def verify(mission: Mission) -> Verification:
            target = Path(path).expanduser()
            try:
                data = target.read_bytes()
            except FileNotFoundError:
                return Verification(condition_id, ConditionStatus.FAILED,
                                    f"{target} does not exist after the step")
            except OSError as exc:
                return Verification(condition_id, ConditionStatus.UNKNOWN,
                                    f"{target} could not be read: {exc}")
            text = data.decode("utf-8", "replace")
            digest = hashlib.sha256(data).hexdigest()[:16]
            if needle in text:
                return Verification(condition_id, ConditionStatus.VERIFIED,
                                    f"{target} contains {needle!r} "
                                    f"(sha256:{digest}, {len(data)} bytes)")
            return Verification(condition_id, ConditionStatus.FAILED,
                                f"{target} does not contain {needle!r} "
                                f"(sha256:{digest}, {len(data)} bytes)")

        return verify

    @staticmethod
    def file_hash(path: str, expected_sha256: str, condition_id: str) -> Verifier:
        """The file's content hashes to the expected value."""

        def verify(mission: Mission) -> Verification:
            target = Path(path).expanduser()
            try:
                data = target.read_bytes()
            except FileNotFoundError:
                return Verification(condition_id, ConditionStatus.FAILED,
                                    f"{target} does not exist")
            except OSError as exc:
                return Verification(condition_id, ConditionStatus.UNKNOWN,
                                    f"{target} could not be read: {exc}")
            actual = hashlib.sha256(data).hexdigest()
            if actual == expected_sha256:
                return Verification(condition_id, ConditionStatus.VERIFIED,
                                    f"{target} sha256 matches ({actual[:16]}…)")
            return Verification(condition_id, ConditionStatus.FAILED,
                                f"{target} sha256 is {actual[:16]}…, "
                                f"expected {expected_sha256[:16]}…")

        return verify

    @staticmethod
    def file_identical(path: str, source: str, condition_id: str) -> Verifier:
        """The file at ``path`` holds exactly the bytes at ``source``.

        Both are read at verification time, after the step ran, so this compares
        states rather than trusting a copy call's return value. A missing either
        side is a FAILED (the effect is not there), not an UNKNOWN: the
        condition claimed the destination would hold the source's contents.
        """

        def verify(mission: Mission) -> Verification:
            target, origin = Path(path).expanduser(), Path(source).expanduser()
            try:
                target_bytes = target.read_bytes()
            except FileNotFoundError:
                return Verification(condition_id, ConditionStatus.FAILED,
                                    f"{target} does not exist after the step")
            except OSError as exc:
                return Verification(condition_id, ConditionStatus.UNKNOWN,
                                    f"{target} could not be read: {exc}")
            try:
                source_bytes = origin.read_bytes()
            except FileNotFoundError:
                return Verification(
                    condition_id, ConditionStatus.UNKNOWN,
                    f"{origin} no longer exists, so the copy cannot be compared")
            except OSError as exc:
                return Verification(condition_id, ConditionStatus.UNKNOWN,
                                    f"{origin} could not be read: {exc}")

            if target_bytes == source_bytes:
                digest = hashlib.sha256(target_bytes).hexdigest()[:16]
                return Verification(condition_id, ConditionStatus.VERIFIED,
                                    f"{target} matches {origin} exactly "
                                    f"(sha256:{digest}, {len(target_bytes)} bytes)")
            return Verification(
                condition_id, ConditionStatus.FAILED,
                f"{target} is {len(target_bytes)} bytes, {origin} is "
                f"{len(source_bytes)}; the contents differ")

        return verify

    @staticmethod
    def file_absent(path: str, condition_id: str) -> Verifier:
        """The path no longer exists."""

        def verify(mission: Mission) -> Verification:
            target = Path(path).expanduser()
            if target.exists():
                return Verification(condition_id, ConditionStatus.FAILED,
                                    f"{target} still exists")
            return Verification(condition_id, ConditionStatus.VERIFIED,
                                f"{target} is gone")

        return verify

    @staticmethod
    def always_unknown(reason: str, condition_id: str) -> Verifier:
        """For a condition this system cannot observe. Never returns verified."""
        return lambda mission: Verification(
            condition_id, ConditionStatus.UNKNOWN, reason)


def _parked_confirmation(detail: str) -> str:
    """The confirmation id recorded in a parked step's detail, if any."""
    import re

    match = re.search(r"confirmation (\S+)", detail or "")
    return match.group(1).rstrip(")").strip() if match else ""


def _intent_refusal(mission: Mission, step, plan_revision: int) -> str:
    """Why the mission's own intent refuses this step, or "" when it allows it.

    A mission with no recorded intent returns "" here: the permission engine
    still gates every step, and this is an additional refusal, never a
    replacement. An intent that exists but will not parse refuses the step --
    an authorization nobody can check is not an authorization.
    """
    raw = str(getattr(mission, "intent", "") or "")
    if not raw:
        return ""
    from ..security.intentshield import IntentScope

    import json

    try:
        scope = IntentScope.from_dict(json.loads(raw))
    except (TypeError, ValueError) as exc:
        return ("the mission's recorded intent could not be read, so no step "
                f"can be checked against it: {exc}")

    decision = scope.check_step(
        step.tool or "", dict(step.params or {}), plan_revision=plan_revision,
        risk=_stepped_risk(step))
    if decision.allowed:
        return ""
    return f"refused by the mission's intent ({decision.violation}): {decision.reason}"

def _stepped_risk(step) -> Optional[int]:
    raw = (getattr(step, "params", None) or {}).get("risk")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return -1

def _verifier_from_spec(spec: str, condition_id: str) -> Optional[Verifier]:
    """Build a verifier from a condition's stored declarative spec.

    The spec is JSON naming one of the observers above and the fields it needs,
    e.g. ``{"kind": "file_contains", "path": "/a", "needle": "x"}``. It is data,
    not code: a mission row can name an observer this build already has, never a
    callable. Anything unparseable or unknown returns None so the condition is
    recorded UNKNOWN rather than silently passing.
    """
    import json

    if not spec:
        return None
    try:
        parsed = json.loads(spec)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None

    kind = str(parsed.get("kind") or "")
    if kind == "file_contains":
        return Verifiers.file_contains(
            str(parsed.get("path") or ""), str(parsed.get("needle") or ""), condition_id)
    if kind == "file_hash":
        return Verifiers.file_hash(
            str(parsed.get("path") or ""), str(parsed.get("sha256") or ""), condition_id)
    if kind == "file_absent":
        return Verifiers.file_absent(str(parsed.get("path") or ""), condition_id)
    if kind == "file_identical":
        return Verifiers.file_identical(
            str(parsed.get("path") or ""), str(parsed.get("source") or ""), condition_id)
    # Effects that are not files -- a page, a command, a process, a port, the
    # frontmost app. These observers read the world and never the executor's
    # message, and an address the egress firewall refuses is UNKNOWN rather than
    # a pass. Resolved by name, so a condition cannot name a callable.
    from .outcome_assurance import KINDS as _ASSURANCE_KINDS
    from .outcome_assurance import verifier_from_spec as _assurance_verifier

    if kind in _ASSURANCE_KINDS:
        return _assurance_verifier(spec, condition_id)
    return None


class MissionRunner:
    """Drives one mission through gating, execution and independent verification."""

    def __init__(self, service: MissionService, *, execute_step=None,
                 permission=None, audit=None, leases=None,
                 confirmations=None) -> None:
        self.service = service
        #: `execute_step(action, ctx)` -> ActionResult-shaped object. Injected so
        #: a test can drive the runner without a live agent registry, and so the
        #: production caller can hand in the orchestrator's own executor.
        self._execute_step = execute_step
        self._permission = permission
        self._audit = audit
        #: A `LeaseService`, when the caller wants per-step authorization spent
        #: against a scoped grant. It is checked *in addition to* the permission
        #: engine, never instead of it.
        self._leases = leases
        #: `(confirmation_id) -> record-or-None`, the permission engine's own
        #: confirmation store. The id on a parked step says what was shown; the
        #: row is what carries whether it is still alive (expiry is the engine's
        #: rule, enforced by its sweeper). Injected for the same reason as the
        #: gate: a runner with no store cannot claim an id is unexpired.
        self._confirmations = confirmations

    # -- public -------------------------------------------------------------
    def checkpoint_snapshot(self, mission_id: str) -> Dict[str, Any]:
        """Structured resumable checkpoint summary for one mission."""
        from .scheduler import ready_steps

        mission = self.service.get(mission_id)
        if mission is None:
            raise ValueError(f"no mission {mission_id!r}")
        done = [s.step_id for s in mission.steps if s.status == "done"]
        failed = [s.step_id for s in mission.steps if s.status == "failed"]
        skipped = [s.step_id for s in mission.steps if s.status == "skipped"]
        pending = [s.step_id for s in mission.steps if s.status not in ("done", "failed", "skipped")]
        next_ready = [s.step_id for s in ready_steps(mission.steps)] if not mission.is_terminal else []
        resumable = MissionState(mission.state) in (
            MissionState.PAUSED, MissionState.BLOCKED, MissionState.RECOVERING,
            MissionState.PLANNED, MissionState.AWAITING_APPROVAL,
        )
        return {
            "mission_id": mission.mission_id,
            "state": mission.state,
            "plan_revision": mission.plan_revision,
            "completed_steps": done,
            "pending_steps": pending,
            "failed_steps": failed,
            "skipped_steps": skipped,
            "next_ready_steps": next_ready,
            "condition_summary": mission.condition_summary(),
            "verdict": mission.verdict(),
            "resumable": resumable,
            "reason": mission.reason,
        }

    async def run(self, mission_id: str, *, verifiers: Optional[Dict[str, Verifier]] = None,
                  actor: str = "mission_runner",
                  approval: Optional[Dict[str, Any]] = None,
                  budget: Optional[MissionBudget] = None) -> Mission:
        """Plan -> gate -> execute -> verify, one step at a time.

        Stops at the first blocked step or failed execution. It does not guess
        its way past a refusal.
        """
        mission = self.service.get(mission_id)
        if mission is None:
            raise ValueError(f"no mission {mission_id!r}")

        verifiers = dict(verifiers or {})
        started_at = time.monotonic()
        steps_executed = 0

        # A finished mission does not run again. Without this the loop below ran
        # any step that was not already done/skipped, so `run()` on a CANCELLED
        # mission dispatched its handler (a real side effect) and only then hit
        # "cancelled -> verifying is not a legal transition" -- the error was
        # raised *after* the damage. Measured: with a mission already cancalled,
        # the executor recorded S1 and the step was rewritten to "done" while the
        # mission stayed cancelled. A terminal state means the person or the
        # system decided this work is over; a later call must not revive it.
        if MissionState(mission.state) in (MissionState.CANCELLED,
                                           MissionState.COMPLETED,
                                           MissionState.FAILED,
                                           MissionState.PARTIALLY_COMPLETED):
            return mission

        if MissionState(mission.state) is MissionState.DRAFT:
            mission = self.service.transition(
                mission_id, MissionState.PLANNED, actor=actor,
                reason="plan reviewed and accepted")

        if MissionState(mission.state) is MissionState.AWAITING_APPROVAL:
            # Resuming from a parked approval is only legal when the caller
            # supplies one. Without it the mission stays parked -- this is the
            # difference between "the person approved" and "the runner decided".
            if not approval or not str(approval.get("confirmation_id") or "").strip():
                return mission

        if MissionState(mission.state) in (MissionState.PLANNED,
                                           MissionState.AWAITING_APPROVAL):
            mission = self.service.transition(
                mission_id, MissionState.RUNNING, actor=actor,
                reason=("approval supplied; continuing"
                        if approval else
                        "no step requires approval before execution"))
        elif MissionState(mission.state) in (MissionState.PAUSED,
                                             MissionState.BLOCKED,
                                             MissionState.RECOVERING):
            # These are work that stopped, not work that finished, and the
            # transition table already allows each of them to resume -- paused
            # -> running, blocked -> running, recovering -> running -- for
            # exactly this. `run()` simply never used those edges, so a mission
            # resumed from any of them ran its steps and then died on the final
            # move to VERIFYING with "paused -> awaiting_approval is not a legal
            # transition": the work had already happened and the ledger said the
            # run was illegal. Measured 2026-11-24 while wiring project
            # continuation, whose RESUMABLE set names all three.
            #
            # A BLOCKED mission that is being resumed for a reason other than an
            # approval is a person saying "try again", which is the same
            # precondition-changed case the table's blocked -> running edge is
            # for. Nothing here widens authority: every step below still goes
            # through the gate.
            mission = self.service.transition(
                mission_id, MissionState.RUNNING, actor=actor,
                reason="resuming interrupted work")

        # A step that already finished is not repeated: resuming a mission must
        # not re-run a side effect that already happened.
        revision = mission.plan_revision

        for step in mission.steps:
            if step.status in ("done", "skipped"):
                continue

            if budget is not None:
                cap_reason = budget.exceeded_reason(
                    steps_run=steps_executed,
                    waves_run=steps_executed,
                    elapsed_s=time.monotonic() - started_at,
                )
                if cap_reason:
                    return self.service.transition(
                        mission_id, MissionState.PAUSED, actor=actor,
                        reason=f"mission paused at budget checkpoint: {cap_reason}")

            # A step that already finished is not repeated: resuming a mission must
            # not re-run a side effect that already happened. The `done`/`skipped`
            # check above catches the step itself; this catches a *different* step
            # that names the same effect through an idempotency key. Without it a
            # plan whose two steps share a key wrote the file twice (measured:
            # executed == ['S1','S2'] for one logical write).
            if _already_applied(self.service.get(mission_id) or mission, step):
                self.service.mark_step(
                    mission_id, step.step_id, status="skipped",
                    detail=_detail_with_outcome(
                        StepOutcomeKind.SKIPPED,
                        f"not re-applied: idempotency key "
                        f"{step.idempotency_key!r} was already applied by a "
                        f"finished step"), actor=actor)
                continue

            # The guard above only covers a mission that was *already* terminal
            # when this call started. A cancel that lands while the loop is
            # between steps -- the ordinary case for a person pressing Stop --
            # is a separate decision, and `mission.steps` is a snapshot taken
            # before it. Re-read the mission before each step so a cancel
            # arriving mid-run stops the steps that have not started yet.
            #
            # Without this, a cancelled mission executed every remaining step
            # and only then raised "cancelled -> verifying is not a legal
            # transition" -- that is, the error came after the side effects.
            # Measured: cancel during S1 left executed=['S1','S2'] and both
            # steps rewritten to "done" while the mission stayed cancelled.
            current = self.service.get(mission_id)
            if current is not None and MissionState(current.state) in (
                    MissionState.CANCELLED, MissionState.COMPLETED,
                    MissionState.FAILED, MissionState.PARTIALLY_COMPLETED):
                if MissionState(current.state) is MissionState.CANCELLED:
                    _annotate_unstarted_as_cancelled(
                        self.service, mission_id, actor=actor)
                    current = self.service.get(mission_id)
                return current

            # The intent recorded for the original request is a second,
            # independent refusal beside the permission engine: the engine asks
            # "may this tool be used at all", the intent asks "was this what
            # the person asked for". A plan revision is checked against the
            # revision it belongs to, so a steered plan cannot reuse the old
            # approval. Both must pass.
            intent_refusal = _intent_refusal(mission, step, revision)
            if intent_refusal:
                self.service.mark_step(
                    mission_id, step.step_id, status="failed",
                    detail=_detail_with_outcome(
                        StepOutcomeKind.REFUSED, f"not executed: {intent_refusal}"),
                    actor=actor)
                self._record_refusal(mission, step, "intent", intent_refusal)
                return self.service.transition(
                    mission_id, MissionState.BLOCKED, actor=actor,
                    reason=(f"step {step.step_id} was refused "
                            f"(refused-before-execution): {intent_refusal}"))

            gate = self._gate(step, mission)
            if gate is not None and not gate.get("allowed", False):
                reason = str(gate.get("reason") or "refused by policy")

                # A CONFIRM matched by an approval the caller supplied is the
                # person answering. The confirmation id must match the one the
                # gate issued for this step: an approval for something else is
                # not an approval for this.
                # `PermissionEngine.evaluate` mints a fresh confirmation id on
                # every call, so comparing against the one it just returned can
                # never match a stored approval -- a parked run would re-park
                # forever. The id that matters is the one recorded when the run
                # was parked; that is what a person was shown and approved.
                parked_conf = str(getattr(step, "detail", "") or "")
                parked_conf = _parked_confirmation(parked_conf)
                offered = str((approval or {}).get("confirmation_id") or "").strip()

                approved_here = (
                    str(gate.get("decision") or "").upper() == "CONFIRM"
                    and offered
                    and (offered == parked_conf or
                         (not parked_conf and
                          offered == str(gate.get("confirmation_id") or "").strip())))

                # Matching the recorded id is not enough: the engine's own
                # record of that id decides whether the answer is still alive.
                # Checked only for an id that already matched, so a wrong
                # credential keeps the refusal it had (and, critically, does not
                # rotate the live one -- see the park branch below).
                expiry_refusal = self._approval_expiry(offered) if approved_here else ""
                if expiry_refusal:
                    approved_here = False

                if approved_here:
                    self.service.mark_step(
                        mission_id, step.step_id, status="pending",
                        detail=f"approved ({gate.get('confirmation_id')}); running",
                        actor=actor)
                elif expiry_refusal:
                    # The id was the right one and is now dead. Parking on it
                    # would wait forever on an answer that can never be given;
                    # parking with the fresh id the gate minted for THIS run
                    # would put a working credential in the response to a
                    # refused one -- the rotation pattern an earlier fix
                    # forbids. So the stale id is cleared, the refusal is
                    # recorded, and the mission BLOCKS: recovering it is a
                    # deliberate act (`BLOCKED -> PLANNED|RUNNING`), and the
                    # next run is a fresh ask that mints a fresh id.
                    self.service.mark_step(
                        mission_id, step.step_id, status="pending",
                        detail=("no live approval: the parked answer expired "
                                "before the step was used"),
                        actor=actor)
                    self._record_refusal(mission, step, "expired_approval",
                                         expiry_refusal)
                    return self.service.transition(
                        mission_id, MissionState.BLOCKED, actor=actor,
                        reason=f"step {step.step_id} could not resume: "
                               f"{expiry_refusal}")
                else:
                    # CONFIRM is neither a refusal nor a permission: the engine
                    # is asking a person. Park in AWAITING_APPROVAL with the
                    # confirmation id, so resuming is explicit and checkable. A
                    # mission parked here stays parked across a restart.
                    if str(gate.get("decision") or "").upper() == "CONFIRM":
                        # An already-parked step keeps the id it was parked with.
                        # That id is what a person was shown; re-issuing one here
                        # meant a run carrying a WRONG approval did not simply
                        # fail -- it rotated the valid id, invalidating the
                        # operator's approval and putting a fresh working id in
                        # the response for the caller to try again with. Measured:
                        # park (CONF-a) -> run with "deadbeef" -> response leaks
                        # CONF-b -> run with CONF-b executes the write. A refused
                        # credential must not be exchangeable for a usable one.
                        confirmation = (parked_conf
                                        or str(gate.get("confirmation_id") or "").strip())
                        # A run that is not allowed to park must not touch the
                        # step at all. `mark_step` re-reads the mission and
                        # persists the steps from that fresh copy, so mutating
                        # first and transitioning second made a refused /run
                        # rewrite the step while the mission stayed put --
                        # measured: a /run on a mission whose step was DENIED
                        # returned 404 ("blocked -> awaiting_approval") but had
                        # already replaced "denied by the operator" with a fresh
                        # "awaiting approval", making the denied step approvable
                        # again. A request that changes nothing must change
                        # nothing, including the record of a refusal.
                        if MissionState(mission.state) not in (
                                MissionState.PLANNED,
                                MissionState.RUNNING,
                                MissionState.AWAITING_APPROVAL):
                            # Not a state a park can come from. Refuse loudly and
                            # leave everything alone -- the caller gets the same
                            # error the illegal transition would have raised,
                            # without the step having been rewritten first.
                            raise MissionTransitionError(
                                f"{mission.state} -> awaiting_approval is not a "
                                f"legal transition (from {mission.state} the "
                                f"legal targets are: "
                                f"{', '.join(sorted(s.value for s in TRANSITIONS.get(MissionState(mission.state), frozenset()))) or 'none'})")
                        # A step an operator DENIED must not be re-parked.
                        # BLOCKED->RUNNING is legal on purpose (a precondition may
                        # later become true), so a recovery can legitimately reach
                        # this point -- but re-parking would rewrite "denied by the
                        # operator" into "awaiting approval" and mint a fresh
                        # working confirmation, which is a refused credential
                        # exchanged for a usable one. Measured live before this
                        # guard: park -> decide deny -> transition running -> run
                        # left the denial absent from the mission and the new id
                        # spendable, executing the action the operator refused.
                        # A denial is a decision, not a state to be cleared by
                        # retrying.
                        denied = (str(getattr(step, "status", "") or "") == "failed"
                                  and "denied by the operator"
                                  in str(getattr(step, "detail", "") or "").lower())
                        if denied:
                            # Stop here with the mission untouched. Raising would
                            # turn the refusal into a 404 with no body, so a
                            # caller could not read the record it was refused
                            # against -- and the denial, which is the thing worth
                            # preserving, would not be in the response. The step
                            # stays `failed` with its detail intact, and no
                            # confirmation is minted.
                            return self.service.transition(
                                mission_id, MissionState.BLOCKED, actor=actor,
                                reason=(f"step {step.step_id} was denied by the "
                                        "operator; a denial is not cleared by "
                                        "running the mission again"))
                        self.service.mark_step(
                            mission_id, step.step_id, status="pending",
                            detail=f"awaiting approval: {reason}; "
                                   f"confirmation {confirmation or 'unspecified'}",
                            actor=actor)
                        return self.service.transition(
                            mission_id, MissionState.AWAITING_APPROVAL, actor=actor,
                            reason=(f"step {step.step_id} needs approval "
                                    f"({reason}); confirmation "
                                    f"{confirmation or 'unspecified'}"))

                    self.service.mark_step(
                        mission_id, step.step_id, status="failed",
                        detail=_detail_with_outcome(
                            StepOutcomeKind.REFUSED, f"not executed: {reason}"),
                        actor=actor)
                    self._record_refusal(mission, step, "permission", reason)
                    return self.service.transition(
                        mission_id, MissionState.BLOCKED, actor=actor,
                        reason=(f"step {step.step_id} was refused "
                                f"(refused-before-execution): {reason}"))

            # A lease, when the caller supplied one for this step, is spent *immediately
            # before* the step runs and *after* it passed the permission engine.
            # Both checks are required: the engine says the tool is allowed at
            # all, the lease says this mission may use it on this resource now.
            # A revoked, expired or out-of-scope lease stops the step here.
            lease_refusal = self._spend_lease(step, mission, approval)
            if lease_refusal is not None:
                self.service.mark_step(
                    mission_id, step.step_id, status="failed",
                    detail=_detail_with_outcome(
                        StepOutcomeKind.REFUSED, f"not executed: {lease_refusal}"),
                    actor=actor)
                return self.service.transition(
                    mission_id, MissionState.BLOCKED, actor=actor,
                    reason=(f"step {step.step_id} was refused "
                            f"(refused-before-execution): {lease_refusal}"))

            mission = self.service.mark_step(mission_id, step.step_id,
                                             status="running", actor=actor)
            outcome = await self._run_one(step, mission)
            kind = (StepOutcomeKind.SUCCEEDED if outcome.ok else
                    StepOutcomeKind.NOT_ATTACHED if not outcome.ran else
                    StepOutcomeKind.FAILED)
            steps_executed += 1
            mission = self.service.mark_step(
                mission_id, step.step_id,
                status="done" if outcome.ok else "failed",
                detail=_detail_with_outcome(kind, outcome.detail), actor=actor)

            if not outcome.ok:
                return self.service.transition(
                    mission_id, MissionState.FAILED, actor=actor,
                    reason=(f"step {step.step_id} failed ({kind}): "
                            f"{outcome.detail}"))

        # Deterministic settle: a cancel that landed during the last step leaves
        # the mission terminal, and pushing it to VERIFYING would raise on an
        # illegal transition. Re-read and return the terminal record instead, so
        # no work remains and the mission is never left in `running`.
        current = self.service.get(mission_id)
        if current is not None and MissionState(current.state) in _TERMINAL_STATES:
            return current

        # Every step has run. Now the part that decides whether it worked.
        mission = self.service.transition(
            mission_id, MissionState.VERIFYING, actor=actor,
            reason="all steps executed; verifying the acceptance conditions")

        mission = self._verify_all(mission, verifiers, actor=actor)

        verdict = mission.verdict()
        if verdict == "verified":
            return self.service.transition(
                mission_id, MissionState.COMPLETED, actor=actor,
                reason=("every acceptance condition was independently verified "
                        "(outcome: succeeded)"))
        if verdict == "unknown":
            return self.service.transition(
                mission_id, MissionState.PARTIALLY_COMPLETED, actor=actor,
                reason=("steps ran, but the outcome could not be confirmed: no "
                        "condition could be independently verified "
                        "(outcome: executed-but-unverifiable)"))
        return self.service.transition(
            mission_id, MissionState.PARTIALLY_COMPLETED, actor=actor,
            reason=f"steps ran, but the outcome is {verdict}: "
                   "see the unverified conditions (outcome: partial)")

    # -- internals ----------------------------------------------------------
    def _gate(self, step, mission: Mission) -> Optional[Dict[str, Any]]:
        """Ask the real permission engine about one step.

        A mission's scope narrows permission; it never widens it. The engine
        decides, and this method only relays.
        """
        if self._permission is None:
            # No gate supplied is not "allowed". Running ungated would be a
            # capability the rest of the system does not grant.
            return {"allowed": False,
                    "reason": "no permission engine is attached to this runner"}
        return self._permission(step, mission)

    async def run_parallel(self, mission_id: str, *,
                           verifiers: Optional[Dict[str, Verifier]] = None,
                           actor: str = "mission_runner",
                           approval: Optional[Dict[str, Any]] = None,
                           max_concurrent: int = 4,
                           step_timeout: Optional[float] = None,
                           budget: Optional[MissionBudget] = None) -> Mission:
        """Run eligible steps concurrently, honouring dependencies and resources.

        The difference from `run` is ordering, not authority: every step still
        passes the permission engine and spends its lease, and any refusal
        stops the mission exactly as it does in the sequential path. What can
        happen at the same time is decided by `scheduler.ready_steps`, which
        refuses to run two steps that name the same file.

        Concurrency is bounded by `max_concurrent` so a mission with many
        independent writes cannot open an unbounded number of them.

        ``step_timeout`` (seconds) bounds how long any single step may run
        before the runner stops waiting. It is *cooperative*: a tool that cannot
        be interrupted is cancelled at the ``asyncio`` level and may still be
        finishing its write in the background -- so a timed-out step's record
        says the runner stopped waiting, not that the effect was undone. When
        the bound is ``None`` a step runs to completion, as before.
        """
        mission = self.service.get(mission_id)
        if mission is None:
            raise ValueError(f"no mission {mission_id!r}")
        verifiers = dict(verifiers or {})

        if MissionState(mission.state) in _TERMINAL_STATES:
            return mission

        if MissionState(mission.state) is MissionState.DRAFT:
            mission = self.service.transition(mission_id, MissionState.PLANNED,
                                              actor=actor, reason="plan accepted")
        if MissionState(mission.state) is MissionState.AWAITING_APPROVAL:
            if not approval or not str(approval.get("confirmation_id") or "").strip():
                return mission
        if MissionState(mission.state) in (MissionState.PLANNED,
                                           MissionState.AWAITING_APPROVAL):
            mission = self.service.transition(
                mission_id, MissionState.RUNNING, actor=actor,
                reason="eligible steps may run concurrently")
        elif MissionState(mission.state) in (MissionState.PAUSED,
                                             MissionState.BLOCKED,
                                             MissionState.RECOVERING):
            mission = self.service.transition(
                mission_id, MissionState.RUNNING, actor=actor,
                reason="resuming concurrent mission from checkpoint")

        from .scheduler import _FINISHED, ready_steps

        semaphore = asyncio.Semaphore(max(1, int(max_concurrent)))
        started_at = time.monotonic()
        waves_executed = 0
        steps_executed = 0

        async def run_one(step):
            async with semaphore:
                # Mark this step as part of a concurrent run so a never-suspending
                # executor may go to a worker thread. A context variable (not a
                # shared attribute) means each step's own task carries it, so one
                # step finishing can never reset it for a sibling still queued.
                token = _PARALLEL_DISPATCH.set(True)
                try:
                    return await self._run_step_guarded(
                        step, mission, approval, actor, step_timeout)
                finally:
                    _PARALLEL_DISPATCH.reset(token)

        # A batch is one wave of eligible steps. Each wave waits for the whole
        # wave to finish before the next is chosen, which is what keeps the
        # resource reservations `ready_steps` made valid for the wave. (Waiting
        # for the whole wave also means a step never starts before a sibling it
        # does not depend on; per-dependency barriers are re-checked at the top
        # of each wave, so a dependent step begins only once its own
        # `depends_on` all read as finished in the freshly-fetched mission.)
        while True:
            current = self.service.get(mission_id)
            if current is None or MissionState(current.state) is not MissionState.RUNNING:
                # A cancel (or any terminal move) that landed between waves ends
                # the run here, before another step starts.
                return self._settle_terminal(current, actor=actor)
            batch = ready_steps(current.steps)
            if not batch:
                # Nothing is eligible. If a step is still pending, nothing will
                # ever make it eligible -- its dependency names a step that does
                # not exist, or the graph has a cycle -- so the run must stop
                # here rather than fall through to verification.
                #
                # Measured before this guard: a single pending step depending on
                # a non-existent id made the wave loop break, the conditions then
                # verified (they did not depend on that step), and the mission
                # settled COMPLETED/verified with its only step still "pending"
                # and its handler never called. A mission claiming full success
                # for work that never ran is the worst shape this can take.
                #
                # It is a planning failure, not a policy refusal, so the mission
                # settles FAILED with the reason naming the stranded step, and
                # the step stays "pending" -- which is the truth: it never ran.
                stranded = [s.step_id for s in current.steps
                            if str(getattr(s, "status", "")) not in _FINISHED]
                if stranded:
                    return self.service.transition(
                        mission_id, MissionState.FAILED, actor=actor,
                        reason=(f"step(s) {', '.join(stranded)} could never become "
                                "eligible: a dependency is missing or the "
                                "dependency graph has a cycle"))

                # Everything finished: a cancel that landed on the *last* step
                # leaves the mission terminal, and verifying it would raise on an
                # illegal transition. Re-read and return the terminal record so
                # the mission is never pushed forward from `cancelled`.
                latest = self.service.get(mission_id)
                if latest is None or MissionState(latest.state) in _TERMINAL_STATES:
                    return self._settle_terminal(latest, actor=actor)
                break

            if budget is not None:
                cap_reason = budget.exceeded_reason(
                    steps_run=steps_executed,
                    waves_run=waves_executed,
                    elapsed_s=time.monotonic() - started_at,
                )
                if cap_reason:
                    return self.service.transition(
                        mission_id, MissionState.PAUSED, actor=actor,
                        reason=f"mission paused at budget checkpoint: {cap_reason}")
                if budget.max_steps is not None:
                    remaining = max(0, int(budget.max_steps) - steps_executed)
                    if remaining < len(batch):
                        batch = batch[:remaining]

            # `return_exceptions=True` so one step's guard raising (a defect in
            # the gate or the executor, or the step task itself being cancelled)
            # cannot abort the siblings mid-write while the mission is left in
            # `running`. Each result is inspected below; an exception is treated
            # as that step failing, which settles the mission FAILED rather than
            # leaving a row nothing will ever move again.
            outcomes = await asyncio.gather(
                *[run_one(step) for step in batch], return_exceptions=True)
            waves_executed += 1
            steps_executed += len(batch)

            # A cancel that arrives during the wave is the settle point. The
            # order here matters: a slow step's own success record lands in the
            # same `gather` window a cancel can land in, so we must (a) return
            # early when the mission is already terminal (a queued step's
            # `_SKIP_ALREADY_TERMINAL` carries no verdict), and (b) only settle
            # this wave when *every* step produced a verdict. If a step was
            # skipped-because-terminal or was cancelled mid-flight, the record is
            # still being written by that step's own guard -- settling now would
            # race it and could stamp FAILED/BLOCKED over the record of a step
            # that truly ran. So re-read and give the in-flight guards one more
            # chance to record before deciding.
            latest = self.service.get(mission_id)
            if latest is None or MissionState(latest.state) in _TERMINAL_STATES:
                return self._settle_terminal(latest, actor=actor)

            unsettled = [o for o in outcomes
                         if o is _SKIP_ALREADY_TERMINAL
                         or isinstance(o, BaseException)]
            if unsettled:
                # A step was cancelled by the guard because the mission stopped,
                # or a task raised; either way the mission is mid-settle. Re-read
                # once more: a guard that ran to completion will have recorded
                # its step, and the loop can then make a clean decision.
                latest = self.service.get(mission_id)
                if latest is None or MissionState(latest.state) in _TERMINAL_STATES:
                    return self._settle_terminal(latest, actor=actor)
                # Not terminal but a step reported no verdict: this is a defect
                # (a guard that escaped), so fail closed rather than fall through
                # to verification with an unknown step.
                for step, outcome in zip(batch, outcomes):
                    if isinstance(outcome, BaseException):
                        return self.service.transition(
                            mission_id, MissionState.FAILED, actor=actor,
                            reason=(f"step {step.step_id} could not be run "
                                    f"(gate-exception): the runner raised "
                                    f"{type(outcome).__name__}: {outcome}"))

            # Prefer the most specific verdict from the wave: a refusal (policy /
            # lease) BLOCKS, a failure FAILS. Declaration order decides among the
            # same kind, so the report names the first step that went wrong.
            blocked = None
            failed = None
            for step, outcome in zip(batch, outcomes):
                if isinstance(outcome, BaseException):
                    continue
                if outcome is _SKIP_ALREADY_TERMINAL:
                    continue
                if outcome.kind == "refused" and \
                        outcome.outcome != StepOutcomeKind.GATE_EXCEPTION:
                    blocked = blocked or outcome
                elif outcome.kind == "failed" or \
                        outcome.outcome == StepOutcomeKind.GATE_EXCEPTION:
                    # A gate exception is a defect, not a policy decision: it
                    # fails closed into FAILED rather than BLOCKED.
                    failed = failed or outcome

            if blocked is not None:
                return self.service.transition(
                    mission_id, MissionState.BLOCKED, actor=actor,
                    reason=(f"step {blocked.step.step_id} was refused "
                            f"({blocked.outcome or StepOutcomeKind.REFUSED}): "
                            f"{blocked.detail}"))
            if failed is not None:
                return self.service.transition(
                    mission_id, MissionState.FAILED, actor=actor,
                    reason=(f"step {failed.step.step_id} failed "
                            f"({failed.outcome or StepOutcomeKind.FAILED}): "
                            f"{failed.detail}"))

        mission = self.service.transition(
            mission_id, MissionState.VERIFYING, actor=actor,
            reason="every eligible step ran; verifying the acceptance conditions")
        mission = self._verify_all(mission, verifiers, actor=actor)
        verdict = mission.verdict()
        if verdict == "verified":
            return self.service.transition(
                mission_id, MissionState.COMPLETED, actor=actor,
                reason=("every acceptance condition was independently verified "
                        "(outcome: succeeded)"))
        if verdict == "unknown":
            return self.service.transition(
                mission_id, MissionState.PARTIALLY_COMPLETED, actor=actor,
                reason=("steps ran, but the outcome could not be confirmed: no "
                        "condition could be independently verified "
                        "(outcome: executed-but-unverifiable)"))
        return self.service.transition(
            mission_id, MissionState.PARTIALLY_COMPLETED, actor=actor,
            reason=f"steps ran, but the outcome is {verdict}")

    async def _run_step_guarded(self, step, mission: Mission,
                                approval: Optional[Dict[str, Any]],
                                actor: str, step_timeout: Optional[float] = None):
        """Gate, lease, execute and record one step, concurrently-safe.

        Returns a ``_GuardedOutcome`` (``ok`` / ``failed`` / ``refused``) whose
        ``outcome`` names the precise ending, or ``_SKIP_ALREADY_TERMINAL`` when
        the mission stopped being ``running`` (a cancel landed) -- in which case
        the record is owned by the settling caller, not this step.

        Every await here is a point a cancel can land. The mission state is
        re-checked *before the step starts* (closing the window between wave
        selection and this call), *after the gate* (which may park/await) and
        *after the step runs*. If a cancel lands while the step is in flight the
        step is recorded with its **true** outcome (``succeeded`` /
        ``executed-and-failed``, plus a note that the mission was cancelled
        afterwards) -- it did run, and the record must not claim otherwise. A
        step this guard never started returns ``_SKIP_ALREADY_TERMINAL`` with no
        record; the settling caller then marks it ``cancelled-before-execution``.
        """
        # Re-check before doing anything: a cancel that landed between waves must
        # stop this step from even being gated (the gate can have side effects,
        # such as minting a confirmation).
        if self._stopped(mission.mission_id):
            return _SKIP_ALREADY_TERMINAL

        # A step whose idempotency key was already applied by a finished step
        # must not repeat the side effect. Recorded ``skipped`` so the receipt
        # says why it did not run, rather than leaving it pending forever. The
        # check uses a freshly-read mission: the snapshot the wave passed in was
        # taken before this step's sibling finished, so its statuses are stale.
        fresh = self.service.get(mission.mission_id) or mission
        if _already_applied(fresh, step):
            self.service.mark_step(
                mission.mission_id, step.step_id, status="skipped",
                detail=_detail_with_outcome(
                    StepOutcomeKind.SKIPPED,
                    f"not re-applied: idempotency key "
                    f"{step.idempotency_key!r} was already applied by a "
                    f"finished step"), actor=actor)
            return _GuardedOutcome(step, "ok", "already applied",
                                   StepOutcomeKind.SKIPPED)

        try:
            gate = self._gate(step, mission)
        except Exception as exc:
            # A gate that raises is a defect, not a policy decision. Record it as
            # a gate-exception and let the wave settle FAILED rather than
            # leaving the mission running.
            detail = f"not executed: the gate raised: {exc}"
            self.service.mark_step(
                mission.mission_id, step.step_id, status="failed",
                detail=_detail_with_outcome(StepOutcomeKind.GATE_EXCEPTION, detail),
                actor=actor)
            return _GuardedOutcome(
                step, "refused",
                f"the permission check raised {type(exc).__name__}: {exc}",
                StepOutcomeKind.GATE_EXCEPTION)

        if gate is not None and not gate.get("allowed", False):
            reason = str(gate.get("reason") or "refused by policy")

            # The person answering a parked step is not a refusal.
            #
            # This path refused every CONFIRM unconditionally. The sequential
            # `run()` has always matched an approval against the confirmation id
            # recorded when the step parked, and then asked the engine whether
            # that answer is still alive; `run_parallel` never did, so a step a
            # person had approved re-parked on every concurrent run and could
            # never execute (measured 2026-11-24). Ordering was supposed to be
            # the only difference between the two paths, and this made it an
            # authority difference as well.
            #
            # The engine keeps the authority: the id must be the one this step
            # parked with (or, when nothing was recorded, the one the gate just
            # minted), and `_approval_expiry` decides whether that answer is
            # still live. A pending, denied, expired or foreign id changes
            # nothing here.
            approved_here = False
            if str(gate.get("decision") or "").upper() == "CONFIRM":
                parked_conf = _parked_confirmation(
                    str(getattr(step, "detail", "") or ""))
                offered = str((approval or {}).get("confirmation_id") or "").strip()
                approved_here = bool(
                    offered
                    and (offered == parked_conf
                         or (not parked_conf
                             and offered == str(gate.get("confirmation_id") or "").strip())))
                if approved_here and self._approval_expiry(offered):
                    approved_here = False

            if approved_here:
                self.service.mark_step(
                    mission.mission_id, step.step_id, status="pending",
                    detail=f"approved ({gate.get('confirmation_id')}); running",
                    actor=actor)
            else:
                self.service.mark_step(
                    mission.mission_id, step.step_id, status="failed",
                    detail=_detail_with_outcome(
                        StepOutcomeKind.REFUSED, f"not executed: {reason}"),
                    actor=actor)
                return _GuardedOutcome(step, "refused", reason, StepOutcomeKind.REFUSED)

        refusal = self._spend_lease(step, mission, approval)
        if refusal is not None:
            self.service.mark_step(
                mission.mission_id, step.step_id, status="failed",
                detail=_detail_with_outcome(
                    StepOutcomeKind.REFUSED, f"not executed: {refusal}"),
                actor=actor)
            return _GuardedOutcome(step, "refused", refusal, StepOutcomeKind.REFUSED)

        # The gate may have awaited; a cancel could have arrived while it did.
        if self._stopped(mission.mission_id):
            return _SKIP_ALREADY_TERMINAL

        self.service.mark_step(mission.mission_id, step.step_id,
                               status="running", actor=actor)
        timed_out = False
        if step_timeout is not None and step_timeout > 0:
            try:
                outcome = await asyncio.wait_for(
                    self._run_one(step, mission), timeout=float(step_timeout))
            except asyncio.TimeoutError:
                timed_out = True
                outcome = StepOutcome(
                    step.step_id, ran=True, ok=False,
                    detail=(f"the step did not finish within {step_timeout}s; the "
                            "runner stopped waiting, but a step that cannot be "
                            "interrupted may still be finishing in the background"))
        else:
            outcome = await self._run_one(step, mission)

        # A cancel that landed mid-step: the step still ran, so its ``outcome.ok``
        # decides the recorded verdict. A step that *succeeded* keeps
        # ``succeeded`` as its outcome and gains a note that the mission was
        # stopped afterwards; a step that failed keeps ``executed-and-failed``.
        # Either way the label is the step's *true* outcome -- we do not claim it
        # was undone, and we do not relabel a success as a cancellation (which
        # would hide that its effect is on disk).
        cancelled_midstep = self._stopped(mission.mission_id)

        if timed_out:
            kind = StepOutcomeKind.TIMEOUT
            detail = outcome.detail
        elif outcome.ok:
            kind = StepOutcomeKind.SUCCEEDED
            detail = outcome.detail
        elif not outcome.ran:
            kind = StepOutcomeKind.NOT_ATTACHED
            detail = outcome.detail
        else:
            kind = StepOutcomeKind.FAILED
            detail = outcome.detail

        if cancelled_midstep:
            detail = (f"{detail}; the mission was cancelled after this step "
                      "finished -- its effect, if any, is not undone")

        self.service.mark_step(
            mission.mission_id, step.step_id,
            status="done" if outcome.ok else "failed",
            detail=_detail_with_outcome(kind, detail), actor=actor)

        # When the mission was stopped mid-step the wave loop re-reads and
        # returns the terminal record. This step's own verdict must not then be
        # used to *transition* a mission that is already cancelled/failed, so
        # report it as skip-for-settling even though its outcome was recorded.
        if cancelled_midstep:
            return _SKIP_ALREADY_TERMINAL

        return _GuardedOutcome(step, "ok" if outcome.ok else "failed",
                               outcome.detail, kind)

    def _stopped(self, mission_id: str) -> bool:
        """Whether the mission has left ``running`` (cancelled or otherwise finished)."""
        current = self.service.get(mission_id)
        return current is None or current.state != MissionState.RUNNING.value

    def _settle_terminal(self, mission: Optional[Mission], *, actor: str) -> Optional[Mission]:
        """Return a terminal mission, marking never-started steps on a cancel.

        A cancel can leave steps ``pending`` forever; this turns each into a
        ``skipped`` step tagged ``cancelled-before-execution`` so the receipt says
        why it did not run. Steps that already ran keep their own outcome.
        """
        if mission is None:
            return None
        if MissionState(mission.state) is MissionState.CANCELLED:
            _annotate_unstarted_as_cancelled(self.service, mission.mission_id,
                                             actor=actor)
            return self.service.get(mission.mission_id) or mission
        return mission

    def _approval_expiry(self, confirmation_id: str) -> str:
        """Why the approval named by ``confirmation_id`` is no longer alive, or "".

        The id recorded on a parked step is a *copy* of what the person was
        shown. The confirmation row is the engine's own record of whether that
        answer is still usable, and the engine's expiry sweeper moves it to
        ``expired`` once ``confirm_timeout`` passes -- the rule that keeps an
        unanswered request from becoming a standing authorization. The mission
        path compared the id and never read the row, so an answer the engine had
        itself expired still resumed and executed the step (measured
        2026-11-20). This consults the row before the id is honoured.

        A missing store is not a refusal: the tests that drive the runner with a
        stand-in gate have no policy database, and inventing an expiry rule they
        cannot see would be worse than not having one. A store that is attached
        but has no row for the id refuses -- an approval this runner cannot
        corroborate is not one it may spend.
        """
        if self._confirmations is None or not confirmation_id:
            return ""
        try:
            record = self._confirmations(confirmation_id)
        except Exception as exc:      # a store that cannot answer is not a pass
            return (f"the approval {confirmation_id} could not be checked "
                    f"against the confirmation store: {exc}")
        if record is None:
            return (f"the approval {confirmation_id} is not a confirmation this "
                    "engine issued, so it cannot authorize the step")
        state = str(record.get("state") or "").lower()
        if state == "expired":
            return (f"the approval {confirmation_id} has expired; the person was "
                    "asked too long ago and the answer no longer authorizes the step")
        if state and state != "pending":
            # `approved` is the ordinary value once the engine's own resolver
            # has marked it; `denied` means the operator answered no.
            return (f"the approval {confirmation_id} was {state}, not pending, "
                    "so it cannot resume this step")
        return ""

    def _spend_lease(self, step, mission: Mission,
                     approval: Optional[Dict[str, Any]]) -> Optional[str]:
        """Spend this step's lease, returning a refusal reason or None.

        `approval` names the lease to spend (`{"lease_id": ...}`), so the
        authorization a person granted is the one actually used. A runner with a
        lease service but no lease for the step refuses: an unleased step under a
        lease-enforcing runner has no authorization to point at.
        """
        if self._leases is None:
            return None

        lease_id = str((approval or {}).get("lease_id") or "").strip()
        if not lease_id:
            return ("this mission is running under lease enforcement, and this "
                    "step has no lease to spend")

        resource = str((step.params or {}).get("path") or "")
        try:
            self._leases.consume(
                lease_id,
                capability=step.tool or "",
                resource=resource,
                plan_revision=mission.plan_revision,
                session_id=str((approval or {}).get("session_id") or ""),
            )
        except Exception as exc:      # LeaseRefusal and anything it wraps
            return f"the lease does not authorize this step: {exc}"
        return None

    async def _run_one(self, step, mission: Mission) -> StepOutcome:
        if self._execute_step is None:
            return StepOutcome(step.step_id, ran=False, ok=False,
                               detail="no step executor is attached to this runner")
        try:
            result = self._dispatch_executor(step, mission)
            if hasattr(result, "__await__"):
                result = await result
        except Exception as exc:  # a tool raising is a failed step, not a crash
            return StepOutcome(step.step_id, ran=True, ok=False,
                               detail=f"the tool raised: {exc}")

        ok = bool(getattr(result, "ok", False))
        detail = str(getattr(result, "message", "") or "")
        if not detail:
            # `ActionResult` puts the reason in `error` when it fails and in
            # `output`/`message` when it succeeds. Reading only `message` made a
            # real failure report the word "failed" and nothing else -- the
            # person is owed the tool's own reason.
            detail = str(getattr(result, "error", "") or "")
        if not detail:
            output = getattr(result, "output", None)
            if isinstance(output, dict) and output:
                detail = str(output)[:300]
        return StepOutcome(step.step_id, ran=True, ok=ok, detail=detail or
                           ("succeeded" if ok else "failed"))

    def _dispatch_executor(self, step, mission: Mission):
        """Call the step executor, off the loop when it cannot suspend.

        ``run_parallel`` overlaps *awaits* on one loop. It did not overlap a
        synchronous/never-suspending executor: two such steps ran one after the
        other, the second starting as the first ended (measured before the fix).
        When ``_PARALLEL_DISPATCH`` is set (only inside a ``run_parallel`` wave)
        and the executor is a coroutine that cannot yield to the loop, it is run
        on a worker thread via ``asyncio.to_thread``. The runner already bounds
        in-flight steps by ``max_concurrent`` through its semaphore, so at most
        that many threads are in use; the bound is the runner's.

        A suspending executor stays on the loop -- awaiting it already lets other
        steps run, and loop-bound objects must stay where they were made. The
        synchronous ``run`` never sets the variable, so it keeps its inline
        semantics.
        """
        if _PARALLEL_DISPATCH.get() and _never_suspends(self._execute_step):
            return asyncio.to_thread(_drive, self._execute_step(step, mission))
        return self._execute_step(step, mission)

    def _verify_all(self, mission: Mission, verifiers: Dict[str, Verifier],
                    *, actor: str, request_id: str = "") -> Mission:
        """Run each condition's independent observer and record what it found.

        A caller-supplied verifier wins. When none is supplied, the condition's
        own declarative spec is used -- a mission created from a recorded
        demonstration carries the check it was recorded with, so verification
        does not depend on the caller remembering to pass it again. A condition
        with neither stays UNKNOWN, which is what it is: nobody looked.
        """
        for condition in mission.conditions:
            verifier = verifiers.get(condition.condition_id)
            if verifier is None:
                verifier = _verifier_from_spec(condition.verifier,
                                               condition.condition_id)
            if verifier is None:
                # No verifier is not a pass. The condition stays UNKNOWN, which
                # is exactly what it is: nobody looked.
                result = Verification(
                    condition.condition_id, ConditionStatus.UNKNOWN,
                    "no independent verifier was supplied for this condition")
            else:
                try:
                    result = verifier(mission)
                except Exception as exc:
                    result = Verification(
                        condition.condition_id, ConditionStatus.UNKNOWN,
                        f"the verifier raised: {exc}")

            evidence_id = self._record_evidence(mission, condition, result,
                                                request_id=request_id)

            # Evidence is what a VERIFIED verdict rests on. If an audit log is
            # attached and the write failed, the observation exists only in
            # memory -- so the condition is downgraded to UNKNOWN rather than
            # recorded as verified with a reference pointing at nothing. The
            # mission then reports partial/unknown instead of claiming proof it
            # cannot produce.
            if self._audit is not None and not evidence_id and \
                    result.status is ConditionStatus.VERIFIED:
                result = Verification(
                    condition.condition_id, ConditionStatus.UNKNOWN,
                    "the observation could not be recorded as evidence "
                    f"({result.observation}), so it cannot be checked later")

            mission = self.service.record_condition(
                mission.mission_id, condition.condition_id,
                status=result.status, observation=result.observation,
                evidence_id=evidence_id, actor=actor)
        return mission

    def _record_refusal(self, mission: Mission, step, why_kind: str,
                        reason: str) -> str:
        """Write a refused step to the audit log and return its id.

        A refusal that exists only on the mission row is invisible to everything
        that reads the audit chain -- passports count refusals from there, and a
        person reviewing "what did it try" has no entry to find. Recording it
        here is the durable half of "the denial was recorded".

        Returns "" when no audit log is attached or the write failed. The
        mission is already marked failed by the caller either way: a lost audit
        write must not turn a refusal into a pass.
        """
        if self._audit is None:
            return ""
        try:
            record = self._audit.record(
                intent=f"refuse mission {mission.mission_id} step {step.step_id}",
                tool=step.tool or "mission_step",
                target=json.dumps(step.params or {}, sort_keys=True),
                risk="read",
                result="denied",
                detail={
                    "mission_id": mission.mission_id,
                    "step_id": step.step_id,
                    "refused_by": why_kind,
                    "reason": reason,
                },
            )
            return str(getattr(record, "log_id", "") or "")
        except Exception as exc:
            log.info("could not record a refusal",
                     extra_fields={"error": str(exc)[:120]})
            return ""

    def _record_evidence(self, mission: Mission, condition, result: Verification,
                         *, request_id: str = "") -> str:
        """Write the observation to the hash-chained audit log and return its id.

        Returns "" when no audit log is attached or the write failed; the caller
        treats that as "this claim has no citable evidence".

        ``request_id`` links the row to the response that carried the outcome.
        Every audit row a request produces must be retraceable to it; a
        verification written from inside an approval would otherwise be the one
        row in the chain with no way to ask "which answer produced this".
        """
        if self._audit is None:
            return ""
        try:
            record = self._audit.record(
                intent=f"verify mission {mission.mission_id} condition "
                       f"{condition.condition_id}",
                tool="mission_verifier",
                target=condition.statement,
                risk="read",
                result=result.status.value,
                request_id=request_id,
                detail={
                    "mission_id": mission.mission_id,
                    "condition_id": condition.condition_id,
                    "observation": result.observation,
                },
            )
            return str(getattr(record, "log_id", "") or "")
        except Exception as exc:
            log.info("could not record verification evidence",
                     extra_fields={"error": str(exc)[:120]})
            return ""