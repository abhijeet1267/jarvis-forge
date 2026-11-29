"""Vantage Doctor: one place that answers "does this actually work right now?".

The distinction that matters here, and the reason this is not just `/health`
restated: a component being **installed** is different from being
**operational**. A configured provider that cannot be reached, a microphone
macOS has never been asked about, and a desktop executor whose Accessibility
grant was invalidated by a rebuild all look fine to a config check and none of
them work. Every check below therefore reports what it actually observed, and
uses NOT_TESTED rather than PASS when it did not observe anything.

Statuses, deliberately not booleans:

    pass                a check ran and the capability works
    warning             works, but something is degraded or expiring
    fail                ran and the capability is broken
    not_tested          not run -- no evidence either way
    permission_required macOS has not granted something this needs
    blocked_external    cannot be determined from inside this process
    unsupported         this platform/configuration does not offer it

The reference project this concept was drawn from (audited 2026-11-29) runs 18
checks and does some of them well -- its key-store and clipboard checks do a real
round-trip rather than asking whether a library imported. That idea is adopted
here; its outcome-verification fail-open behaviour is not.
"""

from __future__ import annotations

import ipaddress
import os
import platform
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

#: Statuses, most severe first, for ordering a report.
STATUS_ORDER = ("fail", "permission_required", "blocked_external", "warning",
                "not_tested", "unsupported", "pass")

@dataclass
class Check:
    """One observation about one capability."""

    check_id: str
    section: str
    name: str
    status: str
    detail: str = ""
    #: What the person can do about it, when there is something.
    action: str = ""
    #: Whether re-running this check alone is meaningful.
    retestable: bool = True
    #: Machine-readable observations, for a report a person can read or paste.
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "check_id": self.check_id, "section": self.section,
            "name": self.name, "status": self.status, "detail": self.detail,
            "action": self.action, "retestable": self.retestable,
            "evidence": self.evidence,
        }

def _status_rank(status: str) -> int:
    try:
        return STATUS_ORDER.index(status)
    except ValueError:
        return len(STATUS_ORDER)

# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------

def check_system(settings: Any) -> List[Check]:
    checks: List[Check] = []
    checks.append(Check(
        "system.platform", "system", "Operating system",
        "pass", f"{platform.system()} {platform.release()} ({platform.machine()})",
        evidence={"python": sys.version.split()[0]},
    ))

    # Storage: a backend that cannot write its own database is broken, so this
    # is a real threshold rather than a curiosity.
    try:
        usage = shutil.disk_usage(os.path.expanduser("~"))
        free_gb = usage.free / (1024 ** 3)
        status = "pass" if free_gb >= 2 else ("warning" if free_gb >= 0.5 else "fail")
        checks.append(Check(
            "system.storage", "system", "Free storage", status,
            f"{free_gb:.1f} GB available",
            action="" if status == "pass" else "Free space before running missions that write files.",
            evidence={"free_gb": round(free_gb, 2), "total_gb": round(usage.total / 1024 ** 3, 1)},
        ))
    except OSError as exc:
        checks.append(Check("system.storage", "system", "Free storage",
                            "blocked_external", f"could not measure: {exc}"))

    # The profile directory is where every durable fact lives.
    profile = getattr(settings, "home", None)
    if profile:
        exists = os.path.isdir(str(profile))
        writable = exists and os.access(str(profile), os.W_OK)
        checks.append(Check(
            "system.profile", "system", "Profile directory",
            "pass" if writable else "fail",
            f"{profile} {'is writable' if writable else ('exists but is not writable' if exists else 'is missing')}",
            action="" if writable else "Check permissions on the profile directory.",
        ))
    return checks

def check_database() -> List[Check]:
    """Integrity of the actual SQLite file, not the library's availability."""
    try:
        from ..db.database import get_db
    except Exception as exc:  # noqa: BLE001
        return [Check("system.database", "system", "Database",
                      "fail", f"the database module did not import: {exc}")]
    try:
        db = get_db()
        rows = db.query("PRAGMA integrity_check")
        result = rows[0][0] if rows else "no result"
    except Exception as exc:  # noqa: BLE001
        return [Check("system.database", "system", "Database", "fail",
                      f"integrity check raised: {type(exc).__name__}: {exc}")]
    ok = str(result).lower() == "ok"
    return [Check("system.database", "system", "Database integrity",
                  "pass" if ok else "fail", f"PRAGMA integrity_check: {result}",
                  action="" if ok else "Restore from a verified backup before continuing.")]

# ---------------------------------------------------------------------------
# Desktop
# ---------------------------------------------------------------------------

