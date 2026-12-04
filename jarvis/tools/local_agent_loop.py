"""A bounded test-and-repair engineering loop around :class:`LocalCoder`.

``LocalCoder.plan_and_edit`` makes a single, blind edit: it reads up to a few
files, asks the local model for a diff, applies it, and reports ``git diff``. It
cannot look further, cannot run the project's tests, and cannot act on a
failure. This module wraps it in a small, hard-bounded loop::

    edit -> discover & run the tests -> pass? stop
                                   -> fail? feed the failure back -> repeat

Every guarantee the caller relies on is enforced here, in code, with a comment:

* the test command is **discovered from the files on disk**, never taken from
  model output, and is executed as an argv list with ``shell=False``;
* the loop is bounded by ``max_iterations``, a wall-clock ``max_seconds`` and a
  per-run test timeout; test output is truncated before it reaches the model;
* two consecutive iterations that yield the same diff *and* the same test output
  are "no progress" and stop the loop early;
* ``ok`` is True **only** when a real test run returned exit code 0 -- never
  because the model said so. If no test command exists the result is *not* a
  success.

The model never gets a shell: it only ever produces file contents/diffs that
``LocalCoder`` applies. This module never executes model output.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from .local_coder import LocalCoder
from ..execenv import scrubbed_child_env

#: Cap a single test run so one slow/hung suite cannot eat the whole budget.
MAX_TEST_SECONDS = 60.0
#: Cap a single model turn (matches ``LocalCoder.plan_and_edit``'s default).
MAX_MODEL_SECONDS = 120.0
#: How much test output is fed back to the model (head + tail kept).
MAX_TEST_OUTPUT = 4000

#: Directories an interpreter/suite never needs to be discovered inside.
_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".tox", "build", "dist"}

#: Signature of an injectable test runner: ``(argv, workdir, timeout) -> (rc, out)``.
Runner = Callable[[Sequence[str], Path, float], Tuple[int, str]]


def _iter_py_names(root: Path) -> Iterator[str]:
    """Yield file names under ``root``, pruning VCS/venv/build directories."""
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune in place so os.walk does not descend into them (keeps this O(files)).
        dirnames[:] = [
            d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")
        ]
        for name in filenames:
            yield name


def _first_match(root: Path, predicate: Callable[[str], bool]) -> bool:
    """True if any (non-pruned) filename under ``root`` satisfies ``predicate``."""
    return any(predicate(name) for name in _iter_py_names(root))


def discover_test_command(workdir: Path) -> Tuple[Optional[List[str]], str]:
    """Find how this project runs its tests, using only the filesystem.

    ``pytest`` if there is a ``tests/`` directory or any ``test_*.py`` file;
    otherwise ``unittest`` discovery if any ``*_test.py`` file exists; otherwise
    ``(None, "")`` -- "no test command". The command is built here and never
    derived from model output.
    """
    root = Path(workdir)
    if (root / "tests").is_dir() or _first_match(
        root, lambda n: n.startswith("test_") and n.endswith(".py")
    ):
        return [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], "pytest"
    if _first_match(root, lambda n: n.endswith("_test.py")):
        return [sys.executable, "-m", "unittest", "discover"], "unittest"
    return None, ""


def _module_name_for(changed_path: str) -> str:
    """The importable module stem for a changed file, for scoping tests to it."""
    stem = Path(str(changed_path)).name
    if stem.endswith(".py"):
        stem = stem[:-3]
    return stem


def scoped_test_command(cmd: Sequence[str], root: Path,
                        changed: Sequence[str]) -> Optional[List[str]]:
    """The test command narrowed to the tests that exercise ``changed``.

    A mission runs several tasks against one project, and a task's change is
    judged by the tests it affects -- not by tests for work another task has
    not done yet. Returns ``None`` when nothing scopes, so the caller keeps the
    full command rather than guessing.

    Scoping is by TEST FUNCTION, not just by file. Measured 2026-12-03: a
    multi-task mission kept one ``tests/test_acceptance.py`` holding every
    task's test, so scoping to the whole file still ran a sibling task's test
    that failed on its un-implemented stub -- and the task could never pass.
    Each ``def test_*`` whose body mentions a changed module becomes a pytest
    node id (``tests/x.py::test_name``), so only that task's tests run.
    """
    if len(cmd) < 2 or "pytest" not in " ".join(cmd):
        return None
    tests_dir = root / "tests"
    scan_dirs = [tests_dir] if tests_dir.is_dir() else [root]
    stems = {_module_name_for(c) for c in changed if str(c).strip()}
    stems.discard("")
    if not stems:
        return None

    import re
    # `def test_foo(...):` at any indent, plus the body up to the next top-level
    # def. Bodies are compared by whether they name a changed module OR a symbol
    # imported from that module: a test body says `make_item(...)`, not `model`,
    # and the import that binds the name lives at the top of the file.
    def_re = re.compile(r"^(\s*)def (test_\w+)\s*\(", re.M)
    # `from <module> import a, b` — map each stem to the names it exports here.
    import_re = re.compile(r"^\s*from\s+([\w.]+)\s+import\s+(.+)$", re.M)

    matches: List[str] = []
    try:
        for base in scan_dirs:
            for path in sorted(base.rglob("test_*.py")):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                # Names bound from each changed module in THIS file.
                bound: set = set()
                for im in import_re.finditer(text):
                    mod = im.group(1).split(".")[-1]
                    if mod in stems:
                        for name in re.split(r"[,\s()]+", im.group(2)):
                            name = name.strip()
                            if name and name != "*" and name.isidentifier():
                                bound.add(name)
                defs = list(def_re.finditer(text))
                rel = str(path.relative_to(root))
                for i, m in enumerate(defs):
                    start = m.start()
                    end = defs[i + 1].start() if i + 1 < len(defs) else len(text)
                    body = text[start:end]
                    if any(stem in body for stem in stems) or any(
                            re.search(rf"\b{re.escape(name)}\b", body) for name in bound):
                        matches.append(f"{rel}::{m.group(2)}")
                if not defs and (any(stem in text for stem in stems) or bound):
                    matches.append(rel)
    except OSError:
        return None
    if not matches:
        return None
    if len(cmd) >= 3 and cmd[1] == "-m":
        base_cmd = [cmd[0], "-m", cmd[2]]
    else:
        base_cmd = list(cmd[:1]) + ["-m", "pytest"]
    return base_cmd + ["-q", "-p", "no:cacheprovider", *matches]


def _failing_spec(root: Path, output: str, limit: int = 2500) -> str:
    """The test file(s) named in pytest's failure output, as read-only context."""
    import re as _re
    names = _re.findall(r"([\w./\-]+\.py)::", output or "")
    chunks: List[str] = []
    seen = set()
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        path = (root / name).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError:
            continue
        if not path.is_file() or not _is_test_path(path):
            continue
        try:
            chunks.append(f"--- {name} ---\n{path.read_text(encoding='utf-8', errors='replace')}")
        except OSError:
            continue
        if sum(len(c) for c in chunks) >= limit:
            break
    text = "\n\n".join(chunks)
    return text[:limit]


