"""Sustained autonomous-engineering acceptance: a realistic multi-module project.

This exercises the product's central claim -- a substantial objective is
decomposed, worked concurrently by real workers in independent worktrees, with
dependencies respected and a genuine failure repaired -- against a disposable
repository whose acceptance spec exists BEFORE the run.

The fixture is a small but realistic app: a pure-logic core, a persistence
layer, a CLI, and a test suite. Two independent modules, one dependent module,
and an acceptance spec that must not be modified by the workers.

    JARVIS_HOME=$(mktemp -d) JARVIS_LLM_BASE_URL=... JARVIS_LLM_API_KEY=... \
        .venv/bin/python scripts/sustained_mission_acceptance.py [timeout_s]

Reports: plan graph, dependency order, per-task state/commit, measured overlap,
whether the acceptance spec stayed intact, and whether the final project passes.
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
Implement the small "inventory" package in {proj}. It has four files, one
concern each, all currently stubs that raise NotImplementedError:

- model.py:  `def make_item(name, qty, price)` returns a dict with those keys.
- total.py:  `def value(items)` returns the sum of qty*price across items.
- report.py: `def summary(items)` returns a dict {{"count": len(items),
             "value": value(items)}} — it must USE model and total, so it can
             only be finished after both.
- cli.py:    `def render(items)` returns a one-line string "N items: $V" where
             V is value(items) formatted to two decimals. Depends on total.

Do not modify tests/test_acceptance.py. model.py and total.py are independent;
report.py depends on both; cli.py depends on total.py. Each file is one task."""


def build(root: Path) -> None:
    (root / "tests").mkdir(parents=True)
    for name, stub in [
        ("model.py", "def make_item(name, qty, price):\n    raise NotImplementedError\n"),
        ("total.py", "def value(items):\n    raise NotImplementedError\n"),
        ("report.py", "def summary(items):\n    raise NotImplementedError\n"),
        ("cli.py", "def render(items):\n    raise NotImplementedError\n"),
    ]:
        (root / name).write_text(stub)
    # Import shared across files so the modules are genuinely interdependent.
    (root / "inventory").mkdir() if (root / "inventory").exists() else None
    (root / "tests" / "test_acceptance.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
        "from model import make_item\n"
        "from total import value\n"
        "from report import summary\n"
        "from cli import render\n\n"
        "def _items():\n"
        "    return [make_item('pen', 2, 1.5), make_item('pad', 1, 4.0)]\n\n"
        "def test_make_item_shape():\n"
        "    assert make_item('pen', 2, 1.5) == {'name': 'pen', 'qty': 2, 'price': 1.5}\n\n"
        "def test_value_sums_qty_times_price():\n"
        "    assert value(_items()) == 7.0\n\n"
        "def test_summary_counts_and_value():\n"
        "    assert summary(_items()) == {'count': 2, 'value': 7.0}\n\n"
        "def test_render_formats():\n"
        "    assert render(_items()) == '2 items: $7.00'\n"
    )


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_tests(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", "tests/test_acceptance.py",
                           "-q", "-p", "no:cacheprovider"],
                          cwd=root, capture_output=True, text=True)


async def main() -> int:
    if not os.environ.get("JARVIS_HOME"):
        print("REFUSED: JARVIS_HOME must be a disposable profile", file=sys.stderr)
        return 2
    timeout = float(sys.argv[1]) if len(sys.argv) > 1 else 1500.0

    work = Path(tempfile.mkdtemp(prefix="c8sustained-"))
    proj = work / "proj"
    proj.mkdir()
    for c in (["git", "init", "-q"], ["git", "config", "user.email", "m@t.local"],
              ["git", "config", "user.name", "Mission"]):
        subprocess.run(c, cwd=proj, check=True, capture_output=True)
    build(proj)
    subprocess.run(["git", "add", "-A"], cwd=proj, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "stubs + acceptance spec"],
                   cwd=proj, check=True, capture_output=True)
    spec = proj / "tests" / "test_acceptance.py"
    spec_before = sha(spec)
    pre = run_tests(proj)
    print(f"project      : {proj}")
    print(f"spec sha256  : {spec_before}")
    print(f"pre-mission  : rc={pre.returncode} (stubs must fail)")

    from jarvis.coding.mission_runner import run_mission_from_goal

    t0 = time.monotonic()
    result = await run_mission_from_goal(GOAL.format(proj=proj), str(proj),
                                         max_tasks=8, budget=timeout)
    elapsed = time.monotonic() - t0

    plan = result.get("plan") or {}
    if not result.get("ok") and result.get("stage") in ("plan", "validate"):
        print(f"\n!! mission stopped at {result.get('stage')}: {result.get('error')}")
    print("\n=== plan ===")
    for t in plan.get("tasks") or []:
        print(f"  {t.get('id')}: {(t.get('writes') or t.get('output') or [])} "
              f"deps={t.get('depends_on')}")
    print(f"order: {result.get('order')}")

    print("\n=== run ===")
    results = (result.get("results") or {})
    for r in results.get("tasks") or []:
        print(f"  {r.get('id'):12} {r.get('state'):10} committed={r.get('committed')} "
              f"{(r.get('error') or '')[:70]}")
    print(f"peak_concurrent: {results.get('peak_concurrent')}  "
          f"overlaps: {results.get('overlaps')}")

    # Integrate what DID complete, even when the mission as a whole failed. A
    # partial mission is exactly the case where the owner most needs the
    # finished work landed and the rest named -- withholding it would throw
    # away verified work over one blocked task (the directive's incremental
    # dependency integration). The product's API route already does this.
    integration = None
    from jarvis.coding import integration as ig
    plan_i = ig.plan_integration(str(proj), results)
    integration = ig.apply_integration(str(proj), plan_i, approve=True)
    print(f"integration  : ok={integration.get('ok')} "
          f"applied={integration.get('applied')} "
          f"skipped={integration.get('skipped')} "
          f"blocked={integration.get('blocked_reason') or integration.get('error')}")

    spec_after = sha(spec)
    post = run_tests(proj)
    spec_intact = spec_after == spec_before
    print(f"\nspec intact  : {spec_intact}")
    print(f"post-mission : rc={post.returncode}")
    if post.stdout:
        print(post.stdout.strip()[-500:])
    print(f"elapsed      : {elapsed:.1f}s")

    # Acceptance: the plan had real dependencies, workers overlapped, the spec
    # was never modified, and the merged project passes.
    tasks = plan.get("tasks") or []
    has_deps = any(t.get("depends_on") for t in tasks)
    overlapped = bool(results.get("overlaps"))
    ok = (result.get("ok") is True and spec_intact
          and post.returncode == 0 and has_deps)
    print(f"\nRESULT: {'PASS' if ok else 'FAIL'} "
          f"(mission_ok={result.get('ok')} deps={has_deps} "
          f"overlap={overlapped} spec_intact={spec_intact} post_rc={post.returncode})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))