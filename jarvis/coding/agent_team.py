"""Run a mission's tasks as a dependency-aware team of coding workers.

A single coding tool can spawn one worktree and run one agent in it. A mission
is several tasks that should not all run one after another: two tasks that touch
disjoint files have no reason to wait for each other, so they run *concurrently*,
each in its own worktree on its own branch. A task that declares a dependency
starts only once every task it depends on has actually **completed**.

The rules are structural, not advisory:

* **The graph is validated before anything is created.** Unknown dependencies,
  cycles, and two tasks that name the same output path are refused up front. Two
  workers writing the same file is a source-ownership conflict, not a race to be
  resolved by timing, so it is an error rather than a coin flip.
* **One worktree per task.** ``jarvis.coding.worktrees.create_worktree`` gives
  every task an independent working directory and branch, so a task's edits are
  isolated from the user's checkout and from every other task.
* **Concurrency is bounded and measured.** At most ``max_concurrent`` workers
  hold a slot at once; the observed peak and the interval overlap between tasks
  are reported so "they ran in parallel" is a measurement, not a claim.
* **A failure is contained.** A task that fails, blocks, or is cancelled marks
  its dependents ``BLOCKED`` -- they never run on top of a half-finished
  prerequisite, and they are never reported ``COMPLETED``.
* **The diff is the evidence.** Each task's ``git diff`` is collected from its
  own worktree; the source repository is never written to.

The worker is injectable: ``worker(task, worktree_path) -> dict``. Tests pass a
fake worker so the dispatcher is exercised without a network or a real agent.
With no worker, the real coding path is resolved through
``jarvis.tools.coding_agent``; when no agent can run, each task reports
``BLOCKED`` with a sentence saying why rather than pretending it did work.

``run`` is async and cooperatively cancellable: cancelling it settles every task
to ``CANCELLED`` (never ``COMPLETED``), records the partial report on
``last_result``, and re-raises ``asyncio.CancelledError`` so the caller's task is
still seen as cancelled.
"""

from __future__ import annotations

import asyncio
import json
import posixpath
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..logging_setup import get_logger
from .worktrees import create_worktree, remove_worktree

log = get_logger("coding.agent_team")

# Task states. QUEUED and RUNNING are transient; the rest are terminal.
QUEUED = "QUEUED"
RUNNING = "RUNNING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
BLOCKED = "BLOCKED"
CANCELLED = "CANCELLED"

_TERMINAL = frozenset({COMPLETED, FAILED, BLOCKED, CANCELLED})
_DID_NOT_COMPLETE = frozenset({FAILED, BLOCKED, CANCELLED})

#: What the ``/coding/team`` route accepts, one place so the route clamp and the
#: native view's steppers cannot drift apart. Measured 2026-12-04: the view
#: offered "Tasks: 1...10" and "Max concurrent: 1...5" while the route silently
#: clamped to 6 and 4 -- a person who chose 10 got 6 and was never told.
MAX_TEAM_TASKS = 6
MAX_TEAM_CONCURRENCY = 4

#: Local git calls for evidence collection; bounded so a wedged index cannot hang
#: a run that has otherwise finished.
_GIT_TIMEOUT_SECONDS = 30.0

#: ``worker(task, worktree_path) -> dict``. A dict with ``ok`` True marks the
#: task complete; ``ok`` False (or ``blocked`` True) is a failure/block.
Worker = Callable[[Dict[str, Any], str], Any]


class AgentTeamError(Exception):
    """A mission graph was refused, with a sentence saying why."""


def _git(path: str, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", path, *args],
                              capture_output=True, text=True, timeout=_GIT_TIMEOUT_SECONDS)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:  # pragma: no cover - environment
        return subprocess.CompletedProcess(args, returncode=1, stdout="", stderr=str(exc))


def _norm_write(path: Any) -> str:
    """Normalise a write path so ``a//b`` and ``./a/b`` collide as they should."""
    text = str(path).strip().replace("\\", "/")
    normalised = posixpath.normpath(text)
    return normalised