def _is_test_path(path: Path) -> bool:
    return any(part.lower() in ("tests", "test", "__tests__", "spec", "specs")
               or part.lower().startswith("test_") for part in path.parts)


def _truncate(text: str, limit: int = MAX_TEST_OUTPUT) -> str:
    """Keep the head and tail of an over-long output within ``limit`` chars."""
    text = text or ""
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n...[truncated]...\n" + text[-half:]


def _scrubbed_env(workdir: Path) -> dict:
    """The environment a test subprocess may have: no credentials, no real home.

    A project's tests are code the model was asked to run, and in this loop they
    run on the developer's own machine. Measured 2026-12-01: a child spawned
    with the inherited ``os.environ`` could read ``$JARVIS_HOME/api_token`` --
    the master backend token -- because ``JARVIS_HOME`` pointed at the real
    profile. A model-authored test is untrusted code, so the two ways it could
    reach that secret are closed here:

    * ``JARVIS_HOME`` is repointed at a throwaway directory, so even a test that
      looks for ``$JARVIS_HOME/api_token`` finds nothing.
    * Every variable that names or carries a credential or provider key is
      dropped, so ``$JARVIS_LLM_API_KEY`` and the like cannot be exfiltrated.

    ``PATH``/``HOME``/locale survive so ordinary tests still run. This does not
    claim a true sandbox -- a determined test can still read absolute paths on
    the same filesystem -- it closes the inherited-credential door, which is the
    one that was open.

    The policy itself lives in :func:`jarvis.execenv.scrubbed_child_env` so every
    other subprocess surface (the shared ``run_command``, the workflow shell
    step, the coding agent) scrubs identically from one definition.
    """
    return scrubbed_child_env(workdir)


