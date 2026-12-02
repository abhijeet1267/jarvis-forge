"""Run the companion gateway as a managed sibling process of the backend.

The gateway is a *separate* process (own event loop, own TLS cert, own port
— see :mod:`jarvis.companion.gateway`) because it binds ``0.0.0.0`` and must
not take the main backend down with it. This module owns its lifecycle so
that "start the backend" reliably means "start the backend *and*, when LAN
mode is on, the gateway" and "stop the backend" reliably tears both down —
instead of the gateway being a forgotten ``uv run`` left holding port 8766.

Security notes:
- The readiness probe verifies the gateway's TLS certificate against the
  exact file we generated (``verify=<cert>``); it never disables verification.
- The child runs in its own process group; ``stop()`` signals the group so a
  uvicorn reload worker cannot outlive the request to quit.
- The child also watches the pid that spawned it and exits when that process is
  gone, so a backend killed without reaching its lifespan's ``finally`` cannot
  leave the gateway bound (see ``COMPANION_PARENT_ENV``).
- Certificate generation failures are fatal to *start* (a gateway without a
  valid cert would serve traffic it cannot authenticate), and are reported,
  not swallowed.
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import httpx

from ..config import Settings, get_settings
from ..process import guardian_gone
from .cert import CompanionCertError, ensure

log = logging.getLogger("jarvis.companion.server")

HEALTH_PATH = "/companion/health"
STARTUP_TIMEOUT_SECONDS = 15.0
_STOP_GRACE_SECONDS = 10.0

#: Environment variable the manager sets on the gateway child, naming the pid
#: that spawned it. The child exits when that process is gone, so a gateway
#: cannot outlive its backend even when the backend dies without reaching its
#: lifespan's ``finally`` (SIGKILL, a test harness tearing down, os._exit).
#:
#: The manager sets it explicitly rather than inheriting whatever a launcher
#: left in the environment: the gateway is a child of the *backend*, not of the
#: Mac app, and watching the wrong pid would either kill the gateway early or
#: never.
COMPANION_PARENT_ENV = "JARVIS_COMPANION_PARENT_PID"

#: How often the gateway child checks whether its parent is still alive.
#: One second: the requirement is a bounded grace period, and a tighter poll
#: buys nothing (the parent is already dead; the port just needs to be released).
PARENT_POLL_SECONDS = 1.0


def watch_parent(parent_pid: int, on_exit: Callable[[], None],
                 *, interval: float = PARENT_POLL_SECONDS) -> Optional[threading.Thread]:
    """Exit this process when ``parent_pid`` disappears. Returns the thread, or None.

    ``on_exit`` is called from a daemon thread after the parent is gone; it is
    expected to end the process immediately (the gateway's caller uses
    ``os._exit``), because there is no correct work left to do once the backend
    that owned this child is dead. Liveness is :func:`jarvis.process.guardian_gone`,
    which checks reparenting first: the kernel reparents us to launchd the
    moment the parent dies, so a pid that has been recycled by another process
    cannot pass for the original.

    ``parent_pid <= 1`` disarms the watchdog: a gateway started deliberately
    detached (or from a shell that has already exited) has no parent whose
    lifetime could bound it.
    """
    if parent_pid <= 1:
        return None

    def watch() -> None:
        while True:
            if guardian_gone(parent_pid):
                on_exit()
                return
            time.sleep(interval)

    thread = threading.Thread(target=watch, name="companion-parent-watchdog",
                              daemon=True)
    thread.start()
    return thread


def watch_parent_from_env(on_exit: Callable[[], None],
                          *, interval: float = PARENT_POLL_SECONDS) -> Optional[threading.Thread]:
    """Arm :func:`watch_parent` from the pid the manager recorded. None when unset.

    Only :meth:`CompanionServer.start` sets :data:`COMPANION_PARENT_ENV`, so an
    in-process or deliberately detached gateway is not armed -- and tests that
    build the app with ``TestClient`` never acquire a watchdog tied to pytest's
    own parent.
    """
    raw = os.environ.get(COMPANION_PARENT_ENV, "").strip()
    if not raw.isdigit():
        return None
    return watch_parent(int(raw), on_exit, interval=interval)


def _verified_context(cert: Path) -> ssl.SSLContext:
    """A client TLS context that verifies the chain against *our own* cert.

    The gateway's certificate is self-signed and its subject is the laptop's
    host name, not the address a client dials — so a naive ``verify=cert``
    (which also checks the host) refuses a perfectly legitimate connection.
    The correct check for a self-signed LAN endpoint is chain verification
    against the exact certificate we generated: a MITM presenting any
    *other* certificate still fails, but the host name is not required to
    match. The Android client performs the equivalent fingerprint pin
    (roadmap R1.4); this is the same guarantee, expressed as a CA check.
    Verification is never disabled — ``CERT_REQUIRED`` stays on.
    """
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(str(cert))
    return ctx


@dataclass
class GatewayStatus:
    running: bool
    port: int
    detail: str = ""

    def as_dict(self) -> dict:
        return {"running": self.running, "port": self.port, "detail": self.detail}


@dataclass
class CompanionServer:
    """Manages one gateway subprocess. Safe to construct more than once; the
    module-level :func:`get_companion_server` hands out a single instance so
    the backend lifespan and the API route agree on one child."""

    settings: Optional[Settings] = None
    _proc: Optional[subprocess.Popen] = field(default=None, repr=False, compare=False)
    _gw_log: Optional[Path] = field(default=None, repr=False, compare=False)
    _last_error: str = ""

    def _s(self) -> Settings:
        return self.settings or get_settings()

    @property
    def port(self) -> int:
        return self._s().companion_port

    def _port_in_use(self) -> bool:
        """Whether something already listens on the gateway port.

        Probed on the loopback address the gateway itself binds; a foreign
        listener there (another Mac's backend, a leaked test child) is enough
        to make the spawn fail, so the check is deliberately conservative.
        """
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", self.port))
            return False
        except OSError:
            return True
        finally:
            probe.close()

    def start(self) -> GatewayStatus:
        """Start the gateway if LAN mode is on and it is not already running.

        Returns the current status; never raises. A failed start is reported
        in ``status.detail`` so the caller can surface it instead of pretending.
        """
        s = self._s()
        # The gateway runs whether or not LAN mode is on. LAN mode decides only
        # how *widely* it binds. This is what lets an emulator or a USB device
        # pair over a loopback transport (adb reverse) without the Mac opening
        # its backend -- or this gateway -- to the local network. Before this,
        # "LAN mode off" meant "no companion at all", so the only way to pair a
        # phone was to widen the binding to 0.0.0.0.
        if self._alive():
            return self.status()

        # A port held by another process is the one failure a retry can only
        # repeat. Report it at once, with the real bind reason, instead of
        # spawning a child that dies on bind and waiting out the full startup
        # window for a "no healthy response" that hides why.
        if self._port_in_use():
            self._last_error = (f"port {self.port} is already in use by another "
                                "process; the gateway was not started")
            log.error("companion gateway not started: %s", self._last_error)
            return GatewayStatus(False, self.port, self._last_error)

        try:
            cert_fp = ensure(s)
        except CompanionCertError as exc:
            self._last_error = f"certificate generation failed: {exc}"
            log.error("companion gateway not started: %s", self._last_error)
            return GatewayStatus(False, self.port, self._last_error)

        cert = Path(s.home) / "companion" / "companion.crt"
        key = Path(s.home) / "companion" / "companion.key"
        # Tell the child which pid spawned it, so it can end itself when that
        # process is gone. ``stop()`` remains the clean path; this is the
        # backstop for every exit that does not reach it (SIGKILL, a crashed
        # harness, os._exit), which is how a gateway outlived its backend and
        # kept the port bound with a certificate from a deleted test home.
        #
        # Set explicitly, never inherited: the gateway is this process's child,
        # so watching a launcher's pid from this environment would be wrong.
        child_env = dict(os.environ)
        child_env[COMPANION_PARENT_ENV] = str(os.getpid())
        # stderr -> a log file, not a pipe: a pipe fills at 64KB and would block a
        # chatty child; a file we can tail on failure never does.
        gw_log = Path(s.home) / "companion" / "gateway.log"
        log_fh = open(gw_log, "ab", buffering=0)
        cmd = [
            sys.executable, "-m", "uvicorn",
            "jarvis.companion.gateway:build_companion_app", "--factory",
            # Loopback unless the owner explicitly turned LAN mode on. A
            # loopback bind is reachable from the Android emulator through
            # `adb reverse tcp:<port> tcp:<port>`, and from a USB device the
            # same way, because both make the port appear on the device's own
            # 127.0.0.1 -- so no network exposure is needed to pair.
            "--host", ("0.0.0.0" if s.lan_mode else "127.0.0.1"),
            "--port", str(self.port),
            "--ssl-keyfile", str(key),
            "--ssl-certfile", str(cert),
            "--log-level", "info",
        ]
        # The gateway is package code, so any cwd works; use the jarvis package's
        # repo root so relative paths (if ever added) resolve predictably.
        repo_root = Path(__file__).resolve().parent.parent.parent
        try:
            self._proc = subprocess.Popen(
                cmd, cwd=str(repo_root),
                stdout=subprocess.DEVNULL, stderr=log_fh,
                env=child_env,
                start_new_session=True,
            )
        except OSError as exc:
            self._proc = None
            log_fh.close()
            self._last_error = f"spawn failed: {exc}"
            log.error("companion gateway not started: %s", self._last_error)
            return GatewayStatus(False, self.port, self._last_error)
        self._gw_log = gw_log

        # Readiness: verify the TLS chain against the exact certificate we
        # generated (a MITM presenting a different cert still fails). The host
        # name is not required to match a self-signed LAN endpoint — see
        # :func:`_verified_context` for why that is the correct check here.
        try:
            client = httpx.Client(verify=_verified_context(cert), timeout=2.0)
        except ssl.SSLError as exc:
            self.stop()
            self._last_error = f"could not build TLS client context: {exc}"
            log.error("companion gateway not started: %s", self._last_error)
            return GatewayStatus(False, self.port, self._last_error)
        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        url = f"https://127.0.0.1:{self.port}{HEALTH_PATH}"
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                tail = self._drain_stderr()
                self._last_error = f"process exited early (rc={self._proc.returncode}): {tail[-400:]}"
                self._proc = None
                log.error("companion gateway %s", self._last_error)
                return GatewayStatus(False, self.port, self._last_error)
            try:
                if client.get(url).status_code == 200:
                    return GatewayStatus(True, self.port, f"cert-fp {cert_fp[:16]}")
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        self.stop()
        self._last_error = f"no healthy response within {STARTUP_TIMEOUT_SECONDS:.0f}s"
        log.error("companion gateway: %s", self._last_error)
        return GatewayStatus(False, self.port, self._last_error)

    def stop(self) -> None:
        """Terminate the gateway (process group) and wait, escalating to SIGKILL."""
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            proc.terminate()
        try:
            proc.wait(timeout=_STOP_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                log.error("companion gateway did not exit after SIGKILL")

    def status(self) -> GatewayStatus:
        if self._alive():
            return GatewayStatus(True, self.port, "running")
        # Off: say *why*, so a "running: false" the panel shows is never a
        # mystery. LAN off is the common, intentional case.
        if not self._s().lan_mode:
            return GatewayStatus(False, self.port, "LAN mode is off")
        return GatewayStatus(False, self.port, self._last_error or "not started")

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _drain_stderr(self) -> str:
        # The child's stderr is a log file; read its tail on failure. A diagnostic
        # read must never raise or block.
        path = self._gw_log
        if not path or not path.exists():
            return ""
        try:
            data = path.read_bytes()
            return data[-1000:].decode("utf-8", "replace")
        except OSError:
            return ""


_server: Optional[CompanionServer] = None


def get_companion_server(settings: Optional[Settings] = None) -> CompanionServer:
    """The single gateway manager shared by the backend's lifespan and API.

    The instance is reused even when the caller passes a *different* ``Settings``
    object that means the same thing. The lifespan and the API routes each call
    this with their own ``get_settings()`` result, and every call to
    ``get_settings()``/``model_copy()`` produces a fresh object — so comparing by
    identity (``is not``) replaced the manager on every call, and the manager
    that had actually spawned the gateway was dropped without being stopped.
    That is how a gateway child survived its backend: the child kept
    ``0.0.0.0:8766`` bound with a certificate from a since-deleted test home,
    long after the process that started it was gone.

    A manager that already has a running child is therefore never replaced —
    only stopped explicitly (by ``stop()``), which is the only path that
    terminates the child.
    """
    global _server
    if _server is None:
        _server = CompanionServer(settings=settings)
    elif settings is not None and _server.settings is None:
        # The manager was created without settings (so it resolves them lazily);
        # pin them now so both callers agree on one configuration.
        _server.settings = settings
    return _server