def check_desktop() -> List[Check]:
    from ..desktop import executor

    checks: List[Check] = []
    path = executor.executor_path()
    if path is None:
        checks.append(Check(
            "desktop.executor", "desktop", "Desktop executor", "fail",
            "no executor binary was found",
            action="Build it with native/desktop_executor/build.sh",
        ))
        return checks

    # Ask the executor what macOS actually grants it. This is a real probe: it
    # reports the grants the running binary has, which a rebuild can silently
    # change because an ad-hoc signature includes the binary hash.
    try:
        perms = executor._run("permissions", timeout=10)  # noqa: SLF001 - the doctor's whole job
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("desktop.executor", "desktop", "Desktop executor", "fail",
                            f"{path} could not answer: {type(exc).__name__}: {exc}"))
        return checks

    status = str(perms.get("status") or "unknown")
    if status in ("failed", "permission_required"):
        checks.append(Check(
            "desktop.executor", "desktop", "Desktop executor", "permission_required",
            str(perms.get("reason") or "macOS refused the probe"),
            action="Grant Accessibility to the executor in System Settings → Privacy & Security.",
        ))
    else:
        checks.append(Check("desktop.executor", "desktop", "Desktop executor", "pass",
                            f"answered from {path.name}", evidence={"path": str(path)}))

    # Accessibility and screen recording are separate grants and one can be held
    # without the other, so they are reported separately.
    body = perms.get("result") if isinstance(perms.get("result"), dict) else perms
    for key, label in (("accessibility", "Accessibility"),
                       ("screen_capture", "Screen Recording"),
                       ("post_events", "Input Monitoring")):
        granted = None
        if isinstance(body, dict) and key in body:
            granted = bool(body.get(key))
        checks.append(Check(
            f"desktop.{key}", "desktop", label,
            "pass" if granted else ("permission_required" if granted is False else "not_tested"),
            "granted" if granted else ("not granted" if granted is False else "the probe did not report it"),
            action="" if granted else
                  f"Grant {label} to the executor in System Settings if you want desktop actions.",
            evidence={"raw": body.get(key) if isinstance(body, dict) else None},
        ))
    return checks

def check_screen_lock() -> List[Check]:
    """Whether the desktop is locked, because that changes what can be done.

    Reported as a state, not a fault: the focus guard is *supposed* to refuse
    while the screen is locked, and a person reading the Doctor should see why a
    desktop mission would decline.
    """
    try:
        import subprocess
        out = subprocess.run(
            ["/usr/bin/python3", "-c",
             "import Quartz;d=Quartz.CGSessionCopyCurrentDictionary();"
             "print(1 if (d or {}).get('CGSSessionScreenIsLocked') else 0)"],
            capture_output=True, text=True, timeout=5)
        locked = out.stdout.strip() == "1"
    except Exception:  # noqa: BLE001
        return [Check("desktop.screen_lock", "desktop", "Screen state",
                      "blocked_external", "could not read the session state")]
    return [Check("desktop.screen_lock", "desktop", "Screen state",
                  "warning" if locked else "pass",
                  "locked — desktop actions will be refused" if locked
                  else "unlocked",
                  action="Unlock the Mac to run desktop missions." if locked else "")]

# ---------------------------------------------------------------------------
# Voice
# ---------------------------------------------------------------------------

