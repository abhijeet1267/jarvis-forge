"""Tool execution context and helpers.

Every tool handler receives a :class:`ToolContext` giving it access to
configuration, persistence, memory and the audit log -- but never to a raw
unrestricted shell.
"""

from __future__ import annotations

import asyncio
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import Settings, get_settings
from ..core.models import ActionResult, Verification
from ..db.database import get_db
from ..execenv import scrubbed_child_env
from ..logging_setup import get_logger
from ..memory.graph import ProjectGraph
from ..memory.store import MemoryStore
from ..registry.apps import AppRegistry
from ..registry.devices import DeviceRegistry, get_device_registry

log = get_logger("tools.base")


@dataclass
class ToolContext:
    """Everything a tool may need to do its job."""

    device_id: str = "laptop_main"
    session_id: str = ""
    request_id: str = ""
    #: The project the person has selected for this request
    #: (``request.context["workspace_id"]``), or "" when none was chosen. Tools
    #: that resolve a project must treat this as *context*, never authority: it
    #: says which project they mean, not what they are allowed to touch, so it is
    #: still resolved against the workspace registry before use.
    workspace_id: str = ""
    #: The mission this action is a step of, when it is one. Lets a tool record
    #: what it produced against the mission that asked for it (an artifact, for
    #: instance) instead of leaving the link to be guessed from a timestamp.
    #: Empty for a one-off command that never became a mission.
    mission_id: str = ""
    #: The approval record this call is executing under, when it was approved.
    #: A tool that must be sure *this* call was approved checks the engine's own
    #: record (``confirmation_for_tool``) rather than trusting a static boolean.
    confirmation_id: str = ""
    settings: Settings = field(default_factory=get_settings)
    apps: AppRegistry = field(default_factory=AppRegistry)
    devices: DeviceRegistry = field(default_factory=get_device_registry)
    #: The live core, when a tool needs to drive the pipeline (e.g. run a
    #: scheduled job or compose a briefing). None in unit tests.
    core: Any = None
    memory: MemoryStore = field(default_factory=MemoryStore)
    graph: ProjectGraph = field(default_factory=ProjectGraph)

    @property
    def platform(self) -> str:
        device = self.devices.get(self.device_id)
        return device.platform if device else "macos"


async def run_command(
    args: List[str],
    *,
    timeout: float = 20.0,
    cwd: Optional[str] = None,
    detach: bool = False,
    env: Optional[dict] = None,
) -> tuple[int, str, str]:
    """Run an argv list directly (no shell) and capture output.

    Using ``create_subprocess_exec`` with an explicit argv avoids shell
    interpolation entirely -- this is the core of "do not give the model
    unrestricted shell access".

    The child is given a **scrubbed** environment by default
    (:func:`jarvis.execenv.scrubbed_child_env`): no provider keys, no backend
    token, and a throwaway ``JARVIS_HOME``. Many callers here run model-reachable
    binaries (the coding agent, ``run_allowlisted_command``), so inheriting the
    backend's own credentials would leak the master token to code that was told
    to run. A caller that truly needs the real home (the companion gateway, the
    persistence service) builds its env explicitly and passes it as ``env``.

    ``detach`` is for launching applications. A GUI app keeps the pipe it inherited
    open for as long as it runs, so a capturing caller waits for the app to *quit*
    and reports a timeout on a launch that worked. The caller is then expected to
    observe the real effect (that the editor opened the folder) rather than read an
    exit code as proof.
    """
    child_env = dict(env) if env is not None else scrubbed_child_env(cwd or Path.cwd())
    # argv can carry project content (the coding team passes the task goal on the
    # command line) and a token can appear in a URL or flag. Mask credential-shaped
    # text so it is not persisted to logs the dashboard reads; the rest of the
    # argv stays visible for debugging. Measured 2026-12-04.
    try:
        from ..security.privacy import redact as _redact
        logged_argv = [_redact(str(a)) for a in args]
    except Exception:  # noqa: BLE001 - logging must never break an exec
        logged_argv = args
    log.info("exec", extra_fields={"argv": logged_argv, "detach": detach})
    if detach:
        try:
            await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=cwd,
                env=child_env,
                start_new_session=True,
            )
        except FileNotFoundError:
            return 127, "", f"{args[0] if args else ''} is not installed"
        except OSError as exc:
            return 126, "", f"could not start {args[0] if args else ''}: {exc}"
        return 0, "", ""

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=child_env,
        )
    except FileNotFoundError as exc:
        # Two different causes raise the same error here: the binary is absent, or
        # `cwd` no longer exists (a workspace directory deleted or unmounted under
        # us). Both are "could not start", not an uncaught crash -- the detach path
        # above already guards the first; this guards the cwd case that made a
        # status route return HTTP 500 for a vanished project folder.
        return 127, "", f"could not start {args[0] if args else ''}: {exc}"
    except OSError as exc:
        return 126, "", f"could not start {args[0] if args else ''}: {exc}"
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", f"command timed out after {timeout}s"
    return (
        proc.returncode or 0,
        stdout.decode("utf-8", errors="replace").strip(),
        stderr.decode("utf-8", errors="replace").strip(),
    )


def ok(
    tool: str,
    message: str,
    device: str = "laptop_main",
    *,
    verified: Optional[bool] = None,
    verification: Optional[Verification] = None,
    **output: Any,
) -> ActionResult:
    """Build a successful :class:`ActionResult`.

    ``verified`` used to be hardcoded ``True`` and placed *after* ``**output``,
    so a tool reporting ``verified=dst.exists()`` wrote into the output dict and
    the field silently claimed success anyway -- which is how an offline robot
    command with no bridge ended up audited as a success. Both spellings are
    now honoured, and a handler that observed nothing can say so.

    Default is ``UNKNOWN`` — honest. A read or local computation whose answer
    is inherently self-verifying (e.g. the file was just written and re-read)
    should pass ``verified=True`` (or ``verification=Verification.SUCCESS``).
    A bare ``ok()`` means "the handler returned without exception," which is not
    the same as "the world changed as intended." See ``unverified()`` for the
    same default spelled explicitly.
    """
    if verification is None:
        verification = Verification.UNKNOWN if verified is None else (
            Verification.SUCCESS if verified else Verification.UNKNOWN
        )
    return ActionResult(
        ok=True,
        tool=tool,
        device=device,
        message=message,
        output=output,
        verified=bool(verification is Verification.SUCCESS),
        verification=verification,
    )


def unverified(tool: str, message: str, device: str = "laptop_main", **output: Any) -> ActionResult:
    """The handler ran; whether the world changed is not established."""
    return ok(tool, message, device, verification=Verification.UNKNOWN, **output)


def fail(tool: str, error: str, device: str = "laptop_main", **output: Any) -> ActionResult:
    """Build a failed :class:`ActionResult`."""
    return ActionResult(
        ok=False,
        tool=tool,
        device=device,
        error=error,
        output=output,
        verified=False,
    )


def quote(value: str) -> str:
    """Shell-quote a single value for AppleScript/argv construction."""
    return shlex.quote(value)


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def as_dict(**kwargs: Any) -> Dict[str, Any]:
    return {k: v for k, v in kwargs.items() if v is not None}
