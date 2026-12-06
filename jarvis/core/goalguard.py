"""Goal guard: which standing goals are due to be looked at, and one look each.

Vantage can watch a goal -- a local service answers, a file still holds the text
it should -- on a cadence, without a person asking each time. Three properties
make that safe:

* **Monitoring is opted into and bounded.** Calling ``add()`` is the opt-in, and
  ``add()`` refuses any interval shorter than 30 seconds. There is no
  "check as often as possible" setting to fall into, and a goal only exists
  because someone deliberately created it.
* **The cadence lives in the goal's persisted state, not in a timer.** ``due()``
  answers "what has earned another look right now" from ``last_observed_at``,
  and it hands each goal out at most once per interval even if it is called
  repeatedly at the same moment. A scheduler therefore never needs its own
  per-goal timers, and a restart cannot duplicate a monitor loop: the new
  process asks ``due()`` and gets the same answer the old one would have.
* **A disabled goal is never observed.** ``due()`` filters on ``enabled`` and
  ``run_due_observations`` checks it again immediately before dialing out.

**This module owns no background thread and contains no ``while True``.** It is
a pure "what is due, go look" primitive: ``due()`` and
``run_due_observations()`` each run once per call and return. Whatever cadence
drives them -- the scheduler, an HTTP route, a cron job -- belongs to the
caller. Keeping the loop out of here is what leaves exactly one place that
decides to poll, instead of one per caller.

Observation itself is *not* reimplemented here. The actual look goes through the
observers in :mod:`jarvis.core.selfhealing` (``observe_http``, ``observe_file``),
so a goal checked on a schedule and a goal checked during recovery see the world
the same way. Repair is also not here: ``RecoveryController`` decides what, if
anything, may be done about a failed observation.

Persistence is one JSON document at ``<JARVIS_HOME>/goals.json`` (or an injected
path), written atomically with mode 0600 like the other small stores.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from .selfhealing import GoalObservation, observe_file, observe_http

#: The floor on how often one goal may be looked at. Thirty seconds is long
#: enough that a scheduler cannot turn monitoring into a busy loop, and short
#: enough to notice a local service that died. Enforced rather than clamped:
#: silently slowing a 1-second request would hide that it was wrong.
MIN_INTERVAL_SECONDS = 30.0

#: What a goal gets when its creator did not pick a cadence. One look a minute
#: is the modest default; nothing here polls faster than the floor above.
DEFAULT_INTERVAL_SECONDS = 60.0

#: The two shapes of goal this module knows how to observe.
GOAL_KINDS: tuple = ("http", "file")

#: The only outcomes a recorded observation may carry. There is deliberately no
#: "ok"-ish synonym: an observer says verified, failed, or unknown.
OBSERVATION_RESULTS: tuple = ("verified", "failed", "unknown")

#: The file under ``JARVIS_HOME`` that holds every goal and its last result.
GOALS_FILE_NAME = "goals.json"

#: Detail text is for a person reading a screen or a log line, not an archive.
MAX_DETAIL_LENGTH = 500

#: How many recent looks one goal keeps. Enough to show a break and its repair;
#: small enough that a goal checked every minute for a year stays a small file.
MAX_HISTORY = 50

#: How many times one goal may be recovered in a row before the monitor stops
#: trying. A service that has to be restarted forever is not recovering, and an
#: unbounded restart loop is how "self-healing" becomes a machine that fights a
#: person. Three attempts covers a transient crash; a fourth failure is
#: something the monitor cannot fix and should say so.
DEFAULT_MAX_RECOVERIES = 3

#: The recovery kinds this build can execute:
#:
#:   restart_command -- run an argv list verbatim. No shell, so a target cannot
#:     inject one through the stored document.
#:   start_command   -- same execution, for a service that is merely stopped
#:     rather than one that needs stopping first.
#:
#: Both mean "run this exact argv", never "restart whatever is called X": the
#: monitor has to be told what to do, not left to guess what a service is.
RECOVERY_KINDS: tuple = ("restart_command", "start_command")

#: Recovery backs off. Attempt n may not run until this long after the previous
#: attempt; without it a fast observation interval turns a crash loop into a
#: restart loop, and a restart loop makes the failure harder to see.
RECOVERY_BACKOFF_SECONDS: tuple = (0.0, 30.0, 120.0)

#: How long a launched recovery command must survive before it counts as
#: started. A failing exec fails in milliseconds; this only has to be long
#: enough to catch that, not to wait for a daemon that never exits.
RECOVERY_STARTUP_GRACE_SECONDS = 2.0


class GoalStoreError(ValueError):
    """The goals file cannot be read or does not hold the expected shape.

    A ``ValueError`` subclass so callers already handling validation errors
    catch it too. Raised instead of degrading to an empty store: treating a
    corrupt file as "no goals" would silently drop every standing monitor.
    """


def _default_path() -> Path:
    """``<JARVIS_HOME>/goals.json``, the same home every other store uses."""
    root = os.environ.get("JARVIS_HOME") or str(Path.home() / ".jarvis-forge")
    return Path(root).expanduser() / GOALS_FILE_NAME


@dataclass
class Goal:
    """One standing thing to keep an eye on, plus what the last look found."""

    goal_id: str
    kind: str                                  # "http" | "file"
    target: str                                # URL or filesystem path
    expect_body: str = ""                      # http only: substring of the body
    expect_text: Optional[str] = None          # file only: substring of the text
    interval_seconds: float = DEFAULT_INTERVAL_SECONDS
    enabled: bool = True
    created_at: float = field(default_factory=time.time)
    last_observed_at: float = 0.0              # 0 means "never looked at yet"
    last_result: str = ""                      # verified | failed | unknown | ""
    last_detail: str = ""                      # what the observer actually saw
    run_count: int = 0
    #: Failed observations in a row. Incremented only on "failed" and reset on
    #: "verified"; an "unknown" (could not look) leaves it untouched because
    #: silence is not evidence either way.
    consecutive_failures: int = 0
    #: The most recent looks, newest last. ``last_result`` answers "is it
    #: healthy now"; this answers "did it ever break, and when" -- without it a
    #: failure followed by a recovery leaves no evidence the failure happened.
    #: Bounded by ``MAX_HISTORY`` so the file cannot grow without limit.
    history: List[Dict[str, Any]] = field(default_factory=list)
    #: What the person authorized this monitor to DO about a failure. Empty
    #: means observe only: the goal reports and never acts. This is the whole
    #: difference between monitoring and autonomous recovery, and it is opt-in
    #: per goal rather than a global switch, because authorizing a repair for
    #: one service must not authorize it for any other.
    #:
    #: Shape: ``{"kind": "restart_command"|"start_command",
    #: "command": [...], "allow_pid": int|0}``.
    recovery: Dict[str, Any] = field(default_factory=dict)
    #: How many times this goal may be recovered in a row before the monitor
    #: stops trying and reports a persisting failure. A service that has to be
    #: restarted forever is not recovering.
    max_recoveries: int = DEFAULT_MAX_RECOVERIES
    #: Recoveries performed so far, and when the last one ran. ``last_recovery_at``
    #: is what the backoff is measured from.
    recovery_count: int = 0
    last_recovery_at: float = 0.0
    #: Why the last recovery did or did not happen, in words a person can read.
    last_recovery_detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "goal_id": self.goal_id,
            "kind": self.kind,
            "target": self.target,
            "expect_body": self.expect_body,
            "expect_text": self.expect_text,
            "interval_seconds": self.interval_seconds,
            "enabled": self.enabled,
            "created_at": self.created_at,
            "last_observed_at": self.last_observed_at,
            "last_result": self.last_result,
            "last_detail": self.last_detail,
            "run_count": self.run_count,
            "consecutive_failures": self.consecutive_failures,
            "history": [dict(item) for item in self.history],
            "recovery": dict(self.recovery),
            "max_recoveries": self.max_recoveries,
            "recovery_count": self.recovery_count,
            "last_recovery_at": self.last_recovery_at,
            "last_recovery_detail": self.last_recovery_detail,
        }

    def public(self) -> Dict[str, Any]:
        """The same view, with "never observed" made explicit for a UI."""
        out = self.to_dict()
        out["due_at"] = (self.last_observed_at + self.interval_seconds
                         if self.last_observed_at else None)
        return out


def _goal_from_dict(raw: Dict[str, Any]) -> Goal:
    """Build a Goal from stored JSON, tolerating fields older files lack."""
    expect_text = raw.get("expect_text")
    return Goal(
        goal_id=str(raw.get("goal_id") or ""),
        kind=str(raw.get("kind") or ""),
        target=str(raw.get("target") or ""),
        expect_body=str(raw.get("expect_body") or ""),
        expect_text=None if expect_text is None else str(expect_text),
        interval_seconds=_as_float(raw.get("interval_seconds"),
                                   DEFAULT_INTERVAL_SECONDS),
        enabled=bool(raw.get("enabled", True)),
        created_at=_as_float(raw.get("created_at"), 0.0),
        last_observed_at=_as_float(raw.get("last_observed_at"), 0.0),
        last_result=str(raw.get("last_result") or ""),
        last_detail=str(raw.get("last_detail") or ""),
        run_count=int(raw.get("run_count") or 0),
        consecutive_failures=int(raw.get("consecutive_failures") or 0),
        history=[dict(item) for item in (raw.get("history") or [])
                 if isinstance(item, dict)][-MAX_HISTORY:],
        # An older goals file has no recovery block, and "no recovery" is the
        # correct reading of that: the person never authorized one. Defaulting
        # to something executable here would turn every pre-existing monitor
        # into an actor on upgrade.
        recovery=dict(raw.get("recovery") or {}),
        max_recoveries=int(raw.get("max_recoveries") or DEFAULT_MAX_RECOVERIES),
        recovery_count=int(raw.get("recovery_count") or 0),
        last_recovery_at=_as_float(raw.get("last_recovery_at"), 0.0),
        last_recovery_detail=str(raw.get("last_recovery_detail") or ""),
    )


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class GoalStore:
    """The goals document: add, list, enable, disable, remove, and say what is due.

    The store is the only place that knows when a goal was last looked at, which
    is what lets callers be stateless. It does not observe anything itself --
    that is :func:`run_due_observations` -- and it does not repair anything.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else _default_path()
        # The API and a scheduler can share one process; the lock keeps two
        # read-modify-write cycles from losing each other's observation. Cross
        # process writers rely on the atomic replace below, not on this lock.
        self._lock = threading.RLock()
        #: When this process last handed each goal out from ``due()``. In
        #: memory on purpose: a claim is "I am about to look right now", which
        #: says nothing durable. After a restart an unobserved goal is due
        #: again, which is correct -- it was never actually looked at.
        self._claimed: Dict[str, float] = {}

    # -- persistence --------------------------------------------------------

    def _read(self) -> Dict[str, Any]:
        if not self.path.is_file():
            return {}
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise GoalStoreError(
                f"the goals file {self.path} cannot be read: {exc}") from exc
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise GoalStoreError(
                f"the goals file {self.path} is not valid JSON; it is left "
                "untouched so its contents are not silently replaced") from exc
        if not isinstance(data, dict):
            raise GoalStoreError(
                f"the goals file {self.path} must hold a JSON object")
        return data

    def _write(self, data: Dict[str, Any]) -> None:
        """Write the whole document to a temp file, chmod 0600, then replace.

        ``os.replace`` makes the swap atomic on one filesystem, so a crash
        mid-write leaves the previous complete file rather than a truncated one.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".goals-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, sort_keys=True)
                handle.write("\n")
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @staticmethod
    def _block(data: Dict[str, Any]) -> Dict[str, Any]:
        block = data.get("goals")
        return block if isinstance(block, dict) else {}

    def _entries(self) -> List[Goal]:
        goals = [_goal_from_dict(raw) for raw in self._block(self._read()).values()
                 if isinstance(raw, dict)]
        goals.sort(key=lambda g: (g.created_at, g.goal_id))
        return goals

    # -- writing ------------------------------------------------------------

    def add(self, goal: Dict[str, Any]) -> Goal:
        """Validate and store one goal, returning it as persisted.

        This is the opt-in point, so the validation is strict rather than
        forgiving:

        * ``kind`` must be ``"http"`` or ``"file"``, and ``target`` must be a
          URL of that kind or a non-empty path.
        * ``expect_body`` belongs to http goals and ``expect_text`` to file
          goals; setting the wrong one is refused instead of stored as a
          silent no-op.
        * ``interval_seconds`` below 30 is refused with: "monitoring must be
          opt-in and bounded; the shortest allowed interval is 30s". A cadence
          that fast turns watching a goal into a polling loop.
        """
        raw = goal if isinstance(goal, dict) else {}

        kind = str(raw.get("kind") or "").strip().lower()
        if kind not in GOAL_KINDS:
            raise ValueError(
                f"{kind!r} is not a goal kind. Known: {', '.join(GOAL_KINDS)}.")

        target = str(raw.get("target") or "").strip()
        if not target:
            raise ValueError(
                "a goal needs a target: a URL for an http goal or a path for a "
                "file goal")
        if kind == "http" and not target.lower().startswith(("http://", "https://")):
            raise ValueError(
                f"an http goal target must be an http(s) URL, got {target!r}")

        expect_body = str(raw.get("expect_body") or "")
        expect_text_raw = raw.get("expect_text")
        expect_text = None if expect_text_raw is None else str(expect_text_raw)
        if kind == "file" and expect_body:
            raise ValueError("expect_body applies to http goals; use expect_text "
                             "for a file goal")
        if kind == "http" and expect_text is not None:
            raise ValueError("expect_text applies to file goals; use expect_body "
                             "for an http goal")

        raw_interval = raw.get("interval_seconds", DEFAULT_INTERVAL_SECONDS)
        try:
            interval = float(raw_interval)
        except (TypeError, ValueError):
            raise ValueError(
                f"interval_seconds must be a number, got {raw_interval!r}") from None
        if interval != interval:  # NaN: comparisons below would all be false
            raise ValueError("interval_seconds must be a number, got NaN")
        if interval < MIN_INTERVAL_SECONDS:
            raise ValueError(
                "monitoring must be opt-in and bounded; the shortest allowed "
                f"interval is 30s (got {interval:g}s)")

        goal_id = str(raw.get("goal_id") or "").strip()
        if not goal_id:
            goal_id = f"goal-{uuid.uuid4().hex[:12]}"

        recovery = _validate_recovery(raw.get("recovery"))

        raw_max = raw.get("max_recoveries", DEFAULT_MAX_RECOVERIES)
        try:
            max_recoveries = int(raw_max)
        except (TypeError, ValueError):
            raise ValueError(
                f"max_recoveries must be an integer, got {raw_max!r}") from None
        if max_recoveries < 0:
            raise ValueError("max_recoveries cannot be negative")

        with self._lock:
            data = self._read()
            block = self._block(data)
            if goal_id in block:
                raise ValueError(
                    f"a goal with id {goal_id!r} already exists; remove it first "
                    "if it should be replaced")
            entry = Goal(
                goal_id=goal_id,
                kind=kind,
                target=target,
                expect_body=expect_body,
                expect_text=expect_text,
                interval_seconds=interval,
                enabled=bool(raw.get("enabled", True)),
                created_at=time.time(),
                recovery=recovery,
                max_recoveries=max_recoveries,
            )
            block[goal_id] = entry.to_dict()
            data["version"] = 1
            data["goals"] = block
            self._write(data)
            return entry

    def enable(self, goal_id: str) -> Goal:
        """Turn a goal's monitoring back on and return the updated goal."""
        return self._set_enabled(goal_id, True)

    def disable(self, goal_id: str) -> Goal:
        """Stop a goal being observed without forgetting its history."""
        return self._set_enabled(goal_id, False)

    def _set_enabled(self, goal_id: str, enabled: bool) -> Goal:
        with self._lock:
            data = self._read()
            block = self._block(data)
            entry = block.get(goal_id)
            if not isinstance(entry, dict):
                raise KeyError(f"no goal with id {goal_id!r}")
            entry["enabled"] = bool(enabled)
            block[goal_id] = entry
            data["goals"] = block
            self._write(data)
            return _goal_from_dict(entry)

    def remove(self, goal_id: str) -> bool:
        """Delete a goal entirely. Returns whether it existed."""
        with self._lock:
            data = self._read()
            block = self._block(data)
            if goal_id not in block:
                return False
            block.pop(goal_id, None)
            data["goals"] = block
            self._write(data)
            self._claimed.pop(goal_id, None)
            return True

    def record_observation(self, goal_id: str, *, result: str, detail: str = "",
                           now: Optional[float] = None) -> Goal:
        """Store what one look found and return the updated goal.

        ``consecutive_failures`` is incremented only for ``"failed"`` and reset
        to 0 on ``"verified"``. An ``"unknown"`` -- the observer could not look
        -- changes neither: treating silence as a failure would escalate on a
        network blip, and treating it as health would hide one.
        """
        if result not in OBSERVATION_RESULTS:
            raise ValueError(
                f"{result!r} is not an observation result. "
                f"Known: {', '.join(OBSERVATION_RESULTS)}.")
        moment = float(now) if now is not None else time.time()

        with self._lock:
            data = self._read()
            block = self._block(data)
            entry = block.get(goal_id)
            if not isinstance(entry, dict):
                raise KeyError(f"no goal with id {goal_id!r}")

            entry["last_observed_at"] = moment
            entry["last_result"] = result
            entry["last_detail"] = str(detail or "")[:MAX_DETAIL_LENGTH]
            entry["run_count"] = int(entry.get("run_count") or 0) + 1
            failures = int(entry.get("consecutive_failures") or 0)
            if result == "failed":
                failures += 1
            elif result == "verified":
                failures = 0
            entry["consecutive_failures"] = failures

            history = entry.get("history")
            if not isinstance(history, list):
                history = []
            history.append({"result": result,
                            "detail": str(detail or "")[:MAX_DETAIL_LENGTH],
                            "at": moment})
            entry["history"] = history[-MAX_HISTORY:]

            block[goal_id] = entry
            data["goals"] = block
            self._write(data)
            # The observation is now the durable record; the in-memory claim is
            # folded into it. Max, not plain assignment: a caller whose clock is
            # behind the last claim must not reopen the duplicate-look window.
            self._claimed[goal_id] = max(moment, self._claimed.get(goal_id, 0.0))
            return _goal_from_dict(entry)

    def record_recovery(self, goal_id: str, *, attempted: bool, ok: bool,
                        detail: str = "", now: Optional[float] = None) -> Goal:
        """Store the result of one recovery attempt and return the updated goal.

        A refused attempt (``attempted=False``) is recorded but does **not**
        spend budget or start a backoff: nothing ran, so there is nothing to
        space out and no attempt to count. Only an action that actually
        executed counts, which is what makes ``max_recoveries`` mean "three
        restarts", not "three times a gate said no".
        """
        moment = float(now) if now is not None else time.time()

        with self._lock:
            data = self._read()
            block = self._block(data)
            entry = block.get(goal_id)
            if not isinstance(entry, dict):
                raise KeyError(f"no goal with id {goal_id!r}")

            entry["last_recovery_detail"] = str(detail or "")[:MAX_DETAIL_LENGTH]
            if attempted:
                entry["recovery_count"] = int(entry.get("recovery_count") or 0) + 1
                entry["last_recovery_at"] = moment

            history = entry.get("history")
            if not isinstance(history, list):
                history = []
            history.append({"result": "recovery" if attempted else "recovery-refused",
                            "detail": str(detail or "")[:MAX_DETAIL_LENGTH],
                            "ok": bool(ok), "at": moment})
            entry["history"] = history[-MAX_HISTORY:]

            block[goal_id] = entry
            data["goals"] = block
            self._write(data)
            return _goal_from_dict(entry)

    def reset_recovery_budget(self, goal_id: str) -> Goal:
        """Clear the attempt count after a person has looked at a stuck goal.

        Kept separate from ``enable``: re-enabling monitoring is not the same
        decision as deciding the service deserves three more attempts.
        """
        with self._lock:
            data = self._read()
            block = self._block(data)
            entry = block.get(goal_id)
            if not isinstance(entry, dict):
                raise KeyError(f"no goal with id {goal_id!r}")
            entry["recovery_count"] = 0
            entry["last_recovery_at"] = 0.0
            block[goal_id] = entry
            data["goals"] = block
            self._write(data)
            return _goal_from_dict(entry)

    # -- reading ------------------------------------------------------------

    def list(self) -> List[Goal]:
        """Every goal, oldest first. Disabled goals included: they still exist."""
        with self._lock:
            return self._entries()

    def get(self, goal_id: str) -> Optional[Goal]:
        """One goal, or None when that id is unknown."""
        with self._lock:
            entry = self._block(self._read()).get(goal_id)
            return _goal_from_dict(entry) if isinstance(entry, dict) else None

    def due(self, now: Optional[float] = None) -> List[Goal]:
        """The enabled goals that have earned a look at ``now``.

        A goal is due when it has never been observed, or when at least its own
        interval has passed since the last look (or since this process last
        handed it out).

        **This is the duplicate-loop guard.** Each call records an in-memory
        claim at ``now``, so calling ``due()`` repeatedly in a tight loop hands
        each goal out exactly once per interval -- the second call at the same
        moment returns nothing. A scheduler that asks this question instead of
        keeping timers cannot run two loops over the same goal, and a restarted
        process cannot either: its answer is derived from the persisted
        ``last_observed_at``, so a look that already happened is not repeated.
        """
        moment = float(now) if now is not None else time.time()
        out: List[Goal] = []
        with self._lock:
            for goal in self._entries():
                if not goal.enabled:
                    continue
                last_look = max(goal.last_observed_at,
                                self._claimed.get(goal.goal_id, 0.0))
                if last_look <= 0.0 or last_look + goal.interval_seconds <= moment:
                    self._claimed[goal.goal_id] = moment
                    out.append(goal)
        return out


