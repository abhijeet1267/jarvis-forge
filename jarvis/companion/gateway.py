"""Companion gateway: TLS-secured FastAPI app for Android pairing.

This is a SEPARATE application from the main API. It listens on its own port
(8766 by default) with TLS enabled. The main backend stays on 127.0.0.1:8765
and is never exposed to the network. This gateway:

1. Generates a one-shot pairing code the user shares with their Android device.
2. Accepts that code once, issues a gateway-scoped session token.
3. Proxies PHONE_ALLOWED paths to the main backend, authenticating as the
   master API token (which lives on the same machine and is never sent over
   the network).
4. Rejects any path not in PHONE_ALLOWED — the phone surface is narrow by
   design, and the gateway adds a second enforcement layer.

Architecture:
    Android (TLS)  →  Companion Gateway :8766  →  Main Backend :8765
    session token     validates session token      master API token
    (per-device)      issues/revokes sessions      (local, never leaves Mac)
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from contextlib import asynccontextmanager
from typing import Dict, Optional, Tuple

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from ..config import Settings, get_settings
from ..core.models import new_id
from ..logging_setup import get_logger
from ..security.auth import TokenStore

from .cert import ensure, fingerprint as cert_fingerprint_str

log = get_logger("companion.gateway")

# ---------------------------------------------------------------------------
# Constants — companion-surface restrictions
# ---------------------------------------------------------------------------
# The gateway is the remote/LAN surface for the Android companion. Its
# phone-capability paths are a strict subset of the local phone surface in
# api/app.py (PHONE_ALLOWED there) — the local dashboard phone page talks to
# the backend directly on loopback and needs more (e.g. /tools, /projects).
# The remote surface gets fewer capabilities, never more, plus /health for
# liveness (a backend path, not a phone capability). tests/test_companion_gateway.py
# pins the subset invariant.
SESSION_TTL_SECONDS = 8 * 60 * 60
PAIRING_CODE_BYTES = 16   # 128-bit random value
PAIRING_CODE_TTL = 120     # 2 minutes to type/scan the code

PHONE_ALLOWED: frozenset = frozenset({
    "/command",
    "/devices",
    "/devices/pair/request",
    "/health",
    # Read-only build/process identity (version, revision, stale flag). It is
    # unauthenticated on the backend and discloses no secret; the phone needs it
    # to tell a current backend from a stale one rather than treating any HTTP
    # answer as "healthy". Nothing here can change state.
    "/health/identity",
    "/confirmations",
    "/emergency_stop",
    # The phone's side of the Mac-to-phone channel: drain its own queue and
    # acknowledge what it showed. Scoped by the session's own device id, so it
    # cannot reach another device's messages -- and the session must be
    # *entitled* to that device's queue, which a re-pair claiming an existing
    # identity is not (see `create_session`). There is no enqueue route here --
    # queuing is a Mac-surface act.
    "/companion/collect",
    "/companion/acknowledge",
    # Google reads only -- see the note on the backend's PHONE_ALLOWED. The
    # phone could already reach this data through /command, which is on this
    # list, so a structured read route widens nothing. The connection lifecycle
    # (/google/connect*, /google/disconnect) is deliberately absent.
    "/google/status",
    "/google/calendar/events",
    "/google/tasks",
    # Stage 6 Android companion voice parity (strict subset of app.py PHONE_ALLOWED).
    "/voice/status",
    "/voice/transcribe",
})
PHONE_ALLOWED_PREFIXES: tuple = ("/confirm/", "/missions/")

#: Paths that drain or acknowledge one device's private Mac-to-phone queue.
#: Being bound to a device id is not, by itself, permission to reach them --
#: see `may_bind_device` and `session_may_collect` for why the two are separate.
OUTBOX_PATHS: frozenset = frozenset({"/companion/collect", "/companion/acknowledge"})

#: How long an explicit owner re-trust (`POST /companion/re-trust`) allows a
#: re-paired device to inherit its queue. Long enough to issue a code and pair
#: the phone, short enough that it is one decision, not a standing permission.
RETRUST_TTL_SECONDS = 10 * 60

#: Mission sub-paths a companion may never reach, at this layer as well as the
#: backend's. A mission is readable by the companion that raised it -- that is
#: why the prefix above exists -- but running, cancelling, steering, resuming or
#: deciding one is the operator's business alone. Enforced here *and* on the
#: backend: a second layer that trusts the first is not a second layer.
PHONE_DENIED_MISSION_SUFFIXES: tuple = (
    "/run", "/cancel", "/pause", "/steer", "/steer/preview", "/transition", "/resume",
    "/leases", "/shadow", "/decide", "/revoke",
)


def _mission_write(path: str) -> bool:
    """Whether ``path`` asks a mission to change state, or lists them all."""
    tail = path.rstrip("/")
    # The cross-mission lease roster is a read, so the verb list below cannot
    # express it -- and leaving it out meant a paired phone could read every
    # active approval lease while `/missions/leases/{id}/revoke` was refused.
    # Measured 2026-11-29: `_phone_allowed("/missions/leases/active")` was True
    # here and in the backend. Denied by name so both layers agree.
    if tail.endswith("/leases/active"):
        return True
    return any(tail.endswith(suffix) for suffix in PHONE_DENIED_MISSION_SUFFIXES)

# ---------------------------------------------------------------------------
# In-memory credential stores (independent from the main backend)
# ---------------------------------------------------------------------------
#: pairing_code -> (expires_at, surface)
_pairing_codes: Dict[str, Tuple[float, str]] = {}
#: session_token -> (expires_at, surface, client_info, device_id, can_act)
#
# The device id is kept because a session and a device are different facts and
# the Mac has to be able to show both: "_no_ live session" is not the same as
# "no such device", and "paired but its session expired" is not the same as
# "never paired". Without this field the backend could only guess a session
# state from `last_seen`, which is evidence of past traffic, not of a live
# credential.
#
# `can_act` is the separate permission, and it is what makes the device id a
# routing label rather than a credential. Possession of a pairing code proves
# the owner authorized *a* device to pair; it does not prove the client holding
# the code is the physical phone that previously held this id's trust. A
# session that merely claims an already-paired id is tracked (so the Mac can
# see it, and so the one-live-session rule holds) but may not act as that
# device and may not drain its queue. Only a pairing the gateway can tell is
# the same physical phone -- a brand-new id, or an id whose owner explicitly
# re-trusted its next pairing on the Mac -- gets `can_act = True`.
_sessions: Dict[str, Tuple[float, str, str, str, bool]] = {}

#: device_id -> (monotonic deadline, pairing_code, surface). Set only by
#: `POST /companion/re-trust`, which is loopback-only: the owner, on the Mac,
#: saying "the phone pairing with THIS code is my phone". One-shot; consumed by
#: the pairing it authorizes.
#:
#: The grant is bound to the *pairing code* it was issued for, not to the
#: device id and a clock. A grant keyed on (device id, time) is raceable: any
#: client that knows the id and presents any valid code inside the window
#: consumes it, so the owner ends up authorizing "the next thing that asks"
#: rather than the pairing they meant. The code is the credential the owner
#: hands to the intended phone, so binding to it makes the grant usable only
#: by a redeem presenting that code.
#:
#: An empty ``pairing_code`` means the grant was issued while no code was live
#: (the Mac lets the owner click "Allow next pairing" whether or not a code is
#: on screen). At the next mint for its surface it binds to that code, which
#: only the Mac itself can trigger (`issue_pairing_code` is reachable only
#: through loopback). Empty is matched only by a caller that passes no code at
#: all -- never by a redeem, which always passes the code it consumed -- so an
#: empty grant cannot be spent through the routes; it is the in-process
#: contract that predates code binding (see `may_bind_device`).
#:
#: What remains racy is the code itself: it is a bearer credential, so whoever
#: redeems that exact code before the owner's phone does -- and claims the
#: device id -- is treated as the intended phone. Learning it requires seeing
#: the Mac's screen (the code is never sent anywhere but the phone and is
#: replaced by each new mint). The gateway cannot tell two handsets presenting
#: the same code apart; binding to the code is the tightest the existing
#: code mechanism allows.
_retrust_windows: Dict[str, Tuple[float, str, str]] = {}

SESSION_CAP = 500
BOOTSTRAP_CAP = 20


def _phone_allowed(path: str) -> bool:
    if path in PHONE_ALLOWED:
        return True
    if path.startswith("/missions/") and _mission_write(path):
        return False
    return any(path.startswith(p) for p in PHONE_ALLOWED_PREFIXES)


def _canonical_path(path: str) -> Optional[str]:
    """The one path that is both checked and forwarded, or ``None`` to refuse.

    The allowlist and the forward used to see the *same raw string*, so a path
    like ``/missions/../openapi.json`` passed the ``/missions/`` prefix check
    and then ``httpx`` canonicalized ``..`` on the way out -- the backend
    received ``/openapi.json`` (and the master token reaches everything on it).
    Measured 2026-12-04: ``_phone_allowed`` said True for that string and
    ``httpx.Request(...).url`` printed ``http://127.0.0.1:8765/openapi.json``.

    There is no legitimate reason for a companion path to carry a dot segment,
    an encoded dot, or a doubled slash: every route on this surface is a fixed
    literal. Such a path is refused outright rather than normalised, so what
    the allowlist approves is exactly what the backend receives and no decode
    step anywhere can turn an approved string into a different one.
    """
    if not path.startswith("/"):
        return None
    if "\x00" in path or "\\" in path:
        return None
    segment_lower = path.lower()
    if "%2e" in segment_lower or "%2f" in segment_lower or "%5c" in segment_lower:
        return None
    for segment in path.split("/"):
        if segment in (".", ".."):
            return None
    if "//" in path:
        return None
    return path


#: Peers allowed to *issue* pairing codes. Everything else may only redeem.
#: "testclient" is Starlette TestClient's in-process peer sentinel — a value
#: only a same-process client can present (a network peer's host always comes
#: from a real socket address), so it is safe to treat as local; it is what
#: the test suite uses in place of 127.0.0.1.
_LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def _is_local_peer(peer: Optional[str]) -> bool:
    return peer in _LOOPBACK_PEERS


def _capped_cleanup(store: Dict, cap: int) -> None:
    """Remove expired entries, then oldest if still over cap."""
    now = time.monotonic()
    expired = [k for k, (exp, *_) in store.items() if now > exp]
    for k in expired:
        del store[k]
    if len(store) > cap:
        oldest = sorted(store.items(), key=lambda kv: kv[1][0])[:len(store) - cap]
        for k, _ in oldest:
            del store[k]


def _capped_deadline_cleanup(store: Dict[str, Tuple[float, ...]], cap: int = 500) -> None:
    """Drop expired entries from a ``key -> (deadline, ...)`` map, then trim."""
    now = time.monotonic()
    for key in [k for k, value in store.items() if now > value[0]]:
        del store[key]
    if len(store) > cap:
        for key in sorted(store, key=lambda k: store[k][0])[:len(store) - cap]:
            del store[key]


def issue_pairing_code(surface: str = "phone") -> str:
    """Create a one-shot pairing code with a short TTL.

    Only one code is live at a time — issuing a new one replaces any existing
    code for the same surface.
    """
    _capped_cleanup(_pairing_codes, BOOTSTRAP_CAP)
    _capped_deadline_cleanup(_retrust_windows)
    # Enforce the documented "one live code per surface" rule: a freshly
    # generated code invalidates any un-redeemed code for the same surface,
    # so an old QR screenshot can no longer pair a device.
    superseded = [c for c, (_exp, srf) in _pairing_codes.items() if srf == surface]
    for c in superseded:
        del _pairing_codes[c]
    code = secrets.token_hex(PAIRING_CODE_BYTES // 2)
    expires = time.monotonic() + PAIRING_CODE_TTL
    _pairing_codes[code] = (expires, surface)
    # A re-trust granted while no code was live binds to THIS code: the owner
    # allowed the next pairing, and the Mac is the only peer that can mint one
    # (see `_retrust_windows`). A grant that named a code which was then
    # superseded cannot redeem the new one, so an old grant never reaches it.
    for device_id, (deadline, granted_code, granted_surface) in list(
            _retrust_windows.items()):
        if not granted_code and granted_surface == surface:
            _retrust_windows[device_id] = (deadline, code, surface)
            log.info("companion re-trust bound to a newly issued pairing code",
                     extra_fields={"device_id": device_id})
    log.info("companion pairing code issued", extra_fields={
        "surface": surface, "ttl": PAIRING_CODE_TTL,
    })
    return code


def consume_pairing_code(code: str) -> Optional[str]:
    """Validate and consume a pairing code. Returns the surface or None.

    A re-trust grant naming this code is deliberately left in place: the
    redeem route consumes the code before it asks `may_bind_device`, so
    deleting the grant here would destroy it before the pairing it authorizes
    could spend it. Once the code is gone the grant can no longer be spent by
    anything (no redeem can present that code again), and it is dropped by
    `may_bind_device` if this redeem binds, or by its deadline otherwise.
    """
    _capped_cleanup(_pairing_codes, BOOTSTRAP_CAP)
    entry = _pairing_codes.pop(code, None)
    if entry is None:
        return None
    expires, surface = entry
    if time.monotonic() > expires:
        return None
    log.info("companion pairing code redeemed", extra_fields={"surface": surface})
    return surface


def create_session(surface: str, client: str = "unknown",
                   device_id: str = "", *,
                   can_act: Optional[bool] = None) -> str:
    """Issue a gateway session token. ``device_id`` is a label, not a credential.

    A device id may hold only ONE live session at a time. Two sessions for the
    same id meant two clients could both collect that device's queued messages,
    because `collect` resolves the device from the session -- measured
    2026-11-29: two sessions created for one id, both live, both able to read
    its outbox.

    A re-pair therefore SUPERSEDES the previous session rather than sitting
    beside it -- but only when the new binding is *entitled* (``can_act``).
    A client that merely claims an already-paired id must not be able to log
    the real phone out: the one-live-session rule exists so that two clients
    cannot read one queue, and a session that may not read the queue at all
    earns no such exclusivity. Its entry is still tracked (it is a live
    credential, and the Mac may want to see it), but the legitimate device's
    session and queue stay exactly as they were.

    ``can_act=None`` means "the caller vouches for this binding" -- the
    historical contract for direct callers. The redeem route always passes the
    answer of `may_bind_device`, never the default, because its id comes from
    an untrusted body.
    """
    _capped_cleanup(_sessions, SESSION_CAP)
    entitled = True if can_act is None else bool(can_act)
    if device_id and entitled:
        superseded = 0
        for existing_token, entry in list(_sessions.items()):
            if entry[3] == device_id:
                del _sessions[existing_token]
                superseded += 1
        if superseded:
            log.info("companion session superseded by a new pairing",
                     extra_fields={"device_id": device_id,
                                   "superseded": superseded})
    token = new_id("CMP")
    expires = time.monotonic() + SESSION_TTL_SECONDS
    _sessions[token] = (expires, surface, client, device_id, entitled)
    log.info("companion session created", extra_fields={
        "surface": surface, "ttl": SESSION_TTL_SECONDS,
        "device_id": device_id or None, "can_act": entitled,
    })
    return token


def _auth_state_fresh(device_id: str) -> Tuple[bool, Optional[str]]:
    """``(readable, auth_state)`` for this device, read from the database.

    Fresh, not cached: the backend writes revocations and pairings, and the
    gateway's registry cache can predate either. ``auth_state`` is None when
    there is no row (a brand-new device). ``readable`` is False when the
    registry could not be read at all -- which every caller treats as "cannot
    confirm trust", never as "trusted".
    """
    if not device_id:
        return True, None
    try:
        from ..registry.devices import get_device_registry

        row = get_device_registry().db.query(
            "SELECT auth_state FROM devices WHERE device_id = ?", (device_id,)
        )
    except Exception as exc:  # noqa: BLE001 - unreadable is not a "yes"
        log.warning("could not read a device's trust state",
                    extra_fields={"device_id": device_id, "error": str(exc)})
        return False, None
    if not row:
        return True, None
    return True, str(row[0]["auth_state"] or "")


def may_bind_device(device_id: str, pairing_code: str = "") -> bool:
    """Whether a redeem that *claims* ``device_id`` may take over that identity.

    A device id is derived from the handset (ANDROID_ID) and travels in a
    request body -- it is observable and guessable, so it is a routing label,
    never a credential. The only credential in a redeem is the pairing code, and
    that proves the owner authorized *a* device to pair, not that this client is
    the physical phone that held the id's trust before.

    So: a brand-new id (no registry row, or a row that was never paired) binds
    with full entitlement -- there is no prior identity to steal, and no queue
    can exist for it. An id that is already paired or trusted binds only when
    the owner has, on the Mac, explicitly re-trusted the pairing named by
    ``pairing_code`` (`POST /companion/re-trust`, loopback-only). The grant is
    bound to that code, so a redeem presenting any OTHER code cannot consume it.
    A revoked id never binds here; the pairing route refuses it outright with
    `RevokedDeviceRefusal`.

    ``pairing_code=""`` never matches a grant bound to a code, and a code never
    matches an unnamed grant: the match is exact. The redeem route always
    passes the code it just consumed, so a route-level grant -- which is bound
    to a code when the Mac mints it (see `_retrust_windows`) -- is spendable
    only by that pairing. The unnamed-grant/empty-code match exists for
    in-process callers that predate code binding; it is not reachable through
    the routes, because no route calls this without a code.

    Otherwise the redeem still gets a session -- the ordinary reconnect after a
    gateway restart must keep working, and refusing outright would break it --
    but that session may not act as the device, cannot drain its queue, and
    cannot sign a device assertion.

    The trade is deliberate and asymmetric: the gateway cannot tell an impostor
    who knows an id from the real phone in the same ordinary re-pair flow, so it
    favours not disclosing queued private data. The cost is that a legitimate
    phone reconnecting after a gateway restart does not collect its queue until
    the owner re-trusts it once; refusing to disclose is recoverable,
    disclosing is not.
    """
    if not device_id:
        # No device to steal: a redeem that names no id binds to nothing, and
        # an unnamed in-process grant (keyed under "") must not be spendable by
        # the empty-string key. See `_retrust_windows`.
        return True if pairing_code else False
    _capped_deadline_cleanup(_retrust_windows)
    grant = _retrust_windows.get(device_id)
    # Exact match on the pairing code. An unnamed grant ("" from an in-process
    # caller) is not spendable by a redeem that presents a code; a code-bound
    # grant is not spendable by a caller that presents none.
    if grant is not None and grant[1] == (pairing_code or ""):
        # One-shot: the owner authorized exactly this pairing, and this is it.
        del _retrust_windows[device_id]
        log.info("companion device re-trusted by its owner",
                 extra_fields={"device_id": device_id})
        return True
    _readable, state = _auth_state_fresh(device_id)
    if not _readable:
        # Trust that cannot be confirmed is not trust. The session is still
        # minted (the caller decides whether to refuse), but it may not act as
        # the device and may not drain its queue.
        return False
    # None: no row (brand new). Nothing can have been queued for an id no
    # pairing has ever registered, so it is safe to bind.
    return state is None or state not in ("paired", "trusted", "revoked")


def grant_re_trust(device_id: str, ttl: float = RETRUST_TTL_SECONDS,
                   pairing_code: str = "", surface: str = "phone") -> float:
    """Let the pairing presenting ``pairing_code`` bind to ``device_id``.

    The owner's explicit act, made on the Mac (the route is loopback-only):
    "the phone pairing with this code is my phone." It authorizes one redeem --
    of *that* code -- not a standing ability and not "whatever asks next", so
    possession of the id alone still buys nothing after it is consumed or the
    window closes. A grant that named a code the owner's phone never redeemed
    expires with the window and is never spendable by another code.

    ``pairing_code=""`` defers the binding to the next code minted for
    ``surface``; see `_retrust_windows`. Callers that want the tightest grant
    should pass the code the owner is about to hand to the phone.
    """
    _capped_deadline_cleanup(_retrust_windows)
    deadline = time.monotonic() + max(1.0, float(ttl))
    _retrust_windows[device_id] = (deadline, str(pairing_code or ""), surface)
    log.info("companion re-trust granted",
             extra_fields={"device_id": device_id,
                           "ttl": int(deadline - time.monotonic()),
                           "code_bound": bool(pairing_code)})
    return max(0.0, deadline - time.monotonic())


def device_has_session(device_id: str) -> Optional[int]:
    """Seconds left on this device's live session, or None if it has none.

    Several sessions can be open for one device (a phone that pairs, signs out
    and pairs again), so the longest-lived one is the answer: the device is not
    signed out while any of its sessions is still valid. A session that claimed
    the id without proving it is the same phone (`can_act` false) is not a
    session *for* this device and does not count -- the Devices screen must not
    say a phone is signed in because an impostor holding its label is.

    This reads the gateway's own credential store. It is only meaningful inside
    the gateway process -- the backend keeps sessions in a different store and
    must not pretend to know about these.
    """
    if not device_id:
        return None
    _capped_cleanup(_sessions, SESSION_CAP)
    now = time.monotonic()
    remaining: list = []
    for expires, _surface, _client, bound, can_act in _sessions.values():
        if bound and bound == device_id and can_act and expires > now:
            remaining.append(expires - now)
    if not remaining:
        return None
    return int(max(remaining))


class RevokedDeviceRefusal(Exception):
    """A revoked device tried to pair again.

    Raised instead of silently re-trusting it. Clearing a revocation is an owner
    decision made in the Devices workspace, never a consequence of the device
    presenting itself a second time.
    """

    def __init__(self, device_id: str) -> None:
        super().__init__(
            f"device {device_id!r} was revoked by its owner; re-pairing does not "
            "restore trust. Remove the revocation in Devices first.")
        self.device_id = device_id


def _register_device(device_id: str, device_name: str, client: str) -> None:
    """Record the phone in the device registry, as a known device.

    The registry holds the laptops, watches and phones this system knows about,
    and the permission gate reads it: an action aimed at a device that is not
    registered is refused, and one aimed at a device that is offline is
    refused too. A phone that redeems a pairing code and then issues a command
    has to be *in* that registry, or every command it sends is refused for
    want of a device to aim at.

    The device is registered as online, because it has just proved it can
    reach the gateway over TLS. It is recorded as paired, because redeeming a
    pairing code is the owner's act of trusting it.
    """
    from ..core.models import DeviceSpec
    from ..registry.devices import get_device_registry

    registry = get_device_registry()
    existing = registry.get(device_id)
    if existing is None:
        existing = DeviceSpec(
            device_id=device_id,
            type="android",
            platform="android",
            trust_level="medium",
            capabilities=["notifications", "device_status"],
            online=True,
            connection=["local_transfer"],
        )
    else:
        # A REVOKED DEVICE MUST NOT BE RE-TRUSTED BY PAIRING AGAIN.
        #
        # This used to set `auth_state = "paired"` unconditionally, so a client
        # that presented a revoked device's id and redeemed a fresh code became
        # paired again -- revocation undid itself through reinstall-and-pair.
        # Measured 2026-11-29: register -> revoke -> register produced
        # auth_state "revoked" then "paired" for the same id.
        #
        # Clearing a revocation is an owner act, not a side effect of the
        # device's own request, so it happens only through the explicit
        # re-trust path. The refusal is recorded rather than silent, because a
        # revoked device trying to pair is exactly what an operator should see.
        if str(getattr(existing, "auth_state", "")) == "revoked":
            log.info("companion refused to re-pair a revoked device",
                     extra_fields={"device_id": device_id})
            raise RevokedDeviceRefusal(device_id)
        existing.online = True
    # Redeeming a pairing code IS the pairing. Leaving `auth_state` at its
    # default recorded a freshly paired phone as "unpaired", so every surface
    # that reads that field -- the Mac's Devices list included -- showed a
    # device that had just authenticated as not paired.
    from datetime import datetime, timezone
    existing.auth_state = "paired"
    existing.paired_at = datetime.now(timezone.utc)
    existing.last_seen = datetime.now(timezone.utc)
    existing.metadata["gateway_client"] = client
    if device_name:
        existing.metadata["device_name"] = device_name
    registry.register(existing)
    log.info("companion device registered", extra_fields={"device_id": device_id})


def _note_activity(device_id: str) -> None:
    """Record that this device was heard from, now.

    The registry's ``online`` flag is set once when a phone redeems its pairing
    code and is never cleared, so it says "this device is trusted to be acted
    on" -- not "this device is here right now". A row with
    ``online: true, last_seen: null`` is the giveaway: the Mac showed it as
    Connected having never once heard from it since pairing. Measured
    2026-11-27: every row in the live profile had ``last_seen = NULL``.

    The gateway is where real traffic arrives, so this is the only place that
    can honestly answer "when did we last hear from it". It runs in its own
    process, so it writes through its own registry instance straight to the
    shared table rather than touching this process's cache.

    Never raises: a bookkeeping write must not refuse the command the phone is
    making.
    """
    if not device_id:
        return
    try:
        from ..registry.devices import get_device_registry
        get_device_registry().mark_seen(device_id)
    except Exception as exc:  # noqa: BLE001 - liveness is not worth a failed request
        log.warning("could not record device activity",
                    extra_fields={"device_id": device_id, "error": str(exc)})


def _device_is_still_trusted(device_id: str) -> bool:
    """Whether the backend registry still trusts this device.

    Measured 2026-11-28 on the running app: a device was revoked through
    ``POST /devices/{id}/revoke``, the API reported ``state: revoked``, and the
    handset then sent another command which the Mac executed. Revocation set
    ``auth_state='revoked'`` in the registry, but this process keeps its own
    in-memory session table and ``validate_session`` only looked at expiry -- so
    until the session aged out (8 hours) a revoked device kept acting.

    Both processes share one registry database (same ``JARVIS_HOME``), so the
    answer is read straight from it rather than by a network round-trip. Read
    fresh, not from this process's cache: the backend is what wrote the
    revocation, and a cache populated before it would say ``paired``.

    Returns False when the row is missing or unreadable as well: a device whose
    trust cannot be confirmed is not trusted.
    """
    if not device_id:
        return False
    try:
        from ..registry.devices import get_device_registry

        registry = get_device_registry()
        row = registry.db.query(
            "SELECT auth_state FROM devices WHERE device_id = ?", (device_id,)
        )
    except Exception as exc:  # noqa: BLE001 - an unreadable registry is not a "yes"
        log.warning("could not confirm device trust",
                    extra_fields={"device_id": device_id, "error": str(exc)})
        return False
    if not row:
        return False
    return str(row[0]["auth_state"] or "") in ("paired", "trusted")


def validated_binding(token: str) -> Tuple[str, bool]:
    """``(surface, can_act)`` for a live, trusted session, or ``("", False)``.

    This is `validate_session` plus the one extra fact the proxy needs: whether
    the session is entitled to *act as* the device it is labelled with. A
    session that merely claimed an existing id is not, and must not reach the
    outbox or sign a device assertion.
    """
    _capped_cleanup(_sessions, SESSION_CAP)
    entry = _sessions.get(token)
    if entry is None:
        return "", False
    expires, surface, _client, device, can_act = entry
    if time.monotonic() > expires:
        del _sessions[token]
        return "", False
    if device and not _device_is_still_trusted(device):
        del _sessions[token]
        log.info("companion session ended: device no longer trusted",
                 extra_fields={"device_id": device})
        return "", False
    return surface, can_act


def validate_session(token: str) -> Optional[str]:
    """Check a gateway session token. Returns surface or None.

    A session is valid only while the device it was bound to is still trusted.
    Expiry alone was not enough: revoking a device left its live session working
    for the rest of the 8-hour lifetime (measured 2026-11-28). A revoked device
    now loses its session on the next request, and the entry is dropped so the
    check is paid once rather than on every call.
    """
    surface, _can_act = validated_binding(token)
    return surface or None


def revoke_session(token: str) -> bool:
    """Remove a session token."""
    return _sessions.pop(token, None) is not None


def _bound_device(token: str) -> str:
    """The device id this live session was bound to at redeem time, or "".

    A session created before devices were recorded has no binding and reports
    "", which the proxy treats as "no proven identity".
    """
    entry = _sessions.get(token)
    if not entry:
        return ""
    expires, _surface, _client, bound, _can_act = entry
    if expires <= time.monotonic():
        return ""
    return bound or ""


def session_may_collect(token: str) -> bool:
    """Whether this session may drain the queue of the device it is labelled with.

    Only a session whose binding the gateway could confirm is the same physical
    phone as before may see that queue. A redeem that merely claimed an
    existing, already-paired id does not -- `can_act` is False for it -- because
    possessing the id (a guessable ANDROID_ID derived label sent in a request
    body) is not possession of the phone.
    """
    _capped_cleanup(_sessions, SESSION_CAP)
    entry = _sessions.get(token)
    if not entry:
        return False
    expires, _surface, _client, bound, can_act = entry
    if expires <= time.monotonic() or not bound:
        return False
    return bool(can_act)


#: Header carrying the gateway's signed statement that "this device id belongs
#: to the session whose token digest is this". See `sign_device_assertion`.
DEVICE_ASSERTION_HEADER = "X-Vantage-Device-Assertion"


def _assertion_key() -> bytes:
    """The key that binds a gateway assertion to the backend that reads it.

    The two processes already share exactly one secret -- the master API token,
    which the gateway must hold to forward anything at all. Deriving from it
    means no new file, no new distribution problem, and no second credential
    that could drift out of sync.
    """
    from ..security.auth import TokenStore

    return hashlib.sha256(
        b"vantage-device-assertion:" + TokenStore().token().encode("utf-8")
    ).digest()


def sign_device_assertion(session_digest: str, device_id: str) -> str:
    """Sign the (session, device) pair the gateway validated.

    Unforgeable without the master token: a companion holds only its own opaque
    session token, whose digest it does not even learn.
    """
    message = f"{session_digest}|{device_id}".encode("utf-8")
    return hmac.new(_assertion_key(), message, hashlib.sha256).hexdigest()


def verify_device_assertion(session_digest: str, device_id: str,
                            assertion: str) -> bool:
    """Constant-time check of an assertion minted by `sign_device_assertion`.

    Imported by the backend: both sides compute the same key from the same
    master token, so the digest the backend derives from the presented session
    credential is the one the gateway signed.
    """
    if not assertion or not session_digest or not device_id:
        return False
    expected = sign_device_assertion(session_digest, device_id)
    return hmac.compare_digest(expected, assertion.strip())


#: Header carrying the gateway's signed statement about the *whole* session it
#: validated: which session, which surface, and which device. See
#: `sign_session_proof`. One signature covers all three because they are one
#: fact -- "this request is session X, on surface S, for device D" -- and three
#: separately-trusted headers could be mixed and matched.
SESSION_PROOF_HEADER = "X-Vantage-Session-Proof"


def sign_session_proof(session_digest: str, surface: str,
                       device_id: str = "") -> str:
    """Sign the session, surface and device the gateway actually validated.

    Why this exists (R9.7): the gateway forwards every request under the *master*
    token, so the backend cannot look the session up and learn that the caller
    was a phone. It used to be told by a bare ``X-Vantage-Surface`` header,
    which is a value the caller chooses -- the same mistake R9.3 fixed for the
    device id, one route over. Measured 2026-11-28: a phone's command was
    recorded as ``surface: master``, and the self-approval guard therefore never
    saw a narrow surface.

    The backend needs a fact it can *check*. This is that fact: an HMAC over
    (session digest, surface, device) under a key derived from the one secret
    both processes hold. A companion holds only its own opaque session token,
    whose digest it never learns, so it cannot mint or replay one.

    The signature covers a tagged message (``session|<digest>|<surface>|<device>``)
    so a caller cannot pair one request's surface with another request's device,
    and the wire form is ``<digest>|<surface>|<device>|<signature>`` as a single
    header value.
    """
    message = f"session|{session_digest}|{surface}|{device_id}".encode("utf-8")
    return hmac.new(_assertion_key(), message, hashlib.sha256).hexdigest()


def verify_session_proof(proof_header: str) -> Tuple[str, str, str]:
    """Check a ``SESSION_PROOF_HEADER`` value, or return ``("", "", "")``.

    The header carries ``digest|surface|device|signature``. Parsed defensively:
    a malformed value is simply not a proof, never an exception on a request
    path.
    """
    raw = (proof_header or "").strip()
    if not raw:
        return "", "", ""
    parts = raw.split("|")
    if len(parts) != 4:
        return "", "", ""
    digest, surface, device_id, signature = parts
    if not digest or not surface:
        return "", "", ""
    expected = sign_session_proof(digest, surface, device_id)
    if not hmac.compare_digest(expected, signature):
        return "", "", ""
    return digest, surface, device_id


def device_bound_to_session(session_digest: str, device_id: str) -> bool:
    """Whether this process's live session table binds that digest to that device.

    Only meaningful *inside the gateway process*; the backend cannot call it,
    because it keeps a separate session store. The backend therefore checks the
    signed assertion instead. This function exists for the gateway's own use and
    for tests. Only an entitled binding counts -- a session that merely claimed
    the id is not bound to the device in the sense any caller means.
    """
    if not session_digest or not device_id:
        return False
    now = time.monotonic()
    for token, (expires, _surface, _client, bound, can_act) in list(_sessions.items()):
        if expires <= now or not bound or not can_act or bound != device_id:
            continue
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:32]
        if hmac.compare_digest(digest, session_digest):
            return True
    return False


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------

def build_companion_app(settings: Optional[Settings] = None) -> FastAPI:
    s = settings or get_settings()
    cert_fp = ensure(s)
    token_store = TokenStore(s)

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        # When this gateway was spawned by the backend's CompanionServer, the
        # backend's pid travels in the environment. End this process when that
        # pid is gone: the backend's lifespan `finally` is the clean teardown,
        # but nothing runs it when the backend is SIGKILLed or a test harness
        # dies without unwinding -- and the child used to keep its port bound
        # forever (measured: 7+ hours, certificate from a deleted home).
        import os as _os

        from .server import watch_parent_from_env

        watch_parent_from_env(lambda: _os._exit(0))
        log.info("companion gateway starting", extra_fields={
            "port": s.companion_port,
            "cert_fingerprint": cert_fp[:16] + "...",
        })
        yield
        log.info("companion gateway stopped")

    app = FastAPI(
        title="Vantage Companion Gateway",
        version="0.1.0",
        lifespan=_lifespan,
    )

    # -- Loopback-only: issue pairing code (called by the macOS dashboard) --
    # The gateway binds 0.0.0.0 so a phone on the LAN can reach redeem/health.
    # Issuance must NOT be LAN-reachable: a code is the owner's act of
    # authorizing a specific phone, and only the owner's own dashboard
    # (loopback) may mint one. Left public, any device on the network could
    # issue-and-redeem its own code and self-pair. So this route refuses
    # non-loopback clients before it does anything.
    @app.post("/companion/pairing-code")
    async def issue_code(request: Request):
        peer = request.client.host if request.client else ""
        if not _is_local_peer(peer):
            raise HTTPException(
                status_code=403,
                detail="Pairing codes may only be issued from the Mac itself.",
            )
        code = issue_pairing_code("phone")
        return {
            "code": code,
            "certificate_fingerprint": cert_fingerprint_str(s),
            "expires_in_seconds": PAIRING_CODE_TTL,
            "companion_port": s.companion_port,
        }

    # -- Loopback-only: authorize the next pairing of an existing id -------
    # A re-pair claiming an already-paired id does not silently inherit that
    # device's trust and queue (see `may_bind_device`). The ordinary recovery
    # path -- one phone reconnecting after a gateway restart -- is the same
    # code path as an impostor knowing the id, and the gateway cannot tell them
    # apart. So the owner, on the Mac, says "the pairing with THIS code is my
    # phone"; that authorizes exactly one redeem, of exactly that code, and
    # nothing more. Loopback only, for the same reason code issuance is: it is
    # the owner's own act, and a remote peer must never be able to grant it to
    # itself.
    #
    # Binding to the code is what makes the grant name a pairing rather than a
    # moment. A grant keyed on the id and a clock could be spent by any client
    # that knows the id and presents any valid code inside the window. The
    # code is the credential the owner actually hands to the intended phone.
    #
    # The body may name ``pairing_code``. The Mac's current flow does not send
    # it (it clicks "Allow next pairing" while a code is on screen, and the
    # gateway does not expose that code back to the Mac for a second call), so
    # an unnamed grant binds to the next code minted for the surface -- which
    # only the Mac can trigger. Pass the code when you can: it is the tighter
    # binding, because it survives a second code being minted afterwards.
    @app.post("/companion/re-trust")
    async def re_trust(request: Request):
        peer = request.client.host if request.client else ""
        if not _is_local_peer(peer):
            raise HTTPException(
                status_code=403,
                detail="Re-trusting a device may only be done from the Mac itself.",
            )
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Expected JSON body")
        if not isinstance(body, dict):
            body = {}
        device_id = str(body.get("device_id") or "").strip()
        if not device_id:
            raise HTTPException(status_code=400, detail="Missing 'device_id' field")
        pairing_code = str(body.get("pairing_code") or "").strip()
        try:
            from ..registry.devices import get_device_registry

            row = get_device_registry().db.query(
                "SELECT auth_state FROM devices WHERE device_id = ?", (device_id,)
            )
        except Exception as exc:  # noqa: BLE001 - cannot confirm, cannot grant
            raise HTTPException(status_code=503,
                                detail=f"the device registry is unreadable: {exc}")
        if not row:
            raise HTTPException(status_code=404,
                                detail=f"no device {device_id!r} is registered")
        if str(row[0]["auth_state"] or "") == "revoked":
            # Re-trust must not become the revocation bypass the pairing route
            # refuses. Restoring a revoked device is a separate owner decision
            # with its own explicit path; this one is not it.
            raise HTTPException(
                status_code=409,
                detail=(f"device {device_id!r} is revoked; re-trust does not "
                        "restore a revocation."))
        if pairing_code:
            _capped_cleanup(_pairing_codes, BOOTSTRAP_CAP)
            live = _pairing_codes.get(pairing_code)
            if live is None or time.monotonic() > live[0]:
                # A grant naming a code that cannot be redeemed would be a
                # grant nobody can spend -- and, worse, could be mistaken for
                # "allow the next pairing". Refused rather than silently
                # widened to the next code.
                raise HTTPException(
                    status_code=409,
                    detail=(f"pairing code {pairing_code[:6]}... is not live; "
                            "issue a code and authorise that one, or omit "
                            "'pairing_code' to bind to the next code issued."))
        seconds = grant_re_trust(device_id, pairing_code=pairing_code)
        return {
            "device_id": device_id,
            "re_trusted": True,
            "expires_in_seconds": int(seconds),
            "code_bound": bool(pairing_code),
            "note": ("The pairing presenting this code may act as this device "
                     "and drain its queue. One pairing only; the window closes "
                     "when it is used or after the stated seconds."),
        }

    # -- Public: redeem pairing code for session token (Android calls this)
    @app.post("/companion/pairing-redeem")
    async def redeem_code(request: Request):
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Expected JSON body")
        code = (body.get("code", "") if isinstance(body, dict) else "").strip()
        if not code:
            raise HTTPException(status_code=400, detail="Missing 'code' field")

        surface = consume_pairing_code(code)
        if surface is None:
            raise HTTPException(status_code=403, detail="Invalid or expired pairing code")

        client = request.client.host if request.client else "unknown"

        # The device id the phone calls itself. Redeeming the code is where the
        # phone's identity is established, so this is where the backend should
        # learn it -- otherwise the id travels in the X-Vantage-Device-Id
        # header naming a device the registry has never heard of.
        device_id = ""
        device_name = ""
        if isinstance(body, dict):
            device_id = str(body.get("device_id") or "").strip()
            device_name = str(body.get("device_name") or "").strip()

        # The id is a label the client chose; it is not proof this client is the
        # phone that label belonged to. Settle the entitlement BEFORE minting
        # the session and registering the device: a claim on an already-paired
        # id that the owner has not re-trusted gets a session (the ordinary
        # reconnect must not break) but no entitlement, so `collect` and the
        # device assertion refuse it and it cannot read that queue.
        #
        # The code just consumed is what the owner's re-trust named, so it is
        # passed in: a grant issued for one pairing must not be spendable by a
        # redeem presenting a different code (measured 2026-11-30: the grant
        # was keyed on the id and a clock, so any valid code spent it).
        #
        # Order matters: `may_bind_device` consults the registry, so it must run
        # before `_register_device` turns (or keeps) the id "paired".
        may_act = may_bind_device(device_id, code) if device_id else True

        # A revocation written by the backend after this process started lives
        # in the shared table, not in this process's registry cache, so
        # `_register_device` alone can miss it and re-pair a revoked device.
        # The fresh row is authoritative; the refusal is the same one
        # `_register_device` raises. Checked before the session is minted so a
        # refused pairing leaves nothing behind -- not even a superseded
        # binding for the real phone.
        if device_id:
            readable, state = _auth_state_fresh(device_id)
            if not readable:
                raise HTTPException(
                    status_code=503,
                    detail=("the device registry is unreadable, so this pairing "
                            "cannot be checked against it; try again"),
                )
            if state == "revoked":
                log.info("companion refused to re-pair a revoked device",
                         extra_fields={"device_id": device_id})
                raise HTTPException(status_code=403,
                                    detail=str(RevokedDeviceRefusal(device_id)))

        token = create_session(surface, client, device_id, can_act=may_act)

        # Only an entitled pairing writes into the device's registry row. An
        # unentitled claim may not touch the real phone's record -- refreshing
        # its last_seen or overwriting its name would let anyone who knows the
        # id falsify "when did we last hear from it". (A brand-new id is always
        # entitled, so a device that needs registering reaches here.)
        if device_id and may_act:
            try:
                _register_device(device_id, device_name, client)
            except RevokedDeviceRefusal as exc:
                # The session was minted a moment ago; a revoked device must not
                # keep it. Ending the session before answering means the refusal
                # leaves nothing usable behind.
                revoke_session(token)
                raise HTTPException(status_code=403, detail=str(exc))

        if device_id and not may_act:
            log.info("companion session cannot act as the device it claimed",
                     extra_fields={"device_id": device_id})

        return {
            "session_token": token,
            "surface": surface,
            "expires_in": SESSION_TTL_SECONDS,
            # The phone is told, in the redeem response, whether this pairing
            # may act as the claimed device -- so its UI can offer the
            # owner-side re-trust instead of showing a queue that will never
            # arrive.
            "device_bound": bool(device_id) and may_act,
        }

    # -- Loopback-only: which devices hold a live session right now --------
    # The Devices screen runs in the backend process, which keeps its own
    # session store and therefore cannot see this one. A device's session state
    # is a different fact from its trust and its reachability, so it is asked
    # for rather than inferred. Loopback-only for the same reason code issuance
    # is: it is the owner's own panel asking, and no remote peer has any use for
    # a list of live session ids. It reports *ids and seconds left*, never a
    # token.
    @app.get("/companion/sessions")
    async def live_sessions(request: Request):
        peer = request.client.host if request.client else ""
        if not _is_local_peer(peer):
            raise HTTPException(
                status_code=403,
                detail="Session state may only be read from the Mac itself.",
            )
        now = time.monotonic()
        out: Dict[str, int] = {}
        for expires, _surface, _client, bound, can_act in list(_sessions.values()):
            # A session that claimed the id without proving it is the same
            # phone is not this device being signed in.
            if not bound or not can_act or expires <= now:
                continue
            left = int(expires - now)
            if out.get(bound, -1) < left:
                out[bound] = left
        return {"sessions": out, "counting": len(out)}

    # -- Health check (no auth needed) ----------------------------------
    @app.get("/companion/health")
    async def health():
        return {
            "status": "ok",
            "certificate_fingerprint": cert_fingerprint_str(s),
            "port": s.companion_port,
        }

    # -- Sign-out (revoke session) --------------------------------------
    @app.delete("/companion/session")
    async def sign_out(request: Request):
        token = request.headers.get("X-JARVIS-Token", "")
        if token and revoke_session(token):
            return {"status": "signed_out"}
        raise HTTPException(status_code=404, detail="Session not found")

    # -- Authenticated proxy: forward PHONE_ALLOWED paths to main backend
    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def proxy(request: Request):
        path = "/" + request.url.path.lstrip("/")

        # 1. Validate the Android's session token
        session_token = request.headers.get("X-JARVIS-Token", "")
        if not session_token:
            raise HTTPException(status_code=401, detail="Missing X-JARVIS-Token header")
        surface, can_act = validated_binding(session_token)
        if not surface:
            raise HTTPException(status_code=401, detail="Invalid or expired session token")

        # 2. Reject non-phone paths BEFORE they reach the main backend.
        #
        # The path is canonicalised first and the one canonical form is both
        # checked here and forwarded below. Checking the raw string and letting
        # httpx normalise it on the way out was a real bypass: a traversal
        # path passed the `/missions/` prefix and arrived at the backend as a
        # different route (see `_canonical_path`).
        clean_path = _canonical_path(path.split("?")[0])
        if clean_path is None:
            raise HTTPException(
                status_code=403,
                detail="Path not available to companion devices.",
            )
        if not _phone_allowed(clean_path):
            raise HTTPException(
                status_code=403,
                detail=f"Path not available to companion devices: {clean_path}",
            )

        # 2b. The queue and device standing are for the device itself, and a
        # session that only *claimed* an already-paired id is not entitled to
        # them (see `may_bind_device`). Refused here, before the master-token
        # forward, so the private rows are never read for it.
        if clean_path in OUTBOX_PATHS and not can_act:
            log.info("gateway refused the outbox to a session that claimed an "
                     "already-paired identity",
                     extra_fields={"path": clean_path,
                                   "session_bound": _bound_device(session_token) or "<unbound>"})
            raise HTTPException(
                status_code=403,
                detail=("This session claimed an existing device id without the "
                        "owner re-trusting it. It cannot read that device's "
                        "messages. Re-trust the device on the Mac and pair again."),
            )

        # 3. Forward to main backend with the MASTER API TOKEN
        #    The Android's session token never touches the main backend.
        #    The gateway authenticates as the trusted local client.
        target_url = f"http://127.0.0.1:{s.port}{clean_path}"
        if request.url.query:
            target_url += f"?{request.url.query}"

        body = await request.body()
        headers: Dict[str, str] = {
            "X-JARVIS-Token": token_store.token(),
            "Host": f"127.0.0.1:{s.port}",
            "Accept": "application/json",
        }
        # Forward the request's own Content-Type.
        #
        # Without it, a JSON body from the phone arrives at the backend as
        # `text/plain` -- the body is a JSON *string*, and the API reads a
        # string where it wants a dictionary, so it answers 422 ("Input should
        # be a valid dictionary"). Every command the phone sent was refused,
        # and the phone's own client was not at fault: it set the header, and
        # the proxy dropped it.
        #
        # The content type is forwarded, never replaced: the backend must
        # read the body as whatever the phone sent it as, not as JSON because
        # the proxy decided so.
        if request.headers.get("content-type"):
            headers["Content-Type"] = request.headers["content-type"]
        # Preserve the Android's device identity for audit trails -- but only
        # the identity this session actually vouches for.
        #
        # The gateway learned the device id at redeem time and stored it with the
        # session. A request may name any id it likes in the header; forwarding
        # that name unchecked is how a companion could be attributed as another
        # device. So the claimed id is compared with the session's bound id, and
        # the *bound* id is what gets forwarded.
        bound = _bound_device(session_token)
        claimed = (request.headers.get("X-Vantage-Device-Id") or "").strip()
        # A session proves identity only for the device it redeemed its code as,
        # and only when that binding is *entitled* (the same phone, not merely
        # someone who knows its id). A claimed id that does not agree with the
        # binding is refused -- forwarding it would assert an identity no
        # credential supports. An *unentitled* session that agrees with its own
        # binding is not refused outright: the Android client sends its device
        # header on every request, and a reconnect after a gateway restart must
        # still reach /health and the rest of the surface. It simply forwards
        # no identity, so the backend has nothing to aim a device action at;
        # the outbox itself is refused above. (Found by test: the unbound case
        # was passing the header straight through.)
        if claimed and claimed != bound:
            log.info("gateway refused a device id the session does not own",
                     extra_fields={"session_bound": bound or "<unbound>"})
            raise HTTPException(
                status_code=403,
                detail="This session is not bound to the claimed device.",
            )
        forwarded_device = bound if (bound and can_act) else ""
        session_digest = hashlib.sha256(session_token.encode("utf-8")).hexdigest()[:32]
        if forwarded_device:
            headers["X-Vantage-Device-Id"] = forwarded_device
            # The backend cannot read this process's session table, so the
            # binding is proven by a signature only the gateway can mint.
            headers[DEVICE_ASSERTION_HEADER] = sign_device_assertion(
                session_digest,
                forwarded_device,
            )
            _note_activity(forwarded_device)
        # The surface this session belongs to.
        #
        # The gateway replaces the session token with the master token, so the
        # backend can no longer look the session up and learn that the caller
        # was a phone. It has to be told. Without this, the backend's
        # self-approval guard -- which refuses a *narrow* surface approving its
        # own request -- saw surface "unknown" and let a phone approve its own
        # consequential action. The gateway had already validated the surface
        # (line above); forwarding it is what makes that validation reach the
        # rule it exists to enforce.
        #
        # R9.7 (measured 2026-11-28): this header was forwarded but the backend
        # never read it on /command, so a phone's command was recorded as
        # `surface: master`. Forwarding alone was never enough -- a bare header
        # is a value the caller chooses. So it now travels with a signature over
        # (session, surface, device), and the backend honours it only when that
        # signature verifies. The header stays for readers that already trust
        # it; the proof is what makes it evidence.
        headers["X-Vantage-Surface"] = surface or "unknown"
        proven_surface = surface or "unknown"
        headers[SESSION_PROOF_HEADER] = "|".join((
            session_digest,
            proven_surface,
            forwarded_device,
            sign_session_proof(session_digest, proven_surface, forwarded_device),
        ))

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(
                method=request.method,
                url=target_url,
                headers=headers,
                content=body,
            )

        try:
            content = resp.json()
        except Exception:
            content = {"detail": resp.text[:500]}

        return JSONResponse(content=content, status_code=resp.status_code)

    return app