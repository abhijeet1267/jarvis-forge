"""Contract and graceful-degradation tests for the optional interop clients (P9).

V38 adds *optional* interoperability with ActionMesh (trusted-device execution)
and AI Studio (local model management/inference). Neither is installed here, and
this file does **not** reach a real app or the network: a fake transport is
injected. What is proven is the part that must be true regardless of the remote:

* (a) with the service absent or unconfigured, ``available()`` reports a clear
  NOT CONFIGURED / UNREACHABLE, none of it raises, and importing the package
  touches no configuration or filesystem — Vantage has no startup dependency
  on either app;
* (b) a valid response round-trips through the typed dataclasses;
* (c) a malformed or unauthenticated response is REJECTED, never accepted;
* (d) a consequential ActionMesh call whose outcome is uncertain is reported as
  unknown and is **not** retried;
* (e) a contract-version mismatch is refused.

Live interoperability with real ActionMesh / AI Studio is **UNVERIFIED**. Only
this contract and the degradation behaviour are tested.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from jarvis.interop import (
    CONTRACT_VERSION,
    AvailabilityState,
    EnvelopeError,
    Status,
    TransportResult,
    version_compatible,
)
from jarvis.interop.actionmesh import ActionMeshClient
from jarvis.interop.ai_studio import AiStudioClient

# ---------------------------------------------------------------------------
# Fake transport — a scripted sequence of raw exchanges, recording each call
# ---------------------------------------------------------------------------

class FakeTransport:
    """Stands in for the real transport. Returns a scripted result per call.

    ``script`` is a list of ``TransportResult`` (or exceptions to raise). It is
    consumed in order; a call past the end fails the test, so a test can prove
    *how many* exchanges happened — which is how "not retried" is verified.
    """

    def __init__(self, *script):
        self._script = list(script)
        self.calls: list = []

    def exchange(self, *, method, url, headers, body, budget):
        self.calls.append({"method": method, "url": url,
                           "headers": dict(headers), "body": body,
                           "budget": budget})
        if not self._script:
            raise AssertionError(
                "the transport was called more times than the test scripted "
                f"({len(self.calls)} calls); an unexpected retry likely happened")
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

def envelope(*, ok=True, service="ai_studio", capability="discover",
             version=CONTRACT_VERSION, result=None, error="") -> bytes:
    return json.dumps({
        "vantage_contract": version,
        "ok": ok,
        "service": service,
        "capability": capability,
        "result": {} if result is None else result,
        "error": error,
    }).encode("utf-8")

def answered(body: bytes, status: int = 200) -> TransportResult:
    return TransportResult(status=status, body=body, sent=True, duration_ms=1)

def connect_refused() -> TransportResult:
    return TransportResult(status=0, body=b"", sent=False,
                           error="URLError: connection refused",
                           connect_failed=True)

def timed_out() -> TransportResult:
    # bytes were sent; no answer came back — ambiguous.
    return TransportResult(status=0, body=b"", sent=True,
                           error="TimeoutError: timed out", duration_ms=5000)

def _ai(transport, **kw) -> AiStudioClient:
    kw.setdefault("base_url", "http://127.0.0.1:5555")
    kw.setdefault("credential", "scoped-ai-token")
    return AiStudioClient(transport=transport, **kw)

def _am(transport, **kw) -> ActionMeshClient:
    kw.setdefault("base_url", "http://127.0.0.1:5556")
    kw.setdefault("credential", "scoped-am-token")
    return ActionMeshClient(transport=transport, **kw)

# ---------------------------------------------------------------------------
# (a) graceful absence — a missing service is a clear state and never a crash
# ---------------------------------------------------------------------------

def test_unconfigured_ai_studio_reports_not_configured_without_touching_transport():
    transport = FakeTransport()  # any call would raise AssertionError
    discovery = _ai(transport, base_url="").available()
    assert discovery.state is AvailabilityState.NOT_CONFIGURED
    assert not discovery.available
    assert transport.calls == [], "an unconfigured service must not be probed"

def test_unconfigured_actionmesh_reports_not_configured():
    transport = FakeTransport()
    discovery = _am(transport, base_url="").discover()
    assert discovery.state is AvailabilityState.NOT_CONFIGURED
    assert transport.calls == []

def test_unconfigured_request_is_refused_not_raised():
    status, _env, sentence = _am(FakeTransport(), base_url="").call(
        "execute", {"action": "x"}, consequential=True)
    assert status is Status.UNREACHABLE
    assert "not configured" in sentence.lower()

def test_unreachable_service_reports_unreachable_not_raise():
    discovery = _ai(FakeTransport(connect_refused())).available()
    assert discovery.state is AvailabilityState.UNREACHABLE
    assert discovery.http_status == 0

def test_importing_the_package_has_no_config_or_startup_dependency():
    """The package must import in a bare interpreter with no side-service setup
    and without touching the Vantage profile (which would need a home/config)."""
    repo_root = str(__import__("pathlib").Path(__file__).resolve().parents[1])
    code = (
        f"import sys; sys.path.insert(0, {repo_root!r}); "
        "import jarvis.interop, jarvis.interop.ai_studio, "
        "jarvis.interop.actionmesh; "
        "print(jarvis.interop.CONTRACT_VERSION)"
    )
    # A clean subprocess: if importing the package ran logging_setup (which reads
    # settings and creates the profile), this would raise a profile-safety error
    # rather than print a version. ``-I`` keeps the interpreter isolated.
    out = subprocess.run([sys.executable, "-I", "-c", code],
                         capture_output=True, text=True,
                         env={"JARVIS_HOME": "", "PATH": "/usr/bin:/bin"},
                         cwd="/tmp")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == CONTRACT_VERSION

# ---------------------------------------------------------------------------
# (b) a valid response round-trips through the dataclasses
# ---------------------------------------------------------------------------

def test_ai_studio_discovery_round_trips_capabilities_and_version():
    body = envelope(service="ai_studio", capability="discover", version="1.4",
                    result={"version": "studio-3.1", "capabilities":
                            ["list_models", "inference"]})
    discovery = _ai(FakeTransport(answered(body))).available()
    assert discovery.state is AvailabilityState.AVAILABLE
    assert discovery.version == "studio-3.1"
    assert discovery.capabilities == ("list_models", "inference")

def test_ai_studio_list_models_round_trips_to_modelinfo():
    body = envelope(service="ai_studio", capability="list_models", result={
        "models": [
            {"id": "llama-3", "display_name": "Llama 3", "parameters": "8B",
             "quantization": "q4"},
            {"id": "mistral-7b"},
        ],
    })
    result = _ai(FakeTransport(answered(body))).list_models()
    assert result.ok
    assert [m.id for m in result.models] == ["llama-3", "mistral-7b"]
    assert result.models[0].parameters == "8B"
    assert result.models[1].display_name == ""

def test_ai_studio_loaded_and_inference_round_trip():
    loaded = _ai(FakeTransport(answered(envelope(
        service="ai_studio", capability="loaded",
        result={"loaded": True, "model_id": "llama-3"})))).loaded()
    assert loaded.ok and loaded.loaded and loaded.model_id == "llama-3"

    infer = _ai(FakeTransport(answered(envelope(
        service="ai_studio", capability="inference",
        result={"text": "hello", "model": "llama-3"})))).infer("hi")
    assert infer.ok and infer.text == "hello" and infer.model_id == "llama-3"
    assert not infer.outcome_unknown

def test_actionmesh_execute_returns_a_receipt_round_trip():
    body = envelope(service="actionmesh", capability="execute", result={
        "receipt_id": "rcpt-42", "state": "accepted", "output": {"devices": 2}})
    result = _am(FakeTransport(answered(body))).execute(
        "dim_lights", params={"level": 20}, confirmation_id="confirm-1")
    assert result.ok
    assert result.receipt is not None
    assert result.receipt.receipt_id == "rcpt-42"
    assert result.receipt.output == {"devices": 2}

def test_scoped_credential_is_sent_never_the_master_token():
    transport = FakeTransport(answered(envelope(
        service="actionmesh", capability="execute",
        result={"receipt_id": "r1", "state": "accepted"})))
    _am(transport).execute("x", confirmation_id="c1")
    sent = transport.calls[0]["headers"]
    assert sent["Authorization"] == "Bearer scoped-am-token"
    assert "master" not in json.dumps(sent).lower()

# ---------------------------------------------------------------------------
# (c) a malformed or unauthenticated response is rejected, never accepted
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    b"",                                   # empty
    b"not json",                           # not JSON
    b"[]",                                 # JSON, but not an object
    b'{"ok": true}',                       # no contract version
    b'{"vantage_contract": "1.0", "ok": "yes", "service": "x", "capability": "y"}',
    b'{"vantage_contract": "1.0", "ok": true, "capability": "y"}',   # no service
    b'{"vantage_contract": "1.0", "ok": true, "service": "x"}',      # no capability
    b'{"vantage_contract": "1.0", "ok": true, "service": "x", '
    b'"capability": "y", "result": "nope"}',                         # bad result type
])
def test_malformed_response_is_rejected_not_accepted(body):
    result = _ai(FakeTransport(answered(body))).list_models()
    assert not result.ok
    assert result.status is Status.REJECTED
    assert result.models == ()

def test_unauthenticated_response_is_rejected():
    transport = FakeTransport(answered(b'{"error": "unauthorized"}', status=401))
    result = _am(transport).capabilities()
    assert not result.ok
    assert result.status is Status.REJECTED
    assert "credential" in result.detail.lower()

def test_service_identity_mismatch_is_rejected():
    # A response claiming to be a different service must not be trusted.
    body = envelope(service="not_actionmesh", capability="execute",
                    result={"receipt_id": "r", "state": "accepted"})
    result = _am(FakeTransport(answered(body))).execute(
        "x", confirmation_id="c1")
    assert not result.ok
    assert result.status is Status.REJECTED
    assert result.receipt is None

def test_a_2xx_with_a_missing_receipt_is_not_success():
    body = envelope(service="actionmesh", capability="execute",
                    result={"state": "accepted"})  # no receipt_id
    result = _am(FakeTransport(answered(body))).execute(
        "x", confirmation_id="c1")
    assert not result.ok
    assert result.status is Status.REJECTED
    assert result.receipt is None

def test_coerce_envelope_rejects_non_json_directly():
    from jarvis.interop._base import _coerce_envelope
    with pytest.raises(EnvelopeError):
        _coerce_envelope(b"<html>")
    with pytest.raises(EnvelopeError):
        _coerce_envelope(b'{"vantage_contract": "1.0"}')

# ---------------------------------------------------------------------------
# (d) a consequential call with an uncertain outcome is unknown, NOT retried
# ---------------------------------------------------------------------------

def test_consequential_timeout_is_reported_unknown_and_not_retried():
    # Script ONE ambiguous result. If the client retried, the fake would be
    # called a second time and raise AssertionError("called more times...").
    transport = FakeTransport(timed_out())
    result = _am(transport).execute("deploy_patch", confirmation_id="c1")
    assert not result.ok
    assert result.outcome_unknown is True
    assert result.status is Status.TIMEOUT
    assert result.receipt is None
    assert len(transport.calls) == 1, "a consequential request was retried"
    assert "not retried" in result.detail.lower()

def test_consequential_5xx_is_reported_unknown_and_not_retried():
    transport = FakeTransport(answered(b"boom", status=502))
    result = _am(transport).execute("deploy_patch", confirmation_id="c1")
    assert result.outcome_unknown is True
    assert result.status is Status.DROPPED
    assert len(transport.calls) == 1

def test_consequential_execute_needs_confirmation_before_sending():
    transport = FakeTransport()  # any call would raise
    result = _am(transport).execute("deploy_patch")  # no confirmation_id
    assert result.status is Status.REJECTED
    assert transport.calls == [], "a request was sent without a confirmation"

def test_status_outcome_known_contract():
    assert Status.SUCCEEDED.outcome_known
    assert Status.REJECTED.outcome_known
    assert Status.UNREACHABLE.outcome_known
    assert not Status.TIMEOUT.outcome_known
    assert not Status.DROPPED.outcome_known

# ---------------------------------------------------------------------------
# (e) a contract-version mismatch is refused
# ---------------------------------------------------------------------------

def test_version_compatibility_rule():
    assert version_compatible("1.0")
    assert version_compatible("1.9")           # same major, additive minor
    assert not version_compatible("2.0")       # different major
    assert not version_compatible("")          # empty is refused
    assert not version_compatible("one")       # non-numeric is refused

def test_discovery_with_wrong_major_is_version_mismatch():
    body = envelope(version="2.0", result={"version": "studio-9",
                                           "capabilities": []})
    discovery = _ai(FakeTransport(answered(body))).available()
    assert discovery.state is AvailabilityState.VERSION_MISMATCH
    assert "2.0" in discovery.detail

def test_request_with_wrong_major_is_refused():
    body = envelope(version="2.0", service="ai_studio", capability="inference",
                    result={"text": "should not be accepted"})
    result = _ai(FakeTransport(answered(body))).infer("hi")
    assert not result.ok
    assert result.status is Status.VERSION_MISMATCH
    assert result.text == ""

def test_proving_no_retry_means_exactly_one_exchange_per_request():
    """A successful call also makes exactly one exchange — retrying success is
    also a defect (it would run a consequential action twice)."""
    transport = FakeTransport(answered(envelope(
        service="actionmesh", capability="execute",
        result={"receipt_id": "r1", "state": "accepted"})))
    _am(transport).execute("x", confirmation_id="c1")
    assert len(transport.calls) == 1