def _observe(goal: Goal) -> GoalObservation:
    """One look at one goal, through the existing self-healing observers."""
    try:
        if goal.kind == "http":
            return observe_http(goal.target, expect_body=goal.expect_body,
                                goal_id=goal.goal_id)
        return observe_file(goal.target, expect_text=goal.expect_text,
                            goal_id=goal.goal_id)
    except Exception as exc:
        # One goal whose observer raises must not abort the rest of the pass,
        # and must not be recorded as healthy: "unknown" is the honest answer
        # to "I could not look", and the error is kept in the detail.
        return GoalObservation(
            goal_id=goal.goal_id, observer=goal.kind, target=goal.target,
            expected="", actual=f"observer error: {str(exc)[:200]}",
            result="unknown")

def _observe_for_monitor(goal: Goal) -> GoalObservation:
    """One look, with a dead local service read as down rather than unreachable.

    `observe_http` is right to call an unreachable endpoint UNKNOWN: as a
    *verifier* it must not manufacture a failure out of a network condition, and
    a timeout or an unresolvable name genuinely says nothing about the service.
    A *monitor* asks a different question -- "should I act?" -- and for a local
    endpoint there is one answer it can act on: the address refused the
    connection, so something on this machine is not serving where the person
    said it would be.

    Only a refusal is reclassified. A timeout, a DNS failure or a remote host
    stays UNKNOWN, because none of them says the service is down; treating them
    as failures would let a network blip trigger a restart. The distinction is
    made here, at the monitor, rather than in the observer, so the verifier's
    contract is unchanged.
    """
    observation = _observe(goal)
    if observation.result != "unknown" or goal.kind != "http":
        return observation
    if not _is_local_target(goal.target):
        return observation
    if "refused" not in (observation.actual or "").lower():
        return observation
    return GoalObservation(
        goal_id=observation.goal_id, observer=observation.observer,
        target=observation.target, expected=observation.expected,
        actual=observation.actual, result="failed", at=observation.at)

