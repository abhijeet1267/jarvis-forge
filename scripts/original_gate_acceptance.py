"""The ORIGINAL four-module acceptance gate, executed through Vantage's API.

This is the gate the earlier campaigns named but never reached: a substantial,
multi-module objective planned and run by Vantage itself -- not by a harness
calling the same module functions -- against a disposable repository whose
acceptance spec is written before the run and must survive it unchanged.

The fixture is deliberately the same one the controlled experiment uses, so the
result is comparable: four independent stubs, each with its own test file,
exactly six tests, and a version-control baseline.

    JARVIS_HOME=$(mktemp -d) JARVIS_AI_PROVIDER=chat2api JARVIS_LLM_API_KEY=... \
    JARVIS_LLM_BASE_URL=http://127.0.0.1:1234/v1 JARVIS_LLM_MODEL=... \
        .venv/bin/python scripts/original_gate_acceptance.py

Exit code 0 only when the gate genuinely passes: 4/4 tasks COMPLETED, all six
fixture tests green AFTER integration, and the spec digest unchanged.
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
Implement the small "units" package. Four independent modules, each a stub raising
NotImplementedError, each with its own test file:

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


def digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted((root / "tests").rglob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()


def run_tests(root: Path):
    return subprocess.run([sys.executable, "-m", "pytest", "tests/", "-q",
                           "-p", "no:cacheprovider"], cwd=root,
                          capture_output=True, text=True)


def make_repo() -> Path:
    work = Path(tempfile.mkdtemp(prefix="look4-gate-"))
    proj = work / "proj"
    proj.mkdir()
    for c in (["git", "init", "-q"], ["git", "config", "user.email", "g@t.local"],
              ["git", "config", "user.name", "Gate"]):
        subprocess.run(c, cwd=proj, check=True, capture_output=True)
    build(proj)
    subprocess.run(["git", "add", "-A"], cwd=proj, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "stubs"], cwd=proj, check=True,
                   capture_output=True)
    return proj


async def main() -> int:
    if not os.environ.get("JARVIS_HOME"):
        print("REFUSED: set JARVIS_HOME", file=sys.stderr)
        return 2

    from fastapi.testclient import TestClient
    from jarvis.api.app import app

    proj = make_repo()
    spec_before = digest(proj)
    print(f"fixture: {proj}")
    print(f"spec digest before: {spec_before}")

    client = TestClient(app, base_url="http://127.0.0.1:8765")
    t0 = time.monotonic()
    planned = client.post("/coding/team",
                          json={"goal": GOAL, "path": str(proj), "tasks": 4})
    if planned.status_code != 200:
        print("PLAN HTTP", planned.status_code, planned.text[:400])
        return 1
    plan = planned.json()
    if not plan.get("ok"):
        print("PLAN FAILED:", plan.get("error"))
        return 1
    tasks = plan["plan"]["tasks"]
    print(f"plan: {plan['plan']['count']} task(s) in {time.monotonic() - t0:.1f}s")
    for t in tasks:
        print(f"  {t['id']}: writes {t['writes']}")

    # The real contract: a plan response that needs approval names a
    # confirmation_id; resuming with it runs the graph the backend itself
    # derived. Posting our own task list is not what the route accepts.
    confirmation_id = str(plan.get("confirmation_id") or "")
    if plan.get("needs_confirmation") and not confirmation_id:
        print("the route asked for approval but named no confirmation_id")
        return 1
    print(f"needs_confirmation={bool(plan.get('needs_confirmation'))} "
          f"confirmation_id={confirmation_id or '(policy allowed the run)'}")

    started = time.monotonic()
    run = client.post("/coding/team", json={
        "goal": GOAL, "path": str(proj), "tasks": 4, "max_concurrent": 3,
        "timeout": 300, "confirmation_id": confirmation_id,
    })
    elapsed = time.monotonic() - started
    print("RUN HTTP", run.status_code)
    body = run.json()
    if body.get("mode") == "plan" or ("tasks" not in body and "plan" in body):
        print("the route answered a plan, not a run -- refusing to claim a gate pass")
        print(json.dumps(body, indent=1)[:1200])
        return 1

    states = {t.get("id"): t.get("state") for t in body.get("tasks", [])}
    errors = {t.get("id"): t.get("error") for t in body.get("tasks", [])
              if t.get("state") != "COMPLETED"}
    # Keep the evidence, not just the verdict: a bare "max_iterations" hides
    # whether the model never changed a file, wrote broken code, or was cut off.
    evidence = {t.get("id"): {
        "test_output": (t.get("test_output") or "")[-800:],
        "evidence": t.get("evidence") or [],
        "adapter": t.get("adapter"),
        "files": t.get("files"),
    } for t in body.get("tasks", [])}
    completed = sum(1 for s in states.values() if s == "COMPLETED")
    integration = body.get("integration") or {}
    spec_after = digest(proj)
    post = run_tests(proj)

    record = {
        "fixture": str(proj),
        "plan_count": plan["plan"]["count"],
        "states": states,
        "errors": errors,
        "evidence": evidence,
        "completed": completed,
        "run_ok": body.get("ok"),
        "integration_applied": integration.get("applied"),
        "integration_skipped": integration.get("skipped"),
        "spec_intact": spec_after == spec_before,
        "post_rc": post.returncode,
        "post_tail": (post.stdout or "").strip()[-400:],
        "elapsed_s": round(elapsed, 1),
    }
    out = REPO / "build/artifacts/original-gate-acceptance.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=2, default=str))
    Path(str(out) + ".done").write_text("done")
    print(json.dumps(record, indent=1)[:2000])

    passed = (completed == 4 and spec_after == spec_before and post.returncode == 0)
    print("GATE:", "PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
