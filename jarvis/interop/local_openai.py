"""Real client for a **local, OpenAI-compatible** model server (e.g. LM Studio).

This is the *live* counterpart to :mod:`jarvis.interop.ai_studio`. That module
speaks Vantage's own versioned envelope (``vantage_contract``) against a declared
``/vantage/v1/*`` contract shape. A local LM Studio (or any OpenAI-compatible
server) does **not** speak that envelope: it exposes the OpenAI HTTP schema —

    GET  /v1/models           → {"object": "list", "data": [{"id": ...}, ...]}
    POST /v1/chat/completions → {"choices": [{"message": {"content": ...}}], ...}

Trying to force those responses through the Vantage envelope would (correctly)
classify every real answer as ``REJECTED``, because a valid LM Studio response has
no ``vantage_contract`` field. So this module reuses the parts of the contract
that *do* fit — the ``Transport`` seam, ``TransportResult``, the ``Status`` outcome
taxonomy, ``Discovery``/``AvailabilityState`` and ``budget_seconds`` — and parses
the OpenAI schema itself, strictly.

Rules that hold here (the same ones the rest of the package enforces):

1. **Loopback only.** The base URL is validated to a loopback host at
   construction, and :class:`LocalOpenAITransport` re-checks every URL before it
   connects. A non-loopback host is refused *before* any bytes are sent, so a
   bearer token or prompt can never be sent off the machine.
2. **A scoped credential is optional and never the master token.** No
   ``Authorization`` header is sent unless the caller supplies one explicitly.
3. **No I/O at import or construction time.** Nothing connects until an operation
   is called.
4. **Honest degradation.** A dead port is ``UNREACHABLE`` (provably unsent); a
   timeout after send is ambiguous (``TIMEOUT``/``DROPPED``) and a consequential
   inference is **not** retried; a malformed 2xx is ``REJECTED``, never accepted
   as an empty success.
5. **Exactly one exchange per operation.** Bounded budgets, no retry loops.

This module does not load, unload or enumerate the *loaded* state of models —
that is the server's job. :meth:`LocalOpenAIClient.list_models` lists what the
server advertises; nothing is unloaded.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple

from ._base import (
    MAX_BODY_BYTES,
    AvailabilityState,
    Discovery,
    Status,
    Transport,
    TransportResult,
    budget_seconds,
)

#: The address a local LM Studio serves the OpenAI API on by default.
DEFAULT_BASE_URL = "http://127.0.0.1:1234"

#: Inference gets a longer budget than the package default: a cold model load can
#: take a few seconds before the first token. Still bounded and well under the
#: 60 s ceiling enforced by :func:`budget_seconds`.
DEFAULT_INFERENCE_BUDGET_SECONDS = 30.0

#: Discovery is read-only and cheap; a hung server must not stall a probe.
DISCOVERY_BUDGET_SECONDS = 8.0

_LOOPBACK_NAMES = frozenset({"localhost", "localhost.localdomain"})

def _is_loopback_host(host: str) -> bool:
    """True only for a loopback host (``localhost`` / ``127.0.0.0/8`` / ``::1``)."""
    if not host:
        return False
    if host.lower() in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False

def _require_loopback_base_url(base_url: str) -> None:
    """Refuse (raise ``ValueError``) a base URL that is not loopback or not http(s)."""
    parts = urllib.parse.urlsplit(base_url)
    if parts.scheme not in ("http", "https"):
        raise ValueError(
            f"local OpenAI base URL must be http/https, not {parts.scheme!r}")
    if not _is_loopback_host(parts.hostname or ""):
        raise ValueError(
            "local OpenAI base URL must point at a loopback host "
            f"(localhost / 127.0.0.0/8 / ::1); {parts.hostname!r} is refused so no "
            "prompt or credential can leave this machine")

class LocalOpenAITransport(Transport):
    """The real network seam for a local OpenAI-compatible server.

    Uses the stdlib ``http.client`` directly (no third-party HTTP library) so the
    sent/unsent distinction is explicit and redirects are never followed. It
    refuses any non-loopback URL before connecting, as defence in depth on top of
    the constructor's check.
    """

    def exchange(self, *, method: str, url: str, headers: Mapping[str, str],
                 body: Optional[bytes], budget: float) -> TransportResult:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if not _is_loopback_host(host):
            # Provably unsent: we never opened a socket to a non-loopback peer.
            return TransportResult(
                sent=False, connect_failed=True,
                error=f"refused: {host!r} is not a loopback host")
        scheme = parts.scheme or "http"
        if scheme not in ("http", "https"):
            return TransportResult(
                sent=False, connect_failed=True,
                error=f"refused: unsupported scheme {scheme!r}")
        port = parts.port or (443 if scheme == "https" else 80)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"

        started = time.monotonic()
        connection_cls = (http.client.HTTPSConnection if scheme == "https"
                          else http.client.HTTPConnection)
        conn = connection_cls(host, port, timeout=budget)
        try:
            # Phase 1: connect. A failure here provably happened before any bytes
            # of the request were written, so it is UNREACHABLE, not ambiguous.
            try:
                conn.connect()
            except (ConnectionRefusedError, socket.gaierror, socket.herror,
                    ConnectionError, OSError) as exc:
                duration = int((time.monotonic() - started) * 1000)
                return TransportResult(sent=False, connect_failed=True,
                                       duration_ms=duration,
                                       error=f"{type(exc).__name__}: {exc}")
            # Phase 2: send + receive. From here the request may have run.
            try:
                conn.request(method, path, body=body, headers=dict(headers))
                response = conn.getresponse()
                status = int(getattr(response, "status", 0))
                raw = response.read(MAX_BODY_BYTES + 1)
                duration = int((time.monotonic() - started) * 1000)
                if len(raw) > MAX_BODY_BYTES:
                    return TransportResult(status=status, body=raw[:MAX_BODY_BYTES],
                                           sent=True, duration_ms=duration,
                                           error="response body exceeded the limit")
                return TransportResult(status=status, body=raw, sent=True,
                                       duration_ms=duration)
            except (socket.timeout, TimeoutError) as exc:
                duration = int((time.monotonic() - started) * 1000)
                return TransportResult(sent=True, duration_ms=duration,
                                       error=f"{type(exc).__name__}: {exc}")
            except (ConnectionError, OSError, http.client.HTTPException) as exc:
                duration = int((time.monotonic() - started) * 1000)
                return TransportResult(sent=True, duration_ms=duration,
                                       error=f"{type(exc).__name__}: {exc}")
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001 - close best-effort
                pass

# ---------------------------------------------------------------------------
# Typed results
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LocalModel:
    """One entry from the server's ``/v1/models`` list."""

    id: str
    owned_by: str = ""