def _is_local_target(url: str) -> bool:
    """Whether a goal points at this machine, where a refusal means 'down'."""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return False
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def _validate_recovery(raw: Any) -> Dict[str, Any]:
    """Accept a recovery block only when it says exactly what to run.

    Stored recovery is executable, so it is validated as strictly as the goal
    itself. An empty or absent block is not an error -- it means "observe only",
    which is what every goal written before recovery existed meant.
    """
    if raw in (None, {}, ""):
        return {}
    if not isinstance(raw, dict):
        raise ValueError(
            f"recovery must be an object, got {type(raw).__name__}")

    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in RECOVERY_KINDS:
        raise ValueError(
            f"{kind!r} is not a recovery kind. Known: {', '.join(RECOVERY_KINDS)}.")

    command = raw.get("command")
    if isinstance(command, str) or not isinstance(command, (list, tuple)):
        # A string would have to be split to become argv, and splitting a string
        # into a command line is how a stored value becomes shell injection. The
        # caller states the argv it means.
        raise ValueError(
            "recovery.command must be a list of arguments (an argv), not a "
            "string; a string would have to be split into one, and that is "
            "where a stored value turns into shell injection")
    argv = [str(part) for part in command]
    if not argv:
        raise ValueError("recovery.command cannot be empty")
    if not argv[0].strip():
        raise ValueError("recovery.command[0] must name the program to run")

    allow_pid = raw.get("allow_pid", 0)
    try:
        allow_pid = int(allow_pid or 0)
    except (TypeError, ValueError):
        raise ValueError(f"allow_pid must be an integer, got {allow_pid!r}") from None
    if allow_pid < 0:
        raise ValueError("allow_pid cannot be negative")

    return {"kind": kind, "command": argv, "allow_pid": allow_pid}

