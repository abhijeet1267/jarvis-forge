"""P9 live integration test for the local OpenAI-compatible client (V38 / AI Studio).

Unlike ``tests/test_interop_contract_p9.py`` (fake transport only, no network),
this file exercises :mod:`jarvis.interop.local_openai` against the **real** local
model server if one is running — currently an LM Studio instance on
``http://127.0.0.1:1234/v1``.

The live tests **skip with a stated reason** when that server is not reachable.
A skip here is honest: it means "no live peer was available", not "it passed".

What is proven when the server *is* up:

* (a) discovery lists the real advertised models (non-empty, real ids);
* (b) a real inference returns a real, non-empty assistant message and is not an
  error — bounded prompt, bounded tokens, ~30 s budget;
* (c) pointing the client at a dead loopback port degrades to ``UNREACHABLE``
  gracefully: no raise, no infinite retry, in well under a second or two.

Deterministic, server-independent checks are also included: a non-loopback URL is
refused before any socket is opened, a malformed 2xx is REJECTED (never an empty
success), and an inference makes exactly one exchange (never retried).
"""

from __future__ import annotations

import json
import os
import time

import pytest

from jarvis.interop._base import AvailabilityState, Status, TransportResult
from jarvis.interop.local_openai import (
    DEFAULT_BASE_URL,
    LocalOpenAIClient,
)

#: Overridable so the skip path can be demonstrated (point it at a dead port) and
#: so CI can target a different local server without editing this file.
LIVE_BASE_URL = os.environ.get("VANTAGE_LOCAL_OPENAI_URL", DEFAULT_BASE_URL)
LIVE_BUDGET_SECONDS = 30.0


# ---------------------------------------------------------------------------
# Live peer discovery — reachable now, or skip with a clear reason
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def live_client() -> LocalOpenAIClient:
    client = LocalOpenAIClient(base_url=LIVE_BASE_URL, budget=LIVE_BUDGET_SECONDS)
    probe = client.discover()
    if probe.state is not AvailabilityState.AVAILABLE:
        pytest.skip(
            f"no live local OpenAI server at {LIVE_BASE_URL} "
            f"(state={probe.state.value}, http_status={probe.http_status}, "
            f"detail={probe.detail!r}); live integration not exercised")
    return client


def _pick_chat_model(models) -> str:
    """Pick a chat model without loading a huge one if a smaller one is present."""
    candidates = [m.id for m in models if "embed" not in m.id.lower()]
    if not candidates:
        pytest.skip("the live server advertised no non-embedding chat model")
    smaller = [mid for mid in candidates if "27b" not in mid.lower()]
    pool = smaller or candidates
    for pref in ("mist", "gemma", "qwen3.8-9b", "qwen"):
        for mid in pool:
            if pref in mid.lower():
                return mid
    return pool[0]


# ---------------------------------------------------------------------------
# (a) discovery lists real models
# ---------------------------------------------------------------------------

def test_a_discovery_lists_real_models(live_client):
    discovery = live_client.discover()
    assert discovery.available, discovery.detail
    assert discovery.state is AvailabilityState.AVAILABLE
    assert discovery.http_status == 200

    result = live_client.list_models()
    assert result.ok, result.detail
    assert result.status is Status.SUCCEEDED
    assert len(result.models) >= 1, "the live server advertised no models"

    ids = [m.id for m in result.models]
    print(f"\n[LIVE] advertised models ({len(ids)}): {ids}")
    assert all(isinstance(i, str) and i.strip() for i in ids)
    # Prove these are real, distinct ids rather than a synthesised placeholder.
    assert len(set(ids)) == len(ids), "model ids were not distinct"


# ---------------------------------------------------------------------------
# (b) a real inference returns a real assistant message
# ---------------------------------------------------------------------------