@dataclass(frozen=True)
class ModelsResult:
    status: Status
    models: Tuple[LocalModel, ...] = ()
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status is Status.SUCCEEDED

@dataclass(frozen=True)
class InferenceResult:
    status: Status
    text: str = ""
    model_id: str = ""
    finish_reason: str = ""
    #: True when the request was sent but no definitive answer came back, so it
    #: may or may not have consumed compute. Never retried by this client.
    outcome_unknown: bool = False
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status is Status.SUCCEEDED

def _looks_like_timeout(text: str) -> bool:
    lowered = (text or "").lower()
    return "timeout" in lowered or "timed out" in lowered

def _parse_json_object(raw: bytes) -> Dict[str, Any]:
    """Strictly decode a JSON object. Raises ``ValueError`` on anything else.

    A malformed body must never be reinterpreted into a result.
    """
    if not raw:
        raise ValueError("empty response body")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"response is not UTF-8: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"response is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("response is not a JSON object")
    return data

class LocalOpenAIClient:
    """Thin, strict client for a local OpenAI-compatible model server.

    Construct with ``base_url`` (loopback only). ``transport`` is injectable so
    tests can prove the classification logic offline; the default is the real
    :class:`LocalOpenAITransport`.
    """

    service_name = "local_openai"
    capabilities = ("list_models", "chat_completions")

    def __init__(self, *, base_url: str = DEFAULT_BASE_URL,
                 transport: Optional[Transport] = None,
                 budget: Optional[float] = None,
                 credential: str = "") -> None:
        self._base_url = (base_url or "").rstrip("/")
        # Loopback is enforced up front; an empty base URL is the first-class
        # "not configured" state and is not validated as a URL.
        if self._base_url:
            _require_loopback_base_url(self._base_url)
        # Scoped credential only. We never read the Vantage master token; if the
        # caller passes nothing, no Authorization header is ever sent.
        self._credential = credential or ""
        self._transport = transport or LocalOpenAITransport()
        self._budget = budget_seconds(
            budget if budget is not None else DEFAULT_INFERENCE_BUDGET_SECONDS)

    # -- configuration -----------------------------------------------------

    @property
    def display_name(self) -> str:
        return "Local OpenAI server"

    @property
    def configured(self) -> bool:
        return bool(self._base_url)

    def _headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self._credential:
            headers["Authorization"] = f"Bearer {self._credential}"
        return headers

    def _scrub(self, text: str) -> str:
        out = (text or "").strip()
        if self._credential:
            out = out.replace(self._credential, "[redacted]")
        return out[:400]

    # -- exchange classification (one attempt, no retry) -------------------

    def _exchange(self, method: str, path: str, *, body: Optional[bytes],
                  budget: float) -> TransportResult:
        url = self._base_url + path
        return self._transport.exchange(method=method, url=url,
                                        headers=self._headers(), body=body,
                                        budget=budget)

    def _classify(self, raw: TransportResult, *, consequential: bool,
                  capability: str) -> Tuple[Status, str]:
        """Map a raw exchange to a ``Status`` and a human sentence. Never guesses."""
        if raw.connect_failed or not raw.sent:
            return (Status.UNREACHABLE,
                    self._scrub(f"could not reach the {self.display_name}, so the "
                                f"{capability} request was not sent. "
                                + (raw.error or "")))
        if raw.error is not None and raw.status == 0:
            ambiguous = (Status.TIMEOUT if _looks_like_timeout(raw.error)
                         else Status.DROPPED)
            return (ambiguous,
                    self._scrub(f"the {capability} request was sent but no answer "
                                f"arrived ({raw.error}); its outcome is unknown, so "
                                "it was not retried automatically."))
        if raw.status >= 400:
            if raw.status in (401, 403):
                return (Status.REJECTED,
                        self._scrub(f"the server refused the credential "
                                    f"(HTTP {raw.status}); the request was not run."))
            if raw.status >= 500 and consequential:
                return (Status.DROPPED,
                        self._scrub(f"the server answered HTTP {raw.status} after "
                                    f"the {capability} request; its outcome is "
                                    "unknown, so it was not retried automatically."))
            return (Status.REJECTED,
                    self._scrub(f"the server refused the {capability} request "
                                f"(HTTP {raw.status})."))
        if raw.error is not None:
            return (Status.REJECTED,
                    self._scrub(f"the {capability} response was unacceptable "
                                f"({raw.error})."))
        if raw.status < 200 or raw.status >= 300:
            return (Status.REJECTED,
                    self._scrub(f"the {capability} request got HTTP {raw.status}."))
        return (Status.SUCCEEDED, "")

    # -- discovery ---------------------------------------------------------

    def discover(self) -> Discovery:
        """Probe the server. Never raises; the returned state is the answer."""
        if not self.configured:
            return Discovery(
                state=AvailabilityState.NOT_CONFIGURED, service=self.service_name,
                detail=(f"{self.display_name} is not configured; no address was "
                        "set, so nothing was attempted."))
        started = time.monotonic()
        try:
            raw = self._exchange("GET", "/v1/models", body=None,
                                 budget=min(self._budget, DISCOVERY_BUDGET_SECONDS))
        except Exception as exc:  # noqa: BLE001 - a probe must not raise
            return Discovery(
                state=AvailabilityState.UNREACHABLE, service=self.service_name,
                detail=self._scrub(f"could not probe {self.service_name} "
                                   f"({type(exc).__name__})"),
                latency_ms=int((time.monotonic() - started) * 1000))
        latency = raw.duration_ms or int((time.monotonic() - started) * 1000)
        status, detail = self._classify(raw, consequential=False, capability="probe")

        # A probe is never consequential, so an ambiguous outcome is simply
        # "could not confirm the server is up" — report UNREACHABLE, not UNKNOWN.
        if status is Status.UNREACHABLE or status in (Status.TIMEOUT, Status.DROPPED):
            return Discovery(state=AvailabilityState.UNREACHABLE,
                             service=self.service_name, detail=detail,
                             latency_ms=latency, http_status=raw.status)
        if status is Status.REJECTED:
            return Discovery(state=AvailabilityState.REJECTED,
                             service=self.service_name, detail=detail,
                             latency_ms=latency, http_status=raw.status)
        try:
            data = _parse_json_object(raw.body)
        except ValueError as exc:
            return Discovery(state=AvailabilityState.REJECTED,
                             service=self.service_name,
                             detail=self._scrub(f"unexpected discovery response: {exc}"),
                             latency_ms=latency, http_status=raw.status)
        if not isinstance(data.get("data"), list):
            return Discovery(state=AvailabilityState.REJECTED,
                             service=self.service_name,
                             detail="discovery response had no 'data' list; it was refused.",
                             latency_ms=latency, http_status=raw.status)
        return Discovery(
            state=AvailabilityState.AVAILABLE, service=self.service_name,
            version="openai-compatible/1", capabilities=self.capabilities,
            latency_ms=latency, http_status=raw.status,
            detail=f"{self.display_name} is reachable.")

    # -- operations --------------------------------------------------------

    def list_models(self) -> ModelsResult:
        """List the models the server advertises (read-only; loads nothing)."""
        if not self.configured:
            return ModelsResult(status=Status.UNREACHABLE,
                                detail="not configured; nothing was attempted.")
        try:
            raw = self._exchange("GET", "/v1/models", body=None,
                                 budget=min(self._budget, DISCOVERY_BUDGET_SECONDS))
        except Exception as exc:  # noqa: BLE001 - classify, never propagate
            return ModelsResult(status=Status.DROPPED,
                                detail=self._scrub(
                                    f"the list-models request failed "
                                    f"({type(exc).__name__}); its outcome is unknown."))
        status, detail = self._classify(raw, consequential=False,
                                        capability="list-models")
        if status is not Status.SUCCEEDED:
            return ModelsResult(status=status, detail=detail)
        try:
            data = _parse_json_object(raw.body)
        except ValueError as exc:
            return ModelsResult(status=Status.REJECTED,
                                detail=self._scrub(f"unreadable model list: {exc}"))
        entries = data.get("data")
        if not isinstance(entries, list):
            return ModelsResult(
                status=Status.REJECTED,
                detail="the model list had no 'data' array; it was refused.")
        models = []
        for entry in entries:
            if not isinstance(entry, Mapping):
                return ModelsResult(
                    status=Status.REJECTED,
                    detail="a model entry was not a JSON object; it was refused.")
            model_id = entry.get("id")
            if not isinstance(model_id, str) or not model_id:
                return ModelsResult(
                    status=Status.REJECTED,
                    detail="a model entry was missing a non-empty string 'id'; "
                           "it was refused.")
            owned_by = entry.get("owned_by", "")
            models.append(LocalModel(id=model_id,
                                     owned_by=owned_by if isinstance(owned_by, str)
                                     else ""))
        return ModelsResult(status=Status.SUCCEEDED, models=tuple(models),
                            detail=detail)

    def infer(self, prompt: str, *, model: str = "",
              max_tokens: Optional[int] = None) -> InferenceResult:
        """Request **one** chat completion.

        Consequential (spends compute, non-idempotent): if the request is sent and
        the outcome is ambiguous, the result says ``outcome_unknown`` and the call
        is **not** retried. ``text`` is only non-empty on a definitive success with
        a real, non-empty assistant message.
        """
        if not isinstance(prompt, str) or not prompt.strip():
            return InferenceResult(status=Status.REJECTED,
                                   detail="an inference needs a non-empty prompt.")
        if max_tokens is not None and (not isinstance(max_tokens, int)
                                       or max_tokens <= 0):
            return InferenceResult(status=Status.REJECTED,
                                   detail="max_tokens must be a positive integer.")
        if not self.configured:
            return InferenceResult(status=Status.UNREACHABLE,
                                   detail="not configured; the request was not sent.")

        payload: Dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")

        try:
            raw = self._exchange("POST", "/v1/chat/completions", body=body,
                                 budget=self._budget)
        except Exception as exc:  # noqa: BLE001 - classify, never propagate
            return InferenceResult(
                status=Status.DROPPED, outcome_unknown=True,
                detail=self._scrub(f"the inference request failed "
                                   f"({type(exc).__name__}); its outcome is unknown."))
        status, detail = self._classify(raw, consequential=True,
                                        capability="inference")
        if status is not Status.SUCCEEDED:
            return InferenceResult(
                status=status,
                outcome_unknown=status in (Status.TIMEOUT, Status.DROPPED),
                detail=detail)
        try:
            data = _parse_json_object(raw.body)
        except ValueError as exc:
            return InferenceResult(status=Status.REJECTED,
                                   detail=self._scrub(
                                       f"unreadable inference response: {exc}"))
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return InferenceResult(
                status=Status.REJECTED,
                detail="the inference response had no 'choices'; it was refused.")
        first = choices[0]
        if not isinstance(first, Mapping):
            return InferenceResult(
                status=Status.REJECTED,
                detail="the first choice was not a JSON object; it was refused.")
        message = first.get("message")
        if not isinstance(message, Mapping):
            return InferenceResult(
                status=Status.REJECTED,
                detail="the first choice had no 'message'; it was refused.")
        text = message.get("content")
        if not isinstance(text, str) or not text.strip():
            # A 2xx with no usable text is a rejection, never an empty success.
            return InferenceResult(
                status=Status.REJECTED,
                detail="the assistant message had no non-empty string 'content'; "
                       "it was refused.")
        echoed_model = data.get("model", "")
        finish_reason = first.get("finish_reason", "")
        return InferenceResult(
            status=Status.SUCCEEDED, text=text,
            model_id=echoed_model if isinstance(echoed_model, str) else "",
            finish_reason=finish_reason if isinstance(finish_reason, str) else "",
            detail=detail)

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_INFERENCE_BUDGET_SECONDS",
    "InferenceResult",
    "LocalModel",
    "LocalOpenAIClient",
    "LocalOpenAITransport",
    "ModelsResult",
]
