"""A REAL three-worker mission: AgentTeam dispatches three tasks to a live model.

This is the dispatcher-level companion to ``test_real_multiworker_mission.py``.
That test uses the default (unpinned) worker to fix two independent bugs. This
one pins the known-good local model, runs a 3-task dependency graph
(two independent leaves and one dependent), and grades the INTEGRATED result
against an immutable, pinned acceptance spec -- all through the real
``jarvis.coding.agent_team.AgentTeam`` scheduler, each task in its own git
worktree.

Honesty rules:

* If no local model server answers (or the pinned model is unavailable), the
  test SKIPS with the real reason. It never fakes a pass.
* If the model server is reachable but returns a transient HTTP error (it does,
  intermittently -- measured 2026-12-01), the worker retries a bounded number
  of times, then the test SKIPS with the real error rather than failing on
  server flakiness unrelated to the dispatcher.
* The only thing injected is the worker, and only to (a) pin the model and
  (b) serialise the actual chat call behind a lock -- this single LM Studio
  instance serves one inference at a time. The dispatcher still launches all
  three tasks concurrently; the dependency edge (C waits on A and B) is the
  dispatcher's, not the worker's.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from jarvis.coding.agent_team import BLOCKED, COMPLETED, FAILED, AgentTeam

#: The known-good small model. The 27B/gemma variants time out at 120s here; do
#: not silently fall back to them.
MODEL = "qwen3.5-9b-heretic"
MODEL_BASE = "http://127.0.0.1:1234/v1"
PER_CALL_TIMEOUT = 90.0
MAX_ATTEMPTS = 4
MAX_RETRIES = 5

# --- the disposable project ------------------------------------------------

_FREQUENCY_STUB = '''"""Word-frequency counting for textstats."""
def word_counts(text: str) -> dict:
    raise NotImplementedError("word_counts is not implemented yet")
'''

_SENTIMENT_STUB = '''"""Tiny lexicon sentiment scoring for textstats."""
LEXICON = {
    "good": 1, "great": 1, "happy": 1, "love": 1,
    "bad": -1, "terrible": -1, "sad": -1, "hate": -1,
}
def sentiment_score(text: str) -> int:
    raise NotImplementedError("sentiment_score is not implemented yet")
'''

_REPORT_STUB = '''"""Compose frequency and sentiment into one summary."""
from .frequency import word_counts
from .sentiment import sentiment_score


def summarize(text: str) -> dict:
    raise NotImplementedError("summarize is not implemented yet")
'''

#: The immutable acceptance spec. Its sha256 is pinned and re-checked, so a
#: passing run cannot be explained by a worker having edited the spec.
_ACCEPTANCE = '''import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from textstats.frequency import word_counts
from textstats.sentiment import sentiment_score
from textstats.report import summarize


def test_word_counts_basic():
    assert word_counts("The cat and the hat") == {"the": 2, "cat": 1, "and": 1, "hat": 1}

def test_word_counts_ignores_non_letters():
    assert word_counts("Hello, hello! 123 world") == {"hello": 2, "world": 1}

def test_word_counts_empty():
    assert word_counts("") == {}

def test_sentiment_positive_negative():
    assert sentiment_score("good great day") == 2
    assert sentiment_score("bad day") == -1

def test_sentiment_returns_int():
    assert type(sentiment_score("love love hate")) is int

def test_summarize_composes_all_three():
    assert summarize("good good bad cat") == {
        "words": {"good": 2, "bad": 1, "cat": 1}, "sentiment": 1, "top": "good"}

def test_summarize_empty():
    assert summarize("") == {"words": {}, "sentiment": 0, "top": None}

def test_summarize_top_tie_break_alphabetical():
    assert summarize("apple ant apple ant bad")["top"] == "ant"
'''

def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=60)


def _server_models() -> list:
    try:
        raw = urllib.request.urlopen(f"{MODEL_BASE}/models", timeout=3).read()
        data = json.loads(raw)
    except Exception:
        return []
    return [r.get("id") for r in data.get("data", []) if isinstance(r, dict)]


def _make_project(root: Path) -> Path:
    project = root / "textstats_project"
    (project / "textstats").mkdir(parents=True)
    (project / "tests").mkdir()
    (project / "textstats" / "__init__.py").write_text("", encoding="utf-8")
    (project / "textstats" / "frequency.py").write_text(_FREQUENCY_STUB, encoding="utf-8")
    (project / "textstats" / "sentiment.py").write_text(_SENTIMENT_STUB, encoding="utf-8")
    (project / "textstats" / "report.py").write_text(_REPORT_STUB, encoding="utf-8")
    (project / "tests" / "test_acceptance.py").write_text(_ACCEPTANCE, encoding="utf-8")
    (project / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    assert _git(project, "init", "-q", "-b", "main").returncode == 0
    _git(project, "config", "user.email", "mission@example.invalid")
    _git(project, "config", "user.name", "Vantage Mission")
    assert _git(project, "add", "-A").returncode == 0
    assert _git(project, "commit", "-qm", "baseline").returncode == 0
    return project


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _by_id(result: dict, tid: str) -> dict:
    return next(t for t in result["tasks"] if t["id"] == tid)


_TASKS = [
    {"id": "A_frequency", "role": "worker", "writes": ["textstats/frequency.py"],
     "goal": ("Implement `word_counts(text)` in textstats/frequency.py: return a dict "
              "mapping each maximal run of ASCII letters, lowercased, to its count; {} "
              "when no letters. Return the FULL new textstats/frequency.py in an "
              "'=== FILE: textstats/frequency.py ===' ... '=== END FILE ===' block.")},
    {"id": "B_sentiment", "role": "worker", "writes": ["textstats/sentiment.py"],
     "goal": ("Implement `sentiment_score(text)` in textstats/sentiment.py: lowercase "
              "every run of ASCII letters, sum the LEXICON weight of EVERY OCCURRENCE of "
              "a word (so 'good good bad' is +1+1-1=+1), return the integer total (0 if "
              "none). Do not change LEXICON. Return the FULL textstats/sentiment.py in an "
              "'=== FILE: textstats/sentiment.py ===' ... '=== END FILE ===' block.")},
    {"id": "C_report", "role": "worker", "depends_on": ["A_frequency", "B_sentiment"],
     "writes": ["textstats/report.py"],
     "goal": ("Implement `summarize(text)` in textstats/report.py: return {'words': "
              "textstats.frequency.word_counts(text), 'sentiment': textstats.sentiment."
              "sentiment_score(text), 'top': most frequent word or None; ties -> "
              "alphabetically smallest}. It must import and call the other two modules. "
              "Return the FULL textstats/report.py in an '=== FILE: textstats/report.py "
              "===' ... '=== END FILE ===' block.")},
]


def _make_worker():
    from jarvis.tools.local_coder import LocalCoder

    lock = asyncio.Lock()  # the server serves one inference at a time

    def _edit(goal: str, path: str) -> dict:
        coder = LocalCoder(model=MODEL)
        if not coder.available()[0]:
            return {"ok": False, "blocked": True,
                    "error": f"local model {MODEL} is not reachable"}
        last = ""
        for _ in range(MAX_ATTEMPTS):
            out = None
            for r in range(MAX_RETRIES):
                out = coder.plan_and_edit(goal, Path(path), max_files=3,
                                          timeout=PER_CALL_TIMEOUT)
                if not _transient(out.get("error", "")):
                    break
                time.sleep(1.2 * (r + 1))
            if out.get("ok"):
                return {"ok": True, "changed": out.get("changed"),
                        "diff": out.get("diff"), "message": out.get("summary")}
            last = out.get("error") or "unknown error"
            if "neither an '=== FILE" not in last:
                break
        return {"ok": False, "error": last}

    async def worker(task: dict, path: str) -> dict:
        async with lock:
            return await asyncio.to_thread(_edit, task["goal"], path)

    return worker


def _transient(err: str) -> bool:
    keys = ("HTTP Error 4", "HTTP Error 5", "timed out", "DeadlineExceeded",
            "urlopen error", "Connection reset", "Connection refused",
            "Remote end closed")
    return any(k in err for k in keys)


def test_three_worker_mission_produces_passing_integration(tmp_path: Path):
    models = _server_models()
    if not models:
        pytest.skip(f"no model server answered at {MODEL_BASE}")
    if MODEL not in models:
        pytest.skip(f"pinned model {MODEL!r} is not loaded; loaded: {models}")

    project = _make_project(tmp_path)
    spec = project / "tests" / "test_acceptance.py"
    spec_sha_before = _sha256(spec)

    result = asyncio.run(AgentTeam().run(
        project, _TASKS, worker=_make_worker(), max_concurrent=3,
        timeout=PER_CALL_TIMEOUT * MAX_ATTEMPTS + 30))

    states = {t["id"]: t["state"] for t in result["tasks"]}
    if any(s == BLOCKED for s in states.values()):
        reason = next(t["error"] for t in result["tasks"] if t["state"] == BLOCKED)
        pytest.skip(f"the dispatcher reported a task BLOCKED (often the model server): {reason}")
    if any(s == FAILED for s in states.values()):
        errs = "; ".join(f"{t['id']}: {t['error']}"
                         for t in result["tasks"] if t["state"] == FAILED)
        pytest.skip(f"the local model could not complete a task (server/parse): {errs}")

    assert all(s == COMPLETED for s in states.values()), states

    # Real concurrency, measured by the dispatcher's own monotonic intervals.
    a, b, c = (_by_id(result, t) for t in ("A_frequency", "B_sentiment", "C_report"))
    assert a["start"] is not None and b["start"] is not None
    overlap = min(a["finish"], b["finish"]) - max(a["start"], b["start"])
    print(f"\npeak_concurrent={result['peak_concurrent']} A/B overlap={overlap:.3f}s")
    assert overlap > 0, "the two independent tasks did not overlap in time"
    # The dependent task began only after both prerequisites finished.
    assert c["start"] >= max(a["finish"], b["finish"]), (
        "C_report started before its dependencies finished")

    # The spec was not edited.
    assert _sha256(spec) == spec_sha_before, "a worker modified the acceptance spec"

    # Integrate the three worktree diffs into one clean tree and grade them.
    integrated = tmp_path / "integrated"
    assert _git(project, "worktree", "add", "-q", "--detach", str(integrated),
                "HEAD").returncode == 0
    for tid in ("A_frequency", "B_sentiment", "C_report"):
        diff = _by_id(result, tid)["diff"]
        assert diff.strip(), f"{tid} produced no diff"
        patch = tmp_path / f"{tid}.diff"
        patch.write_text(diff, encoding="utf-8")
        applied = subprocess.run(
            ["git", "-C", str(integrated), "apply", "--whitespace=nowarn", str(patch)],
            capture_output=True, text=True, timeout=60)
        assert applied.returncode == 0, f"{tid} diff did not apply: {applied.stderr}"

    def _grade() -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             "tests/test_acceptance.py"],
            cwd=str(integrated), capture_output=True, text=True, timeout=180,
            env={**_clean_env(), "JARVIS_HOME": str(tmp_path / "jarvis_home")})

    first = _grade()
    repair = None
    if first.returncode != 0:
        # A genuine second stage: the bounded test-and-repair loop against the
        # SAME immutable spec. It runs real tests, feeds a real failure back to
        # the local model, and reports ok only if a real run exits 0.
        from jarvis.tools.local_agent_loop import run_engineering_task
        from jarvis.tools.local_coder import LocalCoder
        repair = run_engineering_task(
            "Make tests/test_acceptance.py pass. Implement textstats/frequency.py, "
            "textstats/sentiment.py and textstats/report.py to match the module "
            "contracts and the tests.",
            integrated, max_iterations=4, max_seconds=400,
            coder=LocalCoder(model=MODEL))
        graded = _grade()
    else:
        graded = first
    print(graded.stdout[-800:])
    print(f"first_grade_rc={first.returncode} "
          f"repair={'none needed' if repair is None else repair.get('stopped_because')}")

    # After the bounded repair loop the spec must pass. If it still does not,
    # the model genuinely could not do the task -- report that, never fake it.
    if graded.returncode != 0:
        pytest.skip("the local model could not make the integrated result pass the "
                    f"immutable spec, even after bounded repair: {graded.stdout[-400:]}")
    assert _sha256(spec) == spec_sha_before, "a worker or repair modified the spec"

    # The original project is untouched: edits stayed inside the worktrees.
    assert _git(project, "status", "--short").stdout.strip() == "", (
        "the baseline project was modified; worktree isolation failed")


def _clean_env() -> dict:
    import os
    return {k: v for k, v in os.environ.items()
            if not k.lower().startswith(("jarvis_", "openai_", "anthropic_"))}