def _pid_is_alive(pid: int) -> bool:
    """Whether a process with ``pid`` currently exists (even if owned by another user).

    ``PermissionError`` (EPERM) proves the PID is alive and owned by another
    user (such as root PID 1). Only ``ProcessLookupError`` (ESRCH) means no
    process exists with that PID.
    """
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True


def _pid_command_line(pid: int) -> Optional[str]:
    """The command line of a live process, or None when unreadable or absent.

    Used to prove the pid the person authorized still belongs to the process
    they meant. Killing by pid alone is not safe: pids are reused, so a stored
    number can name a completely different program by the time a failure fires.
    """
    if pid <= 0:
        return None
    try:
        completed = subprocess.run(
            ["ps", "-o", "command=", "-p", str(pid)],
            capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    line = (completed.stdout or "").strip()
    return line or None

def _tail_of(path: Path, limit: int = 200) -> str:
    """The last line a recovery command wrote, for a detail a person can read.

    Best effort by design: a missing or unreadable log says nothing about the
    recovery, so it returns "" rather than raising into the caller's gate.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if not text:
        return ""
    last = text.splitlines()[-1].strip()
    return last[:limit]

def _recovery_backoff_remaining(goal: Goal, now: float) -> float:
    """Seconds still to wait before this goal's next attempt may run, or 0."""
    if not goal.last_recovery_at:
        return 0.0
    index = min(goal.recovery_count, len(RECOVERY_BACKOFF_SECONDS) - 1)
    wait = float(RECOVERY_BACKOFF_SECONDS[max(0, index - 1)])
    return max(0.0, (goal.last_recovery_at + wait) - now)

def attempt_recovery(goal: Goal, *, now: Optional[float] = None) -> Dict[str, Any]:
    """Run the goal's authorized recovery once, if and only if it is allowed to.

    Every refusal here is a real gate, not a formality:

    * no ``recovery`` block -> nothing was authorized, so nothing runs;
    * the attempt budget is spent -> a service that keeps dying is not being
      fixed, and a fourth restart would only hide that;
    * backoff not yet elapsed -> a fast interval must not become a restart loop;
    * ``allow_pid`` names a live process whose command line is not the one the
      person authorized -> the pid was reused or repurposed, and it is refused.

    The action itself is an argv list executed without a shell. Returns a dict
    describing what happened; the caller records it. This function never runs
    the observer -- verification is separate and independent on purpose.
    """
    moment = float(now) if now is not None else time.time()

    def refuse(why: str) -> Dict[str, Any]:
        return {"goal_id": goal.goal_id, "attempted": False, "ok": False,
                "detail": why, "at": moment}

    if not goal.recovery:
        return refuse("no recovery was authorized for this goal; it observes only")
    if not goal.enabled:
        return refuse("the goal is disabled, so its recovery does not run")

    if goal.recovery_count >= goal.max_recoveries:
        return refuse(
            f"recovery budget spent ({goal.recovery_count}/{goal.max_recoveries}); "
            "the service is not staying up, so this needs a person")

    remaining = _recovery_backoff_remaining(goal, moment)
    if remaining > 0:
        return refuse(f"backing off for another {remaining:.0f}s before retrying")

    allow_pid = int(goal.recovery.get("allow_pid") or 0)
    if allow_pid:
        line = _pid_command_line(allow_pid)
        authorized = " ".join(goal.recovery.get("command") or [])
        if line is not None:
            if line != authorized:
                # The pid is alive but is not the program this recovery was
                # written for. Refusing is the only safe answer: the number has
                # been reused, or someone else's process now holds it.
                return refuse(
                    f"pid {allow_pid} is running {line!r}, not the authorized "
                    f"{authorized!r}; refusing to act on a process this goal "
                    "was not authorized to touch")
        elif _pid_is_alive(allow_pid):
            # Fail closed: the pid is alive (e.g., owned by root/another user
            # or restricted by sandbox), so its command line could not be
            # verified against the authorized command.
            return refuse(
                f"pid {allow_pid} is alive but its command line could not be "
                f"verified against {authorized!r}; refusing to act on a process "
                "this goal was not authorized to touch")

    argv = list(goal.recovery.get("command") or [])
    # A recovery command is normally a daemon launch -- "start this service" --
    # and such a program does not exit. Waiting on it for its exit code meant
    # every recovery blocked until its 30s deadline and then reported failure
    # even when the service had come up perfectly: measured 2026-11-24. So it is
    # started detached, with its output to a log file, and the *program being
    # alive* is what "ran" means here. Whether the service actually works is
    # decided afterwards by the observer, never by this return code.
    log_path = Path(tempfile.gettempdir()) / f"vantage-recovery-{goal.goal_id}.log"
    try:
        with open(log_path, "ab") as sink:
            started = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL, stdout=sink,
                stderr=subprocess.STDOUT, start_new_session=True)
    except FileNotFoundError:
        return refuse(f"the recovery command {argv[0]!r} does not exist")
    except OSError as exc:
        return refuse(f"the recovery command could not run: {exc}")

    # A start command that dies immediately (a typo, a missing config) is a
    # refusal worth reporting now rather than after the next observation. A
    # short grace period is enough: a failing exec fails in milliseconds, and a
    # healthy daemon is still running at the end of it.
    try:
        exit_code = started.wait(timeout=RECOVERY_STARTUP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        exit_code = None

    if exit_code not in (None, 0):
        tail = _tail_of(log_path)
        return refuse(
            f"the recovery command exited {exit_code} straight away"
            + (f": {tail}" if tail else ""))

    detail = (f"started pid {started.pid}"
              + ("" if exit_code is None else f" (exited {exit_code})")
              + (f"; {_tail_of(log_path)}" if _tail_of(log_path) else ""))
    return {"goal_id": goal.goal_id, "attempted": True, "ok": True,
            "detail": detail[:MAX_DETAIL_LENGTH], "exit_code": exit_code,
            "pid": started.pid, "at": moment}


def run_due_recoveries(store: GoalStore, *,
                       now: Optional[float] = None,
                       require_consecutive_failures: int = 1) -> List[Dict[str, Any]]:
    """Observe due goals, and recover the ones that failed and are authorized to be.

    The whole authorized-recovery journey in one place:

        observe -> failure detected -> the goal's own authorization checked ->
        bounded, backed-off recovery runs -> the world is observed AGAIN, by the
        goal's own verifier, and only that second look decides whether it worked.

    Two rules make this honest rather than merely automatic:

    * The recovery's own exit code is never the verdict. A restart command that
      exits 0 proves a process was spawned, not that the service answers. The
      post-recovery observation is what gets recorded as the outcome, and it is
      the same observer that detected the failure.
    * A goal with no ``recovery`` is observed and reported, exactly as before.
      Monitoring never escalates into acting on its own.

    ``require_consecutive_failures`` is the debounce: with 1, one bad look is
    enough to act; a higher number makes the monitor wait for the failure to
    persist so a single network blip does not trigger a restart.

    Returns one dict per goal observed, each carrying what was seen and, where
    one ran, what the recovery did and what it changed.
    """
    moment = float(now) if now is not None else time.time()
    outcomes: List[Dict[str, Any]] = []

    for goal in store.due(moment):
        if not goal.enabled:
            continue

        observation = _observe_for_monitor(goal)
        store.record_observation(goal.goal_id, result=observation.result,
                                 detail=observation.actual, now=moment)
        record: Dict[str, Any] = {
            "goal_id": goal.goal_id,
            "result": observation.result,
            "detail": observation.actual,
        }

        if observation.result != "failed" or not goal.recovery:
            outcomes.append(record)
            continue
        if goal.consecutive_failures + 1 < max(1, require_consecutive_failures):
            # Not yet persistent enough to act on. The observation is recorded;
            # the next look decides.
            outcomes.append(record)
            continue

        attempt = attempt_recovery(goal, now=moment)
        store.record_recovery(goal.goal_id, attempted=bool(attempt["attempted"]),
                              ok=bool(attempt["ok"]),
                              detail=str(attempt["detail"]),
                              now=float(attempt["at"]))

        record["recovery_attempted"] = bool(attempt["attempted"])
        record["recovery_detail"] = attempt["detail"]

        if not attempt["attempted"]:
            outcomes.append(record)
            continue

        # The verdict is what the world looks like now, not what the command
        # said. Observed through the same path that called it broken.
        after = _observe(goal)
        store.record_observation(goal.goal_id, result=after.result,
                                 detail=after.actual, now=moment)
        record["recovered"] = after.result == "verified"
        record["after_recovery"] = after.actual
        outcomes.append(record)

    return outcomes


def run_due_observations(store: GoalStore, *,
                         now: Optional[float] = None) -> List[Dict[str, str]]:
    """Look at every due goal once and record what was found.

    The caller decides the cadence; this function runs once and returns. Each
    observation is written back through ``store.record_observation`` using the
    same ``now``, so several goals checked in one pass share a timestamp and
    none becomes due again until its own interval has passed.

    A disabled goal is skipped even if it appeared in the due list, so a
    ``disable()`` that landed between the two steps still wins. Returns one
    ``{goal_id, result, detail}`` dict per goal actually observed.
    """
    moment = float(now) if now is not None else time.time()
    outcomes: List[Dict[str, str]] = []
    for goal in store.due(moment):
        if not goal.enabled:
            continue
        observation = _observe(goal)
        store.record_observation(goal.goal_id, result=observation.result,
                                 detail=observation.actual, now=moment)
        outcomes.append({
            "goal_id": goal.goal_id,
            "result": observation.result,
            "detail": observation.actual,
        })
    return outcomes

# -- connecting an observation to a mission --------------------------------

def mission_condition_for(goal) -> Dict[str, Any]:
    """How a monitored goal becomes a verifiable mission condition.

    A goal is only worth a mission if its success can be checked independently.
    This maps the goal's own observer to the same declarative verifier shape the
    mission runner uses, so "the mission completed" means the resource was
    actually observed healthy -- not that the monitor fired.
    """
    condition_id = f"G:{goal.goal_id}"
    if goal.kind == "http":
        return {"condition_id": condition_id,
                "statement": f"{goal.target} answers HTTP 200"
                             + (f" with {goal.expect_body!r}" if goal.expect_body else ""),
                "verifier": "http"}
    return {"condition_id": condition_id,
            "statement": f"{goal.target} exists and matches",
            "verifier": "file"}


def verifier_for(goal):
    """A real verifier for this goal, reusing the self-healing observers."""
    from .selfhealing import observe_file, observe_http

    condition_id = f"G:{goal.goal_id}"

    def verify(mission):
        if goal.kind == "http":
            observation = observe_http(goal.target, expect_body=goal.expect_body or "",
                                       goal_id=goal.goal_id)
        else:
            observation = observe_file(goal.target,
                                       expect_text=goal.expect_text,
                                       goal_id=goal.goal_id)
        return _as_verification(observation, condition_id)

    return verify


def _as_verification(observation, condition_id):
    from .mission_runner import Verification
    from .missions import ConditionStatus

    return Verification(condition_id, ConditionStatus(observation.result),
                        observation.actual)


def violation_outcome(outcomes: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """The observations that are not 'verified' -- what a mission should react to.

    UNKNOWN is included: a goal that cannot be observed is not healthy, and a
    monitor that silently dropped it would report a quiet system that is
    actually blind.
    """
    return [o for o in outcomes if o.get("result") != "verified"]
