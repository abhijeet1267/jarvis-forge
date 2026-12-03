"""Run the full pytest suite against the CURRENT tree and record a durable record.

    .venv/bin/python scripts/record_full_suite.py [--out build/artifacts/...json]

WHY THIS EXISTS
The repo default is ``pytest -q | tail -6``, which throws away everything but the
last six lines and leaves no artifact. A release claim needs: the exact commit the
suite ran on, whether the tree was dirty, start/end timestamps, duration, counts,
exit code, and the full log at a stable path. And a suite that prints thousands of
dots into a pipe that gets reaped is opaque -- this writes to a real file so the
result is inspectable and attributable to one commit.

It REFUSES to run if the tracked tree is dirty: a result that says "passed" is only
meaningful over a specific, recorded revision.

The command run is the project's normal one (``pytest -q -p no:cacheprovider``),
no filters -- so this records the same suite CI/the docs mean, not a subset.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="build/artifacts/full-suite.json")
    ap.add_argument("--log", default="build/artifacts/full-suite.log")
    args = ap.parse_args()

    def git(*cmd: str) -> str:
        return subprocess.run(["git", *cmd], cwd=ROOT, capture_output=True,
                              text=True).stdout.strip()

    head = git("rev-parse", "--short", "HEAD")
    dirty = git("status", "--porcelain", "--untracked-files=no")
    if dirty:
        print("REFUSED: the tracked tree is dirty; commit first so the result is "
              "attributable to one revision:\n" + dirty, file=sys.stderr)
        return 2

    out = ROOT / args.out
    log = ROOT / args.log
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]

    started_wall = time.strftime("%Y-%m-%dT%H:%M:%S")
    t0 = time.monotonic()
    with open(log, "w", encoding="utf-8") as fh:
        fh.write(f"# command: {' '.join(cmd)}\n")
        fh.write(f"# commit: {head}\n# started: {started_wall}\n")
        fh.flush()
        proc = subprocess.run(cmd, cwd=ROOT, stdout=fh,
                              stderr=subprocess.STDOUT, text=True)
    duration = time.monotonic() - t0
    ended_wall = time.strftime("%Y-%m-%dT%H:%M:%S")

    tail = log.read_text(encoding="utf-8", errors="replace")
    counts = {}
    for name in ("passed", "failed", "skipped", "error", "errors", "xfailed",
                 "xpassed", "deselected", "warnings"):
        m = re.search(rf"(\d+) {name}\b", tail)
        if m:
            counts[name] = int(m.group(1))
    failed_ids = re.findall(r"^FAILED (\S+)", tail, re.MULTILINE)

    record = {
        "command": " ".join(cmd),
        "commit": head,
        "tree": "clean",
        "started_local": started_wall,
        "ended_local": ended_wall,
        "duration_s": round(duration, 1),
        "exit_code": proc.returncode,
        "counts": counts,
        "failed_tests": failed_ids,
        "log": str(log.relative_to(ROOT)),
        "verdict": "PASS" if proc.returncode == 0 else "FAIL",
    }
    out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, indent=1))
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())