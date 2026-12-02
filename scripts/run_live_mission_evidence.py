"""Run one real autonomous mission against a live model and record the evidence.

This is campaign 8's answer to "is V34 actually working, today, with the parser
and model-selection changes from this campaign?" C7's evidence predates those
changes; this re-runs the capability on the current code with a DIFFERENT,
harder fixture than C7's (three files in one package) so it is a new test of the
capability rather than a repeat of a passed one.

What it does, in order:

1. Builds a disposable project: a small text-processing module with three stubs
   and an immutable acceptance test written BEFORE the mission runs.
2. Records the acceptance spec's SHA-256 (it must be unchanged afterwards).
3. Calls ``run_mission_from_goal`` with the default planner (ModelRouter) and
   default worker (LocalCoder) against LM Studio on 127.0.0.1:1234.
4. Reports the plan, dependency order, per-task results, measured concurrency,
   and whether the acceptance spec still passes.

Run it with JARVIS_HOME pointed at a disposable profile:

    JARVIS_HOME=$(mktemp -d) .venv/bin/python scripts/run_live_mission_evidence.py
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

GOAL = """\
Implement the small text-wrapping package in {proj} using these three files:
- wrap.py: implement `wrap(text, width)` — split text into lines of at most
  `width` characters, breaking on spaces; never split a word.
- indent.py: implement `indent(lines, prefix)` — return each line prefixed.
- report.py: implement `render(text, width, prefix)` — use BOTH wrap() and
  indent() from the other two files, so it can only be done after both exist.
Do not modify tests/test_acceptance.py, README.md, or __init__.py.
Each file is one task; report depends on wrap and indent."""


def build_project(root: Path) -> None:
    (root / "__init__.py").write_text("")
    (root / "README.md").write_text("Text-wrapping helpers.\n")
    (root / "wrap.py").write_text(
        'def wrap(text, width):\n    raise NotImplementedError("wrap")\n')
    (root / "indent.py").write_text(
        'def indent(lines, prefix):\n    raise NotImplementedError("indent")\n')
    (root / "report.py").write_text(
        'def render(text, width, prefix):\n    raise NotImplementedError("render")\n')
    tests = root / "tests"
    tests.mkdir()
    (tests / "test_acceptance.py").write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))\n"
        "from wrap import wrap\n"
        "from indent import indent\n"
        "from report import render\n\n"
        "def test_wrap_breaks_on_spaces():\n"
        "    assert wrap('alpha beta gamma', 10) == ['alpha beta', 'gamma']\n\n"
        "def test_wrap_never_splits_a_long_word():\n"
        "    assert wrap('supercalifragilistic', 5) == ['supercalifragilistic']\n\n"
        "def test_indent_prefixes_each_line():\n"
        "    assert indent(['a', 'b'], '> ') == ['> a', '> b']\n\n"
        "def test_render_composes_wrap_then_indent():\n"
        "    assert render('alpha beta gamma', 10, '- ') == ['- alpha beta', '- gamma']\n"
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_acceptance(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_acceptance.py",
         "-q", "-p", "no:cacheprovider"],
        cwd=root, capture_output=True, text=True,
    )


async def main() -> int:
    home = os.environ.get("JARVIS_HOME", "")
    if not home:
        print("REFUSED: JARVIS_HOME must be set to a disposable profile", file=sys.stderr)
        return 2

    work = Path(tempfile.mkdtemp(prefix="c8-mission-"))
    proj = work / "proj"
    proj.mkdir()
    # git init with one commit: worktrees are cut from HEAD, so the project must
    # be a real repository with the stubs committed.
    for cmd in (["git", "init", "-q"],
                ["git", "config", "user.email", "mission@test.local"],
                ["git", "config", "user.name", "Mission Test"]):
        subprocess.run(cmd, cwd=proj, check=True, capture_output=True)
    build_project(proj)
    subprocess.run(["git", "add", "-A"], cwd=proj, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "stubs + acceptance spec"],
                   cwd=proj, check=True, capture_output=True)

    spec = proj / "tests" / "test_acceptance.py"
    spec_before = sha256(spec)
    print(f"project: {proj}")
    print(f"spec sha256 before: {spec_before}")
    pre = run_acceptance(proj)
    print(f"pre-mission acceptance (must fail on stubs): rc={pre.returncode}")
    if pre.returncode == 0:
        print("REFUSED: the stubs already pass; the fixture does not test the mission")
        return 2

    from jarvis.coding.mission_runner import run_mission_from_goal  # noqa: E402

    started = asyncio.get_event_loop().time()
    result = await run_mission_from_goal(
        GOAL.format(proj=proj), str(proj), max_tasks=6, budget=900.0)
    elapsed = asyncio.get_event_loop().time() - started

    # The workers commit to their own branches. Bring their work into the
    # project so the acceptance spec actually sees it -- a mission that leaves
    # its changes in throwaway worktrees has not changed the software.
    integration_result = None
    if result.get("ok"):
        from jarvis.coding import integration
        run_report = result.get("results") or {}
        plan = integration.plan_integration(str(proj), run_report)
        integration_result = integration.apply_integration(str(proj), plan, approve=True)
        print(f"\nintegration: ok={integration_result.get('ok')} "
              f"applied={integration_result.get('applied')} "
              f"blocked={integration_result.get('blocked_reason') or integration_result.get('error')}")

    plan = result.get("plan") or {}
    tasks = plan.get("tasks") or []
    print("\n=== plan ===")
    for t in tasks:
        print(f"  {t.get('id')}: outputs={t.get('outputs') or t.get('output')} "
              f"depends_on={t.get('depends_on')}")
    print(f"order: {result.get('order')}")

    print("\n=== run ===")
    results = (result.get("results") or {}).get("tasks") or []
    for r in results:
        print(f"  {r.get('id')}: {r.get('state')} "
              f"adapter={r.get('adapter', '')} error={str(r.get('error') or '')[:160]}")
    print(f"peak_concurrent: {(result.get('results') or {}).get('peak_concurrent')}")
    print(f"overlaps: {(result.get('results') or {}).get('overlaps')}")

    spec_after = sha256(spec)
    post = run_acceptance(proj)
    print(f"\nspec sha256 after: {spec_after} (unchanged: {spec_after == spec_before})")
    print(f"post-mission acceptance: rc={post.returncode}")
    if post.stdout:
        print(post.stdout.strip()[-600:])

    ok = (result.get("ok") is True
          and spec_after == spec_before
          and post.returncode == 0)
    print(f"\nelapsed: {elapsed:.1f}s")
    print("RESULT:", "PASS" if ok else f"FAIL stage={result.get('stage')} "
          f"error={result.get('error')}")

    out = Path(os.environ.get("MISSION_EVIDENCE_OUT", work / "evidence.json"))
    out.write_text(json.dumps({
        "goal": GOAL.format(proj=str(proj)),
        "project": str(proj),
        "spec_sha256_before": spec_before,
        "spec_sha256_after": spec_after,
        "pre_rc": pre.returncode,
        "post_rc": post.returncode,
        "elapsed_s": round(elapsed, 1),
        "result": result,
        "pass": ok,
    }, indent=2, default=str))
    print(f"evidence: {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))