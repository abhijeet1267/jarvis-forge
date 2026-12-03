"""Measure the PACKAGED app's warm-to-identity: launch -> backend answers.

    .venv/bin/python scripts/measure_app_startup.py

The release target is "warm < 3 s" for a person opening the app. The backend
alone answers in ~0.5 s (scripts/measure_server_startup.py); this measures the
whole packaged bundle: the SwiftUI process launching its bundled Python backend
until /health/identity answers on the disposable port. Two trials: cold (first
launch after a build) and warm (relaunch, caches populated).
"""
from __future__ import annotations

import json
import os
import statistics
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "macos" / "Vantage" / "Vantage.app"
BIN = APP / "Contents" / "MacOS" / "Vantage"
TRIALS = 2


def one_trial(port: int) -> float:
    home = tempfile.mkdtemp(prefix="appstart-")
    env = dict(os.environ, JARVIS_HOME=home, JARVIS_BACKEND_PORT=str(port))
    started = time.monotonic()
    proc = subprocess.Popen([str(BIN)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        raise TimeoutError("the packaged app did not answer within 60 s")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


def main() -> int:
    if not BIN.is_file():
        print(f"REFUSED: no packaged bundle at {APP}", flush=True)
        return 2
    trials = []
    for index in range(TRIALS):
        trials.append(one_trial(8801 + index))
    summary = {
        "artifact": str(APP),
        "measure": "SwiftUI app launch -> /health/identity over HTTP",
        "trials_s": [round(x, 2) for x in trials],
        "median_s": round(statistics.median(trials), 2),
        "target_warm_max_s": 3.0,
        "within_target": statistics.median(trials) < 3.0,
    }
    print(json.dumps(summary, indent=1))
    out = REPO / "build/artifacts/app-startup-measurement.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2))
    print("evidence:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())