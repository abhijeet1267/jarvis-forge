"""Driving a coding agent from a sentence, through the gate.

What this module can reach is measured, not assumed. On 2026-11-30 this machine
had no ``claude`` binary on PATH nor at any of the historical install paths, but
it did have ``node``/``npx``, and ``@anthropic-ai/claude-code`` is published and
fetchable. Every version and flag below was taken from a command actually run
on this machine:

    $ npx -y @anthropic-ai/claude-code --version
    2.1.332 (Claude Code)
    $ npx --no-install -y @anthropic-ai/claude-code --version    # after the fetch
    2.1.332 (Claude Code)
    $ npx --no-install -y @anthropic-ai/claude-code -p "Reply with HELLO" \\
          --output-format json --add-dir <dir>
    {"terminal_reason":"api_error","is_error":true,
     "result":"Not logged in · Please run /login", ...}          exit 0

That last line is why "installed" is not "usable": the CLI runs, and says
honestly that nobody is signed in. The tool reports the agent's own terminal
reason rather than pretending a run did work.

The tool is confirmation-gated for the same reason a light switch is: run
non-interactively (``-p``) the agent skips its own workspace-trust prompt and
works with file access in whatever directory it is pointed at, which is an
action on the laptop, not a question to a chatbot.

Adapters form a small registry (``ADAPTERS``). Each declares how it is located,
how it is probed, whether it can run without a TTY, and its own invocation. Only
adapters whose every flag was observed on the command line are defined here.
``EchoAgentAdapter`` is TEST_ONLY: it proves the path from instruction to
captured exit status without any agent, and says so in its name.

Nothing is probed at import time -- a module import must not run subprocesses.
``agent_cli_path()`` is the resolution seam: it returns the executable behind
the first adapter that resolves *now*, or None.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.models import RiskLevel, ToolSpec
from ..execenv import scrubbed_child_env
from ..logging_setup import get_logger
from .base import ToolContext, fail, ok, run_command, unverified

log = get_logger("tools.coding_agent")

TOOL = "run_coding_agent"

#: A coding agent is minutes, not milliseconds; the sentence budget covers network
#: reads, and this is a local process. Kept bounded anyway so a wedged agent cannot
#: hold a phone's request open indefinitely.
AGENT_TIMEOUT_SECONDS = 180.0

#: ``--version`` is a local, sub-second check on this machine. Bounded anyway so a
#: corrupted install cannot hang an availability probe from a status screen.
PROBE_TIMEOUT_SECONDS = 10.0

#: The npm package the npx adapter runs. Version measured: 2.1.332.
NPX_PACKAGE = "@anthropic-ai/claude-code"
NPX_VERSION = "2.1.332"

#: Where the CLI hides. ``claude`` is not on the PATH of a process started by
#: Finder, which is the difference between "works in my terminal" and "works".
#: Measured absent on 2026-11-30: every entry here; ``shutil.which`` is tried first.
CLI_LOCATIONS = ("claude", "~/.local/bin/claude", "~/.claude/local/claude",
                 "/opt/homebrew/bin/claude", "/usr/local/bin/claude")


def _run_sync(argv: Sequence[str], *, timeout: float) -> Tuple[int, str, str]:
    """A synchronous bounded exec, for the availability probe.

    ``run_command`` is async because tools live in the event loop; status
    endpoints and ``agent_cli_path()`` callers are plain functions. Same
    contract -- explicit argv, no shell, bounded -- with a blocking call.
    """
    import subprocess

    try:
        proc = subprocess.run(list(argv), capture_output=True, text=True,
                              timeout=timeout, env=scrubbed_child_env(Path.cwd()))
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s"
    except OSError as exc:
        return 126, "", str(exc)
    return proc.returncode or 0, (proc.stdout or "").strip(), (proc.stderr or "").strip()


@dataclass(frozen=True)
class AgentAdapter:
    """One way to reach a coding agent, and how to prove it is reachable.

    ``argv`` is the full command; ``{prompt}`` is replaced with the instruction
    and ``{workspace}`` with the resolved directory.
    """

    name: str
    #: Command that prints the version, or () when the adapter has none.
    version_argv: Tuple[str, ...] = ()
    #: The command that runs a non-interactive instruction.
    argv: Tuple[str, ...] = ()
    #: False when the underlying program cannot run without a TTY.
    supports_noninteractive: bool = True
    #: True for adapters that exist only to prove the runtime path in tests.
    test_only: bool = False
    #: False when the program is merely fetchable (an npx download) rather than
    #: already on disk. An availability check must not trigger that download: a
    #: cold ``npx -y`` fetch measured 3m35s here, so ``available()``/``resolve()``
    #: refuse to probe an adapter that is not installed and it is never offered
    #: as "ready" -- only chosen when the user has already asked to run it.
    installed: bool = True
    #: The version string a probe actually printed ("" until probed).
    version: str = ""

    def available(self) -> bool:
        # A non-installed adapter would start a multi-minute network fetch just
        # to answer "are you there", so it is never "available" by probing.
        if not self.installed:
            return False
        return bool(self.argv) and self.probe() is not None

    def probe(self) -> Optional[str]:
        """Run ``version_argv`` (bounded) and return its first output line, or None."""
        if not self.version_argv:
            return None
        code, out, _ = _run_sync(self.version_argv, timeout=PROBE_TIMEOUT_SECONDS)
        if code != 0:
            return None
        for line in out.splitlines():
            line = line.strip()
            if line:
                return line
        return None

    def resolve(self) -> Optional["AgentAdapter"]:
        """This adapter with its measured version filled in, or None if unreachable.

        A not-installed adapter is not probed (see ``installed``); it is returned
        as-is with an empty version so the caller may still run it on explicit
        request, with the fetch time and the "not installed" label visible.
        """
        if not self.installed:
            return self
        version = self.probe()
        if version is None:
            return None
        return AgentAdapter(
            name=self.name, version_argv=self.version_argv, argv=self.argv,
            supports_noninteractive=self.supports_noninteractive,
            test_only=self.test_only, installed=self.installed, version=version,
        )

    def executable(self) -> Optional[str]:
        return self.argv[0] if self.argv else None

    def build_argv(self, prompt: str, workspace: str, *, resume: bool = False) -> List[str]:
        if not self.argv:
            raise ValueError(f"{self.name} has no non-interactive invocation")
        argv: List[str] = []
        for part in self.argv:
            if part == "{prompt}":
                argv.append(prompt)
            elif part == "{workspace}":
                argv.append(workspace)
            elif part == "{resume}":
                # `-c/--continue` was read from `claude --help` on this machine.
                # The placeholder sits after any npx prefix, so the flag goes to
                # the agent and never to npx itself.
                if resume:
                    argv.append("--continue")
            else:
                argv.append(part)
        return argv


def _claude_binary() -> Optional[str]:
    found = shutil.which("claude")
    if found:
        return found
    for candidate in CLI_LOCATIONS[1:]:
        path = Path(candidate).expanduser()
        if path.is_file():
            return str(path)
    return None


class EchoAgentAdapter(AgentAdapter):
    """TEST_ONLY: proves the runtime path from instruction to captured exit status.

    Runs ``/bin/echo <prompt>`` inside the workspace. It cannot edit files,
    cannot answer a coding question, and must never be presented as a coding
    agent -- the name says TEST_ONLY so a log or status page cannot be read as
    "an agent ran".

    ``/bin/echo --version`` was measured to print ``--version`` itself and exit
    0 (BSD echo has no version flag), which is why the probe means "the
    executable runs" rather than "version X".
    """

    def __init__(self, echo: str = "/bin/echo") -> None:
        super().__init__(
            name="TEST_ONLY echo (not a coding agent)",
            version_argv=(echo, "--version"),
            argv=(echo, "{prompt}"),
            test_only=True,
        )


def default_adapters() -> List[AgentAdapter]:
    """Every adapter this build knows, resolvable or not.

    Claude Code resolutions, in order of preference:
    1. an installed ``claude`` binary;
    2. the npx cache, run with ``--no-install`` so a probe is local and fast;
    3. ``npx -y`` against the pinned package, marked *not installed* so the
       download-and-run stays visible in the confirmation.
    Then the TEST_ONLY echo seam, so tests exercise the same path.
    """
    adapters: List[AgentAdapter] = []
    binary = _claude_binary()
    if binary is not None:
        adapters.append(AgentAdapter(
            name="Claude Code",
            version_argv=(binary, "--version"),
            argv=(binary, "{resume}", "-p", "{prompt}", "--output-format", "json",
                  "--add-dir", "{workspace}"),
        ))

    npx = shutil.which("npx")
    if npx is not None:
        adapters.append(AgentAdapter(
            name="Claude Code (npx, cached)",
            version_argv=(npx, "--no-install", "-y", f"{NPX_PACKAGE}@{NPX_VERSION}", "--version"),
            argv=(npx, "--no-install", "-y", f"{NPX_PACKAGE}@{NPX_VERSION}", "{resume}",
                  "-p", "{prompt}", "--output-format", "json", "--add-dir", "{workspace}"),
        ))
        adapters.append(AgentAdapter(
            name="Claude Code (npx, not installed)",
            version_argv=(npx, "-y", f"{NPX_PACKAGE}@{NPX_VERSION}", "--version"),
            argv=(npx, "-y", f"{NPX_PACKAGE}@{NPX_VERSION}", "{resume}", "-p", "{prompt}",
                  "--output-format", "json", "--add-dir", "{workspace}"),
            installed=False,
        ))
    adapters.append(EchoAgentAdapter())
    return adapters


ADAPTERS: List[AgentAdapter] = default_adapters()


def usable_adapters() -> List[AgentAdapter]:
    """Real adapters that resolve right now, with their measured versions.

    Not-installed (fetch-on-demand) adapters are excluded: answering "what can
    run" must not start a multi-minute download.
    """
    resolved = []
    for adapter in ADAPTERS:
        if adapter.test_only or not adapter.installed:
            continue
        found = adapter.resolve()
        if found is not None:
            resolved.append(found)
    return resolved


def agent_cli_path() -> Optional[str]:
    """The executable behind the first real adapter that resolves, or None.

    Kept as the resolution seam for ``jarvis/api/app.py``'s status endpoints and
    for ``run_coding_agent``. A None means "no coding agent is ready to run
    without a download", which is a capability answer, not an error; TEST_ONLY
    adapters are never returned, and a fetch-on-demand adapter is skipped because
    its probe would download the package (measured: 3m35s cold).

    On this machine (2026-11-30) it returns ``npx`` because the *cached* npx
    package probes in under a second and printed 2.1.332 -- the ``claude`` binary
    is absent but a real non-interactive agent is already on disk.
    """
    for adapter in ADAPTERS:
        if adapter.test_only or not adapter.installed or not adapter.argv:
            continue
        if adapter.probe() is not None:
            return adapter.executable()
    return None


def _adapter_for_cli(cli: str) -> Optional[AgentAdapter]:
    """The registry adapter that runs ``cli``, with its measured version.

    The cached and the fetch-on-demand adapters share the ``npx`` path, so the
    executable alone does not identify one. Each candidate is re-probed and the
    first that actually works is used: if the package is not cached, the
    cached-only argv would fail, and the fetch adapter must take over -- and
    keep saying it is *not installed*.
    """
    for adapter in ADAPTERS:
        if adapter.test_only or not adapter.argv:
            continue
        if adapter.executable() != cli:
            continue
        resolved = adapter.resolve()
        if resolved is not None:
            return resolved
    # A path outside the registry (a newly installed binary that appeared after
    # the registry was built, or a test's pinned path). Claude Code's flags are
    # the ones measured on 2.1.332; the version is unknown until it answers.
    discovered = AgentAdapter(
        name="Claude Code",
        version_argv=(cli, "--version"),
        argv=(cli, "{resume}", "-p", "{prompt}", "--output-format", "json",
              "--add-dir", "{workspace}"),
    )
    return discovered.resolve() or discovered


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------


def _answer(payload: Any) -> Tuple[str, bool]:
    """(the agent's own words, whether it says it failed)."""
    if isinstance(payload, dict):
        text = str(payload.get("result") or payload.get("message") or "").strip()
        return text, bool(payload.get("is_error"))
    return (str(payload).strip(), False)


def _already_a_worktree(path: Path) -> bool:
    """Whether ``path`` is itself a linked git worktree rather than a checkout.

    A linked worktree has a `.git` FILE (a pointer to the parent's
    worktrees/<name> directory); a normal checkout has a `.git` DIRECTORY.
    Checking the filesystem is cheaper and more reliable than asking git to
    describe itself for every run.
    """
    marker = Path(path) / ".git"
    return marker.is_file()


async def run_coding_agent(ctx: ToolContext, prompt: str = "", path: str = "",
                           resume: bool = False, _adapter: Optional[AgentAdapter] = None) -> Any:
    """Send an instruction to the coding agent and report what it answered.

    Resolution goes through ``agent_cli_path()`` -- the same seam the status
    endpoints use -- so "installed" and "can run" cannot drift apart. ``_adapter``
    is the test seam: ``tests/test_coding_agent_runtime.py`` passes the TEST_ONLY
    echo adapter through this same function, so the path proven is the path a
    real adapter takes -- argv construction, ``run_command``, captured output and
    exit status, and the answer check below.
    """
    asked = str(prompt).strip()
    if not asked:
        return fail(TOOL, "What should I ask it to do?", device=ctx.device_id)

    adapter = _adapter
    if adapter is None:
        cli = agent_cli_path()
        adapter = _adapter_for_cli(cli) if cli is not None else None
    if adapter is None:
        return fail(
            TOOL,
            "No coding agent is reachable on this laptop: there is no `claude` binary "
            "and no npm package that can be run. Install Claude Code and ask again.",
            device=ctx.device_id,
        )
    if not adapter.supports_noninteractive:
        return fail(
            TOOL,
            f"{adapter.name} cannot run without a terminal waiting at its menu, so I "
            "will not start it for a sentence. Run it yourself.",
            device=ctx.device_id, adapter=adapter.name,
        )

    from .apps import resolve_folder

    root, problem = (Path.cwd(), None) if not str(path).strip() else resolve_folder(path, ctx)
    if problem:
        return fail(TOOL, problem, device=ctx.device_id)

    # ISOLATE THE WORKING TREE.
    #
    # This used to run the agent in `Path.cwd()` -- the live checkout -- so a
    # coding agent edited the user's working tree directly. Measured 2026-11-30
    # by an independent reviewer: jarvis/coding/worktrees.py existed with ZERO
    # importers, so the isolation it implements was never used.
    #
    # A git project now gets a worktree on its own branch, and the agent runs
    # there. A non-git directory (a scratch folder, a test fixture) keeps the
    # old behaviour, because there is nothing to isolate -- and saying so is
    # better than failing a request that used to work.
    isolated = ""
    from ..coding import worktrees as _wt
    #: Whether this root is a git repo we can cut a worktree from. The first
    #: probe sets it; a non-repo must skip worktree creation *entirely*, not fall
    #: through to ``create_worktree`` (which is what used to happen: ``isolated``
    #: started "" and "" also meant "not yet tried", so a scratch folder failed
    #: the run with a WorktreeError instead of running in place).
    is_repo = False
    try:
        # Does this look like a git repo at all? A non-git directory is left
        # alone: there is nothing to isolate, and refusing would break runs
        # against scratch folders that used to work.
        _wt._repo_root(root)  # noqa: SLF001 - the only way to ask "is this a repo"
        is_repo = True
    except Exception:
        is_repo = False        # not a repo: run in place, as before
    if is_repo and isolated == "" and _already_a_worktree(root):
        # The caller pointed at an isolated worktree already. Nesting another
        # one inside it would be pointless and would confuse the branch the
        # person is working on, so it runs where it was told to.
        isolated = "caller-supplied worktree"
    if is_repo and isolated == "":
        try:
            worked = _wt.create_worktree(root, commit="HEAD")
            root = Path(worked.path)
            isolated = f"{worked.branch} at {worked.path}"
        except Exception as exc:  # noqa: BLE001
            # Isolation failing must NOT silently fall back to the live
            # checkout -- that is the unsafe case. Refuse, and say why.
            return fail(
                TOOL,
                f"I could not isolate this run from your working copy, so I did "
                f"not start it: {type(exc).__name__}: {exc}",
                device=ctx.device_id)

    argv = adapter.build_argv(asked, str(root), resume=resume)
    # `--dangerously-skip-permissions` exists and is deliberately never added: the
    # confirmation that gated this call is the user's, and a second gate should not
    # be removed by the thing being gated.

    code, out, err = await run_command(argv, cwd=str(root), timeout=AGENT_TIMEOUT_SECONDS)

    detail: Dict[str, Any] = {
        "workspace": str(root),
        "worktree": isolated,
        "adapter": adapter.name,
        "agent_version": adapter.version,
        "command": argv[0],
    }

    if adapter.test_only:
        # A TEST_ONLY adapter answers in plain text, not Claude Code's JSON.
        if code != 0:
            return fail(TOOL, err or f"{adapter.name} exited {code}.",
                        device=ctx.device_id, exit_code=code, **detail)
        return ok(
            TOOL,
            f"TEST_ONLY adapter ran through the coding-agent path: exit {code}, "
            f"output {out!r}. No coding agent ran and nothing was changed.",
            device=ctx.device_id, verified=True, exit_code=code, stdout=out, **detail,
        )

    payload = None
    try:
        payload = json.loads(out) if out.strip() else None
    except ValueError:
        payload = None

    if payload is None and code != 0:
        return fail(TOOL, err or "The coding agent returned nothing.", device=ctx.device_id,
                    **detail)

    if payload is None:
        return unverified(
            TOOL,
            f"I sent {asked[:60]!r} to {adapter.name} and it exited without an answer I "
            "could read, so I cannot tell you what it did.",
            device=ctx.device_id, **detail,
        )

    said, errored = _answer(payload)
    if isinstance(payload, dict):
        detail["turns"] = payload.get("num_turns")
        detail["cost_usd"] = payload.get("total_cost_usd")

    # The agent exits 0 with an empty result when it could not reach its model.
    # Measured on this machine: an unauthenticated `claude -p` exits 0 with
    # terminal_reason "api_error" and result "Not logged in · Please run /login".
    # Saying only "it failed" leaves a person with nothing to act on, so the
    # agent's own terminal reason is turned into a sentence naming the fix.
    reason = str(payload.get("terminal_reason") or "") if isinstance(payload, dict) else ""
    no_turns = isinstance(payload, dict) and not payload.get("num_turns")
    if reason == "api_error" or (not said and not errored and no_turns):
        login = (f"Sign in to {adapter.name} (run `claude` in a terminal) or set its API key"
                 if adapter.installed else
                 "Sign in to Claude Code (run `npx @anthropic-ai/claude-code` in a "
                 "terminal) or set its API key")
        return fail(
            TOOL,
            f"{adapter.name} is reachable but could not reach its model, so it did no work. "
            f"{login}, then try again. Nothing was changed in the workspace. "
            f"Its own reason: {said or reason or 'none given'}",
            device=ctx.device_id, terminal_reason=reason, **detail)

    if errored or code != 0:
        return fail(TOOL, said or err or "The coding agent reported an error.",
                    device=ctx.device_id, **detail)

    return ok(TOOL, said or "The coding agent answered without saying anything.",
              device=ctx.device_id, verified=True, **detail)


SPECS: List[Tuple[ToolSpec, Any]] = [
    (
        ToolSpec(
            name=TOOL,
            description=("Give an instruction to the coding agent inside a workspace "
                         "and report what it answers."),
            agent="coding",
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            reversible=False,
            allowed_devices=["laptop_main"],
            parameters={"prompt": "string", "path": "string", "resume": "boolean"},
            required_parameters=["prompt"],
            tags=["coding", "agent", "external"],
        ),
        run_coding_agent,
    ),
]