#!/usr/bin/env python
"""Set up and run a LIVE-model inference probe for Vantage's coding pipeline.

Two subcommands:

  set-key    Write the provider credentials into ``<JARVIS_HOME>/llm.env`` at mode
             0600, WITHOUT echoing the secret. You pipe them in on stdin, so the
             key never appears in shell history, in a process argument list, or in
             this tool's output.

                 printf '%s\\n' "$MY_KEY" | .venv/bin/python scripts/v287_live_inference.py set-key \\
                     --provider openai --model gpt-4o-mini

             Re-running merges into the existing file; it never prints a value. To
             use a hosted-OpenAI-compatible endpoint instead, pass
             ``--provider openai_compatible --base-url https://...``.

  run        Replay the proven secure lifecycle against the CONFIGURED real
             provider (whatever ``llm.env`` / the environment selects), on a
             disposable repository, and report whether that repository's OWN test
             goes green. This is the live-model counterpart of the deterministic
             stub test: it proves a real model reasoned about the fix.

The probe never touches ~/.jarvis-forge's real data, the production backend, or the
user's repositories: the workspace is a temp dir with a genuinely failing test, and
the proposal database is a temp file.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

SELECTION_FIELDS = ("ai_provider", "llm_model", "llm_base_url")


# ---------------------------------------------------------------------------
# set-key: write credentials without ever echoing them
# ---------------------------------------------------------------------------
def _llm_env_path() -> Path:
    root = Path(os.environ.get("JARVIS_HOME") or (Path.home() / ".jarvis-forge")).expanduser()
    return root / "llm.env"


def _read_key_entries(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            t = line.strip()
            if not t or t.startswith("#") or "=" not in t:
                continue
            k, _, v = t.partition("=")
            k = k.strip()
            if k.startswith("JARVIS_"):
                k = k[len("JARVIS_"):]
            entries[k] = v.strip().strip('"').strip("'")
    return entries


def cmd_set_key(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="set-key")
    ap.add_argument("--provider", required=True,
                    help="provider name the build can call (e.g. openai, gemini, groq)")
    ap.add_argument("--model", required=True, help="model id to ask, e.g. gpt-4o-mini")
    ap.add_argument("--base-url", default="", help="only for an OpenAI-compatible endpoint")
    args = ap.parse_args(argv)

    # The secret comes from stdin, never an argument, so it is not in `ps` or history.
    secret = sys.stdin.readline().rstrip("\n")
    if not secret:
        print("refused: no key on stdin. Pipe it:  printf '%s\\n' \"$KEY\" | ... set-key",
              file=sys.stderr)
        return 2

    path = _llm_env_path()
    entries = _read_key_entries(path)
    entries["LLM_API_KEY"] = secret
    entries["AI_PROVIDER"] = args.provider
    entries["LLM_MODEL"] = args.model
    if args.base_url:
        entries["LLM_BASE_URL"] = args.base_url
    else:
        entries.pop("LLM_BASE_URL", None)

    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{k}={entries[k]}\n" for k in sorted(entries))
    # Create with 0600 from the start so the secret is never briefly world-readable.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    os.chmod(path, 0o600)  # O_CREAT mode is masked by umask; force it.

    written_base = entries.get("LLM_BASE_URL", "")
    warned_ipv6 = False
    if "//localhost:" in written_base or "//localhost/" in written_base:
        print("note: `localhost` can resolve to IPv6 ::1 first, which many local "
              "routers do not bind -- if run reports HTTP 000, change the base URL to "
              "127.0.0.1.", file=sys.stderr)
        warned_ipv6 = True

    mode = stat.S_IMODE(path.stat().st_mode)
    print(f"wrote {path} (mode {mode:o})")
    print(f"  provider = {args.provider}")
    print(f"  model    = {args.model}")
    if args.base_url:
        print(f"  base_url = {args.base_url}")
    print(f"  key      = <set, {len(secret)} chars> (not printed)")
    print("Next: .venv/bin/python scripts/v287_live_inference.py run")
    return 0


# ---------------------------------------------------------------------------
# run: the secure lifecycle against the live provider
# ---------------------------------------------------------------------------
def _make_repo(parent: Path) -> Path:
    """A disposable repo whose OWN test genuinely fails: calc.subtracts, test asserts adds."""
    root = parent / "demo"
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (root / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8")
    (root / "conftest.py").write_text("", encoding="utf-8")
    return root


def _run_repo_tests(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=str(repo), capture_output=True, text=True, timeout=180,
    )


async def _run_lifecycle(repo: Path) -> int:
    from jarvis.coding import proposals as store
    from jarvis.coding.changes import apply as apply_change, propose as propose_change
    from jarvis.coding.provider_agent import propose_code_fix
    from jarvis.coding.workspace import get_workspace_registry
    from jarvis.db import database as db_module
    from jarvis.gateway.providers import ProviderUnknown, select_provider
    from jarvis.tools.base import ToolContext
    from jarvis.tools.coding import open_workspace

    # Show what the live configuration resolves to, then stop early if it cannot call.
    settings = _get_settings()
    try:
        provider = select_provider(settings)
    except ProviderUnknown as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1
    print(f"provider = {provider.name}")
    print(f"base_url = {provider.base_url or '(default)'}")
    print(f"model    = {getattr(settings, 'llm_model', '') or '(none)'}")
    if not provider.configured():
        print("BLOCKED: the provider is not configured (no key?). Run set-key first.",
              file=sys.stderr)
        return 1

    # Isolated DB, so this never writes into a real profile's proposals.
    db = db_module.Database(repo.parent / "proposals.db")
    db.init_schema()
    db_module._DB = db
    store.get_db = lambda: db  # the module imported `get_db` by name

    ctx = ToolContext(settings=settings)
    opened = await open_workspace(ctx, path=str(repo))
    if not opened.ok:
        print(f"BLOCKED: could not open the disposable workspace: {opened.error}",
              file=sys.stderr)
        return 1
    workspace_id = opened.output["workspace_id"]

    print("\n>> asking the real model for a fix ...")
    proposed = await propose_code_fix(
        ctx, workspace_id=workspace_id, goal="fix the failing test", paths="calc.py")
    if not proposed.ok:
        msg = str(proposed.error)
        hint = ""
        low = msg.lower()
        if any(w in low for w in ("connection", "refused", "name or service",
                                  "http 000", "timed out", "timeout", "unreachable")):
            hint = ("\n  hint: the endpoint did not answer. Check it is running and the "
                    "base URL includes /v1; if it uses `localhost`, try 127.0.0.1 (IPv6 "
                    "::1 may be refused).")
        print(f"BLOCKED: the model did not return a usable fix: {msg}{hint}",
              file=sys.stderr)
        return 1

    change = proposed.output["change"]
    print("proposed change:")
    print(f"  path = {change['path']}")
    print(f"  old  = {change['old']!r}")
    print(f"  new  = {change['new']!r}")
    print("diff:")
    for line in proposed.output["diff"].splitlines():
        print("  " + line)

    target_text = (repo / change["path"]).read_text(encoding="utf-8")
    proposal = store.create(
        workspace_id=workspace_id, target_path=change["path"],
        old=change["old"], new=change["new"], diff=proposed.output["diff"],
        expected_source_hash=store.source_hash(target_text))
    approved = store.decide(proposal.proposal_id, approve=True, decided_by="live-probe")
    if approved.status != store.APPROVED:
        print(f"BLOCKED: approval did not settle the proposal ({approved.status})",
              file=sys.stderr)
        return 1

    workspace = get_workspace_registry().resolve(workspace_id)
    applied_change = propose_change(workspace, proposal.target_path,
                                    proposal.old_text, proposal.new_text)
    if not applied_change.applies:
        print(f"BLOCKED: the model's `old` did not match the file -- {applied_change.reason}. "
              "The pipeline refused rather than guessing (intended).", file=sys.stderr)
        return 1
    outcome = apply_change(workspace, applied_change)
    if not outcome.get("ok"):
        print(f"BLOCKED: apply failed: {outcome}", file=sys.stderr)
        return 1
    store.mark_applied(
        proposal.proposal_id,
        result_hash=store.source_hash((repo / change["path"]).read_text(encoding="utf-8")),
        backup=str(outcome.get("backup", "")))
    print(f"\n>> applied; backup at {outcome.get('backup')}")

    after = _run_repo_tests(repo)
    if after.returncode == 0:
        print("\nPASS: the real model produced a fix that turned the disposable repo's own "
              "test green.")
        print("PROVIDER_LIVE_VENDOR_CALL: MEASURED")
        return 0
    print("\nFAIL: the fix applied but the repo's test still fails:", file=sys.stderr)
    print(after.stdout[-2000:], file=sys.stderr)
    return 1


def _get_settings():
    # Match how the app configures itself at startup: llm.env first, then the overlay.
    from jarvis.config import get_settings
    return get_settings()


def cmd_run(_argv: list[str]) -> int:
    with tempfile.TemporaryDirectory(prefix="v287-live-") as tmp:
        repo = _make_repo(Path(tmp))
        before = _run_repo_tests(repo)
        if before.returncode == 0:
            print("BLOCKED: the disposable repo already passes; the probe proves nothing.",
                  file=sys.stderr)
            return 1
        print(f"disposable repo starts RED (exit {before.returncode}) -- good, the fix must flip it.")
        rc = asyncio.run(_run_lifecycle(repo))
        return rc


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("set-key", "run"):
        print(__doc__)
        return 2
    if argv[0] == "set-key":
        return cmd_set_key(argv[1:])
    return cmd_run(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