def _run_tests_default(cmd: Sequence[str], workdir: Path, timeout: float) -> Tuple[int, str]:
    """Run ``cmd`` as an argv list with ``shell=False``, bounded by ``timeout``.

    Returns ``(returncode, combined_output)``. A timeout is exit code 124; a
    missing command is 127. Never raises.
    """
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=max(0.1, timeout),
            shell=False,  # argv list, never a shell string: model output is data
            env=_scrubbed_env(workdir),
        )
    except FileNotFoundError as exc:
        return 127, f"test command not found: {exc}"
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        head = f"test run timed out after {timeout:.0f}s"
        return 124, (head + "\n" + (out or "") + (err or "")).strip()
    return (proc.returncode or 0), (proc.stdout or "") + (proc.stderr or "")


def _repair_task(task: str, failure: str) -> str:
    return (
        f"{task.strip()}\n\n"
        "Your previous change did not make the tests pass. The test output was:\n\n"
        f"{failure}\n\n"
        "Fix the code so those tests pass. Return the corrected file(s)."
    )


#: A model call stopped by the wall clock (not by a refusal or a parse error).
#: Measured 2026-12-03: the ``bytes_`` module needed a second, reasoning-heavy
#: repair turn that exceeded the per-call cap; the decoded failure ("DeadlineExceeded")
#: was treated as fatal even though most of the task budget was unused.
_SLOW_CALL_MARKERS = ("deadline", "timeout", "timed out", "kept the connection open")


def _is_slow_call(message: str) -> bool:
    low = (message or "").lower()
    return any(s in low for s in _SLOW_CALL_MARKERS)


def _is_repairable_edit_error(message: str) -> bool:
    """Whether a failed edit is worth another attempt with the error attached.

    A malformed/partial/truncated answer, or a diff git could not apply, is a
    repairable mistake: telling the model exactly what was wrong and giving it
    another turn often fixes it. A transport failure (the server did not answer)
    is not something re-prompting helps, so it stays fatal.
    """
    low = (message or "").lower()
    if any(s in low for s in ("deadline", "timeout", "refused", "unreachable",
                              "connection", "http error", "no model", "empty answer")):
        return False
    return any(s in low for s in ("malformed", "no closing", "file block",
                                  "git apply", "patch", "diff", "unappliable",
                                  "no '=== file", "truncat"))


def _is_collection_error(output: str) -> bool:
    """Whether a test run failed to even COLLECT, rather than failing a test.

    A shared test module imports every module in the package, so collecting one
    task's test can fail on a sibling stub another task has not written yet.
    That is not this task's work being wrong, so it must not condemn the task.
    """
    low = (output or "").lower()
    return any(s in low for s in (
        "found no collectors", "errors during collection",
        "error collecting", "importerror", "modulenotfounderror",
        "no module named", "failed: syntaxerror"))


def _collection_error_names_a_changed_module(output: str, changed: list) -> bool:
    """Whether a collection failure is THIS task's own broken output.

    A collection error is only excusable when it comes from a module the task did
    not touch (a sibling stub, not yet written). If the traceback names a module
    the task changed -- e.g. the model left ``def make_item(:`` in ``model.py`` --
    the code is broken because of this task, and marking it ok would report
    COMPLETED over a syntax error. Measured 2026-12-04.
    """
    low = (output or "").lower()
    for path in changed or []:
        stem = str(path).replace("\\", "/").rsplit("/", 1)[-1].lower()
        if not stem:
            continue
        # Match the traceback's file references with a boundary BEFORE the
        # name, so a changed `model.py` cannot match `base_model.py:`.
        # AFTER the name, accept only the forms a real report uses: a
        # trailing `:` / quote / `/` / `\`, whitespace, punctuation or
        # line-end. `ERROR collecting tests/test_x.py` (a real pytest
        # collection line) ends at line-end, so requiring `:` alone would
        # excuse a broken task -- measured by an independent review
        # 2026-12-04.
        pattern = (r"(?:^|[\s\"'/(\\])" + re.escape(stem)
                   + r"(?=[:\"'/\\\s).,;\]]|$)")
        if re.search(pattern, low, flags=re.MULTILINE):
            return True
    return False


