"""Measured, per-model capability registry for the local model server (P9).

What actually runs on ``127.0.0.1:1234`` was identified on 2026-12-01, not
assumed: ``GET /api/v0/models`` (LM Studio's *native* management API, distinct
from the OpenAI-compatible ``/v1/models``) answered with per-model ``type`` /
``state`` / ``quantization`` / ``max_context_length``, and the listening process
was ``/Applications/LM Studio.app/Contents/MacOS/LM Studio`` (PID 49344,
``lsof -iTCP:1234``). ``/health``, ``/props`` and ``/api/tags`` are *not* served.
So the transport on that port is **LM Studio**, and Vantage talks to it through
:mod:`jarvis.interop.local_openai` (OpenAI schema). It is **not** the
``vantage_contract`` "AI Studio" envelope that :mod:`jarvis.interop.ai_studio`
speaks. This module never assumes an application identity; it records *measured*
behaviour of whatever model server the caller lists.

Why this module exists
-----------------------
A naive "pick the loaded model" or "pick the biggest" policy wrongly selects a
slow 27B for a small coding/structured task when an 8-9B model is present. The
registry replaces guesses with evidence:

* a model that just failed inference is put in a **failure cooldown** and is
  avoided while a healthier model exists;
* a model with **recent successful inference evidence for the task** is preferred
  over a blind size hint;
* a model **marked unusable** is never chosen when any usable model exists;
* with **no evidence at all**, a deterministic, size-aware heuristic picks the
  smaller model for coding / structured tasks (``size hint``);
* an **explicitly requested** model always wins.

The registry performs **no I/O**. All time is injectable, so selection is fully
deterministic and testable: pass ``now=`` and pre-seeded evidence and the result
is reproducible without a live call.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Union

__all__ = [
    "CapabilityRegistry",
    "ModelEvidence",
    "ModelChoice",
    "SERVER_IDENTITY",
    "SERVER_IDENTITY_EVIDENCE",
    "choose_model",
    "parse_size_billions",
    "DEFAULT_REGISTRY",
]

#: What this machine's ``127.0.0.1:1234`` was *measured* to be on 2026-12-01.
#: Kept as data so a caller can record it without re-probing; it is not a claim
#: about any other port or host.
SERVER_IDENTITY = "LM Studio"

#: The concrete facts behind :data:`SERVER_IDENTITY` (operator-readable).
SERVER_IDENTITY_EVIDENCE = (
    "GET /api/v0/models -> 200 with LM Studio-native fields "
    "(type/state/quantization/max_context_length); "
    "listener: /Applications/LM Studio.app/Contents/MacOS/LM Studio "
    "(lsof -nP -iTCP:1234); /health /props /api/tags are 'Unexpected endpoint'."
)

#: Default cooldown after a failed inference, in seconds.
DEFAULT_COOLDOWN_SECONDS = 300.0
#: How recent a success must be to count as "recent" evidence, in seconds.
DEFAULT_SUCCESS_HORIZON_SECONDS = 3600.0

#: Tasks for which a *smaller* model is the safe default (less latency, enough
#: capability). Other tasks bias toward the larger model.
_SMALLER_PREFERRED_TASKS = frozenset(
    {"coding", "code", "struct", "structured", "json", "extraction", "extract"}
)


def parse_size_billions(model_id: str) -> Optional[float]:
    """Best-effort parameter size in billions parsed from a model id.

    Recognises ``8b`` / ``27b`` / ``4B`` style tokens (e.g. ``mist-8b``,
    ``qwen3.8-27b-mlx``). Returns ``None`` when no size token is present; the
    caller treats ``None`` as "unknown/size hint unavailable".
    """
    if not model_id:
        return None
    match = re.search(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)b(?![a-z0-9])",
                      model_id, flags=re.IGNORECASE)
    return float(match.group(1)) if match else None


@dataclass
class ModelEvidence:
    """Accumulated, measured facts about one model. Mutable by design."""

    model_id: str
    #: Did the server accept/load the model? ``None`` = never measured.
    loadable: Optional[bool] = None
    #: Outcome of the most recent inference. ``None`` = never measured.
    inference_ok: Optional[bool] = None
    #: Whether the most recent *structured* (JSON) request succeeded.
    structured_ok: Optional[bool] = None
    #: Most recent observed latency in milliseconds (successful calls only).
    latency_ms: Optional[float] = None
    #: Timestamps (epoch seconds) of the most recent success / failure.
    last_success_ts: Optional[float] = None
    last_failure_ts: Optional[float] = None
    #: Per-task success timestamps, e.g. ``{"coding": 1000.0}``.
    successes_by_task: Dict[str, float] = field(default_factory=dict)
    #: Per-task timestamps of the most recent *structured* (file-block / JSON)
    #: request that succeeded or failed to parse. Tracked separately from the
    #: transport evidence above: a model that answers with the wrong delimiter
    #: did successfully *infer* -- it produced output the contract refuses --
    #: and that is a different signal from "the route is down".
    structured_failures_by_task: Dict[str, float] = field(default_factory=dict)
    #: Per-task timestamp of the most recent *parse success* -- kept apart from
    #: the transport successes above so a later plain answer cannot silently
    #: clear a structured failure it says nothing about.
    structured_successes_by_task: Dict[str, float] = field(default_factory=dict)
    structured_failure_count: int = 0
    structured_failure_reason: str = ""
    #: Set when the caller decided this model must not be picked at all.
    unusable: bool = False
    unusable_reason: str = ""
    last_failure_reason: str = ""
    #: Number of successes / failures ever recorded (cheap confidence signal).
    success_count: int = 0
    failure_count: int = 0


class ModelChoice(str):
    """A selected model id that also carries *why* it was selected.

    It **is** a ``str`` (so ``choice == "mist-8b"`` and ``str(choice)`` hold and
    the documented ``-> model_id`` contract is honoured), with extra read-only
    attributes:

    * ``model_id`` — the chosen id;
    * ``reason`` — short human sentence;
    * ``explicit`` — True when it was the caller's explicit request;
    * ``degraded`` — True when no healthy model existed (cooldown/unusable only);
    * ``in_cooldown`` — True when the chosen model is in a failure cooldown.
    """

    def __new__(cls, model_id: str, *, reason: str = "", explicit: bool = False,
                degraded: bool = False, in_cooldown: bool = False) -> "ModelChoice":
        obj = super().__new__(cls, model_id)
        obj.model_id = model_id
        obj.reason = reason
        obj.explicit = explicit
        obj.degraded = degraded
        obj.in_cooldown = in_cooldown
        return obj

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (f"ModelChoice({self.model_id!r}, explicit={self.explicit}, "
                f"degraded={self.degraded}, in_cooldown={self.in_cooldown}, "
                f"reason={self.reason!r})")


class CapabilityRegistry:
    """In-memory evidence store. No I/O; all time is injectable."""

    def __init__(self, *, cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
                 success_horizon_seconds: float = DEFAULT_SUCCESS_HORIZON_SECONDS
                 ) -> None:
        self.cooldown_seconds = float(cooldown_seconds)
        self.success_horizon_seconds = float(success_horizon_seconds)
        self._evidence: Dict[str, ModelEvidence] = {}

    # -- recording ---------------------------------------------------------

    def evidence(self, model_id: str) -> Optional[ModelEvidence]:
        return self._evidence.get(model_id)

    def _ensure(self, model_id: str) -> ModelEvidence:
        ev = self._evidence.get(model_id)
        if ev is None:
            ev = ModelEvidence(model_id=model_id)
            self._evidence[model_id] = ev
        return ev

    def record(self, model_id: str, *, task: str = "general",
               loadable: Optional[bool] = None,
               inference_ok: Optional[bool] = None,
               structured_ok: Optional[bool] = None,
               latency_ms: Optional[float] = None,
               failure_reason: str = "",
               now: Optional[float] = None) -> ModelEvidence:
        """Record one observation. A success clears the failure cooldown.

        ``inference_ok`` is *transport* evidence (did the model answer at all);
        ``structured_ok`` is *contract* evidence (did the answer parse into the
        shape the task required). They are deliberately separate: campaign 7
        (2026-11-30) showed mist-8b inferring correctly and then closing a file
        block with ``--- END FILE ---``, which the strict parser refused -- the
        route was healthy, the output contract was not.
        """
        ts = time.time() if now is None else float(now)
        ev = self._ensure(model_id)
        if loadable is not None:
            ev.loadable = bool(loadable)
        if structured_ok is not None:
            ev.structured_ok = bool(structured_ok)
            if structured_ok:
                # A parse success is also a task success for selection purposes:
                # the model showed it can emit the contract for this task. It
                # clears only the *structured* failure record; the transport
                # evidence below stays the record of whether the route answers.
                ev.structured_successes_by_task[task] = ts
                ev.successes_by_task[task] = ts
            else:
                ev.structured_failures_by_task[task] = ts
                ev.structured_failure_count += 1
                if failure_reason:
                    ev.structured_failure_reason = failure_reason
        if inference_ok is not None:
            ev.inference_ok = bool(inference_ok)
            if inference_ok:
                ev.last_success_ts = ts
                ev.successes_by_task[task] = ts
                ev.success_count += 1
                if latency_ms is not None:
                    ev.latency_ms = float(latency_ms)
            else:
                ev.last_failure_ts = ts
                ev.failure_count += 1
                ev.last_failure_reason = failure_reason or ev.last_failure_reason
        return ev

    def mark_unusable(self, model_id: str, *, reason: str = "") -> None:
        ev = self._ensure(model_id)
        ev.unusable = True
        ev.unusable_reason = reason

    # -- queries -----------------------------------------------------------

    def in_cooldown(self, model_id: str, *, now: Optional[float] = None) -> bool:
        ev = self._evidence.get(model_id)
        if ev is None or ev.last_failure_ts is None:
            return False
        ts = time.time() if now is None else float(now)
        # A later success supersedes an earlier failure.
        if ev.last_success_ts is not None and ev.last_success_ts >= ev.last_failure_ts:
            return False
        return (ts - ev.last_failure_ts) < self.cooldown_seconds

    def usable(self, model_id: str, *, now: Optional[float] = None) -> bool:
        """True when nothing known forbids trying this model right now."""
        ev = self._evidence.get(model_id)
        if ev is None:
            return True  # unmeasured: allowed, ranked by heuristic
        if ev.unusable:
            return False
        if ev.loadable is False:
            return False
        return not self.in_cooldown(model_id, now=now)

    def recent_success_for_task(self, model_id: str, task: str, *,
                                now: Optional[float] = None) -> bool:
        ev = self._evidence.get(model_id)
        if ev is None:
            return False
        ts = ev.successes_by_task.get(task)
        if ts is None:
            return False
        cur = time.time() if now is None else float(now)
        return (cur - ts) <= self.success_horizon_seconds

    def success_ts_for_task(self, model_id: str, task: str) -> Optional[float]:
        ev = self._evidence.get(model_id)
        return ev.successes_by_task.get(task) if ev else None

    def recent_structured_failure_for_task(self, model_id: str, task: str, *,
                                           now: Optional[float] = None) -> bool:
        """True when this model's latest structured answer for ``task`` failed.

        The failure only counts while it is more recent than a success for the
        same task and inside the cooldown window: one malformed answer 300
        seconds ago should not outvote a clean run since, and evidence older
        than the cooldown is stale by the same rule the transport cooldown uses.
        """
        ev = self._evidence.get(model_id)
        if ev is None:
            return False
        failed = ev.structured_failures_by_task.get(task)
        if failed is None:
            return False
        succeeded = ev.structured_successes_by_task.get(task)
        if succeeded is not None and succeeded >= failed:
            return False
        cur = time.time() if now is None else float(now)
        return (cur - failed) < self.cooldown_seconds

    def reset(self) -> None:
        """Forget every observation. Used by tests to isolate the shared registry."""
        self._evidence.clear()


#: A process-wide default registry so callers need not thread one through.
DEFAULT_REGISTRY = CapabilityRegistry()

_UNSET = object()


def _as_model_id(model: Union[str, object]) -> str:
    """Accept a bare id or an object exposing ``.id`` (e.g. LocalModel)."""
    if isinstance(model, str):
        return model
    model_id = getattr(model, "id", _UNSET)
    if isinstance(model_id, str):
        return model_id
    raise TypeError(f"model entries must be str or expose .id, got {type(model)!r}")


def _size_key(model_id: str, *, prefer_smaller: bool) -> tuple:
    """Deterministic ranking key: smaller (or larger) first, then id."""
    size = parse_size_billions(model_id)
    if size is None:
        # Unknown size ranks behind any known size for both directions.
        return (1, 0.0, model_id)
    primary = size if prefer_smaller else -size
    return (0, primary, model_id)


def choose_model(models: Iterable[Union[str, object]], *, task: str = "coding",
                 now: Optional[float] = None, requested: Optional[str] = None,
                 registry: Optional[CapabilityRegistry] = None) -> ModelChoice:
    """Choose a model id deterministically from measured evidence.

    Precedence, highest first:

    1. an explicit ``requested`` id is honoured verbatim;
    2. among *usable* (not unusable, not cooling down) models, one with recent
       successful inference evidence for ``task`` wins — most recent first — and
       a model whose latest *structured* answer for the task failed to parse is
       demoted below every candidate without that failure (measured: mist-8b
       answers, then closes blocks with the wrong delimiter; preference must
       follow the contract, not the transport);
    3. otherwise the size-aware heuristic (smaller for coding/struct);
    4. if every model is cooling down, the best heuristic candidate is still
       returned but ``degraded`` and ``in_cooldown`` are set (so the caller can
       surface "running the model that just failed");
    5. if every model is marked unusable, the best is returned with
       ``degraded=True`` — never silently, always flagged.

    ``now`` makes the result reproducible; ``registry`` defaults to
    :data:`DEFAULT_REGISTRY`. Raises ``ValueError`` on an empty model list.
    """
    ids: List[str] = []
    seen = set()
    for model in models:
        model_id = _as_model_id(model)
        if model_id not in seen:
            seen.add(model_id)
            ids.append(model_id)
    if not ids:
        raise ValueError("choose_model needs at least one model")

    reg = registry if registry is not None else DEFAULT_REGISTRY
    cur = time.time() if now is None else float(now)

    # 1. Explicit request always wins.
    if requested:
        return ModelChoice(requested, explicit=True,
                           reason="explicitly requested by caller")

    prefer_smaller = task.lower() in _SMALLER_PREFERRED_TASKS
    size_key = lambda mid: _size_key(mid, prefer_smaller=prefer_smaller)  # noqa: E731

    # Partition the candidates by current health.
    cooling = [m for m in ids if reg.in_cooldown(m, now=cur)]
    unusable = [m for m in ids if not reg.usable(m, now=cur)
                and m not in cooling]
    usable = [m for m in ids if reg.usable(m, now=cur)]

    # 2. Recent success for this task beats a blind size hint — but only among
    #    usable models, so we never pick a cooling/unusable one for this reason.
    #    A model whose latest structured answer for this task failed to parse is
    #    demoted below candidates without that failure: it can still answer, it
    #    just has not shown it can answer in the required shape.
    clean = [m for m in usable
             if not reg.recent_structured_failure_for_task(m, task, now=cur)]
    evidenced = [m for m in clean if reg.recent_success_for_task(m, task, now=cur)]
    if evidenced:
        def evidence_key(mid: str) -> tuple:
            recent = reg.success_ts_for_task(mid, task) or 0.0
            ev = reg.evidence(mid)
            structured = 0
            if task.lower() in _SMALLER_PREFERRED_TASKS and ev is not None \
                    and ev.structured_ok:
                structured = 1
            # Most recent success first; for struct tasks, prefer structured-ok;
            # then the size heuristic; then id.
            return (-recent, -structured) + size_key(mid)
        chosen = min(evidenced, key=evidence_key)
        return ModelChoice(chosen, reason=f"recent successful {task} inference")

    # 3. Heuristic among usable models, preferring ones whose latest structured
    #    answer did not fail. If every candidate just failed the contract, pick
    #    one anyway but flag it -- the caller must not read that as readiness.
    if clean:
        chosen = min(clean, key=size_key)
        return ModelChoice(
            chosen,
            reason=(f"no recent {task} evidence; size heuristic "
                    f"({'smaller' if prefer_smaller else 'larger'} first)"))
    if usable:
        chosen = min(usable, key=size_key)
        return ModelChoice(
            chosen, degraded=True,
            reason=(f"every candidate's latest structured {task} answer failed "
                    "to parse; forcing the best on size"))

    # 4. Only cooling-down models exist: still choose, but flag it.
    if cooling:
        chosen = min(cooling, key=size_key)
        return ModelChoice(chosen, degraded=True, in_cooldown=True,
                           reason="all candidates are in failure cooldown; "
                                  "forcing the best on size")

    # 5. Only unusable models exist: last resort, loudly flagged.
    chosen = min(unusable or ids, key=size_key)
    return ModelChoice(chosen, degraded=True,
                       reason="no usable model; only unusable candidates remain")
