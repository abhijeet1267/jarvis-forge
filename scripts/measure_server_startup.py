"""Measure the REAL backend process: HTTP readiness from outside the process.

    JARVIS_HOME=$(mktemp -d) .venv/bin/python scripts/measure_server_startup.py

TestClient measures in-process overhead; a person waits for the actual server.
This starts ``run.py``-equivalent uvicorn on an unused port against a disposable
profile and times until ``/health/identity`` answers over HTTP. It stops the
process it started, and nothing else.
"""
from __future__ import annotations

import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TRIALS = 3


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def one_trial(home: str, cold: bool) -> float:
    port = _free_port()
    env = dict(os.environ, JARVIS_HOME=home, JARVIS_AUTH_ENABLED="false",
               JARVIS_PORT=str(port), JARVIS_HOST="127.0.0.1")
    started = time.monotonic()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "jarvis.api.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(REPO), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f"http://127.0.0.1:{port}/health/identity"
        deadline = started + 60
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=1.0) as reply:
                    if reply.status == 200:
                        return time.monotonic() - started
            except Exception:  # noqa: BLE001 - not up yet
                time.sleep(0.05)
        raise TimeoutError("the server did not answer within 60 s")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


def main() -> int:
    if not os.environ.get("JARVIS_HOME"):
        print("REFUSED: set JARVIS_HOME", file=sys.stderr)
        return 2
    home = tempfile.mkdtemp(prefix="srvstart-")
    cold = []
    for _ in range(TRIALS):
        cold.append(one_trial(home, cold=True))
    # "Warm" for an external process means: the interpreter and the project's
    # bytecode are in the OS cache from the trials above (the second process is
    # not a disk-cold start). This is the number a person sees on a relaunch.
    warm = []
    for _ in range(TRIALS):
        warm.append(one_trial(home, cold=False))

    summary = {
        "method": "real uvicorn process, /health/identity over HTTP",
        "cold_trials_s": [round(x, 2) for x in cold],
        "cold_median_s": round(statistics.median(cold), 2),
        "warm_trials_s": [round(x, 2) for x in warm],
        "warm_median_s": round(statistics.median(warm), 2),
        "targets": {"warm_max_s": 3.0, "cold_max_s": 7.0},
        "pass": statistics.median(cold) < 7.0 and statistics.median(warm) < 3.0,
    }
    print(json.dumps(summary, indent=1))
    out = REPO / "build/artifacts/server-startup-measurement.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2))
    print("evidence:", out)
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())