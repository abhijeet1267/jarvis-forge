"""Shared machinery for the optional interop clients.

This module is the contract's engine. It is imported only when code asks for an
interop client; importing it does no I/O and has no side effects.

Layering:

* ``Transport`` is the one seam that actually talks to a process. Tests inject a
  fake; production uses ``UrllibTransport``. Everything above is pure and
  testable without a network or the real apps.
* ``ServiceClient`` owns version negotiation, envelope validation and the
  outcome taxonomy; :mod:`jarvis.interop.ai_studio` and
  :mod:`jarvis.interop.actionmesh` add only their own request/response shapes on
  top of it.

The outcome taxonomy is the part that must not lie, so it is explicit:

======================  =======================================================
``AVAILABLE``           Reachable, the version is one we speak, a valid answer.
``NOT_CONFIGURED``      No base URL configured. Nothing was attempted.
``UNREACHABLE``         The connection could not be made, or failed *before* the
                        request was sent, so the request provably did not run.
``VERSION_MISMATCH``    The service answered with a contract version we refuse.
``REJECTED``            The service answered, but with a malformed,
                        unauthenticated, or otherwise unacceptable response —
                        or it refused us (401/403). Never silently accepted.
``UNKNOWN``             The request was sent and no definitive answer came back
                        (timeout, or a connection dropped mid-flight). The side
                        effect may or may not have happened. A consequential
                        request in this state is **not** retried.
======================  =======================================================
"""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Mapping, Optional, Tuple

#: The contract version this client speaks. A service may advertise the same
#: major; a different major is a protocol the client does not understand and is
#: refused rather than guessed at.
CONTRACT_VERSION = "1.0"

#: How much of a response body is read, in bytes. A malformed peer must not be
#: able to make this client allocate without bound.
MAX_BODY_BYTES = 256 * 1024

#: The default per-exchange budget. Short, because an optional side service that
#: does not answer promptly must not stall the caller.
DEFAULT_BUDGET_SECONDS = 5.0

#: The most exchanges ``UrllibTransport`` will have in flight at once, process-
#: wide. A timed-out exchange cannot kill its worker thread (Python threads are
#: not killable), so the only way to stop a live-but-slow peer from growing the
#: abandoned-worker set without bound is to refuse to start more work while that
#: many are still outstanding. A refused exchange sent nothing, so it is
#: ``UNREACHABLE`` -- provably did not run -- never ambiguous.
MAX_OUTSTANDING_EXCHANGES = 8

_outstanding_lock = threading.Lock()
_outstanding_count = 0


def outstanding_exchanges() -> int:
    """How many exchanges are currently in flight, including abandoned workers."""
    with _outstanding_lock:
        return _outstanding_count


def _try_acquire_slot() -> bool:
    global _outstanding_count
    with _outstanding_lock:
        if _outstanding_count >= MAX_OUTSTANDING_EXCHANGES:
            return False
        _outstanding_count += 1
        return True


def _release_slot() -> None:
    global _outstanding_count
    with _outstanding_lock:
        _outstanding_count -= 1

class AvailabilityState(str, Enum):
    """What ``discover()`` learned. Each value is a distinct, honest outcome."""

    AVAILABLE = "available"
    NOT_CONFIGURED = "not_configured"
    UNREACHABLE = "unreachable"
    VERSION_MISMATCH = "version_mismatch"
    REJECTED = "rejected"
    #: Only produced by a request, never by discovery: the request may or may not
    #: have run. Kept here because the same word is used across both surfaces.
    UNKNOWN = "unknown"

class EnvelopeError(ValueError):
    """The response was not a well-formed interop envelope."""

