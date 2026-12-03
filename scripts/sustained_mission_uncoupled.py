"""Sustained autonomous-engineering acceptance with UNCoupled tests.

Earlier fixtures put every module's test in one file where each test called
sibling functions, so no independent task could pass its own test until the
others were done -- a fixture flaw that made a sound harness look broken. This
fixture gives each module its own test file, importing ONLY that module, so a
task is genuinely independent and can be judged on its own work.

The run must show: a real plan graph with dependencies, concurrent independent
workers (measured overlap), dependencies respected, the acceptance spec byte-
identical before and after, and the merged project passing.

    JARVIS_HOME=$(mktemp -d) JARVIS_LLM_BASE_URL=... JARVIS_LLM_API_KEY=... \
        .venv/bin/python scripts/sustained_mission_uncoupled.py [timeout_s]
"""
from __future__ import annotations

import asyncio
import hashlib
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
    stubs = {
        "celsius.py": "def to_fahrenheit(c):\n    raise NotImplementedError\n",
        "km.py": "def to_miles(km):\n    raise NotImplementedError\n",
        "bytes_.py": "def human(n):\n    raise NotImplementedError\n",
        "slug.py": "def slugify(text):\n    raise NotImplementedError\n",
    }
    for name, src in stubs.items():
        (root / name).write_text(src)
    # One test file PER module, importing only that module -- so each task is
    # judged solely on its own work.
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


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def tests_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted((root / "tests").rglob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()


def run_tests(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", "tests/", "-q",
                           "-p", "no:cacheprovider"], cwd=root,
                          capture_output=True, text=True)


async def main() -> int:
    if not os.environ.get("JARVIS_HOME"):
        print("REFUSED: JARVIS_HOME must be a disposable profile", file=sys.stderr)
        return 2
    timeout = float(sys.argv[1]) if len(sys.argv) > 1 else 1500.0
    work = Path(tempfile.mkdtemp(prefix="c8uncoupled-"))
    proj = work / "proj"
    proj.mkdir()
    for c in (["git", "init", "-q"], ["git", "config", "user.email", "m@t.local"],
              ["git", "config", "user.name", "Mission"]):
        subprocess.run(c, cwd=proj, check=True, capture_output=True)
    build(proj)
    subprocess.run(["git", "add", "-A"], cwd=proj, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "stubs + tests"], cwd=proj,
                   check=True, capture_output=True)
    spec_before = tests_digest(proj)
    pre = run_tests(proj)
    print(f"project     : {proj}")
    print(f"tests digest: {spec_before}")
    print(f"pre-mission : rc={pre.returncode} (stubs must fail)")

    from jarvis.coding.mission_runner import run_mission_from_goal
    t0 = time.monotonic()
    result = await run_mission_from_goal(GOAL.format(proj=proj), str(proj),
                                         max_tasks=8, budget=timeout,
                                         plan_timeout=240.0)
    elapsed = time.monotonic() - t0
    plan = result.get("plan") or {}
    print("\n=== plan ===")
    for t in plan.get("tasks") or []:
        print(f"  {t.get('id')}: {t.get('writes')} deps={t.get('depends_on')}")
    print(f"order: {result.get('order')}")
    if not result.get("ok") and result.get("stage") == "plan":
        print(f"PLAN ERROR: {result.get('error')}")
    results = result.get("results") or {}
    print("\n=== run ===")
    for r in results.get("tasks") or []:
        print(f"  {r.get('id'):10} {r.get('state'):10} committed={r.get('committed')} "
              f"{(r.get('error') or '')[:70]}")
    print(f"peak_concurrent: {results.get('peak_concurrent')}  "
          f"overlaps: {results.get('overlaps')}")

    # Integrate the tasks that DID complete, even if the whole mission did not.
    # A partial mission's completed work is real and should not be discarded
    # because one unrelated task's model call failed.
    completed_any = any(t.get("state") == "COMPLETED"
                        for t in (results.get("tasks") or []))
    if completed_any:
        from jarvis.coding import integration as ig
        plan_i = ig.plan_integration(str(proj), results)
        integ = ig.apply_integration(str(proj), plan_i, approve=True)
        print(f"integration: ok={integ.get('ok')} "
              f"{integ.get('blocked_reason') or integ.get('error') or ''}")

    spec_after = tests_digest(proj)
    post = run_tests(proj)
    print(f"\ntests intact: {spec_after == spec_before}")
    print(f"post-mission: rc={post.returncode}")
    if post.stdout:
        print(post.stdout.strip()[-400:])
    print(f"elapsed     : {elapsed:.1f}s")

    tasks = plan.get("tasks") or []
    ok = (result.get("ok") is True and spec_after == spec_before
          and post.returncode == 0 and bool(results.get("overlaps")))
    print(f"\nRESULT: {'PASS' if ok else 'FAIL'} (mission_ok={result.get('ok')} "
          f"spec_intact={spec_after == spec_before} post_rc={post.returncode} "
          f"overlap={bool(results.get('overlaps'))})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))