@dataclass
class _TaskRecord:
    """Mutable per-task state for one run."""

    id: str
    state: str = QUEUED
    start: Optional[float] = None
    finish: Optional[float] = None
    diff: str = ""
    files_changed: int = 0
    error: Optional[str] = None
    #: The worktree this task ran in and the branch its work is on. Carried so
    #: the result can be integrated: without them a completed task's diff is
    #: visible but its work is unreachable in the project.
    path: Optional[str] = None
    branch: Optional[str] = None
    files: Optional[List[str]] = None
    committed: bool = False
    test_output: str = ""
    adapter: str = ""
    #: Per-iteration evidence from the engineering loop (discover/edit/test
    #: steps and their errors). Kept so a failed task can be diagnosed from the
    #: report instead of a bare "max_iterations".
    evidence: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "state": self.state,
            "start": self.start,
            "finish": self.finish,
            "diff": self.diff,
            "files_changed": self.files_changed,
            "error": self.error,
            "path": self.path,
            "branch": self.branch,
            "files": self.files or [],
            "committed": self.committed,
            "test_output": self.test_output,
            "adapter": self.adapter,
            "evidence": list(self.evidence),
        }


def _collect_diff(path: str) -> Tuple[str, int]:
    """(unified diff, number of files changed) from one worktree.

    ``git add -N`` marks untracked files intent-to-add so a worker that creates a
    new file still shows up in ``git diff HEAD`` -- otherwise new files (the
    common case) would be invisible evidence.
    """
    try:
        _git(path, "add", "-N", ".")
        completed = _git(path, "diff", "HEAD")
        if completed.returncode != 0:
            completed = _git(path, "diff")
        text = completed.stdout or ""
    except Exception:  # noqa: BLE001 - evidence collection must not fail the run
        return "", 0
    files = sum(1 for line in text.splitlines() if line.startswith("diff --git "))
    return text, files


def _changed_file_list(path: str) -> List[str]:
    """The repo-relative paths a task's worktree changed, from ``git`` itself."""
    try:
        _git(path, "add", "-N", ".")
        completed = _git(path, "diff", "--name-only", "HEAD")
        if completed.returncode != 0:
            completed = _git(path, "diff", "--name-only")
        return [line.strip() for line in (completed.stdout or "").splitlines() if line.strip()]
    except Exception:  # noqa: BLE001 - evidence collection must not fail the run
        return []


def _commit_task(path: str, task_id: str, message: str) -> bool:
    """Commit a completed task's changes to its own branch.

    Without this the work lives only as an uncommitted diff in a worktree, so a
    later integration step (which merges a branch) has nothing to merge, and
    removing the worktree throws the work away. It is committed here so the
    branch is the durable artifact. Returns False when there was nothing to
    commit or git refused -- the task still reports its diff either way.
    """
    try:
        _git(path, "add", "-A")
        # ``diff --cached --quiet`` exits 0 when there is nothing staged.
        staged = _git(path, "diff", "--cached", "--quiet")
        if staged.returncode == 0:
            return False
        done = _git(path, "-c", "user.email=vantage@localhost",
                    "-c", "user.name=Vantage Team",
                    "commit", "-q", "-m", message or f"{task_id}: mission task")
        return done.returncode == 0
    except Exception:  # noqa: BLE001 - a commit failure is reported, not fatal
        return False