@dataclass(frozen=True)
class Discovery:
    """The result of probing a service. Never raises; the state is the answer."""

    state: AvailabilityState
    service: str
    #: The human-readable version the service reported, when it did.
    version: str = ""
    #: What the service says it can do, when it answered usefully.
    capabilities: Tuple[str, ...] = ()
    detail: str = ""
    latency_ms: int = 0
    #: HTTP status of the probe, or 0 when no HTTP exchange happened.
    http_status: int = 0

    @property
    def available(self) -> bool:
        return self.state is AvailabilityState.AVAILABLE

    def as_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state.value,
            "service": self.service,
            "version": self.version,
            "capabilities": list(self.capabilities),
            "detail": self.detail,
            "latency_ms": self.latency_ms,
            "http_status": self.http_status,
        }

# ``Status`` is the outcome of a *request*. It is a separate enum from
# ``AvailabilityState`` on purpose: an availability probe never produces
# ``UNKNOWN`` (probing is not consequential), and a request has no reason to say
# ``NOT_CONFIGURED`` after it was already sent.
class Status(str, Enum):
    SUCCEEDED = "succeeded"
    REJECTED = "rejected"          # the peer answered, but said no / badly
    UNREACHABLE = "unreachable"    # provably did not run
    TIMEOUT = "timeout"            # ambiguous: it may have run
    DROPPED = "dropped"            # ambiguous: the connection died mid-flight
    VERSION_MISMATCH = "version_mismatch"

    @property
    def outcome_known(self) -> bool:
        """Whether the peer definitively did or did not act.

        ``SUCCEEDED`` and ``REJECTED`` mean the request reached a decision;
        ``UNREACHABLE`` and ``VERSION_MISMATCH`` mean it provably did not act;
        ``TIMEOUT`` and ``DROPPED`` mean we cannot say.
        """
        return self is not Status.TIMEOUT and self is not Status.DROPPED

@dataclass(frozen=True)
class TransportResult:
    """A raw exchange with a transport. Deliberately dumb: bytes or an error.

    ``sent`` records whether the request bytes are believed to have left this
    process. It is only ever ``False`` for a failure that provably happened
    before the write (DNS/connect failure, refused connection). Everything after
    that is ambiguous by nature.
    """

    status: int = 0
    body: bytes = b""
    sent: bool = False
    error: Optional[str] = None
    #: True when the failure happened before any bytes were sent.
    connect_failed: bool = False
    #: True when the exchange never started because the outstanding-exchange cap
    #: was already reached. Nothing was sent; this is a refusal, not a failure
    #: of a request that ran.
    saturated: bool = False
    duration_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status >= 200 and self.status < 300 and self.error is None

def budget_seconds(requested: Optional[float]) -> float:
    """Clamp a caller-supplied budget to a sane, bounded value."""
    if requested is None:
        return DEFAULT_BUDGET_SECONDS
    value = float(requested)
    if value <= 0:
        return DEFAULT_BUDGET_SECONDS
    return min(value, 60.0)

class Transport:
    """The one seam that talks to a side service. ``UrllibTransport`` is real."""

    def exchange(self, *, method: str, url: str, headers: Mapping[str, str],
                 body: Optional[bytes], budget: float) -> TransportResult:
        raise NotImplementedError