def check_voice(settings: Any) -> List[Check]:
    """Microphone consent and speech recognition, reported as separate facts.

    Consent, device presence and a usable recogniser are three different things
    that are easy to collapse into one green tick. `microphone_state` already
    keeps them apart, so the Doctor reads it rather than re-deriving it.
    """
    checks: List[Check] = []
    try:
        from ..voice.audio import microphone_state
    except Exception as exc:  # noqa: BLE001
        return [Check("voice.capture", "voice", "Audio capture", "fail",
                      f"the audio module did not import: {exc}")]

    # Afford the probe a real wait.
    #
    # The first-ever run of the consent helper takes macOS ~8s to assess, and the
    # probe allows 45s for it. Asking with `wait=0` therefore returned "still
    # measuring" with an EMPTY device list, and reporting that as `fail` blamed
    # the microphone for the Doctor's own impatience -- measured 2026-11-29 on a
    # machine whose helper answers `{"permission":"authorized","devices":[...]}`
    # in well under a second once the probe has completed once. A check that has
    # not finished observing is NOT_TESTED, never FAIL.
    try:
        state = microphone_state(settings, wait=8.0)
    except Exception as exc:  # noqa: BLE001
        return [Check("voice.capture", "voice", "Audio capture", "blocked_external",
                      f"the probe raised: {type(exc).__name__}: {exc}")]

    still_measuring = state.get("state") == "measuring"

    # The device list is what the probe actually saw, not what the OS advertises.
    devices = state.get("devices") or []
    if devices:
        dev_status, dev_detail = "pass", f"{len(devices)} input device(s) visible"
    elif still_measuring:
        dev_status, dev_detail = "not_tested", "the consent probe has not finished yet"
    else:
        dev_status, dev_detail = "fail", "no input device is visible"
    checks.append(Check(
        "voice.devices", "voice", "Input devices", dev_status, dev_detail,
        action="" if dev_status == "pass" else
              ("Re-run the Doctor in a moment." if still_measuring
               else "Connect or enable an input device."),
        evidence={"devices": devices[:6]},
    ))

    permission = str(state.get("permission") or "unknown")
    granted = bool(state.get("granted"))
    st = state.get("state")
    if granted:
        status, detail = "pass", "microphone access granted"
    elif st == "measuring":
        status, detail = "not_tested", "the consent probe is still measuring"
    elif st == "unknown" or not state.get("known"):
        status, detail = "blocked_external", str(state.get("detail") or "consent state unknown")
    else:
        status, detail = "permission_required", (
            str(state.get("detail") or "") or f"microphone permission is {permission}")
    checks.append(Check(
        "voice.capture", "voice", "Microphone permission", status, detail,
        action="" if granted else
              "Open Vantage as the app (not from a terminal) and allow Microphone.",
        evidence={"permission": permission, "host": state.get("host")},
    ))

    # Recognition is a separate grant from hearing.
    try:
        from ..voice.stt import MacOSSpeechSTT
        stt = MacOSSpeechSTT(settings)
        usable = bool(stt.available())
        note = ""
        try:
            note = stt.runtime_note() or ""
        except Exception:  # noqa: BLE001
            pass
        if usable and not note:
            s_status, s_detail = "pass", "Apple's recogniser is usable"
        elif not usable:
            s_status, s_detail = "permission_required", note or "no speech backend is usable"
        else:
            s_status, s_detail = "warning", note
        checks.append(Check(
            "voice.stt", "voice", "Speech recognition", s_status, s_detail,
            action="" if s_status == "pass" else
                  "Apple's recogniser must run in the app's own process; a separate "
                  "helper is aborted by macOS regardless of how it is bundled.",
        ))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("voice.stt", "voice", "Speech recognition", "not_tested",
                            f"probe failed: {type(exc).__name__}"))
    return checks

# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

def credential_state(provider_id: str, api_key: str, base_url: str) -> str:
    """One of NO_KEY_REQUIRED / KEY_MISSING / KEY_CONFIGURED.

    A missing credential is only a problem when the endpoint would refuse an
    unauthenticated request. Two pieces of real evidence decide that, both
    already used by the call path:

    * the adapter's ``REQUIRES_KEY`` (``gateway.providers``) -- a keyless
      connector such as a local gateway declares ``False``;
    * the base URL's host -- loopback (or unspecified/bind-all) is this machine,
      where an OpenAI-compatible server (LM Studio, llama.cpp) conventionally
      runs with no key at all. A remote host is somebody else's server and
      requires one.

    ``provider_id`` is only consulted for its adapter flag; an unknown name is
    treated as key-requiring, the same safe default ``config`` uses.
    """
    if api_key:
        return "KEY_CONFIGURED"
    if not _provider_requires_key(provider_id):
        return "NO_KEY_REQUIRED"
    if _host_is_local(base_url):
        return "NO_KEY_REQUIRED"
    return "KEY_MISSING"

def _provider_requires_key(provider_id: str) -> bool:
    try:
        from ..gateway.providers import PROVIDERS
    except Exception:  # noqa: BLE001
        return True
    cls = PROVIDERS.get(str(provider_id or "").strip().lower())
    if cls is None:
        return True
    return bool(getattr(cls, "REQUIRES_KEY", True))

def _host_is_local(base_url: str) -> bool:
    """Whether the endpoint names this machine.

    An empty URL is not evidence of anything (it means "not resolved here"), so
    it is reported as not local rather than guessed into the keyless branch.
    """
    try:
        host = (urlparse(str(base_url or "")).hostname or "").strip().lower()
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback or host == "0.0.0.0"
    except ValueError:
        return False