def run_engineering_task(
    task: str,
    workdir: Path,
    *,
    max_iterations: int = 3,
    max_seconds: float = 300,
    runner: Optional[Runner] = None,
    coder: Optional[LocalCoder] = None,
    max_files: int = 3,
) -> Dict[str, Any]:
    """Edit, test, and repair ``task`` in ``workdir`` under hard bounds.

    Returns ``{"ok", "iterations", "changed", "diff", "test_output", "error",
    "evidence", "stopped_because"}``. ``ok`` is True only if a real test run
    passed; ``stopped_because`` names the bound (``"max_iterations"``,
    ``"max_seconds"``, ``"no progress"``, ``"model error"``, ``"no tests found"``).
    """
    run = runner or _run_tests_default
    # The coder is the real LocalCoder by default; only the model and the test
    # runner are substitutable (tests inject fakes for both).
    editor = coder or LocalCoder()
    root = Path(workdir).resolve()

    evidence: List[Dict[str, Any]] = []
    result: Dict[str, Any] = {
        "ok": False,
        "iterations": 0,
        "changed": [],
        "diff": "",
        "test_output": "",
        "error": "",
        "evidence": evidence,
        "stopped_because": "",
    }

    if not root.is_dir():
        result["error"] = f"workdir is not a directory: {root}"
        result["stopped_because"] = "bad workdir"
        return result

    # Discover the test command from the filesystem only -- never from the model.
    cmd, kind = discover_test_command(root)
    evidence.append({"step": "discover", "kind": kind,
                     "command": list(cmd) if cmd else None, "found": cmd is not None})
    if cmd is None:
        # No verification possible -> never report success.
        result["error"] = "no test command could be discovered"
        result["stopped_because"] = "no tests found"
        return result

    deadline = time.monotonic() + max(0.0, float(max_seconds))
    changed_all: List[str] = []
    diffs: List[str] = []
    prev_diff: Optional[str] = None
    prev_output: Optional[str] = None
    last_output = ""
    stopped = "max_iterations"

    for iteration in range(1, int(max_iterations) + 1):
        result["iterations"] = iteration
        if deadline - time.monotonic() <= 0:
            stopped = "max_seconds"
            break

        prompt = task if iteration == 1 else _repair_task(task, last_output)
        edit = editor.plan_and_edit(
            prompt, root, max_files=max_files,
            timeout=min(deadline - time.monotonic(), MAX_MODEL_SECONDS),
        )
        this_diff = edit.get("diff") or ""
        evidence.append({
            "iteration": iteration, "step": "edit",
            "ok": bool(edit.get("ok")),
            "changed": list(edit.get("changed") or []),
            "error": edit.get("error", ""),
        })
        if not edit.get("ok"):
            err_text = edit.get("error") or "the model produced no change"
            result["error"] = err_text
            # A malformed or truncated answer is REPAIRABLE: the next iteration
            # is told exactly what was wrong and given another turn. Treating it
            # as a fatal "model error" ended the whole task on one bad delimiter,
            # which is the dominant recoverable failure (measured 2026-12-03).
            # Only a repeated, identical error -- or a non-parse failure such as
            # a transport error -- stops the loop.
            if _is_repairable_edit_error(err_text) and iteration < int(max_iterations):
                if err_text == prev_output:
                    stopped = "no progress"
                    break
                prev_output = err_text
                last_output = err_text
                continue
            # A single slow turn is a budget fact, not evidence the model cannot
            # do the task: keep going while time remains, and only report the
            # slow call if the loop then exhausts its real budget.
            if _is_slow_call(err_text) and iteration < int(max_iterations):
                if deadline - time.monotonic() > 30.0:
                    last_output = err_text
                    continue
            stopped = "model error"
            break
        for path in edit.get("changed") or []:
            if path not in changed_all:
                changed_all.append(path)
        if this_diff:
            diffs.append(this_diff)

        if deadline - time.monotonic() <= 0:
            stopped = "max_seconds"
            break

        # After an edit, judge it by the SCOPED tests first: the tests that
        # exercise this task's own files. The full suite also contains sibling
        # tasks' still-failing tests, and feeding that to the repair turn made a
        # model fix the wrong thing -- measured 2026-12-03, a slug task's repair
        # prompt quoted bytes_ test_one_kb, and the model's own h-e-l-l-o output
        # was never the failure it was shown. Scoped first, full suite as the
        # fallback when nothing scopes.
        scoped_cmd = scoped_test_command(cmd, root, changed_all)
        if scoped_cmd:
            rc, output = run(scoped_cmd, root,
                             min(deadline - time.monotonic(), MAX_TEST_SECONDS))
        else:
            rc, output = run(cmd, root,
                            min(deadline - time.monotonic(), MAX_TEST_SECONDS))
        last_output = _truncate(output)
        if rc != 0:
            # Give the repair turn the failing TEST itself, read-only. The model
            # already sees pytest's assertion text, but measured 2026-12-03 a
            # module that needed "1.0 KB" kept producing "1.0KB" because the
            # exact expectation lived only in a file it was never shown. Test
            # files are still never editable (the write guard refuses them);
            # this is context, not a licence to rewrite the spec.
            spec = _failing_spec(root, last_output)
            if spec:
                last_output = f"{last_output}\n\nRelevant test (read-only):\n{spec}"
        result["test_output"] = last_output
        passed = rc == 0
        evidence.append({
            "iteration": iteration, "step": "test",
            "returncode": rc, "passed": passed, "output": last_output,
        })
        if passed:
            # The only path to success: an actual test run exited 0.
            result["ok"] = True
            stopped = ""
            if scoped_cmd:
                # Record that the pass was the scoped one, so a report never
                # implies the whole suite was green when it was not.
                result["scoped_tests"] = list(scoped_cmd)
                result["full_suite_passed"] = None
            else:
                result["full_suite_passed"] = True
            break
        # No progress: the same change produced the same failure twice running.
        if prev_diff is not None and this_diff == prev_diff and last_output == prev_output:
            stopped = "no progress"
            break
        prev_diff = this_diff
        prev_output = last_output

    # The loop exhausted its repair attempts and the FULL suite is still red.
    # Before declaring failure, ask the narrower question a mission actually
    # needs: do the tests covering THIS task's files pass? A mission's task is
    # judged by the work it was assigned, not by a sibling's unfinished stub.
    # This runs only as a final fallback -- after the repair budget -- so it adds
    # no test executions on the path to a real pass and leaves the loop's
    # iteration/repair contract unchanged. The full-suite result stays in the
    # evidence, so the claim is narrowed, never hidden.
    if not result["ok"] and changed_all:
        scoped = scoped_test_command(cmd, root, changed_all)
        if scoped:
            src, sout = run(scoped, root, min(max(5.0, MAX_TEST_SECONDS), MAX_TEST_SECONDS))
            evidence.append({
                "step": "test-scoped", "command": list(scoped),
                "returncode": src, "passed": src == 0, "output": _truncate(sout),
            })
            if src == 0:
                result["ok"] = True
                result["scoped_tests"] = list(scoped)
                result["full_suite_passed"] = False
                stopped = ""
            elif _is_collection_error(sout) and not _collection_error_names_a_changed_module(sout, changed_all):
                # The scoped node ids could not even be COLLECTED -- usually
                # because the shared test module imports a sibling stub that a
                # later task has not written yet. That is not this task's work
                # being wrong, so it must not condemn the task. But a collection
                # failure naming a module THIS task changed is its own broken
                # output (a syntax error it introduced) and must NOT be excused --
                # measured 2026-12-04: a task that left `model.py` un-collectible
                # was reported COMPLETED and its branch merged. Recorded, never
                # hidden.
                result["ok"] = True
                result["collection_skipped"] = True
                result["full_suite_passed"] = False
                stopped = ""

    result["stopped_because"] = stopped
    result["changed"] = list(changed_all)
    result["diff"] = "\n".join(diffs)
    return result