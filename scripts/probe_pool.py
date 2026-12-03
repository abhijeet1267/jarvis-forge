"""Reproduce a mission's worker pool with N identical tasks, one per module.

    JARVIS_HOME=... .venv/bin/python scripts/probe_pool.py

Runs the four-module fixture through AgentTeam with a chosen model, printing
each task's state, error, applied files and evidence count, so a
concurrency-dependent failure can be told apart from a model limitation.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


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


TASKS = [
    {"id": "t_celsius", "goal": "Implement celsius.py so to_fahrenheit(c) returns c*9/5+32.\n\nEdit ONLY these file(s): celsius.py. Do not change any other file.",
     "description": "celsius", "depends_on": [], "writes": ["celsius.py"]},
    {"id": "t_km", "goal": "Implement km.py so to_miles(km) returns km * 0.621371.\n\nEdit ONLY these file(s): km.py. Do not change any other file.",
     "description": "km", "depends_on": [], "writes": ["km.py"]},
    {"id": "t_bytes", "goal": 'Implement bytes_.py so human(n) returns e.g. "1.0 KB" for 1024 (divide by 1024, one decimal place, units B/KB/MB/GB).\n\nEdit ONLY these file(s): bytes_.py. Do not change any other file.',
     "description": "bytes", "depends_on": [], "writes": ["bytes_.py"]},
    {"id": "t_slug", "goal": "Implement slug.py so slugify(text) returns lowercase words joined by hyphens.\n\nEdit ONLY these file(s): slug.py. Do not change any other file.",
     "description": "slug", "depends_on": [], "writes": ["slug.py"]},
]


async def main() -> int:
    if not os.environ.get("JARVIS_HOME"):
        print("REFUSED: set JARVIS_HOME", file=sys.stderr)
        return 2
    from jarvis.coding.agent_team import AgentTeam

    work = Path(tempfile.mkdtemp(prefix="pool-"))
    proj = work / "proj"
    proj.mkdir()
    for c in (["git", "init", "-q"], ["git", "config", "user.email", "p@t.local"],
              ["git", "config", "user.name", "Pool"]):
        subprocess.run(c, cwd=proj, check=True, capture_output=True)
    build(proj)
    subprocess.run(["git", "add", "-A"], cwd=proj, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "stubs"], cwd=proj, check=True,
                   capture_output=True)

    team = AgentTeam()
    result = await team.run(str(proj), TASKS, max_concurrent=3, timeout=300,
                            cleanup=False)
    print(f"ok={result.get('ok')} peak={result.get('peak_concurrent')}")
    for t in result.get("tasks", []):
        print(json.dumps({
            "id": t.get("id"), "state": t.get("state"),
            "error": (t.get("error") or "")[:220],
        }, indent=0))
    out = REPO / "build/artifacts/probe-pool.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({k: v for k, v in result.items()}, indent=2, default=str))
    print("evidence:", out)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))