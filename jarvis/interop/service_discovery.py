"""Read-only discovery of local model/inference services.

This module answers one question honestly: *what is actually listening on the
loopback ports that might host a model server, and what kind of product is it?*
It never authenticates, never sends a credential, never writes anything, and
never guesses a product from port number alone — identity comes only from a
response fingerprint (headers, body shape, or a self-naming string).

Why this exists
---------------
Campaign 3 proved that ``127.0.0.1:1234`` is **LM Studio**, not "AI Studio".
Calling an LM Studio response "AI Studio interoperability" is false. Before any
integration claim is made, the service must be *identified*. This module is that
identification step.

Fingerprints used (all observed live on the developer machine):

* **LM Studio** — ``GET /api/v0/models`` returns a ``data`` list whose entries
  carry LM-native fields (``type``/``publisher``/``arch``/``compatibility_type``/
  ``quantization``/``state``). Its ``/health`` and ``/api/tags`` answer with
  ``{"error": "Unexpected endpoint or method. ..."}`` — so a bare HTTP 200 on
  ``/api/tags`` must NOT be read as Ollama.
* **Ollama** — ``GET /api/tags`` returns ``{"models": [{"name": ..., "digest":
  ...}]}`` with no error object.
* **AI Studio** — responses carry ``Server: StudioAPI/...`` and the root page
  is an HTML document titled ``Local AI Studio``; protected endpoints answer
  ``401 {"ok": false, "error": "unauthorized"}``.
* **vLLM** — only when a response actually names ``vllm`` (vLLM usually runs
  behind a generic uvicorn server, so this fingerprint is deliberately narrow).
* **openai_compatible_unknown** — ``GET /v1/models`` is OpenAI-shaped
  (``{"object": "list", "data": [{"id": ...}]}``) but nothing identified the
  product. This is NOT "AI Studio".

Everything else alive is ``unknown``. A port with no HTTP responder is
``alive: False``.

Safety: the host is hardcoded to ``127.0.0.1``; the only caller-controlled input
is a port integer. No ``Authorization`` header is ever sent. One request per
probe, bounded by a short timeout.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

#: Ports scanned by default: the common local model-server ports plus 17801,
#: which is where this machine's "AI Studio" (``Server: StudioAPI``) is observed
#: to listen. 1234 is LM Studio's default. None of these are trusted by number —
#: the classifier identifies each by response.
DEFAULT_PORTS: Tuple[int, ...] = (1234, 8080, 5000, 8000, 11434, 1337, 3000, 17801, 57121)

#: LM Studio's native model entries carry these fields; generic OpenAI
#: ``/v1/models`` entries carry only ``id``/``object``/``owned_by``. Requiring a
#: couple of these keeps a plain OpenAI body from being mistaken for LM Studio.
_LM_NATIVE_FIELDS = frozenset(
    {"type", "publisher", "arch", "compatibility_type", "quantization",
     "state", "max_context_length", "capabilities"}
)


@dataclass(frozen=True)
class ProbeResult:
    """One HTTP response, reduced to what classification needs."""

    status: int
    body: str = ""
    headers: Dict[str, str] = field(default_factory=dict)


#: A probe takes (port, path) and returns a :class:`ProbeResult`, or ``None`` if
#: the port did not answer at all (connection refused / no listener).
Probe = Callable[[int, str], Optional[ProbeResult]]


def _urllib_probe(timeout: float) -> Probe:
    # A loopback probe must never be redirected off the machine: a service that
    # answers 302 -> http://elsewhere would otherwise make this probe fetch a
    # remote target (independent review, 2026-12-01, INFO). Refuse redirects by
    # installing a handler whose redirect_request returns None, so urlopen
    # surfaces the 3xx as an HTTPError instead of following it.
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect())

    def probe(port: int, path: str) -> Optional[ProbeResult]:
        url = f"http://127.0.0.1:{port}{path}"
        request = urllib.request.Request(url, method="GET")
        try:
            with opener.open(request, timeout=timeout) as response:
                headers = {k.lower(): v for k, v in response.headers.items()}
                return ProbeResult(
                    status=response.status,
                    body=response.read(65536).decode("utf-8", "replace"),
                    headers=headers,
                )
        except urllib.error.HTTPError as exc:  # a real HTTP answer (4xx/5xx)
            headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
            try:
                body = exc.read(65536).decode("utf-8", "replace")
            except Exception:  # pragma: no cover - defensive
                body = ""
            return ProbeResult(status=exc.code, body=body, headers=headers)
        except (urllib.error.URLError, OSError, ValueError):
            return None

    return probe


def _json(body: str):
    if not body:
        return None
    try:
        return json.loads(body)
    except (ValueError, TypeError):
        return None


def _hdr(result: Optional[ProbeResult], name: str) -> str:
    if result is None:
        return ""
    target = name.lower()
    for key, value in result.headers.items():
        if key.lower() == target:
            return value
    return ""


def _lm_studio(v0: Optional[ProbeResult]) -> bool:
    payload = _json(v0.body) if v0 and v0.status == 200 else None
    if not isinstance(payload, dict):
        return False
    data = payload.get("data")
    if not isinstance(data, list) or not data:
        return False
    for entry in data:
        if isinstance(entry, dict) and len(_LM_NATIVE_FIELDS.intersection(entry)) >= 2:
            return True
    return False


def _ollama(tags: Optional[ProbeResult]) -> bool:
    if tags is None or tags.status != 200:
        return False
    payload = _json(tags.body)
    if not isinstance(payload, dict):
        return False
    models = payload.get("models")
    return isinstance(models, list) and "error" not in payload


def _ai_studio(root: Optional[ProbeResult], guarded: Optional[ProbeResult]) -> bool:
    # response, including authenticated 401s.
    for result in (root, guarded):
        if "studioapi" in _hdr(result, "server").lower():
            return True
    # The root HTML page titles itself "Local AI Studio".
    if root is not None and root.status == 200 and "local ai studio" in root.body.lower():
        return True
    return False


def _actionmesh(guarded: Optional[ProbeResult], root: Optional[ProbeResult]) -> bool:
    """Identify an ActionMesh instance by content, never by port number.

    ActionMesh speaks its own ``AMP/1.0`` action protocol and names itself in a
    ``/health`` body and a ``Server`` header. Keying on that (the same signal
    the live test uses) means a different service that happens to answer on
    57121 is not mistaken for ActionMesh, and ActionMesh on another port is
    still found.
    """
    for result in (guarded, root):
        if result is None:
            continue
        server = _hdr(result, "server").lower()
        body = (result.body or "").lower()
        if "amp/1.0" in body or "actionmesh" in body:
            return True
        if "amp" in server and "mesh" in server:
            return True
    return False


def _vllm(results: Sequence[Optional[ProbeResult]]) -> bool:
    for result in results:
        if result is None:
            continue
        if "vllm" in _hdr(result, "server").lower() or "vllm" in result.body.lower():
            return True
    return False


def _openai_shaped(v1: Optional[ProbeResult]) -> bool:
    if v1 is None or v1.status != 200:
        return False
    payload = _json(v1.body)
    if not isinstance(payload, dict):
        return False
    data = payload.get("data")
    if not isinstance(data, list):
        return False
    # OpenAI list shape: entries are objects with an "id"; object tag optional.
    return all(isinstance(e, dict) and "id" in e for e in data)


def _evidence(port: int, probes: Dict[str, Optional[ProbeResult]], kind: str) -> str:
    parts: List[str] = []
    for path, result in probes.items():
        if result is None:
            continue
        server = _hdr(result, "server")
        snippet = result.body.strip().replace("\n", " ")[:80]
        piece = f"GET {path} -> {result.status}"
        if server:
            piece += f" [Server: {server}]"
        if snippet:
            piece += f" body={snippet!r}"
        parts.append(piece)
    head = f"port {port}: " + ("; ".join(parts) if parts else "no HTTP response")
    return f"{head} => {kind}"


def _classify(port: int, probes: Dict[str, Optional[ProbeResult]]) -> Tuple[str, str]:
    root = probes.get("/")
    v1 = probes.get("/v1/models")
    v0 = probes.get("/api/v0/models")
    tags = probes.get("/api/tags")
    guarded = probes.get("/health")

    if _lm_studio(v0):
        kind = "lm_studio"
    elif _ai_studio(root, guarded):
        kind = "ai_studio"
    elif _actionmesh(guarded, root):
        kind = "actionmesh"
    elif _ollama(tags):
        kind = "ollama"
    elif _vllm([root, v1, guarded]):
        kind = "vllm"
    elif _openai_shaped(v1):
        kind = "openai_compatible_unknown"
    else:
        kind = "unknown"
    return kind, _evidence(port, probes, kind)


def _probe_port(port: int, probe: Probe) -> Optional[Dict[str, object]]:
    """Probe one port. Returns the discovery record, or ``None`` if nothing
    answered on the first (root) request *and* the port is provably silent."""
    root = probe(port, "/")
    if root is None:
        # Nothing on '/'. Try the cheap model-list liveness probes a pure model
        # server might serve even without a root page, before declaring it dead.
        v1 = probe(port, "/v1/models")
        v0 = probe(port, "/api/v0/models")
        if v1 is None and v0 is None:
            return None
        probes: Dict[str, Optional[ProbeResult]] = {
            "/v1/models": v1,
            "/api/v0/models": v0,
        }
    else:
        probes = {
            "/": root,
            "/v1/models": probe(port, "/v1/models"),
            "/api/v0/models": probe(port, "/api/v0/models"),
            "/api/tags": probe(port, "/api/tags"),
            "/health": probe(port, "/health"),
        }
    kind, evidence = _classify(port, probes)
    return {"port": port, "alive": True, "kind": kind, "evidence": evidence}


def discover_local_services(
    ports: Sequence[int] = DEFAULT_PORTS,
    *,
    probe: Optional[Probe] = None,
    timeout: float = 0.75,
) -> List[Dict[str, object]]:
    """Discover and classify local loopback services.

    Args:
        ports: Ports to scan on ``127.0.0.1``. Defaults to :data:`DEFAULT_PORTS`.
        probe: Optional injection point ``(port, path) -> ProbeResult | None``
            used by tests to supply fake responses with no network. Defaults to
            a real ``urllib`` probe.
        timeout: Per-request timeout in seconds (real probe only).

    Returns:
        One dict per *alive* port, in ``ports`` order, each of the form::

            {"port": int, "alive": True,
             "kind": "lm_studio" | "ai_studio" | "ollama" | "vllm"
                     | "openai_compatible_unknown" | "unknown",
             "evidence": str}

        Dead ports are included as ``{"port": p, "alive": False,
        "kind": "unknown", "evidence": ...}`` so the caller sees the full scan.

    Raises:
        ValueError: if any port is outside ``1..65535``.

    This function is pure inspection: no authentication, no writes, loopback
    only.
    """
    for port in ports:
        if not isinstance(port, int) or not (1 <= port <= 65535):
            raise ValueError(f"invalid port {port!r}; expected an int in 1..65535")

    real = probe if probe is not None else _urllib_probe(timeout)
    results: List[Dict[str, object]] = []
    for port in ports:
        record = _probe_port(port, real)
        if record is None:
            results.append({
                "port": port,
                "alive": False,
                "kind": "unknown",
                "evidence": f"port {port}: no HTTP response on / or /v1/models => unknown",
            })
        else:
            results.append(record)
    return results
