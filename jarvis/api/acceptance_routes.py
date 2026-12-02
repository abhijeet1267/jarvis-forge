"""Owner Acceptance Center: one checklist built from real probes.

The owner is repeatedly told that "something" must be granted or approved. This
route exists so that sentence becomes a precise, observed list instead of a
vague blocker: for each thing the owner must verify or grant it reports what the
backend *actually observed right now* -- and, when it could not observe, says so
explicitly instead of assuming the happy path.

Every item is ``{"id", "label", "status", "detail", "owner_action"}`` and every
``status`` is one of:

* ``ok``               -- the probe observed the thing working.
* ``action_required``  -- the owner must grant or approve something.
* ``blocked_external`` -- something outside Vantage (missing binary, absent app,
                          a GUI-only grant) prevents an answer or the action.
* ``unknown``          -- the probe could not determine the state. Never a
                          disguised "ok": an unmeasured permission is not a
                          granted one.

The probes are deliberately bounded and non-invasive:

* Permissions come from the existing detectors (``jarvis.voice.audio``,
  ``jarvis.voice.stt``, the desktop executor). A GUI-only grant this process
  cannot see is reported ``unknown``/``blocked_external``, never "granted".
* AI Studio and ActionMesh come from loopback discovery only. No credential is
  read or sent: the discovery scan sends no ``Authorization`` header at all, and
  the ActionMesh discovery client is constructed with an empty credential.
* The candidate digest is read from the frozen release manifest on disk when one
  exists; the running revision comes from the live process identity.
* No probe blocks for long: every network probe has a short budget and the
  route runs off the event loop.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends

#: Ports the AI Studio scan looks at. Kept short on purpose: the acceptance page
#: is a status view, not a network sweep. 17801 is the observed StudioAPI port,
#: 1234 is LM Studio's default (so an "AI Studio" claim is checked against what
#: the fingerprint actually says, not the port number).
_AI_STUDIO_PORTS = (17801, 1234)

#: Ports an ActionMesh instance has been observed to listen on locally.
_ACTIONMESH_PORTS = (57121, 49429)

#: The frozen release manifest written by scripts/write_release_manifest.sh.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_RELEASE_MANIFEST = (_REPO_ROOT / "build" / "artifacts" / "release-candidate"
                     / "RELEASE_MANIFEST.json")

_OK = "ok"
_ACTION = "action_required"
_BLOCKED = "blocked_external"
_UNKNOWN = "unknown"

_VALID_STATUSES = frozenset({_OK, _ACTION, _BLOCKED, _UNKNOWN})


def _item(item_id: str, label: str, status: str, detail: str,
          owner_action: str = "") -> Dict[str, str]:
    """One checklist row. Refuses to emit an unknown status silently."""
    if status not in _VALID_STATUSES:  # pragma: no cover - programmer error
        raise ValueError(f"invalid acceptance status {status!r}")
    return {
        "id": item_id,
        "label": label,
        "status": status,
        "detail": detail,
        "owner_action": owner_action,
    }


# ---------------------------------------------------------------------------
# Default probes -- the real observations
# ---------------------------------------------------------------------------

class DefaultProbes:
    """The real probes. Each method returns an observation, never a claim."""

    def identity(self) -> Dict[str, Any]:
        """The live process identity, with the serving profile folded in.

        ``identity()`` itself carries no profile; ``/health/identity`` adds it
        from settings (collapsed to ``~`` so no user name travels). Mirror that
        here so the checklist reports revision, profile and runtime_mode
        together, the three facts that tell a stale backend from a current one.
        """
        from pathlib import Path

        from ..config import get_settings
        from ..runtime.identity import identity

        ident = identity()
        home = str(get_settings().home)
        user_home = str(Path.home())
        if user_home != "/" and (home == user_home or home.startswith(user_home + "/")):
            home = "~" + home[len(user_home):]
        ident["profile"] = home
        return ident

    def microphone(self) -> Dict[str, Any]:
        """The existing microphone consent detector, non-blocking.

        ``wait=0`` means the probe never waits: a first measurement in progress
        reads as ``measuring`` and the centre reports ``unknown`` for it, which
        is honest -- the grant has not been observed yet.
        """
        from ..config import get_settings
        from ..voice.audio import microphone_state

        return microphone_state(get_settings(), wait=0.0)

    def speech(self) -> Dict[str, Any]:
        """Whether Apple's recogniser is usable from this process.

        ``available()`` reports the helper can be built and is not marked
        TCC-blocked; it is *not* proof the OS granted Speech Recognition. The
        runtime note, when one exists, records the real TCC refusal.
        """
        from ..config import get_settings
        from ..voice.stt import MacOSSpeechSTT

        backend = MacOSSpeechSTT(get_settings())
        note = ""
        try:
            note = backend.runtime_note() or ""
        except Exception:  # noqa: BLE001 - a status probe never fails the page
            note = ""
        return {"available": bool(backend.available()), "note": note}

    def desktop_permissions(self) -> Dict[str, Any]:
        """Accessibility / Screen Recording / Input Monitoring, from macOS."""
        from ..desktop import executor

        return executor.permissions()

    def local_services(self) -> List[Dict[str, Any]]:
        """Loopback discovery of local model services. No credential is sent."""
        from ..interop.service_discovery import discover_local_services

        return discover_local_services(ports=_AI_STUDIO_PORTS, timeout=0.25)

    def actionmesh(self) -> Dict[str, Any]:
        """Probe ActionMesh over loopback with **no** credential.

        Returns the first definitive discovery state seen. An empty credential is
        passed on purpose: this is a reachability/auth-required probe, not an
        authenticated call, so nothing secret is read or transmitted.
        """
        from ..interop.actionmesh import ActionMeshClient

        last = None
        for port in _ACTIONMESH_PORTS:
            client = ActionMeshClient(base_url=f"http://127.0.0.1:{port}",
                                      budget=0.75)
            discovery = client.discover()
            last = discovery
            state = str(getattr(discovery.state, "value", discovery.state))
            if state != "unreachable":
                return {"observed": True, "state": state,
                        "detail": discovery.detail}
        return {"observed": False,
                "state": str(getattr(last.state, "value", "unreachable")) if last else "unreachable",
                "detail": getattr(last, "detail", "") if last else ""}

    def migration(self) -> Dict[str, Any]:
        """The runtime profile this process resolved, and the live-profile home."""
        from ..config import get_settings
        from ..runtime.profiles import production_home, resolve_profile

        return {
            "runtime_mode": resolve_profile(),
            "home": str(get_settings().home),
            "production_home": str(production_home()),
        }

    def release_manifest(self) -> Optional[Dict[str, Any]]:
        """The frozen candidate manifest, or ``None`` when no candidate exists."""
        try:
            return json.loads(_RELEASE_MANIFEST.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


#: The module-level default, resolved per request so tests can inject fakes.
_default_probes: Any = DefaultProbes()


def _safe(call: Callable[[], Any]) -> Any:
    """Run a probe; any failure becomes ``None`` (reported as unknown)."""
    try:
        return call()
    except Exception:  # noqa: BLE001 - one broken probe never takes the page down
        return None


# ---------------------------------------------------------------------------
# Item construction -- the status rules
# ---------------------------------------------------------------------------

def _backend_identity(identity: Dict[str, Any]) -> Dict[str, str]:
    revision = identity.get("revision") or "unknown"
    mode = identity.get("runtime_mode") or "unknown"
    profile = identity.get("profile") or "unknown"
    serving = bool(identity.get("instance_id")) and bool(
        identity.get("revision") or identity.get("app_version"))
    if serving:
        return _item(
            "native_backend", "Native app backend identity", _OK,
            f"serving revision {revision} ({mode}), profile {profile}",
        )
    return _item(
        "native_backend", "Native app backend identity", _UNKNOWN,
        "the process could not report its own identity",
        "Restart the backend and re-check.",
    )


def _microphone(state: Optional[Dict[str, Any]]) -> Dict[str, str]:
    if not state:
        return _item("microphone", "Microphone permission", _UNKNOWN,
                     "the microphone consent probe did not answer",
                     "Open Vantage as the app, then re-check.")
    permission = str(state.get("permission") or "unknown")
    st = str(state.get("state") or "unknown")
    host = str(state.get("host") or "")
    if state.get("granted") or st == "granted":
        return _item("microphone", "Microphone permission", _OK,
                     f"granted (measured for {host})" if host else "granted")
    if st == "measuring":
        return _item("microphone", "Microphone permission", _UNKNOWN,
                     "the consent probe is still measuring",
                     "Re-check in a moment.")
    if not state.get("known") or st == "unknown":
        return _item("microphone", "Microphone permission", _BLOCKED,
                     str(state.get("detail") or "consent state unknown"),
                     "Open Vantage as the app (not from a terminal) so macOS can "
                     "attribute the request to it.")
    # A known, non-granted permission: denied, restricted, not determined.
    label = f"{permission}" if permission != "unknown" else "not granted"
    return _item("microphone", "Microphone permission", _ACTION,
                 f"measured permission: {label}",
                 "Allow Microphone for Vantage in System Settings → Privacy & Security.")


def _speech(state: Optional[Dict[str, Any]]) -> Dict[str, str]:
    if not state:
        return _item("speech_recognition", "Speech recognition permission", _UNKNOWN,
                     "the speech backend probe did not answer",
                     "Re-check after launching Vantage as the app.")
    note = str(state.get("note") or "")
    if note:
        return _item("speech_recognition", "Speech recognition permission", _ACTION,
                     note,
                     "Open Vantage as the app and allow Speech Recognition, then re-check.")
    if state.get("available"):
        return _item("speech_recognition", "Speech recognition permission", _OK,
                     "Apple's recogniser helper is present and not TCC-blocked",
                     "")
    return _item("speech_recognition", "Speech recognition permission", _BLOCKED,
                 "the macOS speech helper cannot be built in this process",
                 "Build/launch Vantage as the signed app, or configure another "
                 "STT backend (JARVIS_STT_BACKEND).")


def _desktop_grant(perms: Optional[Dict[str, Any]], key: str, item_id: str,
                   label: str) -> Dict[str, str]:
    if not perms:
        return _item(item_id, label, _UNKNOWN,
                     "the desktop executor probe did not answer",
                     "Build the executor with native/desktop_executor/build.sh, then re-check.")
    status = str(perms.get("status") or "unknown")
    body = perms.get("result") if isinstance(perms.get("result"), dict) else perms
    granted = body.get(key) if isinstance(body, dict) else None
    if status in ("failed", "permission_required") or granted is None:
        reason = str(perms.get("reason") or "the probe did not report this grant")
        return _item(item_id, label, _BLOCKED, reason,
                     f"Grant {label} to the executor in System Settings → Privacy & Security.")
    if bool(granted):
        return _item(item_id, label, _OK, "granted")
    return _item(item_id, label, _ACTION, "not granted",
                 f"Grant {label} to the executor in System Settings → Privacy & Security.")


def _ai_studio(services: Optional[List[Dict[str, Any]]]) -> Dict[str, str]:
    if services is None:
        return _item("ai_studio", "AI Studio connection", _UNKNOWN,
                     "loopback discovery did not complete",
                     "Re-check; no credential is ever sent by this probe.")
    for record in services:
        if record.get("kind") == "ai_studio" and record.get("alive"):
            return _item("ai_studio", "AI Studio connection", _OK,
                         f"identified on 127.0.0.1:{record.get('port')}: "
                         f"{record.get('evidence')}")
    alive = [str(r.get("kind")) for r in services if r.get("alive")]
    detail = ("no AI Studio (StudioAPI) fingerprint on the loopback ports; "
              + (f"observed: {', '.join(alive)}" if alive else "no local service answered"))
    return _item("ai_studio", "AI Studio connection", _BLOCKED, detail,
                 "Start AI Studio locally if you want the connection; Vantage runs without it.")


def _actionmesh(state: Optional[Dict[str, Any]]) -> Dict[str, str]:
    if not state:
        return _item("actionmesh", "ActionMesh connection", _UNKNOWN,
                     "the ActionMesh discovery probe did not answer",
                     "Re-check; the probe sends no credential.")
    observed_state = str(state.get("state") or "unreachable")
    detail = str(state.get("detail") or "")
    if observed_state == "available":
        return _item("actionmesh", "ActionMesh connection", _OK,
                     f"reachable and discovery accepted: {detail}")
    if observed_state == "rejected":
        return _item("actionmesh", "ActionMesh connection", _ACTION,
                     f"reachable but requires a scoped credential: {detail}",
                     "Supply a scoped ActionMesh credential in settings; this probe "
                     "never authenticates.")
    if observed_state == "version_mismatch":
        return _item("actionmesh", "ActionMesh connection", _ACTION,
                     f"contract version mismatch: {detail}",
                     "Align the ActionMesh contract version.")
    if state.get("observed") and observed_state != "unreachable":
        return _item("actionmesh", "ActionMesh connection", _UNKNOWN,
                     f"state {observed_state}: {detail}",
                     "Re-check.")
    return _item("actionmesh", "ActionMesh connection", _BLOCKED,
                 "no ActionMesh instance observed on the loopback ports",
                 "Start ActionMesh if you want trusted-device execution; Vantage runs without it.")


def _candidate(manifest: Optional[Dict[str, Any]],
               identity: Dict[str, Any]) -> Dict[str, str]:
    revision = identity.get("revision") or "unknown"
    if manifest:
        artifact = manifest.get("artifact") if isinstance(manifest, dict) else None
        digest = str((artifact or {}).get("sha256") or "unknown")
        source = str(manifest.get("source_revision") or "unknown")
        # Report the binary's ACTUAL availability, not just the record. A record
        # with no binary on disk is a manifest, not a shippable candidate (the
        # campaign-7 lesson: five records, three binaries). Re-hash if present.
        rel = str((artifact or {}).get("path") or "")
        present, hash_state = "no artifact path recorded", "unknown"
        if rel:
            dmg = (_REPO_ROOT / rel) if not Path(rel).is_absolute() else Path(rel)
            if not dmg.is_file():
                present = f"recorded artifact not on disk ({rel})"
            else:
                import hashlib
                try:
                    actual = hashlib.sha256(dmg.read_bytes()).hexdigest()
                    if digest != "unknown" and actual != digest:
                        present = f"artifact on disk HASHES {actual[:16]}… — does not match"
                    else:
                        present = f"artifact on disk ({dmg.stat().st_size} bytes)"
                    hash_state = "verified" if actual == digest else "MISMATCH"
                except OSError as exc:
                    present = f"artifact unreadable ({type(exc).__name__})"
        return _item(
            "candidate", "Release candidate", _ACTION,
            f"candidate built from {source}; artifact sha256 {digest}; {present}",
            f"Approve install of digest {digest} (revision {source}).",
        )
    return _item(
        "candidate", "Release candidate", _UNKNOWN,
        f"no frozen candidate manifest recorded; running revision is {revision}",
        "Record a candidate with scripts/write_release_manifest.sh, then approve "
        "its digest here.",
    )


def _migration(state: Optional[Dict[str, Any]]) -> Dict[str, str]:
    if not state:
        return _item("migration_copy", "Migration-copy authorization", _UNKNOWN,
                     "the runtime profile could not be resolved",
                     "Re-check.")
    mode = str(state.get("runtime_mode") or "unknown")
    home = str(state.get("home") or "unknown")
    if mode == "migration":
        return _item(
            "migration_copy", "Migration-copy authorization", _ACTION,
            f"a migration process is running against {home}; copying the live "
            "profile requires explicit owner authorization",
            "Confirm the migration copy explicitly; nothing is copied automatically.",
        )
    if mode == "production":
        return _item(
            "migration_copy", "Migration-copy authorization", _OK,
            "the installed app is serving its own profile; no migration copy is pending",
        )
    return _item(
        "migration_copy", "Migration-copy authorization", _OK,
        f"this {mode} process is not permitted to touch the live profile, so no "
        "migration copy is possible from it",
    )


def build_report(probes: Any) -> Dict[str, Any]:
    """Gather every probe once and build the checklist.

    The probes are only read here; this function performs no I/O of its own, so
    a test can hand it a fake object and receive a deterministic report.
    """
    identity = _safe(probes.identity) or {}
    microphone = _safe(probes.microphone)
    speech = _safe(probes.speech)
    desktop = _safe(probes.desktop_permissions)
    services = _safe(probes.local_services)
    actionmesh = _safe(probes.actionmesh)
    migration = _safe(probes.migration)
    manifest = _safe(probes.release_manifest)

    items: List[Dict[str, str]] = [
        _backend_identity(identity if isinstance(identity, dict) else {}),
        _microphone(microphone if isinstance(microphone, dict) else None),
        _speech(speech if isinstance(speech, dict) else None),
        _desktop_grant(desktop if isinstance(desktop, dict) else None,
                       "accessibility", "accessibility", "Accessibility"),
        _desktop_grant(desktop if isinstance(desktop, dict) else None,
                       "screen_capture", "screen_recording", "Screen Recording"),
        _ai_studio(services if isinstance(services, list) else None),
        _actionmesh(actionmesh if isinstance(actionmesh, dict) else None),
        _candidate(manifest if isinstance(manifest, dict) else None,
                   identity if isinstance(identity, dict) else {}),
        _migration(migration if isinstance(migration, dict) else None),
    ]

    counts = {status: 0 for status in (_OK, _ACTION, _BLOCKED, _UNKNOWN)}
    for item in items:
        counts[item["status"]] += 1
    return {
        "schema": "vantage-acceptance-center/1",
        "items": items,
        "counts": counts,
        "owner_summary": _summary(counts),
    }


def _summary(counts: Dict[str, int]) -> str:
    if counts[_ACTION] == 0 and counts[_BLOCKED] == 0 and counts[_UNKNOWN] == 0:
        return "Everything the owner must verify is observed working."
    parts = []
    if counts[_ACTION]:
        parts.append(f"{counts[_ACTION]} item(s) need an owner grant or approval")
    if counts[_BLOCKED]:
        parts.append(f"{counts[_BLOCKED]} item(s) are blocked by something outside Vantage")
    if counts[_UNKNOWN]:
        parts.append(f"{counts[_UNKNOWN]} item(s) could not be observed")
    return "; ".join(parts) + "."


def build_router(require_auth, probes: Any = None) -> APIRouter:
    """Mount the centre under ``/acceptance``.

    ``probes`` is an injection point for tests; in production it is ``None`` and
    the module default (real observations) is used per request.
    """
    router = APIRouter(prefix="/acceptance", tags=["acceptance"],
                       dependencies=[Depends(require_auth)])

    @router.get("/center")
    async def acceptance_center() -> Dict[str, Any]:
        """The owner's checklist, each row from a real probe."""
        import asyncio

        chosen = probes if probes is not None else _default_probes
        # Discovery and the executor probe shell out / open sockets; keep them
        # off the event loop so one slow service cannot stall every other route.
        return await asyncio.to_thread(build_report, chosen)

    return router
