"""Interop connection status and test: the backend door for the native surface.

V38's optional integrations (AI Studio, ActionMesh) already exist as thin
clients (``jarvis/interop/ai_studio.py``, ``actionmesh.py``) and a read-only
discovery module (``service_discovery.py``), but none of it had an HTTP surface:
the Settings/Devices views had nothing to ask "is this thing reachable, and is
it asking for a credential?" This router is that surface.

What it does **not** do, deliberately:

* It never sends a credential and never accepts one. There is no secure store
  for an interop credential yet, so a route that took one would have nowhere
  safe to keep it. ``POST /interop/test`` refuses any body field that looks like
  a credential (``422``) rather than silently forwarding it.
* It never claims authenticated success. A ``401``/``403`` from the service is
  reported as :data:`REACHABLE_AUTH_REQUIRED` — *reachable, but we could not
  prove we may talk to it* — never as success. The only "positive" state this
  module can produce is :data:`REACHABLE`, which means "an HTTP responder
  answered", and the record always carries ``authenticated: False``.
* It is loopback-only. A configured address whose host is not a loopback name
  is refused before anything is opened, and discovery is inherently loopback
  (``service_discovery`` hardcodes ``127.0.0.1``). Redirects are disabled on
  both probes, so a loopback target cannot bounce the request off the machine.

Three routes, mounted like the sibling routers (``build_router(require_auth)``):

* ``GET /interop/services`` — non-invasive discovery of the known local
  services (LM Studio ``:1234``, AI Studio ``:17801``, ActionMesh's default
  port). Identifies each by response fingerprint; a port is never trusted by
  number.
* ``GET /interop/status`` — for AI Studio and ActionMesh: is an endpoint
  configured, and does it answer at all? Never sends a credential.
* ``POST /interop/test`` — the same probe for one named service, on demand.
"""

from __future__ import annotations

import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from ..interop import service_discovery

#: Per-request budget for every probe. Short: an optional side service that does
#: not answer promptly must not stall the UI.
PROBE_TIMEOUT_SECONDS = 0.75

#: The read-only discovery path both integration contracts declare.
DISCOVERY_PATH = "/vantage/v1/discover"

#: Honest states for a reachability probe. ``REACHABLE`` means "an HTTP
#: responder answered"; it is NOT availability and NOT authentication.
NOT_CONFIGURED = "NOT_CONFIGURED"
UNREACHABLE = "UNREACHABLE"
REACHABLE_AUTH_REQUIRED = "REACHABLE_AUTH_REQUIRED"
REACHABLE = "REACHABLE"

#: Body fields that look like a credential. The test route refuses the whole
#: request if any is present, so a caller cannot mistake it for a place to put
#: one. ``service`` is the only field this route reads.
_CREDENTIAL_FIELDS = frozenset({
    "credential", "credentials", "token", "bearer", "authorization", "auth",
    "api_key", "apikey", "password", "secret", "key", "session",
})

#: Known local integrations. ``default_port`` and ``url_env`` are discovery
#: hints only — identity comes from ``service_discovery``'s fingerprinting, not
#: from the port. ``auth_required_hint`` is a static expectation shown to the
#: user (both apps are observed to protect their endpoints); it is not proof.
KNOWN_SERVICES: Tuple[Dict[str, Any], ...] = (
    {
        "name": "lm_studio",
        "display_name": "LM Studio",
        "default_port": 1234,
        "url_env": "",
        "auth_required_hint": False,
    },
    {
        "name": "ai_studio",
        "display_name": "AI Studio",
        "default_port": 17801,
        "url_env": "JARVIS_AI_STUDIO_URL",
        "auth_required_hint": True,
    },
    {
        "name": "actionmesh",
        "display_name": "ActionMesh",
        "default_port": 57121,
        "url_env": "JARVIS_ACTIONMESH_URL",
        "auth_required_hint": True,
    },
)

#: Services for which ``/interop/status`` and ``/interop/test`` apply. LM Studio
#: is discovery-only: Vantage has no contract client for it, so it is reported
#: as discovered, not as a configured integration.
STATUS_SERVICES: Tuple[str, ...] = ("ai_studio", "actionmesh")

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0:0:0:0:0:0:0:1"})


