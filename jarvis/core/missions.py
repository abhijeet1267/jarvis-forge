"""Mission contracts: a durable objective, not a chat command.

A mission is the unit of *intent* in Vantage. The user states an outcome; this
module records it as a typed contract with explicit success conditions, then
tracks it through a validated state machine until every condition is either
**verified** by an independent observer or honestly reported as failed or
unknown.

Why a contract rather than a plan: a plan says *how* something will be done and
is disposable. A contract says *what must be true when we are done* and survives
the plan changing, the app restarting, and the model being unavailable. Without
it, "done" means "the last step did not raise", which is the precise failure mode
this project has been fixing (a successful subprocess exit is not proof of a real
outcome).

Design notes that are load-bearing:

* **States are validated.** A mission cannot reach ``COMPLETED`` without at least
  one verified condition, and cannot skip ``AWAITING_APPROVAL`` to ``RUNNING``
  when a condition needs approval. Illegal transitions raise, rather than being
  silently ignored, so a bug in a caller surfaces instead of corrupting state.
* **Transitions are idempotent and attributable.** Every change is written in one
  transaction with the actor and the reason, so a crash mid-transition leaves
  either the old state or the new one -- never half of each.
* **A step is not verified because it ran.** ``mark_step`` records the outcome of
  an independent observation, and ``VERIFIED`` requires evidence that names what
  was observed. The verifier is separate from the executor by construction.
* **Restart safety.** ``incomplete_missions`` finds work that was mid-flight when
  the process died, so a relaunch can resume rather than replay.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from ..logging_setup import get_logger

log = get_logger("core.missions")

#: Every state a mission can occupy. The three outcomes at the end are the ones
#: that mean "finished": the person reading the list must be able to tell a
#: verified success from a partial one at a glance.
class MissionState(str, Enum):
    DRAFT = "draft"
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    VERIFYING = "verifying"
    PAUSED = "paused"
    BLOCKED = "blocked"
    RECOVERING = "recovering"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PARTIALLY_COMPLETED = "partially_completed"


#: Terminal states. Nothing transitions out of these.
TERMINAL: frozenset = frozenset({
    MissionState.COMPLETED, MissionState.FAILED,
    MissionState.CANCELLED, MissionState.PARTIALLY_COMPLETED,
})

#: The legal transitions. Declared as data so the rules are readable and a test
#: can enumerate them; a transition missing from this map is refused.
TRANSITIONS: Dict[MissionState, frozenset] = {
    MissionState.DRAFT: frozenset({MissionState.PLANNED, MissionState.CANCELLED}),
    MissionState.PLANNED: frozenset({
        MissionState.AWAITING_APPROVAL, MissionState.RUNNING,
        MissionState.CANCELLED, MissionState.BLOCKED}),
    # The BLOCKED edge is for a revision: a steered plan that invalidated the parked
# answer must go back to PLANNED and ask again when it reaches the changed step,
# rather than sit in AWAITING_APPROVAL on an answer that no longer applies.
    MissionState.AWAITING_APPROVAL: frozenset({
        MissionState.RUNNING, MissionState.CANCELLED, MissionState.BLOCKED,
        MissionState.PLANNED}),
    # An approval discovered *during* execution (a step the gate marks CONFIRM)
    # parks the mission without unwinding it; the steps that already ran keep
    # their results and resume after the person answers.
    MissionState.RUNNING: frozenset({
        MissionState.VERIFYING, MissionState.RECOVERING, MissionState.PAUSED,
        MissionState.AWAITING_APPROVAL, MissionState.BLOCKED,
        MissionState.FAILED, MissionState.CANCELLED,
        MissionState.PARTIALLY_COMPLETED}),
    MissionState.VERIFYING: frozenset({
        MissionState.COMPLETED, MissionState.PARTIALLY_COMPLETED,
        MissionState.RECOVERING, MissionState.FAILED, MissionState.PAUSED,
        MissionState.CANCELLED}),
    MissionState.RECOVERING: frozenset({
        MissionState.RUNNING, MissionState.FAILED, MissionState.BLOCKED,
        MissionState.PAUSED, MissionState.CANCELLED}),
    MissionState.PAUSED: frozenset({
        MissionState.RUNNING, MissionState.CANCELLED, MissionState.BLOCKED}),
    # BLOCKED is recoverable by design: a precondition can become true later
    # (a device reconnects, a provider key is added) without a new mission.
    MissionState.BLOCKED: frozenset({
        MissionState.PLANNED, MissionState.RUNNING, MissionState.CANCELLED}),
    MissionState.COMPLETED: frozenset(),
    MissionState.FAILED: frozenset(),
    MissionState.CANCELLED: frozenset(),
    MissionState.PARTIALLY_COMPLETED: frozenset(),
}

#: The three outcomes a success condition can reach. There is deliberately no
#: "probably": an unverifiable condition stays UNKNOWN rather than drifting up.
class ConditionStatus(str, Enum):
    PENDING = "pending"
    VERIFIED = "verified"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass
class SuccessCondition:
    """One thing that must be true, and how an independent observer checks it."""

    condition_id: str
    statement: str
    #: A free-form description of who checks it ("file hash", "http body", ...).
    #: The mission service never trusts this alone; it pairs with a verifier.
    verifier: str = ""
    status: str = ConditionStatus.PENDING.value
    #: What the observer actually saw, when it ran.
    observation: str = ""
    #: The evidence node ids that support or contradict this condition.
    evidence: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "condition_id": self.condition_id,
            "statement": self.statement,
            "verifier": self.verifier,
            "status": self.status,
            "observation": self.observation,
            "evidence": list(self.evidence),
        }


@dataclass
class MissionStep:
    """A step in the plan. A step running is not a step succeeding."""

    step_id: str
    title: str
    tool: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    status: str = "pending"          # pending|running|done|failed|skipped
    detail: str = ""
    #: Which success condition this step is meant to satisfy, if any. This is the
    #: join between "what I did" and "what must be true".
    satisfies: str = ""
    #: An idempotency key so a resumed mission does not repeat a side effect.
    idempotency_key: str = ""
    #: Steps that must finish before this one may start. An empty list means the
    #: step is immediately eligible, which is what lets independent work run at
    #: the same time.
    depends_on: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_id": self.step_id,
            "title": self.title,
            "tool": self.tool,
            "params": dict(self.params),
            "status": self.status,
            "detail": self.detail,
            "satisfies": self.satisfies,
            "idempotency_key": self.idempotency_key,
            "depends_on": list(self.depends_on),
        }


@dataclass
class Mission:
    """The contract itself."""

    mission_id: str
    request: str
    outcome: str
    state: str = MissionState.DRAFT.value
    #: What the mission is allowed to touch. A step outside this is refused by the
    #: permission gate, not merely discouraged.
    scope: Dict[str, Any] = field(default_factory=dict)
    conditions: List[SuccessCondition] = field(default_factory=list)
    steps: List[MissionStep] = field(default_factory=list)
    created_at: float = 0.0
    updated_at: float = 0.0
    #: Audit ids, in order, of everything that touched this mission.
    evidence: List[str] = field(default_factory=list)
    #: Why it is in its current state, in words a person can read.
    reason: str = ""
    #: How many recovery attempts have been made; bounded by the runner.
    recovery_attempts: int = 0
    version: int = 1
    #: Which revision of the plan this mission is on. It moves only when the
    #: plan is steered, so it answers a different question from ``version``
    #: (which moves on every write): "is this still the plan that was
    #: approved?". A lease or an intent bound to an older revision stops
    #: covering the plan.
    plan_revision: int = 0
    #: The IntentScope recorded for the original request, as JSON. Empty means
    #: none was recorded; then intent-based checks do not run and the permission
    #: engine alone decides.
    intent: str = ""
    #: Set by `steering.apply_revision` when the revision changed what a parked
    #: step would do, so the approval recorded for it no longer applies. Read by
    #: `MissionService.apply_revision` to move the mission out of
    #: AWAITING_APPROVAL, so it does not wait on an answer that cannot be given.
    approval_invalidated: bool = field(default=False, compare=False, repr=False)

    # -- derived views ------------------------------------------------------
    @property
    def is_terminal(self) -> bool:
        return MissionState(self.state) in TERMINAL

    def condition_summary(self) -> Dict[str, int]:
        counts = {"verified": 0, "failed": 0, "unknown": 0, "pending": 0}
        for condition in self.conditions:
            counts[condition.status] = counts.get(condition.status, 0) + 1
        return counts

    def verdict(self) -> str:
        """The honest one-word answer to "did this mission do what it promised?".

        This is the whole point of the contract: the app must be able to say
        ``verified`` only when every condition was independently confirmed, and
        ``partial`` when some were not. Anything else -- notably a mission whose
        steps all "completed" but whose conditions were never checked -- is
        unknown, never success.
        """
        if not self.conditions:
            return "unknown"
        counts = self.condition_summary()
        if counts["failed"]:
            return "failed"
        if counts["pending"] or counts["unknown"]:
            return "partial" if counts["verified"] else "unknown"
        return "verified"

    # -- plan graph ---------------------------------------------------------
    def graph_errors(self) -> List[Dict[str, Any]]:
        """Why this plan's dependency graph cannot be executed, or ``[]``.

        Computed from the stored steps, never cached and never repaired: a
        mission recorded before creation-time validation existed is reported
        with the graph it actually has. Nothing here rewrites the row.
        """
        return mission_graph_errors(self.steps)

    def validate_graph(self) -> None:
        """Raise `MissionGraphError` unless every step can become eligible.

        Used by callers that must not execute a malformed plan; a mission that
        merely loads is not rejected, so old records still read back.
        """
        errors = mission_graph_errors(self.steps)
        if errors:
            raise MissionGraphError(errors)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "request": self.request,
            "outcome": self.outcome,
            "state": self.state,
            "scope": dict(self.scope),
            "conditions": [c.to_dict() for c in self.conditions],
            "steps": [s.to_dict() for s in self.steps],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "evidence": list(self.evidence),
            "reason": self.reason,
            "recovery_attempts": self.recovery_attempts,
            "version": self.version,
            "plan_revision": self.plan_revision,
            "intent": self.intent,
            "is_terminal": self.is_terminal,
            "condition_summary": self.condition_summary(),
            "verdict": self.verdict(),
            # Read-only diagnosis of the stored plan, so an operator can see a
            # legacy mission whose graph cannot run without anything being
            # rewritten. An empty list is the normal case.
            "graph_errors": self.graph_errors(),
        }


class MissionTransitionError(ValueError):
    """An illegal state transition. Raised, never silently ignored."""


class MissionGraphError(ValueError):
    """A plan whose dependency graph cannot be executed as written.

    Carries the structured errors so a route can report every problem at once
    instead of the first one it hit. ``errors`` is a list of dicts with
    ``step_id`` and ``reason``; ``str(exc)`` joins them for logs and for the
    ``detail`` of a 4xx.
    """

    def __init__(self, errors: List[Dict[str, Any]]) -> None:
        self.errors = list(errors or [])
        super().__init__("; ".join(
            f"step {e.get('step_id', '?')}: {e.get('reason', '')}"
            for e in self.errors) or "the plan's dependency graph is invalid")


def mission_graph_errors(steps: List[Any]) -> List[Dict[str, Any]]:
    """Every way these steps cannot form an executable dependency graph.

    The checks:

    * **Duplicate step ids.** Two steps sharing an id make every reference to it
      ambiguous and make a step's recorded status unattributable.
    * **Empty step ids.** A blank id cannot be depended on or reported.
    * **A dependency naming no step in the plan.** The step would stay
      ``pending`` forever; ``scheduler.ready_steps`` treats an unknown id as
      permanently unfinished.
    * **A step depending on itself.** It can never become eligible.
    * **A dependency cycle.** Every step in the cycle is permanently ineligible.

    A step may depend on an id that appears *later* in the list; declaration
    order is not execution order, so that is not an error. Only a genuinely
    unexecutable graph is refused.

    **Finished steps are exempt from the eligibility checks.** A step that is
    ``done``, ``failed`` or ``skipped`` does not need to become eligible again,
    and a dependency on it is satisfied (the scheduler treats those three as
    finished). This is what keeps a legacy record readable and loadable: a
    malformed edge that involved work which already ran is an oddity in the
    record, not a reason to call a finished mission invalid. A malformed edge
    that still blocks a *pending* step is reported, because that step really
    cannot run. Creation passes only pending steps, so every malformed shape is
    caught there.

    The input is anything with ``step_id``, ``depends_on`` and optionally
    ``status`` (a `MissionStep` or a dict's step), so the same function serves
    creation, steering, and the read-only diagnosis on a loaded mission.
    """
    def _field(step: Any, name: str, default: Any) -> Any:
        if isinstance(step, dict):
            return step.get(name, default)
        return getattr(step, name, default)

    ids = [str(_field(step, "step_id", "") or "").strip() for step in steps]
    statuses = [str(_field(step, "status", "pending") or "pending")
                for step in steps]
    errors: List[Dict[str, Any]] = []

    seen: set = set()
    duplicates: List[str] = []
    for index, step_id in enumerate(ids):
        if not step_id:
            errors.append({"step_id": "", "reason":
                           f"step {index + 1} has an empty id, which cannot be "
                           "depended on or reported"})
            continue
        if step_id in seen and step_id not in duplicates:
            duplicates.append(step_id)
        seen.add(step_id)
    for step_id in duplicates:
        errors.append({"step_id": step_id, "reason": (
            f"step id {step_id!r} appears more than once; ids must be unique "
            "so a step's status and dependencies name exactly one step")})

    # A duplicate id makes the graph ambiguous; further per-step checks on it
    # would report noise. Keep the duplicate error and check the rest.
    known = set(ids) - {""}
    # A dependency on a finished step is satisfied (the scheduler treats
    # done/failed/skipped as finished), so such an edge can never strand
    # anything.
    finished_ids = {step_id for step_id, status in zip(ids, statuses)
                    if step_id and status in ("done", "failed", "skipped")}
    dependencies: Dict[str, List[str]] = {}
    for step, step_id, status in zip(steps, ids, statuses):
        if not step_id:
            continue
        deps = [str(d) for d in (_field(step, "depends_on", None) or [])]
        if step_id in duplicates:
            continue
        if status in ("done", "failed", "skipped"):
            # It already ran (or is deliberately skipped); whether its own
            # dependencies exist no longer decides anything.
            continue
        missing = [d for d in deps if d not in known]
        self_ref = [d for d in deps if d == step_id]
        if self_ref:
            errors.append({"step_id": step_id, "reason":
                           f"step {step_id} depends on itself, so it can never "
                           "become eligible"})
        for dep in missing:
            label = repr(dep) if dep else "an empty id"
            errors.append({"step_id": step_id, "reason":
                           f"step {step_id} depends on {label}, which is not a "
                           "step in this plan; it would stay pending forever"})
        # Only an edge from this pending step to another still-pending step can
        # form a cycle that matters; unknown and self edges were reported above
        # and finished dependencies are already satisfied.
        dependencies[step_id] = [
            d for d in deps
            if d in known and d != step_id and d not in finished_ids]

    # Cycle detection over the edges that survived (unknown, self, and
    # finished-dependency edges are already settled above). Kahn's algorithm:
    # peel off steps whose dependencies are all satisfied; anything left over
    # is in, or depends on, a cycle. O(V+E), no recursion.
    in_degree = {step_id: len(deps) for step_id, deps in dependencies.items()}
    dependents: Dict[str, List[str]] = {step_id: [] for step_id in dependencies}
    for step_id, deps in dependencies.items():
        for dep in deps:
            dependents[dep].append(step_id)
    ready = [step_id for step_id, count in in_degree.items() if count == 0]
    resolved = 0
    while ready:
        step_id = ready.pop()
        resolved += 1
        for dependent in dependents[step_id]:
            in_degree[dependent] -= 1
            if in_degree[dependent] == 0:
                ready.append(dependent)

    if resolved != len(dependencies):
        stranded = sorted(step_id for step_id, count in in_degree.items()
                          if count > 0)
        remaining = set(stranded)
        # Every stranded step still has a dependency inside the stranded set,
        # so walking dependencies from one must revisit a node; the closed
        # walk contains the cycle a person needs to see.
        walk = [stranded[0]]
        seen_at = {stranded[0]: 0}
        cycle = [stranded[0]]
        while True:
            nxt = next((dep for dep in dependencies[walk[-1]]
                        if dep in remaining), None)
            if nxt is None or nxt in seen_at:
                if nxt is not None:
                    cycle = walk[seen_at[nxt]:] + [nxt]
                break
            seen_at[nxt] = len(walk)
            walk.append(nxt)
        errors.append({"step_id": cycle[0], "reason": (
            "dependency cycle: " + " -> ".join(cycle) +
            "; these steps can never become eligible: " + ", ".join(stranded))})

    return errors


class MissionService:
    """Creates missions, moves them through the state machine, and reads them back.

    All state lives in SQLite so a mission survives the app restarting. The
    service holds no in-memory mission state that could disagree with the row.
    """

    def __init__(self, db: Any) -> None:
        self.db = db

    # -- creation -----------------------------------------------------------
    def create(
        self,
        request: str,
        outcome: str = "",
        *,
        scope: Optional[Dict[str, Any]] = None,
        conditions: Optional[List[Dict[str, Any]]] = None,
        steps: Optional[List[Dict[str, Any]]] = None,
        intent: str = "",
        actor: str = "user",
    ) -> Mission:
        """Open a mission in DRAFT.

        Creation is separate from planning on purpose: a draft is the record of
        what was asked, even if planning fails. Losing the request because the
        planner errored is how a system ends up with no explanation for what it
        did.
        """
        from .models import new_id

        now = time.time()
        mission = Mission(
            mission_id=new_id("MIS"),
            request=str(request or "").strip(),
            outcome=str(outcome or request or "").strip(),
            scope=dict(scope or {}),
            created_at=now,
            updated_at=now,
            intent=str(intent or ""),
        )
        for raw in (conditions or []):
            mission.conditions.append(SuccessCondition(
                condition_id=str(raw.get("condition_id") or f"C{len(mission.conditions) + 1}"),
                statement=str(raw.get("statement") or ""),
                verifier=_verifier_spec_text(raw.get("verifier")),
            ))
        for raw in (steps or []):
            mission.steps.append(MissionStep(
                step_id=str(raw.get("step_id") or f"S{len(mission.steps) + 1}"),
                title=str(raw.get("title") or ""),
                tool=str(raw.get("tool") or ""),
                params=dict(raw.get("params") or {}),
                satisfies=str(raw.get("satisfies") or ""),
                idempotency_key=str(raw.get("idempotency_key") or ""),
                depends_on=[str(d) for d in (raw.get("depends_on") or [])],
            ))

        if not mission.request:
            raise ValueError("a mission needs the request that created it")

        # A malformed dependency graph must be refused here, before the row is
        # written. Once stored it reaches execution, where the only defence is
        # the run-time stranded-step guard -- which catches the problem late and
        # only on the paths that have it. Nothing has been persisted yet, so a
        # refusal leaves no partial mission behind.
        errors = mission_graph_errors(mission.steps)
        if errors:
            raise MissionGraphError(errors)

        self._insert(mission, actor=actor)
        log.info("mission created", extra_fields={
            "mission_id": mission.mission_id,
            "conditions": len(mission.conditions),
            "steps": len(mission.steps),
        })
        return mission

    def _insert(self, mission: Mission, *, actor: str) -> None:
        with self.db.transaction() if hasattr(self.db, "transaction") else _nullcontext():
            self.db.execute(
                """INSERT INTO missions
                     (mission_id, request, outcome, state, scope, conditions, steps,
                      created_at, updated_at, evidence, reason, recovery_attempts,
                      version, last_actor, plan_revision, intent)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    mission.mission_id, mission.request, mission.outcome, mission.state,
                    json.dumps(mission.scope), json.dumps([c.to_dict() for c in mission.conditions]),
                    json.dumps([s.to_dict() for s in mission.steps]),
                    _iso(mission.created_at), _iso(mission.updated_at),
                    json.dumps(mission.evidence), mission.reason,
                    mission.recovery_attempts, mission.version, actor,
                    mission.plan_revision, mission.intent,
                ),
            )

    # -- transitions --------------------------------------------------------
    def transition(self, mission_id: str, to: MissionState, *,
                   actor: str = "system", reason: str = "") -> Mission:
        """Move a mission to a new state, enforcing the transition table."""
        mission = self.get(mission_id)
        if mission is None:
            raise MissionTransitionError(f"no mission {mission_id!r}")

        current = MissionState(mission.state)
        target = MissionState(to)

        if current == target:
            return mission  # idempotent: a repeat is not an error

        allowed = TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise MissionTransitionError(
                f"{current.value} -> {target.value} is not a legal transition "
                f"(from {current.value} the legal targets are: "
                f"{', '.join(sorted(s.value for s in allowed)) or 'none'})")

        # Completing requires evidence, not merely having run.
        if target is MissionState.COMPLETED:
            if not mission.conditions:
                raise MissionTransitionError(
                    "refusing to complete a mission with no success conditions: "
                    "with nothing to check, 'done' would be an assertion")
            unverified = [c.condition_id for c in mission.conditions
                          if c.status != ConditionStatus.VERIFIED.value]
            if unverified:
                raise MissionTransitionError(
                    "refusing to complete: these conditions are not verified: "
                    + ", ".join(unverified)
                    + ". Use PARTIALLY_COMPLETED to report some verified and some not.")

        return self._apply(mission, target, actor=actor, reason=reason)

    def _apply(self, mission: Mission, target: MissionState, *,
               actor: str, reason: str) -> Mission:
        now = time.time()
        self.db.execute(
            """UPDATE missions
                  SET state = ?, updated_at = ?, reason = ?, version = version + 1,
                      last_actor = ?
                WHERE mission_id = ? AND version = ?""",
            (target.value, _iso(now), reason, actor, mission.mission_id, mission.version),
        )
        mission.state = target.value
        mission.updated_at = now
        mission.reason = reason
        mission.version += 1
        if target in TERMINAL:
            self._record_experience(mission)
        return mission

    def _record_experience(self, mission: Mission) -> None:
        """Keep what a finished mission actually established, as an experience.

        `mission` has been a memory category since the store was written and
        nothing ever wrote to it — checked: no code path produced one — so "what
        did we learn when we tried this before" had no answer beyond reading the
        mission again.

        **Only missions that did real work.** Every conversational turn creates a
        mission, so recording every terminal mission wrote one memory per
        sentence: measured, a plain "remember that my old car plate is …" produced
        a second memory describing the mission that remembered it, which is the
        outcome echo three deletion tests exist to prevent. A mission earns an
        experience when it has success conditions to report on, or when it failed
        after starting — that is, when there is something to learn.

        Two other rules:

        * **The verdict is the authoritative one**, from `mission.verdict()`, which
          is computed from independently observed conditions. An assistant saying
          it finished is not evidence, so this never stores a claim as a success.
        * **Only terminal states.** A running mission is not experience; recording
          it would fill memory with work in progress that later contradicts itself.

        Idempotent per mission: the content carries the mission id and the state,
        and a re-entry into the same terminal state finds the existing record
        rather than writing a second copy.
        """
        try:
            # Something must have actually been *done*. Three tests exist to stop
            # a conversational turn writing a second memory about itself, and the
            # earlier gates here did not stop it: every turn creates a mission, and
            # a recall mission verifies its own condition, so "has a verified
            # condition" was true for "do you remember …". Measured, "a command
            # whose only effect was reading memory wrote 1 new memories".
            #
            # The precise question is whether a step that changes something ran.
            # A completed step whose tool is a read establishes nothing new, so it
            # is not experience; a failed mission is recorded regardless, because
            # the failure is the lesson.
            def _did_real_work(m: Mission) -> bool:
                done_tools = [
                    str(step.tool or "")
                    for step in m.steps
                    if step.status == "done" and str(step.tool or "")
                ]
                if not done_tools:
                    return False
                risk_map = _tool_risk_map()
                for tool in done_tools:
                    risk = risk_map.get(tool)
                    if risk is None:
                        # Unknown tool: treat as real work rather than lose a
                        # lesson this code cannot classify.
                        return True
                    # RiskLevel.READ is 0; anything above it changes something.
                    if risk > 0:
                        return True
                return False

            # A failure is always worth remembering — the lesson is the failure.
            # `partially_completed` is NOT: measured, a plain read ("what is on my
            # calendar") settles as partially_completed with its step still
            # pending and no conditions, so treating that state as an exemption
            # let every conversational turn write an experience about itself.
            if not _did_real_work(mission) and mission.state != MissionState.FAILED.value:
                return
            from ..memory.store import (MemoryScope, MemoryStore,
                                        SOURCE_OBSERVED_TOOL_RESULT,
                                        SOURCE_VERIFIED_MISSION_RESULT)

            store = MemoryStore()
            verdict = mission.verdict()
            # `request` is what was asked for; `outcome` is what it promised.
            # The dataclass has no `goal`/`project_id` — read from the fields that
            # exist rather than inventing them.
            asked = " ".join(str(mission.request or "").split())[:200]
            promised = " ".join(str(mission.outcome or "").split())[:160]
            state = str(mission.state)
            counts = mission.condition_summary()
            marker = f"[mission {mission.mission_id}]"
            content = (
                f"{marker} {asked or 'mission'} — finished as {state}, "
                f"verdict {verdict} ({counts.get('verified', 0)} of "
                f"{len(mission.conditions)} conditions verified)."
            )
            if promised:
                content += f" It set out to: {promised}"
            project = str((mission.scope or {}).get("project_id") or "") or None
            # One experience per mission per outcome: a mission that is retried
            # and ends differently is a new lesson, but the same outcome twice is
            # not a second one.
            existing = store.search(content, limit=5)
            for hit in existing:
                text = str(getattr(hit, "content", "") or "")
                if marker in text and f"verdict {verdict}" in text:
                    return
            store.remember(
                content,
                scope=MemoryScope.LONG_TERM,
                source="mission",
                project_id=project,
                category="mission",
                # Provenance is not a label of convenience. `VERIFIED_MISSION_RESULT`
                # is used only when the mission's own verdict is "verified" --
                # every condition independently observed. A cancelled, failed or
                # partial mission is still worth remembering, but it is an
                # observed tool result, not a verified one, and saying otherwise
                # would let a run that did not succeed be recalled as though it had.
                source_type=(SOURCE_VERIFIED_MISSION_RESULT if verdict == "verified"
                             else SOURCE_OBSERVED_TOOL_RESULT),
            )
        except Exception as exc:
            # A memory that cannot be written must not fail the transition: the
            # mission's state is the record that matters, and a completed mission
            # rolled back because the memory store was busy would be worse.
            log.info("mission experience not recorded",
                     extra_fields={"mission_id": mission.mission_id,
                                   "error": str(exc)[:120]})

    # -- steps and conditions ----------------------------------------------
    def mark_step(self, mission_id: str, step_id: str, *, status: str,
                  detail: str = "", actor: str = "system") -> Mission:
        """Record what happened to one step. ``done`` means it ran, not that it worked."""
        if status not in ("pending", "running", "done", "failed", "skipped"):
            raise ValueError(f"{status!r} is not a step status")
        mission = self.get(mission_id)
        if mission is None:
            raise MissionTransitionError(f"no mission {mission_id!r}")
        for step in mission.steps:
            if step.step_id == step_id:
                step.status = status
                step.detail = detail
                break
        else:
            raise KeyError(f"no step {step_id!r} in mission {mission_id!r}")
        self._persist_steps(mission, actor=actor)
        return mission

    def record_condition(self, mission_id: str, condition_id: str, *,
                         status: ConditionStatus, observation: str = "",
                         evidence_id: str = "", actor: str = "verifier") -> Mission:
        """Record what an independent observer found for one success condition.

        Only a verifier calls this. A step's own success message is never passed
        in as ``observation`` -- the caller is responsible for having actually
        observed the world.
        """
        mission = self.get(mission_id)
        if mission is None:
            raise MissionTransitionError(f"no mission {mission_id!r}")
        for condition in mission.conditions:
            if condition.condition_id == condition_id:
                condition.status = ConditionStatus(status).value
                condition.observation = str(observation or "")
                if evidence_id and evidence_id not in condition.evidence:
                    condition.evidence.append(evidence_id)
                break
        else:
            raise KeyError(f"no condition {condition_id!r} in mission {mission_id!r}")
        self._persist_conditions(mission, actor=actor)
        return mission

    # -- persistence helpers ------------------------------------------------
    def apply_revision(self, mission_id: str, *, steps: List[Dict[str, Any]],
                       reason: str, actor: str = "user") -> Mission:
        """Steer a mission onto a new plan revision, atomically.

        The protocol itself lives in ``core.steering``; this method only owns
        the write, so there is one place that decides what a stored mission
        says. The ``version`` guard means a revision computed against a stale
        plan -- the runner advanced a step in the meantime -- changes nothing
        instead of overwriting newer state.
        """
        from .steering import apply_revision as _apply

        mission = self.get(mission_id)
        if mission is None:
            raise MissionTransitionError(f"no mission {mission_id!r}")

        _apply(mission, steps=steps, reason=reason)

        # A revision replaces the remaining plan, so it must pass the same graph
        # check creation does -- otherwise steering is a way to smuggle a plan
        # that cannot run past the validation added at create time. Nothing is
        # written yet: `_apply` only changed the in-memory copy, so a refusal
        # leaves the stored row exactly as it was. Steps that already ran keep
        # their status and are exempt inside `mission_graph_errors`, so a
        # revision is judged only on the work it is actually proposing.
        errors = mission_graph_errors(mission.steps)
        if errors:
            raise MissionGraphError(errors)

        self.db.execute(
            """UPDATE missions
                  SET steps = ?, plan_revision = ?, reason = ?, updated_at = ?,
                      version = version + 1, last_actor = ?
                WHERE mission_id = ? AND version = ?""",
            (json.dumps([s.to_dict() for s in mission.steps]),
             mission.plan_revision, mission.reason, _iso(time.time()),
             actor, mission.mission_id, mission.version),
        )
        mission.version += 1
        log.info("mission steered", extra_fields={
            "mission_id": mission_id, "plan_revision": mission.plan_revision,
            "actor": actor})

        # A revision that invalidated the parked approval leaves the mission
        # sitting in AWAITING_APPROVAL with an answer that no longer applies. The
        # next `run` cannot resume it, so it has to go back to PLANNED and re-ask
        # when it reaches the changed step.
        if mission.approval_invalidated and \
                MissionState(mission.state) is MissionState.AWAITING_APPROVAL:
            mission = self.transition(
                mission_id, MissionState.PLANNED, actor=actor,
                reason="the revision changed what a parked step would do, so it "
                       "must be approved again before it can run")
        return mission

    def record_intent(self, mission_id: str, intent_json: str) -> Mission:
        """Store the IntentScope for a mission. Write-once in practice."""
        mission = self.get(mission_id)
        if mission is None:
            raise MissionTransitionError(f"no mission {mission_id!r}")
        self.db.execute(
            "UPDATE missions SET intent = ?, updated_at = ?, version = version + 1 "
            "WHERE mission_id = ? AND version = ?",
            (str(intent_json), _iso(time.time()), mission_id, mission.version),
        )
        mission.intent = str(intent_json)
        mission.version += 1
        return mission
    def _persist_steps(self, mission: Mission, *, actor: str) -> None:
        self.db.execute(
            "UPDATE missions SET steps = ?, updated_at = ?, version = version + 1, "
            "last_actor = ? WHERE mission_id = ? AND version = ?",
            (json.dumps([s.to_dict() for s in mission.steps]), _iso(time.time()),
             actor, mission.mission_id, mission.version),
        )
        mission.version += 1

    def _persist_conditions(self, mission: Mission, *, actor: str) -> None:
        self.db.execute(
            "UPDATE missions SET conditions = ?, updated_at = ?, version = version + 1, "
            "last_actor = ? WHERE mission_id = ? AND version = ?",
            (json.dumps([c.to_dict() for c in mission.conditions]), _iso(time.time()),
             actor, mission.mission_id, mission.version),
        )
        mission.version += 1

    # -- reading ------------------------------------------------------------
    def get(self, mission_id: str) -> Optional[Mission]:
        rows = self.db.query("SELECT * FROM missions WHERE mission_id = ?", (mission_id,))
        return _from_row(rows[0]) if rows else None

    def list(self, limit: int = 50, *, states: Optional[List[MissionState]] = None) -> List[Mission]:
        limit = max(1, min(int(limit), 200))
        if states:
            marks = ",".join("?" for _ in states)
            rows = self.db.query(
                f"SELECT * FROM missions WHERE state IN ({marks}) "
                "ORDER BY updated_at DESC LIMIT ?",
                tuple(s.value for s in states) + (limit,))
        else:
            rows = self.db.query(
                "SELECT * FROM missions ORDER BY updated_at DESC LIMIT ?", (limit,))
        return [_from_row(r) for r in rows]

    def incomplete_missions(self, limit: int = 50) -> List[Mission]:
        """Missions that a relaunch should surface: work that did not finish.

        This is what makes a relaunch resume rather than replay: the caller can
        see exactly which missions were interrupted and in which state, instead
        of treating every stored mission as new.

        ``AWAITING_APPROVAL`` and ``BLOCKED`` are included because they are
        unfinished work with an outstanding decision -- one is waiting on a
        person's answer, the other stopped on a refusal they need to see. A list
        of only the states with a handler running would hide the parked mission
        whose answer was never given, which is the one most in need of surfacing.
        Each row carries its own state, so the caller can tell them apart.
        """
        rows = self.db.query(
            "SELECT * FROM missions WHERE state IN (?, ?, ?, ?, ?, ?) "
            "ORDER BY updated_at DESC LIMIT ?",
            (MissionState.RUNNING.value, MissionState.VERIFYING.value,
             MissionState.RECOVERING.value, MissionState.PAUSED.value,
             MissionState.AWAITING_APPROVAL.value, MissionState.BLOCKED.value,
             limit))
        return [_from_row(r) for r in rows]


