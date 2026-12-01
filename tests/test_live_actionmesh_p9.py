"""Live ActionMesh discovery — unauthenticated behaviour against a real instance.

A real ActionMesh `actionmesh.api:app` may be running locally (it speaks
"AMP/1.0"). Vantage has no scoped ActionMesh credential in this environment, so
the honest, verifiable claim is: against the LIVE instance Vantage's client
discovers it and reports a clean REJECTED (401) rather than crashing or
pretending success. Full authenticated delegation requires an owner-provided
scoped credential and is BLOCKED_EXTERNAL — this test never fabricates a
receipt and never authenticates.

Skips honestly when no ActionMesh instance is reachable.
"""
from __future__ import annotations

import json
import urllib.request

import pytest

from jarvis.interop import actionmesh


def _live_actionmesh_url() -> str:
    for port in (57121, 49429):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                body = json.loads(r.read())
            if body.get("status") == "ok" and "AMP" in str(body.get("protocol", "")):
                return f"http://127.0.0.1:{port}"
        except Exception:
            continue
    pytest.skip("no ActionMesh (AMP/1.0) instance reachable on 57121/49429")


def test_unauthenticated_discovery_is_rejected_not_faked():
    """Discovery against the live, unauthenticated instance reports REJECTED (401)."""
    url = _live_actionmesh_url()
    client = actionmesh.ActionMeshClient(base_url=url)
    disc = client.discover()
    # The service is up but we hold no credential: the ONLY honest outcome is a
    # rejection, never a fabricated capability list or a fake success.
    assert str(getattr(disc, "state", "")).endswith("REJECTED"), (
        f"expected REJECTED for an unauthenticated live ActionMesh, got {disc}")
