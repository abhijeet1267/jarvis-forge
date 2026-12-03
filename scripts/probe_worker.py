"""Run ONE engineering task through the same path an AgentTeam worker uses.

    JARVIS_HOME=... .venv/bin/python scripts/probe_worker.py /path/to/repo

Prints the real outcome and timing so a mission failure can be attributed to
the worker loop, not guessed at.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def main() -> int:
    if not os.environ.get("JARVIS_HOME"):
        print("REFUSED: set JARVIS_HOME", file=sys.stderr)
        return 2
    if len(sys.argv) < 2:
        print("usage: probe_worker.py REPO [MODULE]", file=sys.stderr)
        return 2
    workdir = Path(sys.argv[1]).expanduser().resolve()
    module = sys.argv[2] if len(sys.argv) > 2 else "celsius.py"

    from jarvis.config import get_settings
    from jarvis.tools.local_agent_loop import discover_test_command, run_engineering_task
    from jarvis.tools.local_coder import LocalCoder

    s = get_settings()
    print(f"model={s.llm_model!r} enabled={s.llm_enabled} base={s.llm_base_url!r}")
    cmd, kind = discover_test_command(workdir)
    print(f"test_command={cmd!r} kind={kind!r}")

    coder = LocalCoder(base_url=s.llm_base_url or None, model=s.llm_model or "",
                       api_key=s.llm_api_key or None)
    print("available:", coder.available())

    prompt = (f"Implement {module}: see the stub and its test file in this repository. "
              f"\n\nEdit ONLY these file(s): {module}. Do not change any other file.")
    t0 = time.monotonic()
    out = run_engineering_task(prompt, workdir, max_iterations=3, max_seconds=360,
                               coder=coder, max_files=1)
    print("elapsed", round(time.monotonic() - t0, 1))
    print(json.dumps({k: out.get(k) for k in
                      ("ok", "iterations", "changed", "error", "stopped_because")},
                     indent=1))
    print((out.get("test_output") or "")[-500:])
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