async def _default_worker(task: Dict[str, Any], worktree_path: str, timeout: float) -> Dict[str, Any]:
    """The real coding path, used when no worker is injected.

    Resolves the coding-agent executable through the same seam the status
    endpoints use (``agent_cli_path``). If none can run, the task is reported
    *blocked* -- honestly -- rather than pretending a run happened. When an agent
    is reachable, it is driven in the worktree the caller already created, and
    its own terminal reason is turned into a plain sentence.
    """
    from ..tools import coding_agent as ca
    from ..tools.base import run_command

    # TRY THE LOCAL MODEL FIRST.
    #
    # Measured 2026-11-30: this function resolved only `agent_cli_path`, which
    # returns the npx-cached Claude Code. That binary is reachable but not
    # signed in, so every task reported BLOCKED -- while LocalCoder, which
    # demonstrably generates real diffs with the local mist-8b model, was never
    # tried. A working code generator and a dispatcher that refused to work,
    # coexisting because nothing connected them.
    #
    # A local adapter is also the right first choice on principle: it keeps
    # project source on this machine, and the user's privacy settings do not
    # have to be consulted to prefer it.
    prompt_text = str(task.get("goal") or "").strip()
    # A task owns exactly the files it declares in `writes`. Pass that scope so
    # the coder edits only those files: measured 2026-12-03, an unscoped task
    # rewrote sibling modules it did not own ("the model proposed 4 files"),
    # which the guard correctly refused. Naming the files is the same principle
    # as the worktree, one level finer.
    writes = [w for w in (task.get("writes") or []) if isinstance(w, str) and w.strip()]
    # A write target the coder refuses to edit must not consume the edit budget.
    # Measured 2026-12-03: a plan whose tasks listed a test file alongside the
    # module sized the budget to 2, the model spent it on the uneditable test,
    # and the legitimate module edit never landed.
    from ..tools.local_coder import _looks_like_test as _is_test_path
    editable = [w for w in writes if not _is_test_path(w.replace("\\", "/").split("/"))]
    if editable:
        prompt_text = (prompt_text + "\n\nEdit ONLY these file(s): "
                       + ", ".join(editable) + ". Do not change any other file.")
    local_outcome = await _try_local_coder(prompt_text, worktree_path, timeout,
                                           max_files=max(1, len(editable)) if editable else 3)
    if local_outcome is not None:
        return local_outcome

    cli = ca.agent_cli_path()
    if cli is None:
        return {"ok": False, "blocked": True,
                "error": "No coding agent is reachable on this laptop, so this task did not run."}
    adapter = ca._adapter_for_cli(cli)  # noqa: SLF001 - the module's own resolution seam
    if adapter is None or not adapter.supports_noninteractive:
        return {"ok": False, "blocked": True,
                "error": "No coding agent that can run without a terminal is reachable."}

    prompt = str(task.get("goal") or "").strip()
    argv = adapter.build_argv(prompt, worktree_path)
    code, out, err = await run_command(argv, cwd=worktree_path, timeout=timeout)

    if code != 0 and not out.strip():
        return {"ok": False, "error": err or f"{adapter.name} exited {code}."}
    payload = None
    if out.strip():
        try:
            payload = json.loads(out)
        except ValueError:
            payload = None
    if payload is None:
        return {"ok": False,
                "error": f"{adapter.name} exited without an answer this tool could read."}
    said, errored = ca._answer(payload)  # noqa: SLF001 - shared answer-parsing helper
    reason = str(payload.get("terminal_reason") or "") if isinstance(payload, dict) else ""
    no_turns = isinstance(payload, dict) and not payload.get("num_turns")
    if reason == "api_error" or (not said and not errored and no_turns):
        return {"ok": False, "blocked": True,
                "error": "The coding agent is reachable but not signed in, so it did no work."}
    if errored or code != 0:
        return {"ok": False, "error": said or err or "The coding agent reported an error."}
    return {"ok": True, "message": said}


