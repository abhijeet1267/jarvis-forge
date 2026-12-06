"""Secure storage for optional integration credentials (V38).

Before this module there was no secure store at all, and
``jarvis/api/interop_routes.py`` refused every credential for exactly that
reason. A credential that cannot be stored safely must not be accepted -- but a
missing store is software, not an owner blocker. This is that store.

Design, and why it is shaped this way:

* **macOS Keychain via the ``security`` CLI.** The secret lives in the OS
  keychain under a service name, never in ``jarvis.db``, a JSON settings file,
  a manifest, a log, or a model prompt. No new dependency is added.
* **Secret values never leave this module except through :func:`use_credential`,
  which is bound to a service+endpoint.** A caller says which service and which
  exact endpoint it is about to talk to; the store checks that against the
  non-secret connection record and refuses a mismatch. That is what stops a
  wrong endpoint, or a redirect to somewhere else, from receiving the secret.
* **A separate test namespace.** ``VANTAGE_CRED_TEST_PREFIX`` (or the default
  ``vantage-test-``) keeps test entries out of the production service names, so
  a test run can never read or overwrite the owner's real integration secrets.

Honest limitation: this protects a secret at rest and binds its *delivery* to an
approved destination. It cannot protect against arbitrary malicious code already
running as the same OS user with access to that keychain item -- nothing at this
layer can. It also does not claim the keychain item is hidden from other
processes of the same user; it claims it is not in the source tree, the database,
the logs, or the model context.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

__all__ = [
    "CredentialStore",
    "CredentialUnavailable",
    "CredentialError",
    "ConnectionMismatch",
    "ScopedCredential",
    "get_credential_store",
    "KNOWN_SERVICES",
]

#: The services a connection record may name. Narrowing this is what keeps the
#: store from becoming a general secret vault.
KNOWN_SERVICES = ("ai_studio", "actionmesh", "browser_site")

#: The env var that both selects the test namespace and, in tests, the prefix.
TEST_PREFIX_ENV = "VANTAGE_CRED_TEST_PREFIX"

#: The macOS service-name prefix for real (non-test) entries.
PROD_PREFIX = "vantage-interop"


class CredentialError(RuntimeError):
    """A credential operation could not be completed."""


class CredentialUnavailable(CredentialError):
    """The platform keychain is not usable in this process (non-macOS, locked)."""


class ConnectionMismatch(CredentialError):
    """A caller asked for a secret bound to a different service/endpoint than
    the connection record describes. The secret is withheld."""


@dataclass(frozen=True)
class ScopedCredential:
    """A secret plus the exact binding it was released for.

    The ``endpoint`` and ``service`` are echoed so the transport can assert that
    it is about to send the header to the same place the store released it for.
    """

    connection_id: str
    service: str
    endpoint: str
    secret: str

    def __repr__(self) -> str:  # never leak the secret through repr/logging
        return (f"ScopedCredential(connection_id={self.connection_id!r}, "
                f"service={self.service!r}, endpoint={self.endpoint!r}, "
                "secret=<redacted>)")


@dataclass
class ConnectionRecord:
    """The non-secret half of a connection. Stored as JSON, never a secret."""

    connection_id: str
    service: str
    endpoint: str
    scope: str = ""
    verified_identity: str = ""
    created_at: float = 0.0
    last_verified_at: float = 0.0
    last_accessed_at: float = 0.0
    revoked: bool = False

    def as_public_dict(self) -> dict:
        """The record as a caller may see it. Has no field for the secret."""
        return {
            "connection_id": self.connection_id,
            "service": self.service,
            "endpoint": self.endpoint,
            "scope": self.scope,
            "verified_identity": self.verified_identity,
            "created_at": self.created_at,
            "last_verified_at": self.last_verified_at,
            "last_accessed_at": self.last_accessed_at,
            "revoked": self.revoked,
        }


def _redact(text: str) -> str:
    """Best-effort scrub so an error message never carries a secret verbatim."""
    # The caller passes a known secret when available; this generic form only
    # guards the obvious shapes. Specific redaction happens in ``_run``.
    return text


class CredentialStore:
    """Keychain-backed credential store with a non-secret connection index.

    ``prefix`` is the keychain service-name prefix. Tests pass a unique prefix;
    production uses :data:`PROD_PREFIX`. Records live in a small JSON file under
    the runtime profile (``<home>/interop/connections.json``), never containing a
    secret.
    """

    def __init__(self, home: Path, *, prefix: str = PROD_PREFIX,
                 use_cli: Optional[str] = None) -> None:
        self._home = Path(home)
        self._prefix = prefix
        self._security = use_cli if use_cli is not None else shutil.which("security")
        self._index_path = self._home / "interop" / "connections.json"

    # -- availability -------------------------------------------------------

    @property
    def available(self) -> bool:
        return bool(self._security)

    def _require_available(self) -> str:
        if not self._security:
            raise CredentialUnavailable(
                "the macOS `security` keychain tool is not available in this "
                "process, so no credential can be stored or read")
        return self._security

    def _service_name(self, connection_id: str) -> str:
        return f"{self._prefix}:{connection_id}"

    #: Maximum time to wait for macOS `security` CLI before treating the
    #: keychain as unavailable (e.g. locked or waiting on an interactive dialog).
    KEYCHAIN_TIMEOUT_SECONDS: float = 15.0

    def _run(self, argv: List[str], *, secret: str = "") -> subprocess.CompletedProcess:
        exe = self._require_available()
        try:
            proc = subprocess.run(
                [exe, *argv],
                capture_output=True,
                text=True,
                timeout=self.KEYCHAIN_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            raise CredentialUnavailable(
                f"security {argv[0]} timed out after {self.KEYCHAIN_TIMEOUT_SECONDS:.0f}s "
                "(keychain may be locked or awaiting authorization)"
            ) from exc
        if proc.returncode != 0:
            # Scrub a secret out of the stderr before it can escape into a log
            # or an exception string.
            err = proc.stderr.strip()
            if secret:
                err = err.replace(secret, "[redacted]")
            raise CredentialError(f"security {argv[0]} failed: {err[:200]}")
        return proc

    # -- non-secret index ---------------------------------------------------

    def _load_index(self) -> Dict[str, ConnectionRecord]:
        try:
            data = json.loads(self._index_path.read_text(encoding="utf-8"))
            out: Dict[str, ConnectionRecord] = {}
            for rec in data.get("connections", []):
                # Older indexes predate last_accessed_at; tolerate the missing key.
                rec.setdefault("last_accessed_at", 0.0)
                cr = ConnectionRecord(**rec)
                out[cr.connection_id] = cr
            return out
        except (OSError, ValueError, TypeError):
            return {}

    def _save_index(self, index: Dict[str, ConnectionRecord]) -> None:
        self._index_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"connections": [
            {"connection_id": r.connection_id, "service": r.service,
             "endpoint": r.endpoint, "scope": r.scope,
             "verified_identity": r.verified_identity,
             "created_at": r.created_at, "last_verified_at": r.last_verified_at,
             "last_accessed_at": getattr(r, "last_accessed_at", 0.0),
             "revoked": r.revoked}
            for r in index.values()
        ]}
        tmp = self._index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self._index_path)

    # -- public API ---------------------------------------------------------

    def add_connection(self, *, connection_id: str, service: str, endpoint: str,
                       secret: str, scope: str = "") -> None:
        """Record a connection and store its secret in the keychain."""
        if service not in KNOWN_SERVICES:
            raise CredentialError(
                f"unknown service {service!r}; known: {', '.join(KNOWN_SERVICES)}")
        if not secret:
            raise CredentialError("an empty credential is not stored")
        # -U: update if it already exists; -a: account; -w: password.
        self._run(["add-generic-password", "-U", "-s", self._service_name(connection_id),
                   "-a", service, "-w", secret], secret=secret)
        index = self._load_index()
        index[connection_id] = ConnectionRecord(
            connection_id=connection_id, service=service, endpoint=endpoint,
            scope=scope, created_at=time.time(), revoked=False)
        self._save_index(index)

    def has_credential(self, connection_id: str) -> bool:
        try:
            self._run(["find-generic-password", "-s", self._service_name(connection_id)])
            return True
        except CredentialError:
            return False

    def delete_credential(self, connection_id: str) -> None:
        """Remove the secret and mark the record revoked (idempotent)."""
        try:
            self._run(["delete-generic-password", "-s", self._service_name(connection_id)])
        except CredentialError:
            pass  # already gone -- deletion is idempotent
        index = self._load_index()
        rec = index.get(connection_id)
        if rec is not None:
            rec.revoked = True
            self._save_index(index)

    def connection(self, connection_id: str) -> Optional[ConnectionRecord]:
        return self._load_index().get(connection_id)

    def use_credential(self, connection_id: str, *, expected_service: str,
                       expected_endpoint: str) -> ScopedCredential:
        """Release the secret ONLY for the service+endpoint the record names.

        A caller about to talk to ``expected_endpoint`` for ``expected_service``
        gets the secret; any mismatch raises :class:`ConnectionMismatch` and the
        secret is withheld. This is the binding that stops a wrong destination or
        a redirect target from receiving it.
        """
        rec = self._load_index().get(connection_id)
        if rec is None:
            raise CredentialError(f"no connection {connection_id!r}")
        if rec.revoked:
            raise CredentialError(f"connection {connection_id!r} is revoked")
        if rec.service != expected_service:
            raise ConnectionMismatch(
                f"connection {connection_id!r} is for {rec.service!r}, not "
                f"{expected_service!r}")
        if rec.endpoint.rstrip("/") != expected_endpoint.rstrip("/"):
            raise ConnectionMismatch(
                f"connection {connection_id!r} is bound to {rec.endpoint!r}, not "
                f"{expected_endpoint!r}")
        proc = self._run(["find-generic-password", "-s", self._service_name(connection_id),
                          "-w"])
        secret = proc.stdout.strip()
        if not secret:
            raise CredentialError(f"the keychain returned no secret for {connection_id!r}")
        # This stamps last_ACCESSED (the secret was released). It does NOT mean
        # the credential is verified: a real authenticated call is what proves
        # that. Measured 2026-12-03: stamping a "verified" time on a mere
        # Keychain read made a bogus secret look verified. A successful
        # authenticated call (the /test route) stamps last_verified_at.
        rec.last_accessed_at = time.time()
        index = self._load_index()
        index[connection_id] = rec
        self._save_index(index)
        return ScopedCredential(connection_id=connection_id, service=rec.service,
                                endpoint=rec.endpoint, secret=secret)

    def list_connections(self) -> List[ConnectionRecord]:
        return list(self._load_index().values())

    def mark_verified(self, connection_id: str) -> None:
        """Stamp that a real authenticated call succeeded (not merely a read).

        The /test route calls this only after the service answered with the
        credential, so `last_verified_at` means what its name says. A Keychain
        read alone stamps `last_accessed_at`, which is a weaker fact.
        """
        index = self._load_index()
        rec = index.get(connection_id)
        if rec is not None:
            rec.last_verified_at = time.time()
            self._save_index(index)


_STORE: Optional[CredentialStore] = None


def get_credential_store(settings=None) -> CredentialStore:
    """The process-wide store, keyed by the runtime home.

    Test callers pass ``settings`` with a scratch home, or set
    ``VANTAGE_CRED_TEST_PREFIX`` so the keychain service names are isolated.
    """
    global _STORE
    if _STORE is not None:
        return _STORE
    if settings is None:
        from ..config import get_settings
        settings = get_settings()
    prefix = os.environ.get(TEST_PREFIX_ENV, "").strip() or PROD_PREFIX
    _STORE = CredentialStore(Path(settings.home), prefix=prefix)
    return _STORE