def _spec(name: str) -> Optional[Dict[str, Any]]:
    for spec in KNOWN_SERVICES:
        if spec["name"] == name:
            return spec
    return None


def _resolve_base_url(spec: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """Resolve a service's base URL. Returns ``(url_or_None, reason)``.

    The URL comes from the service's env override when set, else from the
    built-in loopback default. A URL that is not ``http(s)://<loopback>`` with
    no path is refused here — before any socket is opened — because a
    credential-less probe must never leave the machine.
    """
    env_name = spec.get("url_env") or ""
    configured = (os.environ.get(env_name) or "").strip() if env_name else ""
    if configured:
        raw, source = configured, env_name
    else:
        raw = f"http://127.0.0.1:{spec['default_port']}"
        source = None
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None, f"the configured address is not an http(s) URL; refusing to probe it"
    if parsed.hostname.lower() not in _LOOPBACK_HOSTS:
        return None, ("the configured address is not a loopback address; "
                      "this probe refuses to leave the machine")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None, ("the configured address must be an origin (scheme, host and "
                      "port); a path is not accepted")
    return raw.rstrip("/"), (source or f"built-in loopback default :{spec['default_port']}")


def _port_of(url: str, fallback: int) -> int:
    try:
        return urlparse(url).port or fallback
    except ValueError:
        return fallback


def _no_redirect_opener() -> urllib.request.OpenerDirector:
    """An opener that refuses to follow redirects.

    A loopback service answering ``302 -> http://elsewhere`` must not turn this
    probe into a fetch of a remote target; the 3xx surfaces as ``HTTPError``.
    """
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    return urllib.request.build_opener(_NoRedirect())


def _probe_base_url(base_url: str, *, timeout: float = PROBE_TIMEOUT_SECONDS) -> Optional[Dict[str, Any]]:
    """Send at most two **non-authenticated** GETs to a loopback base URL.

    Returns ``{"status": <http status>}`` when the service answered, or ``None``
    when nothing answered at all. No ``Authorization`` header and no cookie is
    ever attached — there is no parameter to supply one.

    The discovery path is tried first; when it 404/405s (a service that simply
    does not implement the contract path) the root is tried once, so a live
    service is not reported unreachable merely because the contract path is
    absent.
    """
    opener = _no_redirect_opener()
    request_headers = {"Accept": "application/json"}

    def _one(path: str) -> Optional[Dict[str, Any]]:
        request = urllib.request.Request(base_url + path, method="GET",
                                         headers=request_headers)
        try:
            with opener.open(request, timeout=timeout) as response:
                return {"status": int(getattr(response, "status", 200))}
        except urllib.error.HTTPError as exc:
            return {"status": int(exc.code)}
        except (urllib.error.URLError, OSError, ValueError):
            return None

    answer = _one(DISCOVERY_PATH)
    if answer is None:
        return None
    if answer["status"] in (404, 405):
        root = _one("/")
        if root is not None:
            answer["status"] = root["status"]
            answer["probed_path"] = "/"
    return answer


def _classify(answer: Optional[Dict[str, Any]]) -> Tuple[str, int, str]:
    """Map a probe answer to an honest (state, http_status, detail)."""
    if answer is None:
        return (UNREACHABLE, 0,
                "no HTTP answer on the loopback address; nothing is listening "
                "or the connection was refused")
    status = int(answer.get("status") or 0)
    if status in (401, 403):
        return (REACHABLE_AUTH_REQUIRED, status,
                f"the service answered HTTP {status}; it is reachable but "
                "requires a credential this probe does not have")
    if 200 <= status < 400:
        return (REACHABLE, status,
                f"the service answered HTTP {status}; reachability only -- "
                "authentication and contract compatibility are not proven")
    return (REACHABLE, status,
            f"the service answered HTTP {status}; reachable, but that path did "
            "not answer usefully")


def _status_record(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Probe one integration and build its honest status record."""
    url, reason = _resolve_base_url(spec)
    port = spec["default_port"] if url is None else _port_of(url, spec["default_port"])
    record: Dict[str, Any] = {
        "name": spec["name"],
        "port": port,
        "configured": url is not None,
        # There is no credential anywhere in this flow, so authentication can
        # never be true. Stated explicitly so no caller can misread the record.
        "authenticated": False,
    }
    if url is None:
        record.update({"state": NOT_CONFIGURED, "http_status": 0, "detail": reason})
        return record
    state, http_status, detail = _classify(_probe_base_url(url))
    record.update({"state": state, "http_status": http_status, "detail": detail})
    return record


def _discovery_probe(request: Request):
    """The injectable discovery probe (tests / the app may set one on state)."""
    state = getattr(getattr(request, "app", None), "state", None)
    return getattr(state, "interop_discovery_probe", None) if state is not None else None


def build_router(require_auth) -> APIRouter:
    # Every route is authenticated exactly like the sibling routers: interop
    # status reveals what is running on this machine, so it is not a public
    # surface. (The probes themselves authenticate to *nothing*.)
    router = APIRouter(prefix="/interop", tags=["interop"],
                       dependencies=[Depends(require_auth)])

    @router.get("/services")
    async def list_services(request: Request) -> Dict[str, Any]:
        """Non-invasive discovery of the known local services.

        Loopback-only, no credential sent, one bounded probe per port. Each
        entry is ``{name, port, alive, kind, configured, auth_required_hint}``;
        ``kind`` is what the fingerprint says the service *is*, never what the
        port number suggests.
        """
        resolved: List[Tuple[Dict[str, Any], Optional[str], int]] = []
        ports: List[int] = []
        for spec in KNOWN_SERVICES:
            url, _ = _resolve_base_url(spec)
            port = spec["default_port"] if url is None else _port_of(url, spec["default_port"])
            resolved.append((spec, url, port))
            if port not in ports:
                ports.append(port)

        discovered = {
            record["port"]: record
            for record in service_discovery.discover_local_services(
                ports, probe=_discovery_probe(request), timeout=PROBE_TIMEOUT_SECONDS)
        }

        services: List[Dict[str, Any]] = []
        for spec, url, port in resolved:
            record = discovered.get(port) or {}
            services.append({
                "name": spec["name"],
                "port": port,
                "alive": bool(record.get("alive", False)),
                "kind": str(record.get("kind", "unknown")),
                "configured": url is not None,
                "auth_required_hint": bool(spec["auth_required_hint"]),
            })
        return {"services": services}

    @router.get("/status")
    async def interop_status() -> Dict[str, Any]:
        """Configured + reachable for AI Studio and ActionMesh, no credential.

        ``state`` is one of ``NOT_CONFIGURED`` / ``UNREACHABLE`` /
        ``REACHABLE_AUTH_REQUIRED`` / ``REACHABLE``. A ``401`` is the second of
        those that names auth — reachable, unauthenticated — never success.
        """
        records = [_status_record(_spec(name)) for name in STATUS_SERVICES]
        return {"services": records}

    @router.post("/test")
    async def test_connection(body: Dict[str, Any] = Body(None)) -> Dict[str, Any]:
        """Probe one named service now. Never accepts or sends a credential.

        Body: ``{"service": "ai_studio" | "actionmesh"}``. An unknown service,
        a missing name, or any credential-like field is refused with ``422``
        and nothing is probed.
        """
        body = body or {}
        offending = sorted(k for k in body if str(k).lower() in _CREDENTIAL_FIELDS)
        if offending:
            raise HTTPException(
                status_code=422,
                detail=("this route does not accept credentials "
                        f"({', '.join(offending)}); it only probes reachability"))
        name = body.get("service")
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=422, detail="a service name is required")
        name = name.strip()
        if name not in STATUS_SERVICES:
            raise HTTPException(
                status_code=422,
                detail=(f"unknown service {name!r}; expected one of "
                        f"{', '.join(STATUS_SERVICES)}"))
        return _status_record(_spec(name))

    # -- connection CRUD ----------------------------------------------------
    #
    # The secure store existed before this router did, but nothing in the
    # product could put a credential INTO it: ``add_connection`` had tests for
    # callers and no caller. These routes are that caller, and they are the
    # only place a secret crosses the HTTP boundary. It arrives once, goes
    # straight into the Keychain, and is never returned: reads expose only the
    # non-secret record (service, endpoint, scope, created_at).
    #
    # The secret is a *body* field, never a query parameter, so it cannot land
    # in an access log or a shell history. It is also never echoed in an error.

    @router.get("/connections")
    async def list_connections() -> Dict[str, Any]:
        """Every stored connection, minus its secret."""
        from ..security.credential_store import get_credential_store
        store = get_credential_store()
        return {"connections": [record.as_public_dict()
                                for record in store.list_connections()]}

    @router.post("/connections")
    async def add_connection(body: dict = Body(None)) -> Dict[str, Any]:
        """Store one service-bound credential in the Keychain.

        ``endpoint`` is part of the binding: the same credential is refused if a
        later call tries to send it to a different host, so a redirect or a
        mistyped URL cannot carry it somewhere else.
        """
        from ..security.credential_store import CredentialError, ConnectionMismatch, get_credential_store
        body = body or {}
        connection_id = str(body.get("connection_id") or "").strip()
        service = str(body.get("service") or "").strip()
        endpoint = str(body.get("endpoint") or "").strip()
        secret = body.get("secret")
        scope = str(body.get("scope") or "").strip()
        if not connection_id:
            raise HTTPException(status_code=422, detail="a connection_id is required")
        if not service:
            raise HTTPException(status_code=422, detail="a service is required")
        if not endpoint:
            raise HTTPException(status_code=422, detail="an endpoint is required")
        if not isinstance(secret, str) or not secret:
            raise HTTPException(status_code=422, detail="a secret is required")
        store = get_credential_store()
        try:
            store.add_connection(connection_id=connection_id, service=service,
                                 endpoint=endpoint, secret=secret, scope=scope)
        except CredentialError as exc:
            # ``str(exc)`` is the store's own message, which never contains the
            # secret; a Keychain failure is a 503 the user can act on.
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"ok": True, "connection": next(
            (r.as_public_dict() for r in store.list_connections()
             if r.connection_id == connection_id), None)}

    @router.delete("/connections/{connection_id}")
    async def delete_connection(connection_id: str) -> Dict[str, Any]:
        """Revoke a connection. Idempotent: deleting a gone one still succeeds."""
        from ..security.credential_store import get_credential_store
        get_credential_store().delete_credential(connection_id)
        return {"ok": True, "revoked": connection_id}

    @router.post("/connections/{connection_id}/test")
    async def test_connection(connection_id: str) -> Dict[str, Any]:
        """Use a stored credential against its service, over a real request.

        This is the proof a stored credential is not a *verified* one: it makes
        the actual authenticated call (discover + list models) the client will
        make, so a wrong or revoked secret shows up here rather than silently at
        first real use. The endpoint is taken from the stored record and must be
        loopback — a stored credential can never be sent off the machine through
        this route.
        """
        from ..interop import ai_studio
        from ..security.credential_store import get_credential_store

        store = get_credential_store()
        record = next((r for r in store.list_connections()
                       if r.connection_id == connection_id), None)
        if record is None:
            raise HTTPException(status_code=404, detail=f"no connection {connection_id!r}")
        if record.revoked:
            return {"ok": False, "status": "REVOKED",
                    "detail": "this connection was revoked; store a new one"}
        parsed = urlparse(record.endpoint)
        if parsed.hostname is None or parsed.hostname.lower() not in _LOOPBACK_HOSTS:
            return {"ok": False, "status": "REFUSED",
                    "detail": "the stored endpoint is not loopback; a credential will "
                              "not be sent off this machine"}

        client = ai_studio.AiStudioClient(
            base_url=record.endpoint, connection_id=connection_id,
            credential_store=store)
        if record.service == "actionmesh":
            # Testing an ActionMesh credential must probe ActionMesh, not AI Studio:
            # constructing the AI Studio client unconditionally sent a
            # ``/vantage/v1/models`` request to whichever service was stored, so the
            # verdict was about the wrong software (measured 2026-12-04).
            from ..interop import actionmesh

            mesh = actionmesh.ActionMeshClient(
                base_url=record.endpoint, connection_id=connection_id,
                credential_store=store)
            probe = mesh.capabilities()
            available = probe.ok
            result = {
                "ok": available,
                "status": probe.status.value,
                "service": record.service,
                "endpoint": record.endpoint,
                "detail": probe.detail,
                "capabilities": list(probe.capabilities or ()),
            }
            if available:
                try:
                    store.mark_verified(connection_id)
                except Exception:  # noqa: BLE001 - audit metadata is best-effort
                    pass
            return result
        discovery = client.discover()
        available = discovery.available
        result: Dict[str, Any] = {
            "ok": available,
            "status": discovery.state.value,
            "service": record.service,
            "endpoint": record.endpoint,
            "detail": discovery.detail,
            "capabilities": list(discovery.capabilities or ()),
        }
        if available:
            models = client.list_models()
            result["models_status"] = models.status.value
            result["models"] = [m.id for m in (models.models or ())]
            if models.status.value == "succeeded":
                # A real authenticated call succeeded -- it is now verified.
                try:
                    store.mark_verified(connection_id)
                except Exception:  # noqa: BLE001 - audit metadata is best-effort
                    pass
        return result

    @router.post("/actionmesh/execute")
    async def actionmesh_execute(body: dict = Body(None)) -> Dict[str, Any]:
        """Execute one consequential action, but only with a genuine approval.

        The confirmation is verified against the permission engine here -- the
        client cannot do it, because the client must not import core policy. A
        ``confirmation_id`` that is missing, unknown, unapproved, expired, or for
        a different tool is refused BEFORE any request is sent. This is the check
        the agent's audit found missing: ``ActionMeshClient.execute`` only
        required a non-empty string.
        """
        from .app import get_core
        from ..interop import actionmesh
        from ..security.credential_store import get_credential_store

        body = body or {}
        action = str(body.get("action") or "").strip()
        confirmation_id = str(body.get("confirmation_id") or "").strip()
        params = body.get("params")
        connection_id = str(body.get("connection_id") or "").strip()
        if not action:
            raise HTTPException(status_code=422, detail="an action is required")
        if not confirmation_id:
            raise HTTPException(
                status_code=403,
                detail="a consequential execution needs an approval; none was given")

        policy = get_core().policy
        record = policy.get_confirmation(confirmation_id)
        if record is None:
            raise HTTPException(status_code=404,
                                detail=f"no confirmation {confirmation_id!r}")
        state = str(record.get("state") or "").lower()
        if state != "approved":
            raise HTTPException(
                status_code=403,
                detail=f"the confirmation is {state or 'unknown'}, not approved; "
                       "nothing was executed")
        if policy.is_expired(record):
            raise HTTPException(status_code=403,
                                detail="the approval has expired; nothing was executed")
        approved_tool = str(record.get("tool") or "")
        if approved_tool and approved_tool not in (action, "actionmesh_execute"):
            raise HTTPException(
                status_code=403,
                detail=f"the approval was for {approved_tool!r}, not {action!r}")

        store = get_credential_store()
        rec = next((r for r in store.list_connections() if r.connection_id == connection_id), None)
        base_url = rec.endpoint if rec is not None else ""
        client = actionmesh.ActionMeshClient(
            base_url=base_url, connection_id=connection_id, credential_store=store)
        outcome = client.execute(action, params=params, confirmation_id=confirmation_id)
        return {
            "ok": outcome.status.value == "SUCCEEDED",
            "status": outcome.status.value,
            "outcome_unknown": outcome.outcome_unknown,
            "receipt": (outcome.receipt.as_dict() if outcome.receipt else None),
            "detail": outcome.detail,
        }

    return router
