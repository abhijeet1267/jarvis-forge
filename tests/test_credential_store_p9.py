"""The secure credential store (V38 / C8-13..17).

Real Keychain round-trips on this Mac, guarded by a skip when the ``security``
CLI is unavailable. Every test uses a unique ``vantage-test-<pid>`` prefix so it
can never touch a production integration entry.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from jarvis.security.credential_store import (
    ConnectionMismatch,
    CredentialError,
    CredentialStore,
    CredentialUnavailable,
    ScopedCredential,
)

_HAS_SECURITY = shutil.which("security") is not None
_TEST_PREFIX = f"vantage-test-{os.getpid()}"


@pytest.fixture()
def store(tmp_path):
    if not _HAS_SECURITY:
        pytest.skip("no `security` CLI on this machine")
    s = CredentialStore(tmp_path, prefix=_TEST_PREFIX)
    yield s
    # Best-effort cleanup of every entry this test made.
    for rec in s.list_connections():
        s.delete_credential(rec.connection_id)


def test_store_read_delete_round_trip(store):
    store.add_connection(connection_id="c1", service="ai_studio",
                         endpoint="http://127.0.0.1:17801", secret="scoped-secret-1")
    assert store.has_credential("c1")
    got = store.use_credential("c1", expected_service="ai_studio",
                               expected_endpoint="http://127.0.0.1:17801")
    assert isinstance(got, ScopedCredential)
    assert got.secret == "scoped-secret-1"
    store.delete_credential("c1")
    assert not store.has_credential("c1")
    with pytest.raises(CredentialError):
        store.use_credential("c1", expected_service="ai_studio",
                             expected_endpoint="http://127.0.0.1:17801")


def test_wrong_service_is_withheld(store):
    store.add_connection(connection_id="c2", service="ai_studio",
                         endpoint="http://127.0.0.1:17801", secret="s2")
    with pytest.raises(ConnectionMismatch):
        store.use_credential("c2", expected_service="actionmesh",
                             expected_endpoint="http://127.0.0.1:17801")


def test_wrong_endpoint_is_withheld(store):
    """The binding that stops a redirect / wrong host from getting the secret."""
    store.add_connection(connection_id="c3", service="ai_studio",
                         endpoint="http://127.0.0.1:17801", secret="s3")
    with pytest.raises(ConnectionMismatch):
        store.use_credential("c3", expected_service="ai_studio",
                             expected_endpoint="http://evil.example:17801")


def test_revoked_connection_is_rejected(store):
    store.add_connection(connection_id="c4", service="actionmesh",
                         endpoint="http://127.0.0.1:57121", secret="s4")
    store.delete_credential("c4")
    with pytest.raises(CredentialError):
        store.use_credential("c4", expected_service="actionmesh",
                             expected_endpoint="http://127.0.0.1:57121")


def test_secret_never_in_the_nonsecret_record(tmp_path):
    if not _HAS_SECURITY:
        pytest.skip("no `security` CLI")
    s = CredentialStore(tmp_path, prefix=_TEST_PREFIX)
    s.add_connection(connection_id="c5", service="ai_studio",
                     endpoint="http://127.0.0.1:17801", secret="TOP-SECRET-XYZ")
    try:
        # The JSON index must not contain the secret value anywhere.
        index_text = (tmp_path / "interop" / "connections.json").read_text()
        assert "TOP-SECRET-XYZ" not in index_text
        rec = s.connection("c5")
        assert rec is not None
        assert rec.service == "ai_studio"
        # repr must not leak it either.
        cred = s.use_credential("c5", expected_service="ai_studio",
                                expected_endpoint="http://127.0.0.1:17801")
        assert "TOP-SECRET-XYZ" not in repr(cred)
    finally:
        s.delete_credential("c5")


def test_unknown_service_is_refused(store):
    with pytest.raises(CredentialError):
        store.add_connection(connection_id="x", service="not_a_service",
                             endpoint="http://x", secret="y")


def test_test_prefix_isolates_from_production(tmp_path):
    """A test store's keychain service name is prefixed, not the prod name."""
    s = CredentialStore(tmp_path, prefix="vantage-test-isolate")
    assert s._service_name("abc") == "vantage-test-isolate:abc"


def test_unavailable_store_reports_honestly(tmp_path):
    """With no `security` CLI the store says unavailable, never a silent empty."""
    s = CredentialStore(tmp_path, use_cli="")
    assert s.available is False
    with pytest.raises(CredentialUnavailable):
        s.add_connection(connection_id="y", service="ai_studio",
                         endpoint="http://x", secret="z")