class UrllibTransport(Transport):
    """The real transport. Redirects are refused: an interop endpoint is local,
    and following a redirect is how a loopback call is turned into a call
    somewhere else — carrying the Authorization header with it."""

    def exchange(self, *, method: str, url: str, headers: Mapping[str, str],
                 body: Optional[bytes], budget: float) -> TransportResult:
        started = time.monotonic()
        request = urllib.request.Request(url, data=body, headers=dict(headers),
                                          method=method)
        # A TOTAL deadline, not a per-socket-read one. ``urlopen``'s ``timeout``
        # is a socket *inactivity* timeout: a server that trickles one byte
        # every ``timeout`` seconds can hold the read open indefinitely. So the
        # blocking exchange runs in a daemon thread and we join it for at most
        # ``budget`` seconds — the same "one sentence, one deadline" rule
        # jarvis.net.http_read enforces (see tests/test_phase34...). On expiry
        # the request was (probably) sent but never answered: ambiguous, never a
        # silent success.
        #
        # The sentence-level budget is captured HERE, in the calling thread:
        # CPython does not copy contextvars into a new thread, so reading
        # ``remaining_budget()`` inside ``run_it`` would always see ``inf`` and
        # the caller's whole-request deadline would never cap this exchange
        # (measured C7-R08, 2026-12-02). Passing the resolved value down keeps
        # the "whichever is smaller wins" rule true.
        from ..net import remaining_budget

        # A refused exchange must not wait for a slot: the caller's deadline is
        # already ticking, and a queue behind abandoned workers would turn one
        # slow peer into an unbounded stall for every other service. The slot is
        # held by the worker and released only when it truly finishes -- after
        # its read fails or its socket times out -- so abandoned workers can
        # never outnumber ``MAX_OUTSTANDING_EXCHANGES``.
        if not _try_acquire_slot():
            duration = int((time.monotonic() - started) * 1000)
            return TransportResult(
                sent=False, connect_failed=True, saturated=True,
                duration_ms=duration,
                error=(f"transport saturated: {MAX_OUTSTANDING_EXCHANGES} "
                       "exchanges are still outstanding; this one was not sent"))

        try:
            socket_timeout = min(float(budget), remaining_budget())
        except BaseException:
            _release_slot()
            raise
        box: dict = {}

        def run_it() -> None:
            try:
                box["result"] = self._exchange_blocking(request, socket_timeout,
                                                        started)
            except BaseException as exc:  # noqa: BLE001 - surfaced below
                box["error"] = exc
            finally:
                _release_slot()

        worker = threading.Thread(target=run_it, daemon=True)
        try:
            worker.start()
        except BaseException:
            _release_slot()
            raise
        worker.join(max(0.0, float(budget)))
        if worker.is_alive():
            # The worker still holds its slot and its socket; it releases the
            # slot in ``run_it``'s ``finally`` once its read gives up. Any
            # ``box["result"]`` it writes later is never read here: this frame
            # has already returned the ambiguous timeout below.
            duration = int((time.monotonic() - started) * 1000)
            return TransportResult(sent=True, duration_ms=duration,
                                   error=f"total deadline ({budget:.1f}s) exceeded")
        if "error" in box:
            raise box["error"]
        return box["result"]  # type: ignore[return-value]

    @staticmethod
    def _no_redirect_opener() -> urllib.request.OpenerDirector:
        """An opener that refuses to follow redirects.

        A loopback service answering ``302 -> http://elsewhere`` must not turn
        this call into a fetch of a remote target, and must not carry the
        ``Authorization`` header to it. The 3xx surfaces as ``HTTPError``. This
        mirrors the openers already installed in ``service_discovery`` and
        ``api/interop_routes``; the transport previously used bare ``urlopen``
        and DID follow a 302 (measured C7-R07, 2026-12-02).
        """
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        return urllib.request.build_opener(_NoRedirect())

    def _exchange_blocking(self, request: urllib.request.Request,
                           socket_timeout: float,
                           started: float) -> TransportResult:
        # The socket cap is the min of this exchange's budget and the caller's
        # remaining sentence budget, resolved by ``exchange`` before the thread
        # was started (a contextvar does not cross into a thread).
        opener = self._no_redirect_opener()
        try:
            with opener.open(request, timeout=socket_timeout) as response:
                raw = response.read(MAX_BODY_BYTES + 1)
                duration = int((time.monotonic() - started) * 1000)
                if len(raw) > MAX_BODY_BYTES:
                    return TransportResult(status=int(getattr(response, "status", 0)),
                                           body=raw[:MAX_BODY_BYTES],
                                           sent=True, duration_ms=duration,
                                           error="response body exceeded the limit")
                return TransportResult(status=int(getattr(response, "status", 200)),
                                       body=raw, sent=True, duration_ms=duration)
        except urllib.error.HTTPError as exc:  # the peer answered with >= 400
            duration = int((time.monotonic() - started) * 1000)
            try:
                # Cap the read like the 2xx path already does: a loopback service
                # answering 500 with a huge body must not allocate without bound.
                raw = exc.read(MAX_BODY_BYTES + 1) or b""
            except Exception:  # noqa: BLE001 - a broken error body is not worth raising
                raw = b""
            finally:
                try:
                    exc.close()
                except Exception:  # noqa: BLE001
                    pass
            return TransportResult(status=int(exc.code), body=raw[:MAX_BODY_BYTES],
                                   sent=True, duration_ms=duration,
                                   error=f"HTTP {exc.code}")
        except (socket.timeout, TimeoutError) as exc:
            duration = int((time.monotonic() - started) * 1000)
            # The request was (probably) sent; the answer never came. Ambiguous.
            return TransportResult(sent=True, duration_ms=duration,
                                   error=f"{type(exc).__name__}: {exc}")
        except urllib.error.URLError as exc:
            duration = int((time.monotonic() - started) * 1000)
            reason = getattr(exc, "reason", exc)
            # A ``URLError`` wrapping a connect-level failure means nothing was
            # sent. Anything else is treated conservatively as ambiguous.
            connect_failed = isinstance(
                reason, (ConnectionRefusedError, socket.gaierror,
                         socket.herror, NotADirectoryError))
            return TransportResult(sent=not connect_failed, duration_ms=duration,
                                   error=f"URLError: {reason}",
                                   connect_failed=connect_failed)
        except Exception as exc:  # noqa: BLE001 - any other transport failure
            duration = int((time.monotonic() - started) * 1000)
            # Unknown failure mode after construction: do not claim it was unsent.
            return TransportResult(sent=True, duration_ms=duration,
                                   error=f"{type(exc).__name__}: {exc}")