async def _try_local_coder(prompt: str, worktree_path: str,
                           timeout: float, max_files: int = 3) -> Optional[Dict[str, Any]]:
    """Run the task with the local model adapter, or None if it cannot run.

    Returns a result dict when the local adapter is AVAILABLE -- including an
    honest failure if it tried and could not apply a change. Returns None only
    when the adapter is unavailable, so the caller can fall through to a CLI
    agent. That distinction matters: "I could not run" and "I ran and failed"
    are different, and collapsing them is how a blocked task gets mistaken for
    a broken one.
    """
    try:
        from ..tools.local_coder import LocalCoder
    except Exception:  # noqa: BLE001
        return None
    # Construct the coder the way the rest of the app is configured, not bare.
    # A bare ``LocalCoder()`` discovers and picks its own model from whatever the
    # server lists, which on a multi-model server means the largest one (measured
    # 2026-12-02: it chose qwen3.8-27b-mlx while the operator had selected a 9B,
    # and the 27B timed out on every task). The configured model is the one the
    # person chose, so it has to reach the worker.
    try:
        from ..config import get_settings
        _s = get_settings()
        coder = LocalCoder(base_url=_s.llm_base_url or None,
                           model=_s.llm_model or "",
                           api_key=_s.llm_api_key or None)
    except Exception:  # noqa: BLE001 - no settings means fall back to discovery
        coder = LocalCoder()
    try:
        available, _detail = coder.available()
    except Exception:  # noqa: BLE001
        return None
    if not available:
        return None

    import asyncio as _asyncio

    # Prefer the bounded edit -> test -> repair loop when the project has a
    # discoverable test command. That is what lets a worker notice its own
    # change did not pass and try to fix it, instead of the team reporting a
    # task COMPLETED that leaves the project's tests red. It falls back to a
    # single blind edit when there is nothing to run.
    try:
        from ..tools.local_agent_loop import discover_test_command, run_engineering_task
        cmd, _kind = discover_test_command(Path(worktree_path))
    except Exception:  # noqa: BLE001 - no loop available means the simple path
        cmd = None
        run_engineering_task = None  # type: ignore[assignment]

    if cmd and run_engineering_task is not None:
        try:
            outcome = await _asyncio.to_thread(
                run_engineering_task, prompt, Path(worktree_path),
                # Three attempts: an initial edit plus two repairs. Measured
                # 2026-12-03: a small local model needed exactly two repair
                # rounds to pass a real acceptance test, and a budget of two
                # (one repair) reported a task FAILED that a third attempt
                # completed. The loop stops early when a pass or no-progress
                # is detected, so three costs nothing on an easy task.
                max_iterations=3,
                # The inference gate serializes model calls to one local server,
                # so a worker's wall-clock budget must cover its turn PLUS the
                # queued turns ahead of it. With up to three workers each needing
                # a few turns, the old 1.5x budget made the tail workers expire
                # while merely waiting. Scale with the concurrency allowance.
                max_seconds=max(180.0, timeout * 3.0),
                coder=coder,
                max_files=max(1, max_files),
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"the engineering loop raised: {type(exc).__name__}: {exc}"}
        evidence = outcome.get("evidence") or []
        if outcome.get("ok"):
            if outcome.get("collection_skipped"):
                # Tests never actually ran a passing set; say so instead of the
                # flat "tests pass" claim (measured 2026-12-04).
                message = ("the scoped tests could not be collected (a sibling "
                           "module is not written yet); the change was applied "
                           "without a passing test run")
            else:
                message = f"tests pass after {outcome.get('iterations')} iteration(s)"
            return {"ok": True,
                    "message": message,
                    "changed": outcome.get("changed") or [],
                    "diff": outcome.get("diff") or "",
                    "test_output": (outcome.get("test_output") or "")[-1500:],
                    "adapter": "local-loop"}
        return {"ok": False,
                "error": (f"tests did not pass ({outcome.get('stopped_because')}): "
                          + (outcome.get("error") or "")[:300]),
                "changed": outcome.get("changed") or [],
                "diff": outcome.get("diff") or "",
                "test_output": (outcome.get("test_output") or "")[-1500:],
                "evidence": evidence[-4:],
                "adapter": "local-loop"}

    try:
        outcome = await _asyncio.to_thread(
            coder.plan_and_edit, prompt, worktree_path, max_files=3, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"the local coder raised: {type(exc).__name__}: {exc}"}

    if outcome.get("ok"):
        return {"ok": True, "message": outcome.get("summary") or "changed files",
                "changed": outcome.get("changed") or [],
                "diff": outcome.get("diff") or "",
                "adapter": "local:" + str(outcome.get("model") or "unknown")}
    return {"ok": False,
            "error": outcome.get("error") or "the local coder could not apply a change",
            "adapter": "local:" + str(outcome.get("model") or "unknown")}


def _record_worker_outcome(ok: bool, detail: str = "") -> None:
    """File a worker outcome against the configured model, best-effort."""
    try:
        from ..config import get_settings
        from ..interop.capability_registry import DEFAULT_REGISTRY
        model = str(getattr(get_settings(), "llm_model", "") or "").strip()
        if model:
            DEFAULT_REGISTRY.record(model, task="mission:worker", structured_ok=bool(ok),
                                    failure_reason=(detail or "")[:200])
    except Exception:  # noqa: BLE001 - evidence is best-effort
        pass


