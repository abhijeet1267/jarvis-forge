"""A ServiceClient releases its secret through the secure store, bound to its
own service and endpoint (C8-15).

Real Keychain-backed store; skipped if `security` is absent.
"""
from __future__ import annotations

import os
import shutil

import pytest

from jarvis.interop.ai_studio import AiStudioClient
from jarvis.security.credential_store import CredentialStore, ConnectionMismatch

_HAS_SECURITY = shutil.which("security") is not None
_PREFIX = f"vantage-test-client-{os.getpid()}"

BASE = "http://127.0.0.1:17801"


@pytest.fixture()
def store(tmp_path):
    if not _HAS_SECURITY:
        pytest.skip("no `security` CLI")
    s = CredentialStore(tmp_path, prefix=_PREFIX)
    yield s
    for rec in s.list_connections():
        s.delete_credential(rec.connection_id)


def test_client_sends_the_store_secret_when_bound(store):
    store.add_connection(connection_id="a", service="ai_studio",
                         endpoint=BASE, secret="store-secret")
    client = AiStudioClient(base_url=BASE, connection_id="a", credential_store=store)
    assert client._resolved_credential() == "store-secret"
    assert client._headers()["Authorization"] == "Bearer store-secret"


def test_client_refuses_a_store_entry_bound_to_another_endpoint(store):
    store.add_connection(connection_id="b", service="ai_studio",
                         endpoint="http://127.0.0.1:9999", secret="other-secret")
    client = AiStudioClient(base_url=BASE, connection_id="b", credential_store=store)
    with pytest.raises(ConnectionMismatch):
        client._resolved_credential()
    # And an explicit credential still wins, without touching the store.
    explicit = AiStudioClient(base_url=BASE, credential="explicit-token",
                              connection_id="b", credential_store=store)
    assert explicit._headers()["Authorization"] == "Bearer explicit-token"


def test_client_without_connection_id_sends_no_authorization(store):
    client = AiStudioClient(base_url=BASE, credential_store=store)
    assert "Authorization" not in client._headers()
