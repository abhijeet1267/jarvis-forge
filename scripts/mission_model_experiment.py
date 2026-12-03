"""Controlled experiment: does the 4-module mission failure come from the model?

The prior campaigns claimed "the 9B model is the limit" without a controlled
comparison. This runs the SAME immutable fixture (original four modules, one test
file each, spec digest recorded before the run) against each authorized model in
turn and records the actual outcome per model, so the claim is measured rather
than assumed.

    JARVIS_HOME=$(mktemp -d) JARVIS_LLM_BASE_URL=... JARVIS_LLM_API_KEY=... \
        .venv/bin/python scripts/mission_model_experiment.py MODEL [MODEL...]

Each model gets a FRESH disposable repo and its own run; the acceptance spec is
byte-identical across models, so results are comparable.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

GOAL = """\
Implement the small "units" package in {proj}. Four independent modules, each a
stub raising NotImplementedError, each with its own test file:

- celsius.py: `def to_fahrenheit(c)` returns c*9/5 + 32.
- km.py:      `def to_miles(km)` returns km * 0.621371.
- bytes_.py:  `def human(n)` returns e.g. "1.0 KB" for 1024 (divide by 1024,
              one decimal place, units B/KB/MB/GB).
- slug.py:    `def slugify(text)` returns lowercase words joined by hyphens.

Each module is one independent task. Do not modify any file under tests/."""


def build(root: Path) -> None:
    (root / "tests").mkdir(parents=True)
    for name, stub in {
        "celsius.py": "def to_fahrenheit(c):\n    raise NotImplementedError\n",
        "km.py": "def to_miles(km):\n    raise NotImplementedError\n",
        "bytes_.py": "def human(n):\n    raise NotImplementedError\n",
        "slug.py": "def slugify(text):\n    raise NotImplementedError\n",
    }.items():
        (root / name).write_text(stub)
    (root / "tests" / "test_celsius.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
        "from celsius import to_fahrenheit\n"
        "def test_freezing():\n    assert to_fahrenheit(0) == 32\n"
        "def test_boiling():\n    assert to_fahrenheit(100) == 212\n")
    (root / "tests" / "test_km.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
        "from km import to_miles\n"
        "def test_one_km():\n    assert abs(to_miles(1) - 0.621371) < 1e-6\n")
    (root / "tests" / "test_bytes.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
        "from bytes_ import human\n"
        "def test_one_kb():\n    assert human(1024) == '1.0 KB'\n"
        "def test_one_b():\n    assert human(512) == '512.0 B'\n")
    (root / "tests" / "test_slug.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
        "from slug import slugify\n"
        "def test_spaces():\n    assert slugify('Hello World Again') == 'hello-world-again'\n")


def tests_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted((root / "tests").rglob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()


def run_tests(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", "tests/", "-q",
                           "-p", "no:cacheprovider"], cwd=root,
                          capture_output=True, text=True)


async def run_one(model: str) -> dict:
    from jarvis.coding.mission_runner import run_mission_from_goal
    from jarvis.coding import integration as ig

    work = Path(tempfile.mkdtemp(prefix=f"c8exp-{model[:12]}-"))
    proj = work / "proj"
    proj.mkdir()
    for c in (["git", "init", "-q"], ["git", "config", "user.email", "m@t.local"],
              ["git", "config", "user.name", "Mission"]):
        subprocess.run(c, cwd=proj, check=True, capture_output=True)
    build(proj)
    subprocess.run(["git", "add", "-A"], cwd=proj, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "stubs"], cwd=proj, check=True,
                   capture_output=True)
    spec_before = tests_digest(proj)

    os.environ["JARVIS_AI_PROVIDER"] = "chat2api"
    os.environ["JARVIS_LLM_API_KEY"] = os.environ.get("JARVIS_LLM_API_KEY", "local")
    os.environ["JARVIS_LLM_MODEL"] = model
    os.environ["JARVIS_LLM_REASONING_MODEL"] = model
    os.environ["JARVIS_LLM_FAST_MODEL"] = model
    # A fresh settings object so the router sees this model for this run.
    import jarvis.config as _cfg
    _cfg._SETTINGS = None
    # A disabled model would make every planner call return instantly and make
    # the experiment measure nothing (measured 2026-12-03: a wrong provider env
    # name produced 0.0s "the planner did not produce a plan" for every run).
    # Refuse to "measure" in that state rather than report a fake result.
    _settings = _cfg.get_settings()
    if not _settings.llm_enabled:
        raise RuntimeError(
            f"model is not enabled for {model}: provider={_settings.ai_provider!r} "
            f"base={_settings.llm_base_url!r}; the experiment would measure nothing")

    t0 = time.monotonic()
    result = await run_mission_from_goal(GOAL.format(proj=proj), str(proj),
                                         max_tasks=8, budget=1500.0,
                                         plan_timeout=300.0)
    elapsed = time.monotonic() - t0
    results = result.get("results") or {}
    tasks = results.get("tasks") or []
    completed = [t for t in tasks if t.get("state") == "COMPLETED"]

    integrated = False
    if completed:
        plan_i = ig.plan_integration(str(proj), results)
        integ = ig.apply_integration(str(proj), plan_i, approve=True)
        integrated = bool(integ.get("ok"))
    spec_after = tests_digest(proj)
    post = run_tests(proj)
    record = {
        "model": model,
        "mission_ok": result.get("ok"),
        "stage": result.get("stage"),
        "plan_error": (result.get("error") if result.get("stage") == "plan" else None),
        "tasks_total": len(tasks),
        "tasks_completed": len(completed),
        "task_states": {t.get("id"): t.get("state") for t in tasks},
        "task_errors": {t.get("id"): str(t.get("error") or "")[:300] for t in tasks
                        if t.get("state") != "COMPLETED"},
        "task_elapsed": {t.get("id"): t.get("elapsed_s") for t in tasks},
        "plan_task_count": len((result.get("plan") or {}).get("tasks") or []),
        "peak_concurrent": results.get("peak_concurrent"),
        "spec_intact": spec_after == spec_before,
        "integrated": integrated,
        "post_rc": post.returncode,
        "post_tail": (post.stdout or "").strip()[-200:],
        "elapsed_s": round(elapsed, 1),
    }
    print(json.dumps(record, indent=2)[:1200])
    return record


async def main() -> int:
    if not os.environ.get("JARVIS_HOME"):
        print("REFUSED: set JARVIS_HOME", file=sys.stderr)
        return 2
    models = sys.argv[1:]
    if not models:
        print("usage: mission_model_experiment.py MODEL [MODEL...]", file=sys.stderr)
        return 2
    records = []
    for model in models:
        print(f"\n===== {model} =====")
        try:
            records.append(await run_one(model))
        except Exception as exc:  # noqa: BLE001
            print(f"FAILED to run {model}: {type(exc).__name__}: {exc}")
            records.append({"model": model, "error": f"{type(exc).__name__}: {exc}"})
    out = Path(os.environ.get("EXPERIMENT_OUT",
                              REPO / "build/artifacts/c8-mission-experiment.json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(records, indent=2, default=str))
    Path(str(out) + ".done").write_text("done")
    print(f"\nevidence: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))