class AgentTeam:
    """Launch a mission's independent tasks concurrently, honouring dependencies."""

    def __init__(self) -> None:
        #: The report from the most recent run, including a cancelled one. Set
        #: before ``run`` returns or re-raises, so a cancellation is inspectable.
        self.last_result: Optional[Dict[str, Any]] = None

    # -- planning -----------------------------------------------------------

    def plan(self, tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Validate a mission graph and return a topological launch order.

        Refuses (with :class:`AgentTeamError`): duplicate or missing ids, a
        dependency on an id that is not in the mission, a cycle, and two tasks
        that name the same output path (overlapping writers are a conflict).
        """
        return _validate(tasks)

    # -- running ------------------------------------------------------------

    async def run(
        self,
        project: Any,
        tasks: List[Dict[str, Any]],
        *,
        base: str = "HEAD",
        worker: Optional[Worker] = None,
        max_concurrent: int = 3,
        timeout: float = 180,
        cleanup: bool = False,
    ) -> Dict[str, Any]:
        """Run every task in its own worktree, concurrent subject to dependencies.

        Returns ``{"ok", "tasks": [...], "peak_concurrent", "overlaps"}``. ``ok``
        is True only when every task completed. Cancelling the awaited run
        settles every task to ``CANCELLED``, stores the report on
        ``last_result``, and re-raises ``asyncio.CancelledError``.
        """
        if not isinstance(max_concurrent, int) or max_concurrent < 1:
            raise AgentTeamError("max_concurrent must be a positive integer")

        planned = _validate(tasks)  # raises AgentTeamError on an invalid graph
        order: List[str] = planned["order"]
        by_id: Dict[str, Dict[str, Any]] = {t["id"]: t for t in tasks}
        ordered = [by_id[tid] for tid in order]

        records: Dict[str, _TaskRecord] = {tid: _TaskRecord(id=tid) for tid in order}
        done_event: Dict[str, asyncio.Event] = {tid: asyncio.Event() for tid in order}

        # One worktree per task, created before the async fan-out (git worktree
        # operations are synchronous). A failed creation blocks that task only.
        worktrees: Dict[str, Optional[str]] = {}
        branches: Dict[str, str] = {}
        wt_error: Dict[str, str] = {}
        for task in ordered:
            tid = task["id"]
            try:
                wt = create_worktree(project, commit=base)
                worktrees[tid] = wt.path
                branches[tid] = wt.branch
            except Exception as exc:  # noqa: BLE001 - report, do not crash the team
                worktrees[tid] = None
                wt_error[tid] = f"could not create a worktree: {type(exc).__name__}: {exc}"

        sem = asyncio.Semaphore(max_concurrent)
        state_box = {"current": 0, "peak": 0}

        async def _run_one(task: Dict[str, Any], rec: _TaskRecord, path: str) -> None:
            if worker is not None:
                result = await asyncio.wait_for(worker(task, path), timeout=timeout)
            else:
                result = await _default_worker(task, path, timeout)

            diff_text, files = _collect_diff(path)
            rec.diff = diff_text
            rec.files_changed = files
            rec.path = path
            rec.branch = branches.get(rec.id)
            rec.files = _changed_file_list(path)

            if not isinstance(result, dict):
                raise TypeError(f"worker returned {type(result).__name__}, expected a dict")
            if result.get("blocked"):
                rec.state = BLOCKED
                rec.error = str(result.get("error") or "worker reported the task blocked")
            elif result.get("ok"):
                rec.state = COMPLETED
                # Record the worker success against the model so future model
                # selection has real mission evidence, not just per-edit parses.
                _record_worker_outcome(True)
                # Persist the work onto the task's branch before anything else
                # looks at it, so an integration step can merge it.
                if rec.path:
                    rec.committed = _commit_task(
                        rec.path, rec.id, f"{rec.id}: {task.get('goal', 'mission task')}"[:200])
            else:
                rec.state = FAILED
                _record_worker_outcome(False, str(result.get("error") or ""))
                rec.error = str(result.get("error")
                                or result.get("message")
                                or "worker reported failure")
            rec.test_output = str(result.get("test_output") or "")
            rec.adapter = str(result.get("adapter") or "")
            rec.evidence = list(result.get("evidence") or [])

        async def _launch(task: Dict[str, Any]) -> None:
            tid = task["id"]
            rec = records[tid]
            try:
                # Wait for dependencies WITHOUT holding a concurrency slot, so a
                # dependent never starves the very task it waits on.
                for dep in task.get("depends_on", []):
                    await done_event[dep].wait()

                # A task cannot start on top of a prerequisite that did not
                # complete; mark it BLOCKED (never COMPLETED) without spending a slot.
                unmet = [d for d in task.get("depends_on", [])
                         if records[d].state != COMPLETED]
                if unmet:
                    rec.state = BLOCKED
                    rec.error = "dependency " + ", ".join(unmet) + " did not complete"
                    return
                path = worktrees.get(tid)
                if path is None:
                    rec.state = BLOCKED
                    rec.error = wt_error.get(tid, "no worktree was created")
                    return
                # Record the worktree on the report before the worker runs, so a
                # run cancelled mid-flight still names the path and branch it
                # created (the cleanup uses them; the report used to show null).
                rec.path = path
                rec.branch = branches.get(tid)

                async with sem:
                    state_box["current"] += 1
                    state_box["peak"] = max(state_box["peak"], state_box["current"])
                    rec.state = RUNNING
                    rec.start = time.monotonic()
                    try:
                        await _run_one(task, rec, path)
                    except asyncio.CancelledError:
                        rec.state = CANCELLED
                        raise
                    except asyncio.TimeoutError:
                        rec.state = FAILED
                        rec.error = f"worker exceeded {timeout:g}s"
                    except Exception as exc:  # noqa: BLE001 - a worker must not crash the team
                        rec.state = FAILED
                        rec.error = f"{type(exc).__name__}: {exc}"
                    finally:
                        rec.finish = time.monotonic()
                        state_box["current"] -= 1
            except asyncio.CancelledError:
                if rec.state not in _TERMINAL:
                    rec.state = CANCELLED
                    if rec.finish is None:
                        rec.finish = time.monotonic()
                raise
            finally:
                done_event[tid].set()

        child_tasks = [asyncio.ensure_future(_launch(task)) for task in ordered]

        try:
            await asyncio.gather(*child_tasks)
        except asyncio.CancelledError:
            for child in child_tasks:
                child.cancel()
            # Let every child settle its state/finish/done_event, then report.
            await asyncio.gather(*child_tasks, return_exceptions=True)
            for rec in records.values():
                if rec.state not in _TERMINAL:
                    rec.state = CANCELLED
                    if rec.finish is None:
                        rec.finish = time.monotonic()
            result = _build_result(records, state_box["peak"], ok=False, cancelled=True)
            # A cancelled or timed-out run used to leave every worktree and branch
            # it had created behind, because cleanup only ran after a successful
            # gather (found by the orchestration audit, 2026-12-04). Clean up what
            # this run made -- `remove_worktree` keeps a branch with unmerged
            # commits and never force-deletes, so no work is lost.
            if cleanup:
                result["cleanup"] = _cleanup_worktrees(project, worktrees, branches, result)
            self.last_result = result
            raise

        ok = all(rec.state == COMPLETED for rec in records.values())
        result = _build_result(records, state_box["peak"], ok=ok, cancelled=False)
        if cleanup:
            result["cleanup"] = _cleanup_worktrees(project, worktrees, branches, result)
        self.last_result = result
        log.info("agent team finished", extra_fields={
            "tasks": len(records), "ok": ok, "peak_concurrent": state_box["peak"]})
        return result


def _build_result(records: Dict[str, _TaskRecord], peak: int, *,
                  ok: bool, cancelled: bool) -> Dict[str, Any]:
    return {
        "ok": ok,
        "tasks": [rec.as_dict() for rec in records.values()],
        "peak_concurrent": peak,
        "overlaps": _overlaps(records),
        "cancelled": cancelled,
    }


def _cleanup_worktrees(project: Any, worktrees: Dict[str, Optional[str]],
                       branches: Dict[str, str], result: Dict[str, Any]) -> Dict[str, Any]:
    """Remove each task's worktree once its branch is merged into the project.

    Safe by construction: ``remove_worktree`` refuses the main tree, keeps the
    branch with ``git branch -d`` if it holds commits that are not merged, and
    never force-deletes. So a task whose work was integrated is cleaned up, and
    a task whose branch is unmerged is left exactly where it is, with the reason
    reported. Only called when the caller opted in (the API/route path), so a
    test or a debugging caller keeps its worktrees.
    """
    removed: List[str] = []
    kept: Dict[str, str] = {}
    for tid, path in worktrees.items():
        if not path:
            continue
        try:
            outcome = remove_worktree(project, path)
            if outcome.get("kept"):
                kept[tid] = str(outcome.get("note") or "kept")
            else:
                removed.append(tid)
        except Exception as exc:  # noqa: BLE001 - a kept worktree is reported, not fatal
            kept[tid] = f"{type(exc).__name__}: {exc}"
    return {"removed": removed, "kept": kept}


def _overlaps(records: Dict[str, _TaskRecord]) -> List[Dict[str, Any]]:
    """Every pair of tasks whose [start, finish] intervals intersect."""
    spans = [(rec.id, rec.start, rec.finish) for rec in records.values()
             if rec.start is not None and rec.finish is not None]
    overlaps: List[Dict[str, Any]] = []
    for i in range(len(spans)):
        for j in range(i + 1, len(spans)):
            a_id, a_start, a_finish = spans[i]
            b_id, b_start, b_finish = spans[j]
            lo = max(a_start, b_start)
            hi = min(a_finish, b_finish)
            if hi > lo:
                overlaps.append({"a": a_id, "b": b_id, "seconds": round(hi - lo, 6)})
    return overlaps


def _validate(tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Return a topological plan, or raise :class:`AgentTeamError`."""
    if not isinstance(tasks, list):
        raise AgentTeamError("a mission is a list of tasks")

    known: List[str] = []
    seen: set = set()
    for task in tasks:
        if not isinstance(task, dict):
            raise AgentTeamError("every task must be a dict with at least an 'id'")
        tid = task.get("id")
        if not isinstance(tid, str) or not tid.strip():
            raise AgentTeamError("every task needs a non-empty string 'id'")
        if tid in seen:
            raise AgentTeamError(f"duplicate task id {tid!r}; ids must be unique")
        seen.add(tid)
        known.append(tid)
        deps = task.get("depends_on", []) or []
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise AgentTeamError(f"task {tid!r}: 'depends_on' must be a list of task ids")
        writes = task.get("writes", []) or []
        if not isinstance(writes, list) or not all(isinstance(w, str) for w in writes):
            raise AgentTeamError(f"task {tid!r}: 'writes' must be a list of paths")

    # Unknown dependencies.
    for task in tasks:
        for dep in task.get("depends_on", []) or []:
            if dep not in seen:
                raise AgentTeamError(
                    f"task {task['id']!r} depends on unknown task {dep!r}")

    # Overlapping writers: the same normalised path claimed by two tasks.
    owner: Dict[str, str] = {}
    for task in tasks:
        for raw in task.get("writes", []) or []:
            path = _norm_write(raw)
            if path in owner:
                raise AgentTeamError(
                    f"tasks {owner[path]!r} and {task['id']!r} both write {path!r}; "
                    "overlapping writers are a source-ownership conflict, not a race")
            owner[path] = task["id"]

    # Cycle detection (Kahn's algorithm) and a stable topological order.
    indegree = {tid: 0 for tid in known}
    edges: Dict[str, List[str]] = {tid: [] for tid in known}
    for task in tasks:
        for dep in set(task.get("depends_on", []) or []):
            edges[dep].append(task["id"])
            indegree[task["id"]] += 1
    ready = [tid for tid in known if indegree[tid] == 0]
    order: List[str] = []
    while ready:
        tid = ready.pop(0)
        order.append(tid)
        for nxt in edges[tid]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    if len(order) != len(known):
        leftover = sorted(set(known) - set(order))
        raise AgentTeamError(
            f"the task graph has a cycle among {leftover}; dependencies must form a DAG")

    by_id = {t["id"]: t for t in tasks}
    return {
        "ok": True,
        "order": order,
        "tasks": [by_id[tid] for tid in order],
    }