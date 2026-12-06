"""Real-time macOS system pressure probe for resource-aware local AI routing.

Reads actual OS telemetry (unified memory via ``vm_stat`` + ``sysctl hw.memsize``
and CPU load via ``os.getloadavg``) with a short TTL cache so routing decisions
never add per-turn latency.

Honesty invariant:
* Never invents sensor readings. If a platform or sandbox does not expose
  thermal telemetry or memory pages, those fields are reported as ``"unknown"``
  or ``None`` rather than fabricated.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from typing import Any, Dict, Optional

_CACHE_TTL_SECONDS = 5.0
_CACHED_AT: float = 0.0
_CACHED_SNAPSHOT: Optional[Dict[str, Any]] = None

_PAGE_SIZE_RE = re.compile(r"page size of (\d+) bytes", re.I)
_VM_LINE_RE = re.compile(r"^([^:]+):\s+(\d+)\.?$")


def parse_vm_stat(output: str) -> Optional[float]:
    """Return available (free + inactive + speculative + purgeable) RAM in GiB."""
    if not output:
        return None
    page_size = 16384
    first_line = output.splitlines()[0] if output.splitlines() else ""
    m = _PAGE_SIZE_RE.search(first_line)
    if m:
        page_size = int(m.group(1))
    counts: Dict[str, int] = {}
    for line in output.splitlines()[1:]:
        lm = _VM_LINE_RE.match(line.strip())
        if lm:
            counts[lm.group(1).strip().lower()] = int(lm.group(2))
    avail_pages = (
        counts.get("pages free", 0)
        + counts.get("pages inactive", 0)
        + counts.get("pages speculative", 0)
        + counts.get("pages purgeable", 0)
    )
    if avail_pages <= 0 and "pages free" not in counts:
        return None
    return round((avail_pages * page_size) / (1024 ** 3), 2)


def _read_total_memory_gb() -> Optional[float]:
    try:
        proc = subprocess.run(
            ["sysctl", "-n", "hw.memsize"],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip().isdigit():
            return round(int(proc.stdout.strip()) / (1024 ** 3), 2)
    except Exception:
        pass
    return None


def _read_available_memory_gb() -> Optional[float]:
    try:
        proc = subprocess.run(
            ["vm_stat"],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
        if proc.returncode == 0:
            return parse_vm_stat(proc.stdout)
    except Exception:
        pass
    return None


def _read_thermal_state() -> str:
    """Return macOS thermal state when available, else 'unknown' (never fabricated)."""
    try:
        proc = subprocess.run(
            ["pmset", "-g", "therm"],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
        text = (proc.stdout or "").lower()
        if proc.returncode == 0 and "cpu_speed_limit" in text:
            m = re.search(r"cpu_speed_limit\s*=\s*(\d+)", text)
            if m:
                limit = int(m.group(1))
                if limit <= 50:
                    return "critical"
                if limit <= 80:
                    return "serious"
                if limit < 100:
                    return "fair"
                return "nominal"
    except Exception:
        pass
    return "unknown"


def read_system_pressure(*, bypass_cache: bool = False) -> Dict[str, Any]:
    """Return a live (TTL-cached) system pressure snapshot."""
    global _CACHED_AT, _CACHED_SNAPSHOT
    now = time.monotonic()
    if not bypass_cache and _CACHED_SNAPSHOT is not None and (now - _CACHED_AT) < _CACHE_TTL_SECONDS:
        return dict(_CACHED_SNAPSHOT)

    load_1m: Optional[float] = None
    try:
        load_1m = round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):
        pass

    snapshot: Dict[str, Any] = {
        "free_memory_gb": _read_available_memory_gb(),
        "total_memory_gb": _read_total_memory_gb(),
        "load_1m": load_1m,
        "cpu_count": os.cpu_count() or 1,
        "thermal_state": _read_thermal_state(),
    }
    _CACHED_AT = now
    _CACHED_SNAPSHOT = snapshot
    return dict(snapshot)


__all__ = ["parse_vm_stat", "read_system_pressure"]