@dataclass(frozen=True)
class ParsedEnvelope:
    """A validated response envelope."""

    ok: bool
    version: str
    service: str
    capability: str
    #: The operation-specific payload.
    result: Dict[str, Any] = field(default_factory=dict)
    #: A human-readable error, set only when ``ok`` is False.
    error: str = ""

def _coerce_envelope(raw: bytes) -> ParsedEnvelope:
    """Validate the bytes of a response. Raises ``EnvelopeError`` on trouble.

    The schema is intentionally tiny and strict: an unexpected shape is a
    rejection, never a best-effort guess. That is the point — a malformed answer
    must not be reinterpreted into success.
    """
    if not raw:
        raise EnvelopeError("empty response body")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EnvelopeError(f"response is not UTF-8: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EnvelopeError(f"response is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise EnvelopeError("response is not a JSON object")
    version = data.get("vantage_contract")
    if not isinstance(version, str) or not version:
        raise EnvelopeError("response is missing the vantage_contract version")
    ok = data.get("ok")
    if not isinstance(ok, bool):
        raise EnvelopeError("response is missing a boolean 'ok'")
    service = data.get("service")
    if not isinstance(service, str) or not service:
        raise EnvelopeError("response is missing a service name")
    capability = data.get("capability")
    if not isinstance(capability, str) or not capability:
        raise EnvelopeError("response is missing a capability name")
    result = data.get("result", {})
    if result is None:
        result = {}
    if not isinstance(result, dict):
        raise EnvelopeError("response 'result' must be a JSON object")
    error = data.get("error", "")
    if error is None:
        error = ""
    if not isinstance(error, str):
        raise EnvelopeError("response 'error' must be a string")
    return ParsedEnvelope(ok=ok, version=version, service=service,
                          capability=capability, result=result, error=error)

def version_compatible(peer: str, expected: str = CONTRACT_VERSION) -> bool:
    """Whether this client speaks the peer's contract version.

    Only the major must match; minor differences are tolerated because the
    envelope is additive. A non-numeric or empty version is refused.
    """
    def _major(value: str) -> Optional[int]:
        head = (value or "").split(".", 1)[0].strip()
        return int(head) if head.isdigit() else None

    peer_major = _major(peer)
    expected_major = _major(expected)
    if peer_major is None or expected_major is None:
        return False
    return peer_major == expected_major

def _safe_sentence(text: str, credential: str) -> str:
    """A short sentence safe to show, with the credential scrubbed out."""
    out = (text or "").strip()
    if credential:
        out = out.replace(credential, "[redacted]")
    return out[:400]

class ServiceClient:
    """Base for a side-service client. Owns discovery, calls, and the taxonomy.

    A subclass supplies ``service_name`` and an :meth:`_endpoint` mapping from a
    logical capability name to a URL path. Everything security-relevant —
    credential handling, version negotiation, envelope validation, the
    unknown-vs-unreachable distinction — is implemented once, here.
    """

    service_name: str = "service"
    #: The capability names this client can call. A subclass fills this in.
    capabilities: Tuple[str, ...] = ()

    def __init__(self, *, base_url: str = "", credential: str = "",
                 transport: Optional[Transport] = None,
                 budget: Optional[float] = None,
                 connection_id: str = "", credential_store: Any = None) -> None:
        # ``base_url`` empty is a legitimate, first-class state: the service is
        # not configured. No transport is opened and no DNS is attempted.
        self._base_url = (base_url or "").rstrip("/")
        # The credential is scoped and supplied by the caller. It is never a
        # shared or master token; this class simply forwards what it is given.
        self._credential = credential or ""
        #: The secret a store release just handed out, so ``_scrub`` can remove
        #: it from any peer-echoed text. Empty until a release happens.
        self._active_secret = ""
        # Optional secure-store binding: when a ``connection_id`` and a
        # ``credential_store`` are supplied, the secret is released lazily and
        # ONLY for this client's own service + base_url, so a store entry bound
        # to a different endpoint cannot be used to talk to this one (and vice
        # versa). The secret is fetched at call time, never held in settings.
        self._connection_id = connection_id or ""
        self._credential_store = credential_store
        self._transport = transport or UrllibTransport()
        self._budget = budget_seconds(budget)

    # -- configuration -----------------------------------------------------

    @property
    def display_name(self) -> str:
        """A human-readable name for sentences, e.g. ``AI Studio``."""
        return self.service_name.replace("_", " ").title()

    @property
    def configured(self) -> bool:
        return bool(self._base_url)

    def _endpoint(self, capability: str) -> str:
        raise NotImplementedError

    def _resolved_credential(self) -> str:
        """The secret to send: the explicit one, or one released by the store.

        A store release is bound to this client's service and base_url; if the
        bound service/endpoint does not match, the store raises and no secret is
        sent (the caller sees the error, never a silent unauthenticated call).

        The released secret is remembered in ``_active_secret`` so ``_scrub`` can
        remove it from any text before it leaves the process. Without that, a
        peer that echoed the Authorization header in an error body would have
        its echo shown verbatim in the UI, because ``_scrub`` only knew the
        explicit credential and the store path never sets it.
        """
        if self._credential:
            return self._credential
        if self._connection_id and self._credential_store is not None:
            scoped = self._credential_store.use_credential(
                self._connection_id, expected_service=self.service_name,
                expected_endpoint=self._base_url)
            self._active_secret = scoped.secret
            return scoped.secret
        return ""

    def _headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "X-Interop-Contract": CONTRACT_VERSION}
        credential = self._resolved_credential()
        if credential:
            headers["Authorization"] = f"Bearer {credential}"
        return headers

    def _scrub(self, text: str) -> str:
        secret = self._credential or self._active_secret
        return _safe_sentence(text, secret)

    # -- discovery ---------------------------------------------------------

    def available(self) -> Discovery:
        """Probe the service. Never raises; the returned state is the answer."""
        return self.discover()

    def discover(self) -> Discovery:
        """Ask the service who it is and what it can do.

        The probe is a read-only GET against the service's discovery endpoint.
        It is deliberately *not* proof that any particular capability works;
        that is established by calling it.
        """
        if not self.configured:
            return Discovery(
                state=AvailabilityState.NOT_CONFIGURED, service=self.service_name,
                detail=(f"{self.display_name} is not configured; "
                        "no address was set, so nothing was attempted. "
                        "Vantage runs without it."),
            )
        url = self._base_url + self._endpoint("discover")
        started = time.monotonic()
        try:
            raw = self._transport.exchange(method="GET", url=url,
                                           headers=self._headers(), body=None,
                                           budget=self._budget)
        except Exception as exc:  # noqa: BLE001 - a probe must not raise
            return Discovery(
                state=AvailabilityState.UNREACHABLE, service=self.service_name,
                detail=self._scrub(f"could not probe {self.service_name} "
                                   f"({type(exc).__name__})"),
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        latency = raw.duration_ms or int((time.monotonic() - started) * 1000)

        if not raw.ok:
            # An HTTP status means the peer *answered*, so it is reachable but
            # refused us (e.g. a bad credential) — that is a rejection, not
            # "unreachable". A status of 0 means nothing answered at all
            # (connect failure or timeout), which is genuinely unreachable.
            answered = raw.status >= 400
            state = (AvailabilityState.REJECTED if answered
                     else AvailabilityState.UNREACHABLE)
            return Discovery(
                state=state, service=self.service_name,
                detail=self._scrub(raw.error or "the service did not answer"),
                latency_ms=latency, http_status=raw.status,
            )

        try:
            envelope = _coerce_envelope(raw.body)
        except EnvelopeError as exc:
            # It answered, but not in a shape we speak. That is a rejection, not
            # "unavailable": we know it is running, and we know we cannot talk
            # to it as-is.
            return Discovery(
                state=AvailabilityState.REJECTED, service=self.service_name,
                detail=self._scrub(f"unexpected discovery response: {exc}"),
                latency_ms=latency, http_status=raw.status,
            )

        if not version_compatible(envelope.version):
            return Discovery(
                state=AvailabilityState.VERSION_MISMATCH, service=self.service_name,
                version=envelope.version,
                detail=(f"{self.display_name} speaks contract "
                        f"{envelope.version}; this client speaks {CONTRACT_VERSION}."),
                latency_ms=latency, http_status=raw.status,
            )

        if not envelope.ok:
            return Discovery(
                state=AvailabilityState.REJECTED, service=self.service_name,
                version=envelope.version,
                detail=self._scrub(envelope.error or "the service reported an error"),
                latency_ms=latency, http_status=raw.status,
            )

        caps = envelope.result.get("capabilities", [])
        if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
            return Discovery(
                state=AvailabilityState.REJECTED, service=self.service_name,
                version=envelope.version,
                detail="discovery 'capabilities' must be a list of strings",
                latency_ms=latency, http_status=raw.status,
            )
        version = envelope.result.get("version", "")
        return Discovery(
            state=AvailabilityState.AVAILABLE, service=self.service_name,
            version=str(version) if version else envelope.version,
            capabilities=tuple(caps), latency_ms=latency, http_status=raw.status,
            detail=f"{self.display_name} is reachable.",
        )

    # -- requests ----------------------------------------------------------

    def call(self, capability: str, payload: Mapping[str, Any], *,
             consequential: bool) -> Tuple[Status, ParsedEnvelope, str]:
        """Send one request and classify the outcome without ever guessing.

        Returns ``(status, envelope_or_empty, sentence)``.

        ``consequential`` is honoured in one specific way: a consequential
        request is *never retried here*, and an ambiguous outcome is reported as
        ``TIMEOUT``/``DROPPED`` with a sentence that says the outcome is unknown.
        This method makes exactly one attempt, always. A caller that wants to
        retry must do so itself, with knowledge that it is retrying.
        """
        if not self.configured:
            return (Status.UNREACHABLE, _EMPTY_ENVELOPE,
                    f"{self.display_name} is not configured; "
                    "the request was not sent.")

        url = self._base_url + self._endpoint(capability)
        body = json.dumps(dict(payload), separators=(",", ":")).encode("utf-8")
        started = time.monotonic()
        try:
            raw = self._transport.exchange(method="POST", url=url,
                                           headers=self._headers(), body=body,
                                           budget=self._budget)
        except Exception as exc:  # noqa: BLE001 - classify, never propagate
            # An exception from a well-behaved transport did not happen; treat a
            # failure we cannot place as ambiguous rather than claim it unsent.
            return (Status.DROPPED, _EMPTY_ENVELOPE,
                    self._scrub(f"the {capability} request failed "
                                f"({type(exc).__name__}); its outcome is unknown."))

        # 1. No bytes left this process: the request provably did not run.
        if raw.connect_failed or not raw.sent:
            return (Status.UNREACHABLE, _EMPTY_ENVELOPE,
                    self._scrub(f"could not reach {self.service_name}, so the "
                                f"{capability} request was not sent. "
                                + (raw.error or "")))

        # 2. Bytes were sent but nothing came back: ambiguous by nature.
        if raw.error is not None and raw.status == 0:
            ambiguous = Status.TIMEOUT if _looks_like_timeout(raw.error) else Status.DROPPED
            return (ambiguous, _EMPTY_ENVELOPE,
                    self._scrub(f"the {capability} request was sent but no answer "
                                f"arrived ({raw.error}); its outcome is unknown, "
                                "so it was not retried automatically."))

        # 3. An HTTP error status. 401/403 are a rejected credential; 5xx after a
        #    consequential write is ambiguous (the server may have committed).
        if raw.status >= 400:
            if raw.status in (401, 403):
                return (Status.REJECTED, _EMPTY_ENVELOPE,
                        self._scrub(f"{self.service_name} refused the credential "
                                    f"(HTTP {raw.status}); the request was not run."))
            if raw.status >= 500 and consequential:
                return (Status.DROPPED, _EMPTY_ENVELOPE,
                        self._scrub(f"{self.service_name} answered HTTP {raw.status} "
                                    f"after the {capability} request; its outcome is "
                                    "unknown, so it was not retried automatically."))
            return (Status.REJECTED, _EMPTY_ENVELOPE,
                    self._scrub(f"{self.service_name} refused the {capability} "
                                f"request (HTTP {raw.status})."))

        # 4. A 2xx. It is still only a success once the envelope validates.
        try:
            envelope = _coerce_envelope(raw.body)
        except EnvelopeError as exc:
            # Rejecting a malformed 2xx is the point: never reinterpret garbage
            # as success.
            return (Status.REJECTED, _EMPTY_ENVELOPE,
                    self._scrub(f"{self.service_name} returned an unreadable "
                                f"response ({exc}); it was not accepted."))

        if not version_compatible(envelope.version):
            return (Status.VERSION_MISMATCH, envelope,
                    f"{self.display_name} speaks contract "
                    f"{envelope.version}; this client speaks {CONTRACT_VERSION}. "
                    "The response was refused.")

        if envelope.service != self.service_name:
            return (Status.REJECTED, envelope,
                    f"the response claimed to be from “{envelope.service}”, "
                    f"not {self.service_name}; it was not accepted.")

        if not envelope.ok:
            return (Status.REJECTED, envelope,
                    self._scrub(envelope.error or
                                f"{self.service_name} reported a failure"))

        return (Status.SUCCEEDED, envelope,
                self._scrub(f"the {capability} request succeeded."))

_EMPTY_ENVELOPE = ParsedEnvelope(ok=False, version="", service="", capability="")

def _looks_like_timeout(text: str) -> bool:
    lowered = (text or "").lower()
    return "timeout" in lowered or "timed out" in lowered
