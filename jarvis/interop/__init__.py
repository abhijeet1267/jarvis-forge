"""Optional interoperability with two separate local apps.

V38 is *optional* integration with, respectively:

* **ActionMesh** — trusted-device execution; and
* **AI Studio** — local model management and inference.

These are separate programs with their own lives. The rules for this package are
deliberately strict, and every one of them is enforced by a test in
``tests/test_interop_contract_p9.py``:

1. **Vantage never depends on them.** Nothing here is imported by Vantage's
   startup path, and importing this package opens no socket, reads no config and
   starts no thread. With neither app installed, Vantage imports and runs
   unchanged — :meth:`ServiceClient.available` simply reports
   ``NOT CONFIGURED``.
2. **No merging, no duplication.** This module is a *thin client and a versioned
   contract*, not a reimplementation of their capabilities. It discovers what a
   service offers and calls it; it does not own models, devices or execution.
3. **A scoped credential, never the master token.** The caller supplies a
   credential scoped to this one integration. This package never reads or holds
   the Vantage master token, and it refuses to send a credential it did not get
   explicitly.
4. **Absence is a first-class outcome, not an error.** Discovery reports
   ``NOT CONFIGURED`` / ``UNREACHABLE`` / ``VERSION`` without raising.
5. **No blind retry of a consequential action.** A consequential request whose
   outcome is uncertain (timeout, or a dropped connection after the request was
   sent) is reported as ``UNKNOWN`` and is *not* retried. Only a request that
   provably never left (a failure before the bytes were sent) is honestly
   ``UNREACHABLE`` and safe to retry.

Live interoperability with real ActionMesh or AI Studio has **not** been
verified. Only the contract and the graceful-degradation behaviour are tested,
against an injected fake transport. Do not describe this package as a verified
integration.

The public surface lives in two sibling modules, :mod:`jarvis.interop.ai_studio`
and :mod:`jarvis.interop.actionmesh`; the shared machinery (transport, envelope,
version negotiation, the outcome taxonomy) is in :mod:`jarvis.interop._base`.
"""

from __future__ import annotations

from ._base import (
    CONTRACT_VERSION,
    AvailabilityState,
    Discovery,
    EnvelopeError,
    ServiceClient,
    Status,
    Transport,
    TransportResult,
    UrllibTransport,
    budget_seconds,
    version_compatible,
)

__all__ = [
    "CONTRACT_VERSION",
    "AvailabilityState",
    "Discovery",
    "EnvelopeError",
    "ServiceClient",
    "Status",
    "Transport",
    "TransportResult",
    "UrllibTransport",
    "budget_seconds",
    "version_compatible",
]
