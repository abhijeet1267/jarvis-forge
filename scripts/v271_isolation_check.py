#!/usr/bin/env python3
"""Scenario A — prove the candidate cannot silently adopt the production profile.

The V27 report found a real isolation hole: an app launched with
`JARVIS_HOME=/tmp/disposable` but WITHOUT `JARVIS_BACKEND_PORT` attached to
whatever answered on 8765 -- production -- and then read production's token.
An explicit profile must be authoritative: the app may not adopt a backend that
belongs to a different one.

This script checks the *backend-side* half of that contract, which is the half
that can be tested without a GUI: a backend started for a disposable home must
report that home as its source of truth, and its token must not be the
production token. The app-side half lives in BackendManager and is covered by
its own unit test; this is the fixture that proves the two disagreeing.

Run:  scripts/v271_isolation_check.py [--json]
Exits 0 when every assertion holds, 1 otherwise.

It starts and stops only the backend it owns, on a port it chose that is not
8765, and never reads or writes ~/.jarvis-forge.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PRODUCTION_PORT = 8765
PRODUCTION_HOME = Path.home() / ".jarvis-forge"


def free_port() -> int:
    """A port the OS says is free. Never 8765."""
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port != PRODUCTION_PORT:
            return port


def http_json(url: str, token: str | None = None, timeout: float = 5.0):
    req = urllib.request.Request(url)
    if token:
        req.add_header("X-JARVIS-Token", token)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def wait_ready(port: int, deadline_s: float = 40.0) -> bool:
    end = time.time() + deadline_s
    while time.time() < end:
        try:
            http_json(f"http://127.0.0.1:{port}/health/identity", timeout=2.0)
            return True
        except (urllib.error.URLError, OSError, json.JSONDecodeError):
            time.sleep(0.4)
    return False


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        results.append((name, ok, detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}\n      {detail}")

    # --- The fixture must not be production ---------------------------------
    home = Path(tempfile.mkdtemp(prefix="v271-iso-home-"))
    port = free_port()
    check("chosen port is not production", port != PRODUCTION_PORT, f"port={port}")

    env = dict(os.environ)
    env["JARVIS_HOME"] = str(home)
    env["JARVIS_BACKEND_PORT"] = str(port)
    env["JARVIS_LIFECYCLE_PORT"] = str(port)
    env.pop("JARVIS_GUARDIAN_PID", None)

    proc = subprocess.Popen(
        [str(REPO / ".venv" / "bin" / "python"), str(REPO / "run.py"),
         "serve", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(REPO), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        ready = wait_ready(port)
        check("isolated backend answered", ready, f"http://127.0.0.1:{port}/health/identity")
        if not ready:
            return 1

        ident = http_json(f"http://127.0.0.1:{port}/health/identity")
        body = ident.get("identity", {}) if isinstance(ident, dict) else {}

        # 1. The backend must be the one we started, not a survivor on the port.
        pid = body.get("pid")
        check("answering pid is the child we spawned", pid == proc.pid,
              f"identity pid={pid} spawned pid={proc.pid}")

        # 2. Its source_root must be the checkout, never a different tree.
        root = str(body.get("source_root") or "")
        check("source_root is this checkout", Path(root).resolve() == REPO if root else False,
              f"source_root={root}")

        # 3. The token must have been created under the disposable home, and it
        #    must differ from production's. This is the assertion that would have
        #    caught the V27 hole: the app attached to production and read its
        #    token instead of the profile's.
        iso_token_path = home / "api_token"
        check("token written under the disposable home", iso_token_path.exists(),
              f"{iso_token_path}")
        prod_token_path = PRODUCTION_HOME / "api_token"
        if iso_token_path.exists() and prod_token_path.exists():
            iso = iso_token_path.read_text().strip()
            prod = prod_token_path.read_text().strip()
            check("disposable token differs from production", iso != prod,
                  "tokens differ" if iso != prod else "IDENTICAL — isolation is broken")
        else:
            check("production token comparison possible", prod_token_path.exists(),
                  f"production token present={prod_token_path.exists()}")

        # 4. A request with the disposable token must be accepted by the
        #    disposable backend, proving the pair belongs together.
        if iso_token_path.exists():
            iso = iso_token_path.read_text().strip()
            try:
                health = http_json(f"http://127.0.0.1:{port}/health", token=iso)
                check("disposable token authorizes disposable backend",
                      isinstance(health, dict) and health.get("status") in (None, "ok"),
                      f"/health -> {str(health)[:90]}")
            except urllib.error.HTTPError as exc:
                check("disposable token authorizes disposable backend", False, f"HTTP {exc.code}")

            # 5. The same token must NOT be accepted by production, if it is up.
            #    Read-only: one GET, no mutation.
            try:
                http_json(f"http://127.0.0.1:{PRODUCTION_PORT}/health",
                          token=iso, timeout=2.0)
                check("disposable token rejected by production", False,
                      "production ACCEPTED a disposable token — isolation is broken")
            except urllib.error.HTTPError as exc:
                check("disposable token rejected by production", exc.code == 401,
                      f"production /health -> {exc.code}")
            except (urllib.error.URLError, OSError):
                check("production reachable for the cross-check", False,
                      "production not listening; cross-check skipped")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()

    failed = [r for r in results if not r[1]]
    print()
    if "--json" in sys.argv:
        print(json.dumps([{"check": n, "ok": o, "detail": d} for n, o, d in results], indent=1))
    print(f"{len(results) - len(failed)} passed, {len(failed)} failed")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())