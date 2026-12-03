"""Measure the real LocalCoder's reliability on deterministic fix tasks.

Not a product feature: a measurement harness. It runs the production adapter
(``LocalCoder.plan_and_edit``) against a set of small, objectively-checkable
bug-fix tasks and records success/failure and the failure mode. This is how we
tell "the model is weak" apart from "our parser/apply path rejects good output",
which is the difference between a model problem and a product defect.

    JARVIS_HOME=$(mktemp -d) .venv/bin/python scripts/measure_local_coder_reliability.py [runs]

Each task: a file with a known bug, and a check that the resulting file is
correct. The model is asked exactly as the production worker asks it.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# (name, filename, buggy source, instruction, checker(source)->bool)
TASKS = [
    (
        "off_by_one",
        "count.py",
        "def count_up(n):\n    return list(range(1, n))\n",
        "Fix the bug in count.py: count_up(n) should return [0, 1, ..., n-1] "
        "(n items starting at 0), but it currently starts at 1 and stops early.",
        lambda s: "range(0, n)" in s or "range(n)" in s or "range(0,n)" in s,
    ),
    (
        "wrong_operator",
        "calc.py",
        "def add(a, b):\n    return a - b\n",
        "Fix the bug in calc.py: add(a, b) subtracts instead of adding.",
        lambda s: "a + b" in s or "a+b" in s,
    ),
    (
        "missing_return",
        "mul.py",
        "def mul(a, b):\n    a * b\n",
        "Fix the bug in mul.py: mul(a, b) computes a * b but never returns it.",
        lambda s: "return a * b" in s or "return a*b" in s,
    ),
    (
        "bad_comparison",
        "is_even.py",
        "def is_even(n):\n    return n % 2 == 1\n",
        "Fix the bug in is_even.py: is_even(n) returns True for odd numbers; "
        "it should return True for even numbers.",
        lambda s: "% 2 == 0" in s or "%2==0" in s or "% 2 == 0" in s.replace(" ", ""),
    ),
]


def run_task(name: str, filename: str, source: str, instruction: str, checker, *,
             model: str | None) -> dict:
    from jarvis.tools.local_coder import LocalCoder

    work = Path(tempfile.mkdtemp(prefix=f"c8rel-{name}-"))
    target = work / filename
    target.write_text(source, encoding="utf-8")
    coder = LocalCoder(base_url=os.environ.get("JARVIS_LLM_BASE_URL") or None,
                       model=model or os.environ.get("JARVIS_LLM_MODEL") or "",
                       api_key=os.environ.get("JARVIS_LLM_API_KEY") or None)
    available, detail = coder.available()
    if not available:
        return {"task": name, "ok": False, "mode": "no-model", "detail": detail[:160]}
    try:
        outcome = coder.plan_and_edit(instruction, work, max_files=1, timeout=180)
    except Exception as exc:  # noqa: BLE001
        return {"task": name, "ok": False, "mode": f"raised:{type(exc).__name__}",
                "detail": str(exc)[:160], "model": getattr(coder, "_active_model", "")}
    if not outcome.get("ok"):
        err = str(outcome.get("error") or "")
        if "no '=== FILE" in err or "malformed" in err.lower():
            mode = "parse-reject"
        elif "git apply" in err:
            mode = "apply-reject"
        elif "empty answer" in err:
            mode = "empty-answer"
        elif "deadline" in err.lower() or "timeout" in err.lower():
            mode = "timeout"
        else:
            mode = "model-error"
        return {"task": name, "ok": False, "mode": mode, "detail": err[:180],
                "model": outcome.get("model", "")}
    after = target.read_text(encoding="utf-8")
    correct = bool(checker(after))
    return {
        "task": name,
        "ok": correct,
        "mode": "correct" if correct else "wrong-fix",
        "changed": outcome.get("changed"),
        "after": after[:200],
        "model": outcome.get("model", ""),
    }


def main() -> int:
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    model = os.environ.get("JARVIS_LLM_MODEL") or None
    results = []
    for _ in range(runs):
        for t in TASKS:
            r = run_task(*t, model=model)
            results.append(r)
            print(f"{r['task']:16} {'PASS' if r['ok'] else 'FAIL':4} {r['mode']:14} "
                  f"{(r.get('detail') or '')[:80]}")
    total = len(results)
    passed = sum(1 for r in results if r["ok"])
    from collections import Counter
    modes = Counter(r["mode"] for r in results)
    print(f"\n=== {passed}/{total} correct ({100*passed//max(total,1)}%) ===")
    print("modes:", dict(modes))
    out = Path(os.environ.get("RELIABILITY_OUT", REPO / "build/artifacts/c8-reliability.json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": model or "(configured)", "passed": passed,
                               "total": total, "modes": dict(modes),
                               "results": results}, indent=2, default=str))
    print("evidence:", out)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())