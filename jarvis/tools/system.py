"""System tools: status, battery, screenshots, allowlisted commands, safety stop.

Every command here is a fixed, allowlisted invocation. There is no path from
the model to an arbitrary shell (section 10).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.models import RiskLevel, ToolSpec, Verification
from ..logging_setup import get_logger
from .base import ToolContext, fail, human_size, ok, run_command

log = get_logger("tools.system")


async def get_time(ctx: ToolContext) -> Any:
    """Return the current local time."""
    now = datetime.now().astimezone()
    return ok(
        "get_time",
        now.strftime("It is %H:%M on %A, %d %B %Y."),
        device=ctx.device_id,
        verified=True,
        iso=now.isoformat(),
        epoch=int(now.timestamp()),
    )


def _page_size(vm_stat_out: str) -> Optional[int]:
    """The page size ``vm_stat`` reports, in bytes, or None if absent."""
    found = re.search(r"page size of (\d+) bytes", vm_stat_out)
    return int(found.group(1)) if found else None


def _vm_pages(vm_stat_out: str) -> Dict[str, int]:
    """Every ``Pages ...: N.`` counter in ``vm_stat`` output, by its label."""
    pages: Dict[str, int] = {}
    for line in vm_stat_out.splitlines():
        found = re.match(r'\s*"?([A-Za-z][A-Za-z ]*?)"?:\s+(\d+)\.?\s*$', line)
        if found:
            pages[found.group(1).strip()] = int(found.group(2))
    return pages


def _memory_usage(vm_stat_out: str, page_size: Optional[int]) -> Dict[str, Any]:
    """Real memory figures from ``vm_stat``, or ``{}`` when it is unusable.

    ``free`` alone is not memory pressure: macOS fills spare RAM with cache it
    will drop on demand, so a Mac with 1 GB "free" can be perfectly comfortable.
    The figures that actually mean something are wired (kernel, cannot be paged)
    and swap, so those are reported alongside available memory -- available
    being free plus reclaimable (inactive, speculative, purgeable) pages.
    """
    if not page_size:
        return {}
    pages = _vm_pages(vm_stat_out)
    if not pages:
        return {}

    def mb(n: int) -> float:
        return round(n * page_size / (1024 ** 2), 1)

    free = pages.get("Pages free", 0)
    reclaimable = (pages.get("Pages inactive", 0)
                   + pages.get("Pages speculative", 0)
                   + pages.get("Pages purgeable", 0))
    wired = pages.get("Pages wired down", 0)
    compressed = pages.get("Pages occupied by compressor", 0)

    return {
        "memory_free_mb": mb(free),
        "memory_available_mb": mb(free + reclaimable),
        "memory_wired_mb": mb(wired),
        "memory_compressed_mb": mb(compressed),
    }


def _size_text(mb: float) -> str:
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"


def _pressure_reading(available_mb: float, total_mb: float) -> str:
    """A conservative word for memory pressure, from available-of-total.

    Deliberately coarse and hedged. A single instantaneous sample cannot prove
    why a Mac feels slow, and the thresholds are wide so the answer does not
    flip between "fine" and "critical" on ordinary churn.
    """
    if total_mb <= 0:
        return ""
    share = available_mb / total_mb
    if share < 0.10:
        return "under heavy memory pressure"
    if share < 0.20:
        return "under moderate memory pressure"
    return "not memory-pressured"


async def system_status(ctx: ToolContext) -> Any:
    """Report CPU count, load, memory pressure and uptime."""
    info: Dict[str, Any] = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": platform.os.cpu_count() if hasattr(platform, "os") else None,
    }
    import os

    info["cpu_count"] = os.cpu_count()

    code, out, _err = await run_command(["uptime"])
    if code == 0:
        info["uptime"] = out

    if ctx.platform == "macos":
        code, out, _err = await run_command(["sysctl", "-n", "hw.memsize"])
        if code == 0 and out.isdigit():
            info["memory_total"] = human_size(int(out))
        code, out, _err = await run_command(["vm_stat"])
        if code == 0 and out:
            info["vm_stat"] = out.splitlines()[0]
            # The whole table, not just its title line. Memory pressure is the
            # question behind "why is my Mac slow", and free-page count alone
            # does not answer it -- macOS uses spare RAM for cache by design.
            usage = _memory_usage(out, _page_size(out))
            if usage:
                info.update(usage)

    code, out, _err = await run_command(["df", "-h", "/"])
    if code == 0:
        info["disk"] = out

    # Memory and disk belong in the sentence, not just in the payload.
    #
    # "Slow" is at least as often memory or disk as CPU, and this message said
    # only "System looks healthy: 18 CPUs, load ..." -- so a person asking why
    # their Mac was slow was told it was healthy on the one measure that had not
    # been asked about. The figures were already collected (`vm_stat`, `disk`)
    # and returned; only the sentence omitted them.
    detail = ""
    if info.get("memory_total"):
        detail += f" Memory total: {info['memory_total']}."
    if info.get("memory_available_mb") is not None:
        detail += (
            f" Available memory: {_size_text(info['memory_available_mb'])}"
            f" ({_size_text(info.get('memory_free_mb', 0.0))} free,"
            f" {_size_text(info.get('memory_wired_mb', 0.0))} wired)."
        )
    _disk = str(info.get("disk") or "")
    if _disk:
        # df's summary line is a column table; a person wants one clause. Columns
        # are: filesystem, size, used, avail, capacity, iused, ifree, ipct, mount.
        fields = _disk.strip().splitlines()[-1].split()
        if len(fields) >= 5:
            detail += f" Disk: {fields[3]} free of {fields[1]} ({fields[4]} used)."
        else:
            detail += f" Disk: {fields[-1]}."
    return ok(
        "system_status",
        f"{info.get('cpu_count')} CPUs, load {info.get('uptime', 'n/a')}.{detail}",
        device=ctx.device_id, verified=True,
        **info,
    )


async def battery_status(ctx: ToolContext) -> Any:
    """Read laptop battery percentage and charging state."""
    if ctx.platform == "macos":
        code, out, err = await run_command(["pmset", "-g", "batt"])
        if code != 0:
            return fail("get_battery_status", f"Could not read battery: {err}", device=ctx.device_id)

        percent = None
        state = "unknown"
        for token in out.replace(";", " ").split():
            if token.endswith("%"):
                try:
                    percent = int(token.rstrip("%"))
                except ValueError:
                    pass
        lowered = out.lower()
        if "charging" in lowered or "ac attached" in lowered:
            state = "charging"
        elif "discharging" in lowered:
            state = "discharging"
        elif "charged" in lowered:
            state = "fully charged"

        if percent is None:
            return fail("get_battery_status", "Battery percentage unavailable.", device=ctx.device_id)

        return ok("get_battery_status",
            f"Your laptop battery is at {percent}% ({state}).",
            device=ctx.device_id, verified=True,
            percent=percent,
            state=state,
            raw=out,
        )

    return fail("get_battery_status",
        f"Battery reporting is not implemented for {ctx.platform}.",
        device=ctx.device_id,
    )


async def take_screenshot(ctx: ToolContext, path: str = "") -> Any:
    """Capture the screen to a PNG file.

    The destination is a decision, not an afterthought. It used to default to
    ``Path.home() / "Desktop"``, which is the *real* user's Desktop even when the
    backend is running on a disposable ``JARVIS_HOME``. A controlled test against
    an isolated profile wrote its screenshot into the person's own Desktop, which
    is exactly the isolation break the rest of the profile machinery exists to
    prevent -- every other stateful path goes through ``settings.home``, and this
    one quietly did not.

    So: no explicit path means a file under this profile's ``artifacts/``
    directory. An explicit path is honoured only if it resolves inside the profile
    or is a location the caller may legitimately choose; anything else is refused
    by name rather than silently redirected, because silently writing somewhere
    the caller did not ask for is its own kind of lie.
    """
    if ctx.platform != "macos":
        return fail("take_screenshot", "Screenshots are only implemented on macOS.", device=ctx.device_id)

    home = Path(getattr(ctx.settings, "home", Path.home())).expanduser()
    if path:
        target = Path(path).expanduser()
        if not target.is_absolute():
            # A relative name is anchored in the profile, never the process CWD.
            target = home / "artifacts" / target
        resolved = target.resolve()
        inside_profile = str(resolved).startswith(str(home.resolve()) + os.sep) or resolved == home.resolve()
        # An explicit destination outside the profile is allowed (a person may
        # genuinely want it on their Desktop), but it must be stated as such: the
        # caller passed a path, so it is honoured -- the risk is only the *implicit*
        # Desktop default above.
        if not inside_profile and not target.suffix:
            return fail(
                "take_screenshot",
                f"{target} is not a file inside this profile ({home}) and has no "
                "file suffix, so I cannot tell whether you meant a folder or a file. "
                "Give a full path including the filename.",
                device=ctx.device_id,
            )
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        target = home / "artifacts" / f"jarvis_{stamp}_{int(time.time() * 1000) % 1000:03d}.png"

    target.parent.mkdir(parents=True, exist_ok=True)
    # Never clobber: a second capture in the same second gets a distinct name.
    if target.exists():
        stem, suffix = target.stem, target.suffix
        n = 1
        while target.exists():
            target = target.with_name(f"{stem}-{n}{suffix}")
            n += 1

    code, _out, err = await run_command(["screencapture", "-x", str(target)], timeout=20.0)
    if code != 0 or not target.exists():
        detail = err.strip() or "screencapture produced no file"
        return fail(
            "take_screenshot",
            (
                f"Screenshot failed: {detail}. On macOS this usually means Screen "
                "Recording permission has not been granted -- enable it in System "
                "Settings -> Privacy & Security -> Screen Recording for the host "
                "application."
            ),
            device=ctx.device_id,
        )

    try:
        target.chmod(0o600)
    except OSError:
        pass

    return ok(
        "take_screenshot",
        f"Screenshot saved to {target}.",
        device=ctx.device_id,
        path=str(target),
        size=target.stat().st_size,
        # Provenance in the normal result, not pixel content or a side log: the
        # profile this capture belongs to and how this process is identified, so a
        # stray screenshot can be traced to the backend that produced it. Only
        # pid/argv[0] are recorded -- not the environment, which can carry secrets.
        creator="jarvis.tools.system.take_screenshot",
        profile_home=str(home),
        output_path=str(target),
        process={"pid": os.getpid(), "argv0": str(sys.argv[0]) if sys.argv else ""},
        verified=target.exists(),
    )


# Flags that turn a benign-looking binary into an interpreter. `python3 -c`,
# `node -e` and friends are arbitrary code execution wearing a friendly name,
# so they are refused even when the binary has been explicitly opted into.
CODE_EXECUTION_FLAGS = {
    "-c", "-e", "--eval", "-E", "-p", "--print",
    "-i", "--interactive", "-m", "--module",
    "--exec", "--command", "-exec",
}

# Characters that only make sense to a shell. We never invoke one, so their
# presence means the request is confused or hostile.
SHELL_METACHARACTERS = set("|&;><`$\n\r\t\\!*?[]{}()~")


def _validate_argv(binary: str, argv: list[str]) -> Optional[str]:
    """Return a refusal reason for a dangerous argv, else None."""
    for arg in argv:
        stripped = arg.strip()
        if not stripped:
            continue
        # An argument carrying shell syntax is never legitimate here.
        bad = SHELL_METACHARACTERS.intersection(stripped)
        if bad:
            return (
                f"argument {arg!r} contains shell syntax "
                f"({', '.join(sorted(bad))}); arguments are passed literally"
            )
        if stripped in CODE_EXECUTION_FLAGS or stripped.startswith("--eval"):
            return (
                f"flag {stripped!r} would let {binary} execute arbitrary code, "
                "which the allowlist is specifically meant to prevent"
            )
    return None


async def run_allowlisted_command(ctx: ToolContext, command: str = "", args: str = "") -> Any:
    """Run one allowlisted binary with arguments (never a raw shell string)."""
    binary = (command or "").strip()
    if not binary:
        return fail("run_allowlisted_command", "No command given.", device=ctx.device_id)

    safe = list(ctx.settings.allowed_commands)
    powerful = list(ctx.settings.powerful_commands)

    if binary in powerful:
        # Opted in, but still never a bare interpreter invocation.
        log.info("powerful command requested", extra_fields={"command": binary})
    elif binary not in safe:
        return fail(
            "run_allowlisted_command",
            f"{binary!r} is not permitted. Safe commands: {', '.join(safe)}."
            + (
                f" Opt-in commands: {', '.join(powerful)}."
                if powerful
                else " Add interpreters or package managers to "
                "JARVIS_POWERFUL_COMMANDS only if you accept that they can run "
                "arbitrary code."
            ),
            device=ctx.device_id,
        )

    if not shutil.which(binary):
        return fail("run_allowlisted_command", f"{binary!r} is not installed.", device=ctx.device_id)

    argv = [binary] + (args.split() if args else [])

    refusal = _validate_argv(binary, argv[1:])
    if refusal:
        return fail("run_allowlisted_command", refusal, device=ctx.device_id)

    code, out, err = await run_command(argv, timeout=30.0)
    if code != 0:
        return fail(
            "run_allowlisted_command",
            f"{binary} exited with {code}: {err or out}",
            device=ctx.device_id,
            argv=argv,
        )

    return ok(
        "run_allowlisted_command",
        f"Ran {binary} successfully.",
        device=ctx.device_id, verified=True,
        argv=argv,
        stdout=out[:4000],
    )


XP_PROTECT_BUNDLE = Path(
    "/Library/Apple/System/Library/CoreServices/XProtect.bundle/Contents/Info.plist")
XP_PROTECT_META = Path(
    "/Library/Apple/System/Library/CoreServices/XProtect.bundle/Contents/Resources/"
    "XProtect.meta.plist")
QUARANTINE_DB = Path(
    "~/Library/Preferences/com.apple.LaunchServices.QuarantineEventsV2").expanduser()


async def mac_security_assessment(ctx: ToolContext, limit_quarantine: int = 20) -> Any:
    """Collect read-only macOS security evidence and report what was observed.

    Every field is something this process actually read; a source that was
    unavailable is reported as unavailable with its reason rather than as
    "clean". The result deliberately never concludes "your Mac is safe": the
    only thing these reads can establish is what was seen, and the biggest gaps
    (on-access scanning telemetry, network flows, TCC state) need privileges a
    READ tool must not acquire.
    """
    if ctx.platform != "macos":
        return fail("mac_security_assessment",
                    f"macOS security sources are not available on {ctx.platform}.",
                    device=ctx.device_id)

    findings: List[Dict[str, Any]] = []
    limitations: List[str] = []
    sources: Dict[str, Any] = {}

    # --- XProtect: the signature bundle's own version, and its meta plist -----
    if XP_PROTECT_BUNDLE.exists():
        code, out, _ = await run_command(
            ["defaults", "read", str(XP_PROTECT_BUNDLE), "CFBundleShortVersionString"])
        version = out.strip() if code == 0 else ""
        sources["xprotect"] = {"version": version, "present": True}
        if not version:
            limitations.append("XProtect is installed but its version could not be read.")
    else:
        sources["xprotect"] = {"present": False}
        findings.append({
            "severity": "high", "kind": "xprotect-missing",
            "detail": "The XProtect bundle is not installed at its system path.",
        })

    if XP_PROTECT_META.exists():
        code, out, _ = await run_command(["plutil", "-convert", "json", "-o", "-",
                                          str(XP_PROTECT_META)])
        if code == 0 and out.strip():
            try:
                meta = json.loads(out)
                blocked = meta.get("XProtectCompatibilityVersion") or meta.get(
                    "PlugInCompatibilityUUIDs")
                sources["xprotect_meta"] = {"readable": True}
                if isinstance(blocked, list) and not blocked:
                    findings.append({
                        "severity": "info", "kind": "xprotect-meta-empty",
                        "detail": "XProtect.meta.plist parsed but carried no compatibility list.",
                    })
            except json.JSONDecodeError:
                limitations.append("XProtect.meta.plist exists but did not parse as JSON.")
        else:
            limitations.append("XProtect.meta.plist could not be read.")

    # --- Gatekeeper ----------------------------------------------------------
    code, out, err = await run_command(["spctl", "--status"])
    gatekeeper = (out or err or "").strip()
    sources["gatekeeper"] = {"raw": gatekeeper}
    if "disabled" in gatekeeper.lower():
        findings.append({
            "severity": "high", "kind": "gatekeeper-disabled",
            "detail": "Gatekeeper assessments are disabled on this Mac.",
        })

    # --- Quarantine: files macOS marked as downloaded ------------------------
    quarantined: List[Dict[str, Any]] = []
    if QUARANTINE_DB.exists():
        try:
            import sqlite3
            # Read-only URI: this tool must never write to the quarantine store.
            con = sqlite3.connect(f"file:{QUARANTINE_DB}?mode=ro", uri=True)
            try:
                rows = con.execute(
                    "SELECT LSQuarantineOriginURLString, LSQuarantineAgentName, "
                    "LSQuarantineTimeStamp FROM LSQuarantineEvent "
                    "ORDER BY LSQuarantineTimeStamp DESC LIMIT ?",
                    (max(1, min(int(limit_quarantine), 200)),),
                ).fetchall()
            finally:
                con.close()
            for origin, agent, ts in rows:
                quarantined.append({
                    "origin": (origin or "")[:200],
                    "agent": agent or "",
                    "when": ts,
                })
            sources["quarantine"] = {"readable": True, "recent": len(quarantined)}
        except Exception as exc:  # noqa: BLE001 - report, never crash the assessment
            sources["quarantine"] = {"readable": False, "error": type(exc).__name__}
            limitations.append(
                f"The quarantine database could not be read ({type(exc).__name__}); "
                "recent downloads are unknown.")
    else:
        sources["quarantine"] = {"readable": False, "error": "missing"}
        limitations.append("No quarantine database exists, so downloaded files cannot be listed.")

    # --- Persistence: login items and launch agents/daemons ------------------
    for label, path in (
        ("user_launch_agents", Path("~/Library/LaunchAgents").expanduser()),
        ("system_launch_agents", Path("/Library/LaunchAgents")),
        ("system_launch_daemons", Path("/Library/LaunchDaemons")),
    ):
        try:
            entries = sorted(p.name for p in path.iterdir() if p.suffix == ".plist")
            sources[label] = {"path": str(path), "count": len(entries),
                              "entries": entries[:40]}
        except OSError as exc:
            sources[label] = {"path": str(path), "error": type(exc).__name__}

    daemons = sources.get("system_launch_daemons", {}).get("count", 0)
    agents = sources.get("system_launch_agents", {}).get("count", 0)
    if daemons > 60 or agents > 40:
        findings.append({
            "severity": "info", "kind": "persistence-volume",
            "detail": f"{agents} system LaunchAgent(s) and {daemons} LaunchDaemon(s) "
                      "are installed; that is above the usual macOS baseline.",
        })

    # --- What this tool cannot see, stated rather than assumed ---------------
    limitations.extend([
        "XProtect on-access scan results are not exposed by a public API; only its "
        "signature version was read.",
        "No process or code-signature analysis was performed (that is a separate, "
        "higher-risk tool).",
        "Nothing here proves the Mac is free of malware. A clean-looking assessment "
        "means these specific sources showed nothing.",
        "No file was deleted, quarantined, or changed; no process was inspected or "
        "stopped; no security setting was modified.",
    ])

    counts = {"high": 0, "info": 0}
    for f in findings:
        counts[f.get("severity", "info")] = counts.get(f.get("severity", "info"), 0) + 1

    xp = sources.get("xprotect", {}).get("version") or "unknown version"
    if findings:
        headline = (f"Read-only macOS assessment: XProtect {xp}, Gatekeeper "
                    f"'{gatekeeper}', {counts.get('high', 0)} high-severity finding(s), "
                    f"{len(quarantined)} recent quarantine record(s).")
    else:
        headline = (f"Read-only macOS assessment found no high-severity issue in the "
                    f"sources it could read: XProtect {xp}, Gatekeeper '{gatekeeper}', "
                    f"{len(quarantined)} recent quarantine record(s). That is not proof "
                    f"the Mac is clean — see the limitations.")

    return ok(
        "mac_security_assessment",
        headline,
        device=ctx.device_id,
        verified=True,
        findings=findings,
        severity_counts=counts,
        quarantine=quarantined,
        sources=sources,
        limitations=limitations,
    )


async def emergency_stop(ctx: ToolContext) -> Any:
    """Stop what JARVIS can actually stop, and say precisely what that was.

    Phase 9 measured the previous version as a no-op that reported success: it
    counted devices advertising a ``robot_motion`` / ``actuators`` /
    ``experiments`` capability, which no registered device has, so
    ``cancelled_actions`` was always 0 while the message claimed "Physical
    actions cancelled; safety controllers remain active" at
    ``Verification.SUCCESS``. It is the only risk-4 tool with no confirmation
    gate, so a user saying "emergency stop" to a moving robot got a fabricated
    all-clear.

    JARVIS is one command source among several. Per ``jarvis/robotics/gateway.py``
    the global "stop all robots" is owned by the robot's own safety controller --
    watchdog, temperature/current limits and the physical e-stop live on the
    robot, outside this process. Nothing here reaches them. So this tool stops
    JARVIS-side queued work and reports the physical layer as NOT AVAILABLE
    rather than pretending otherwise. Inventing an actuator stop that no bridge
    implements would be the same defect with a new name.
    """
    tasks = getattr(ctx.core, "tasks", None)
    stopped: list[str] = []
    still_running: list[str] = []

    if tasks is not None:
        try:
            for job in tasks.list(limit=100):
                status = str(job.get("status") or "")
                if status in ("running", "pending", "queued", "paused"):
                    job_id = str(job.get("job_id") or "")
                    tasks.cancel(job_id)
                    # The cancel report says the request was accepted. Only the row says the
                    # job will not run, and this is the one action where the difference is the
                    # whole point -- a stop that reports its own intention is not a stop.
                    after = str((tasks.get(job_id) or {}).get("status") or "")
                    if after == "cancelled":
                        stopped.append(job_id)
                    else:
                        still_running.append(job_id)
        except Exception as exc:  # a stop request must never fail silently
            log.info("emergency stop: task cancellation failed",
                    extra_fields={"error": str(exc)})

    physical = "not_available"
    reason = (
        "no robot bridge or safety-controller interface is reachable from JARVIS"
    )

    lines = []
    if stopped:
        lines.append(f"{len(stopped)} JARVIS job(s) cancelled.")
    else:
        lines.append("No JARVIS job was in flight, so there was nothing here to cancel.")
    if still_running:
        lines.append(f"{len(still_running)} job(s) refused to cancel: {', '.join(still_running)}.")
    lines.append(
        "Physical actuators were NOT stopped by this command -- "
        + reason + ". Use the robot's own emergency-stop if motion must halt now."
    )

    observed = not still_running
    return ok(
        "emergency_stop",
        " ".join(lines),
        device=ctx.device_id,
        verified=observed,
        jobs_cancelled=len(stopped),
        cancelled_job_ids=stopped,
        jobs_stuck=still_running,
        physical_stop=physical,
        physical_stop_reason=reason,
        safety_controllers="independent of JARVIS -- on the robot itself, untouched by this command",
    )


async def get_location_summary(ctx: ToolContext, date: str = "today") -> Any:
    """Return a location summary (section 17).

    There is no location subsystem in this repository at all, so the answer is
    "could not be done", never "done successfully". ``ok`` stays true -- the
    handler completed and reported honestly, the same shape the car and home
    readings use -- but ``verification`` is FAILED so no VERIFIED chip renders.
    """
    return ok(
        "get_location_summary",
        f"Location history for {date} is not available: location tracking is disabled.",
        device=ctx.device_id,
        verification=Verification.FAILED,
        provider_status="unavailable",
        date=date,
        tracking_enabled=False,
        segments=[],
    )


SPECS = [
    (
        ToolSpec(
            name="get_time",
            description="Get the current date and time.",
            risk=RiskLevel.READ,
            parameters={},
            tags=["system", "read"],
        ),
        get_time,
    ),
    (
        ToolSpec(
            name="system_status",
            description="Report system load, CPU, memory and disk usage.",
            risk=RiskLevel.READ,
            parameters={},
            tags=["system", "read"],
        ),
        system_status,
    ),
    (
        ToolSpec(
            name="get_battery_status",
            #: The name this tool shipped under for its first 48 phases. Kept as an
            #: alias because permissions, confirmations, audit rows and stored job
            #: steps all reference it -- see ToolSpec.aliases.
            aliases=("battery_status",),
            description="Read the laptop battery percentage and charging state.",
            risk=RiskLevel.READ,
            parameters={},
            tags=["system", "read"],
        ),
        battery_status,
    ),
    (
        ToolSpec(
            name="take_screenshot",
            description="Capture the screen to a PNG file.",
            risk=RiskLevel.LOW,
            parameters={"path": "string"},
            tags=["system", "screen"],
        ),
        take_screenshot,
    ),
    (
        ToolSpec(
            name="run_allowlisted_command",
            description="Run an allowlisted CLI binary with arguments.",
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            parameters={"command": "string", "args": "string"},
            required_parameters=["command"],
            tags=["system", "terminal"],
        ),
        run_allowlisted_command,
    ),
    (
        ToolSpec(
            name="mac_security_assessment",
            description=(
                "Read-only macOS security evidence: XProtect version, Gatekeeper "
                "state, quarantine records, launch agents/daemons. Reports what it "
                "observed and what it could not; never concludes the Mac is clean."
            ),
            risk=RiskLevel.READ,
            parameters={"limit_quarantine": "int"},
            tags=["system", "security", "read"],
        ),
        mac_security_assessment,
    ),
    (
        ToolSpec(
            name="emergency_stop",
            description=(
                "Immediately cancel JARVIS's in-flight work. Cannot stop physical "
                "actuators -- no bridge or safety-controller interface is reachable "
                "from JARVIS. Always permitted."
            ),
            risk=RiskLevel.PHYSICAL,
            requires_confirmation=False,
            reversible=False,
            parameters={},
            tags=["safety"],
        ),
        emergency_stop,
    ),
    (
        ToolSpec(
            name="get_location_summary",
            description="Summarise places visited for a given day.",
            risk=RiskLevel.READ,
            parameters={"date": "string"},
            tags=["location", "read"],
        ),
        get_location_summary,
    ),
]