def test_b_real_inference_returns_real_assistant_message(live_client):
    models = live_client.list_models()
    assert models.ok, models.detail
    model = _pick_chat_model(models.models)

    started = time.monotonic()
    result = live_client.infer(
        "Reply with exactly one short sentence stating the color of the sky.",
        model=model, max_tokens=32)
    elapsed = time.monotonic() - started

    assert result.ok, f"live inference failed: status={result.status.value} "
    "detail=" + repr(result.detail)
    assert result.status is Status.SUCCEEDED
    assert isinstance(result.text, str) and result.text.strip(), \
        "the assistant message content was empty"
    # A real completion is not a bare error token.
    assert result.text.strip().lower() not in {"error", "error.", "n/a"}, \
        "the assistant reply looked like an error marker"

    print(f"\n[LIVE] model={result.model_id!r} finish={result.finish_reason!r} "
          f"elapsed={elapsed:.2f}s")
    print(f"[LIVE] assistant reply: {result.text.strip()[:200]!r}")


# ---------------------------------------------------------------------------
# (c) a dead loopback port degrades to UNREACHABLE, gracefully and fast
# ---------------------------------------------------------------------------

def test_c_dead_port_discovery_is_unreachable_not_a_crash():
    dead = LocalOpenAIClient(base_url="http://127.0.0.1:59999", budget=2.0)
    started = time.monotonic()
    discovery = dead.discover()
    elapsed = time.monotonic() - started

    print(f"\n[LIVE] dead-port discovery: state={discovery.state.value} "
          f"http_status={discovery.http_status} elapsed={elapsed:.2f}s")
    assert discovery.state is AvailabilityState.UNREACHABLE
    assert discovery.http_status == 0
    # Bounded: a refused connection returns immediately; no retry loop.
    assert elapsed < 5.0, f"dead-port probe took {elapsed:.2f}s (a retry loop?)"

    # list_models must degrade the same way rather than raising.
    models = dead.list_models()
    assert not models.ok
    assert models.status is Status.UNREACHABLE


# ---------------------------------------------------------------------------
# Deterministic, server-independent guards
# ---------------------------------------------------------------------------

class _ScriptedTransport:
    """Returns a scripted result and records every exchange."""

    def __init__(self, *script):
        self._script = list(script)
        self.calls = []

    def exchange(self, *, method, url, headers, body, budget):
        self.calls.append({"method": method, "url": url, "body": body,
                           "budget": budget, "headers": dict(headers)})
        if not self._script:
            raise AssertionError(
                f"transport called {len(self.calls)} times; a retry happened")
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _answered(body: bytes, status: int = 200) -> TransportResult:
    return TransportResult(status=status, body=body, sent=True, duration_ms=1)


def test_non_loopback_url_is_refused_before_any_socket():
    with pytest.raises(ValueError):
        LocalOpenAIClient(base_url="http://10.0.0.5:1234")
    with pytest.raises(ValueError):
        LocalOpenAIClient(base_url="http://example.com:1234")


def test_malformed_inference_response_is_rejected_not_accepted():
    # A 2xx whose body has no usable assistant content must be REJECTED.
    for body in (
        b"not json",
        json.dumps({"choices": []}).encode(),
        json.dumps({"choices": [{"message": {"role": "assistant",
                                             "content": "   "}}]}).encode(),
    ):
        transport = _ScriptedTransport(_answered(body))
        client = LocalOpenAIClient(base_url="http://127.0.0.1:1234",
                                    transport=transport)
        result = client.infer("hi", model="m", max_tokens=4)
        assert result.status is Status.REJECTED, body
        assert not result.ok
        assert len(transport.calls) == 1, "a rejected response was retried"


def test_inference_makes_exactly_one_exchange():
    body = json.dumps({"model": "m",
                       "choices": [{"message": {"role": "assistant",
                                                "content": "hello"},
                                    "finish_reason": "stop"}]}).encode()
    transport = _ScriptedTransport(_answered(body))
    client = LocalOpenAIClient(base_url="http://127.0.0.1:1234",
                               transport=transport)
    result = client.infer("hi", model="m", max_tokens=8)
    assert result.ok, result.detail
    assert result.text == "hello"
    assert len(transport.calls) == 1, "inference must not be retried"
    # No Authorization header is sent when no credential was supplied.
    assert "Authorization" not in transport.calls[0].get("headers", {})