def check_providers(settings: Any) -> List[Check]:
    """What is configured, and explicitly not whether it can currently answer.

    Configuration is cheap and local; calling a provider costs money and needs
    the network, so that stays a deliberate separate action. Reporting
    "configured" as "working" is the confusion this check exists to avoid.

    Credentials are read through ``gateway.selection.effective_key`` -- the same
    resolver the adapter and the chat gate use -- not just ``llm_api_key``, or a
    key saved in the AI Settings screen reads as missing here while the
    assistant is answering with it.
    """
    checks: List[Check] = []
    provider_id = str(getattr(settings, "ai_provider", "") or "")
    api_key = ""
    if settings is not None:
        try:
            from ..gateway.selection import effective_key
            api_key = str(effective_key(settings, provider_id) or "")
        except Exception:  # noqa: BLE001
            # The Keychain can be unavailable; the env/llm.env value still counts.
            api_key = str(getattr(settings, "llm_api_key", "") or "")
    base_url = ""
    if settings is not None:
        try:
            from ..gateway.selection import effective_base_url
            base_url = str(effective_base_url(settings, provider_id) or "")
        except Exception:  # noqa: BLE001
            base_url = str(getattr(settings, "llm_base_url", "") or "")

    if not provider_id:
        checks.append(Check(
            "models.provider", "models", "AI provider", "not_tested",
            "no provider is configured",
            action="Configure one in Settings → AI Providers for conversational "
                   "answers. Deterministic commands work without one.",
        ))
        return checks

    state = credential_state(provider_id, api_key, base_url)
    checks.append(Check(
        "models.provider", "models", "AI provider", "pass",
        f"configured: {provider_id}",
        evidence={"provider": provider_id,
                  # Never the value itself: the classification, and whether an
                  # endpoint is on this machine.
                  "credential_state": state,
                  "has_credentials": state == "KEY_CONFIGURED",
                  "local_endpoint": _host_is_local(base_url)},
    ))

    if state == "KEY_MISSING":
        checks.append(Check(
            "models.credentials", "models", "Provider credentials", "warning",
            f"{provider_id} is configured for a remote endpoint without a credential",
            action="Set the provider key in Settings → AI Providers. A local "
                   "endpoint on 127.0.0.1 does not need one.",
            evidence={"credential_state": state},
        ))
    elif state == "NO_KEY_REQUIRED":
        # A state, not a fault: this endpoint legitimately authenticates nobody.
        checks.append(Check(
            "models.credentials", "models", "Provider credentials", "pass",
            f"{provider_id} needs no credential"
            + (" (local endpoint)" if _host_is_local(base_url) else ""),
            evidence={"credential_state": state},
        ))
    else:
        checks.append(Check(
            "models.credentials", "models", "Provider credentials", "pass",
            "a credential is configured",
            evidence={"credential_state": state},
        ))
    return checks

# ---------------------------------------------------------------------------
# Devices
# ---------------------------------------------------------------------------

def check_devices() -> List[Check]:
    checks: List[Check] = []
    try:
        from ..companion.outbox import get_device_outbox
        from ..db.database import get_db
        db = get_db()
        rows = db.query("SELECT device_id, delivered_at, acknowledged_at FROM device_messages")
    except Exception as exc:  # noqa: BLE001
        return [Check("devices.outbox", "devices", "Device outbox", "blocked_external",
                      f"could not read the outbox: {type(exc).__name__}: {exc}")]
    pending = [r for r in rows if r["delivered_at"] is None]
    checks.append(Check(
        "devices.outbox", "devices", "Device outbox",
        "warning" if pending else "pass",
        f"{len(pending)} message(s) queued and not collected" if pending
        else "no messages waiting",
        action="A queued message that no device collects is stranded; open Devices to see it."
        if pending else "",
        evidence={"queued": len(pending)},
    ))
    return checks

# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------

_SECTIONS: Dict[str, List[Callable[..., List[Check]]]] = {
    "system": [check_system, check_database],
    "desktop": [check_desktop, check_screen_lock],
    "voice": [check_voice],
    "models": [check_providers],
    "devices": [check_devices],
}

def run_doctor(settings: Any, *, sections: Optional[List[str]] = None) -> Dict[str, Any]:
    """Run every check that applies, and report what was actually observed.

    `sections` narrows the run; a section that raises produces a FAIL entry for
    itself rather than aborting the whole report, because one broken probe is not
    a reason to answer nothing.
    """
    wanted = sections or list(_SECTIONS)
    results: List[Check] = []
    for name in wanted:
        for probe in _SECTIONS.get(name, []):
            try:
                produced = probe(settings) if _accepts_settings(probe) else probe()
                results.extend(produced)
            except Exception as exc:  # noqa: BLE001
                results.append(Check(f"{name}.error", name, f"{probe.__name__}",
                                     "fail", f"{type(exc).__name__}: {exc}"))
    results.sort(key=lambda c: (_status_rank(c.status), c.section, c.check_id))

    counts: Dict[str, int] = {}
    for c in results:
        counts[c.status] = counts.get(c.status, 0) + 1
    # Overall is the worst status present, because a report is a request to act.
    overall = next((s for s in STATUS_ORDER if counts.get(s)), "pass")
    return {
        "overall": overall,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "secs_since_epoch": int(datetime.now(timezone.utc).timestamp()),
        "counts": counts,
        "checks": [c.to_dict() for c in results],
    }

def _accepts_settings(probe: Callable[..., Any]) -> bool:
    try:
        return probe.__code__.co_argcount > 0
    except AttributeError:
        return False