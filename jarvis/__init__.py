"""Vantage - a permissioned, multi-agent personal AI operating system.

This package implements the *Core* described in section 60 of the plan:

    1. Orchestrator
    2. Tool Registry
    3. Permission Engine
    4. Laptop Agent
    5. Memory
    6. Audit Log

The proof loop is:

    Intent -> Plan -> Permission -> Tool -> Execution -> Verification
           -> Memory -> Response
"""

__version__ = "0.3.0"

# A staged bundle is the authority on its own version.
#
# Measured 2026-11-24: the native bundle's Info.plist said 0.2.0 while its own
# `/health/identity` reported 0.1.0, because this constant and the plist were
# independent. `scripts/build_native_bundle.py` now writes `_build_info.py` at
# stage time; when it is present it wins, so the app can never misreport which
# build is running. A source checkout has no such file and keeps the default.
try:  # pragma: no cover - exercised by the packaged app, not the source tree
    from ._build_info import VERSION as __version__  # noqa: F811
except Exception:  # noqa: BLE001 - absence is the normal source-tree case
    pass

__all__ = ["__version__"]
