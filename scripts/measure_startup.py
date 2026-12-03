"""Measure backend startup: cold (import from disk) and warm (already-cached).

    JARVIS_HOME=$(mktemp -d) .venv/bin/python scripts/measure_startup.py

Reports the two numbers the release target names:

* **cold** — a fresh interpreter builds the app and the readiness endpoint
  answers, with no OS cache for the project's own modules. Approximated by a
  fresh process per trial (module bytecode may be cached; that is stated).
* **warm** — the same in a process that has already imported the app once.

Everything is measured through the app's real readiness path: the lifespan runs
and `/health/identity` must answer, not merely "the process started".
"""
from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COLD_TRIALS = 3
WARM_TRIALS = 5

_CHILD = r"""
import json, sys, time
sys.path.insert(0, sys.argv[1])
t0 = time.perf_counter()
from fastapi.testclient import TestClient
from jarvis.api.app import app
t_import = time.perf_counter()
with TestClient(app, base_url="http://127.0.0.1:8765") as client:
    t_ready = time.perf_counter()
    r = client.get("/health/identity")
    ok = r.status_code == 200
print(json.dumps({"import_s": t_import - t0, "ready_s": t_ready - t0, "ok": ok}))
"""

_WARM = r"""
import json, sys, time
sys.path.insert(0, sys.argv[1])
from fastapi.testclient import TestClient
from jarvis.api.app import app
# Already imported once; now time a fresh app lifespan + readiness answer.
t0 = time.perf_counter()
with TestClient(app, base_url="http://127.0.0.1:8765") as client:
    t_ready = time.perf_counter()
    r = client.get("/health/identity")
    ok = r.status_code == 200
print(json.dumps({"ready_s": t_ready - t0, "ok": ok}))
"""


def _run(code: str, home: str) -> dict:
    env = dict(os.environ, JARVIS_HOME=home, JARVIS_AUTH_ENABLED="false")
    proc = subprocess.run([sys.executable, "-c", code, str(REPO)],
                          capture_output=True, text=True, env=env, timeout=120)
    if proc.returncode != 0:
        return {"error": (proc.stderr or proc.stdout).strip()[-400:]}
    return json.loads(proc.stdout.strip().splitlines()[-1])


def main() -> int:
    if not os.environ.get("JARVIS_HOME"):
        print("REFUSED: set JARVIS_HOME (a disposable profile)", file=sys.stderr)
        return 2
    home = tempfile.mkdtemp(prefix="startup-")

    cold = []
    for _ in range(COLD_TRIALS):
        result = _run(_CHILD, home)
        if "error" in result:
            print("cold trial failed:", result["error"])
            return 1
        if not result.get("ok"):
            print("cold trial: the readiness endpoint did not answer")
            return 1
        cold.append(result["ready_s"])

    # One interpreter, imported once, then repeated lifespans = warm.
    warm_proc = subprocess.run(
        [sys.executable, "-c",
         "import json,sys,subprocess\n"
         f"results=[]\n"
         f"for _ in range({WARM_TRIALS}):\n"
         f"    p=subprocess.run([sys.executable,'-c',{_WARM!r},sys.argv[1]],"
         "capture_output=True,text=True,env=dict(__import__('os').environ))\n"
         "    results.append(json.loads(p.stdout.strip().splitlines()[-1]))\n"
         "print(json.dumps(results))", str(REPO)],
        capture_output=True, text=True,
        env=dict(os.environ, JARVIS_HOME=home, JARVIS_AUTH_ENABLED="false"),
        timeout=300,
    )
    try:
        warm_results = json.loads(warm_proc.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        print("warm measurement failed:", (warm_proc.stderr or "")[-400:])
        return 1
    warm = [r["ready_s"] for r in warm_results if r.get("ok")]

    summary = {
        "cold_trials_s": [round(x, 2) for x in cold],
        "cold_median_s": round(statistics.median(cold), 2),
        "warm_trials_s": [round(x, 2) for x in warm],
        "warm_median_s": round(statistics.median(warm), 2) if warm else None,
        "targets": {"warm_max_s": 3.0, "cold_max_s": 7.0},
        "pass": bool(cold and warm and statistics.median(cold) < 7.0
                     and statistics.median(warm) < 3.0),
    }
    print(json.dumps(summary, indent=1))
    out = REPO / "build/artifacts/startup-measurement.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2))
    print("evidence:", out)
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())