# -- module helpers ---------------------------------------------------------

_TOOL_RISK_CACHE: Optional[Dict[str, int]] = None


def _tool_risk_map() -> Dict[str, int]:
    """Read-only, lazily cached map of tool name -> integer risk level.

    Avoids rebuilding the full tool registry and rewriting 229 SQLite rows on
    every terminal mission transition.
    """
    global _TOOL_RISK_CACHE
    if _TOOL_RISK_CACHE is not None:
        return _TOOL_RISK_CACHE
    mapping: Dict[str, int] = {}
    try:
        from ..tools import _all_specs

        for spec, _handler in _all_specs():
            risk_val = int(getattr(spec.risk, "value", spec.risk) or 0)
            mapping[spec.name] = risk_val
            for alias in getattr(spec, "aliases", ()) or ():
                mapping[str(alias)] = risk_val
    except Exception:
        return {}
    _TOOL_RISK_CACHE = mapping
    return _TOOL_RISK_CACHE


def _iso(epoch: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()

def _verifier_spec_text(raw: Any) -> str:
    """The stored form of a condition's verifier spec: JSON, never ``str()``.

    A condition's verifier is data `mission_runner._verifier_from_spec` reads
    back with `json.loads`. Callers pass either a ready JSON string or the
    declarative dict itself, so a dict is serialised here. `str(dict)` would
    store a Python repr, which is not JSON and parses to nothing -- the
    condition then stays UNKNOWN forever with a spec that looks populated.
    """
    if isinstance(raw, dict):
        return json.dumps(raw, sort_keys=True)
    return str(raw or "")


def _from_row(row: Any) -> Mission:
    def _load(value: Any, default: Any) -> Any:
        if not value:
            return default
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return default

    conditions = [
        SuccessCondition(
            condition_id=str(c.get("condition_id") or ""),
            statement=str(c.get("statement") or ""),
            verifier=_verifier_spec_text(c.get("verifier")),
            status=str(c.get("status") or ConditionStatus.PENDING.value),
            observation=str(c.get("observation") or ""),
            evidence=list(c.get("evidence") or []),
        )
        for c in _load(row["conditions"], [])
    ]
    steps = [
        MissionStep(
            step_id=str(s.get("step_id") or ""),
            title=str(s.get("title") or ""),
            tool=str(s.get("tool") or ""),
            params=dict(s.get("params") or {}),
            status=str(s.get("status") or "pending"),
            detail=str(s.get("detail") or ""),
            satisfies=str(s.get("satisfies") or ""),
            idempotency_key=str(s.get("idempotency_key") or ""),
            depends_on=[str(d) for d in (s.get("depends_on") or [])],
        )
        for s in _load(row["steps"], [])
    ]
    mission = Mission(
        mission_id=str(row["mission_id"]),
        request=str(row["request"] or ""),
        outcome=str(row["outcome"] or ""),
        state=str(row["state"]),
        scope=_load(row["scope"], {}),
        conditions=conditions,
        steps=steps,
        created_at=_epoch(row["created_at"]),
        updated_at=_epoch(row["updated_at"]),
        evidence=_load(row["evidence"], []),
        reason=str(row["reason"] or ""),
        recovery_attempts=int(row["recovery_attempts"] or 0),
        version=int(row["version"] or 1),
        plan_revision=int(_column(row, "plan_revision") or 0),
        intent=str(_column(row, "intent") or ""),
    )
    return mission


def _column(row: Any, name: str, default: Any = None) -> Any:
    """One column of a row, or ``default`` when the column is absent.

    A row read before its migration has run is not a reason to crash the whole
    mission list. ``sqlite3.Row`` raises `IndexError` for a missing key rather
    than returning None, so the read is explicit here.
    """
    try:
        return row[name]
    except (IndexError, KeyError):
        return default

def _epoch(value: Any) -> float:
    from datetime import datetime

    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return 0.0


class _nullcontext:
    """Stand-in when the database wrapper has no transaction helper."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False