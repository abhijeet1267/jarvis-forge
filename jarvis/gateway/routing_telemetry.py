"""Secret-free, prompt-free routing observability ledger (Milestone M1).

Stores a thread-safe bounded ring buffer of routing metadata events and renders
diagnostic summaries for ``GET /ai/router/diagnostics``. Copies and re-sanitizes
every recorded event so post-record mutation cannot inject secrets (F-07).
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import re
import threading
from typing import Any, Deque, Dict, List, Optional


_SECRET_PATTERNS = (
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*\b", re.IGNORECASE),
    re.compile(r"(?i)(api[_-]?key|token|password|secret)\s*=\s*[^\s&]+"),
    re.compile(r"https?://[^/\s:@]+:[^/\s@]+@"),
)


def _sanitize_text(value: str, max_len: int = 240) -> str:
    cleaned = str(value)
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len]
    return cleaned


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RoutingEvent:
    timestamp: str = field(default_factory=_utc_now_iso)
    role: str = ""
    model_id: str = ""
    provider: str = ""
    local: bool = True
    selection_reason: str = ""
    rejected_candidates: List[Dict[str, str]] = field(default_factory=list)
    fallback_used: bool = False
    schema_valid: Optional[bool] = None
    latency_ms: int = 0
    state_trace: List[str] = field(default_factory=list)
    pressure_state: str = "normal"
    status: str = "COMPLETED"

    def __post_init__(self) -> None:
        self.timestamp = _sanitize_text(self.timestamp or _utc_now_iso(), max_len=64)
        self.role = _sanitize_text(self.role, max_len=64)
        self.model_id = _sanitize_text(self.model_id, max_len=128)
        self.provider = _sanitize_text(self.provider, max_len=64)
        self.local = bool(self.local)
        self.selection_reason = _sanitize_text(self.selection_reason, max_len=240)
        self.rejected_candidates = [
            {
                _sanitize_text(str(k), max_len=64): _sanitize_text(str(v), max_len=160)
                for k, v in item.items()
            }
            for item in (self.rejected_candidates or [])
            if isinstance(item, dict)
        ]
        self.fallback_used = bool(self.fallback_used)
        self.schema_valid = None if self.schema_valid is None else bool(self.schema_valid)
        self.latency_ms = max(0, int(self.latency_ms))
        self.state_trace = [_sanitize_text(str(s), max_len=64) for s in (self.state_trace or [])]
        self.pressure_state = _sanitize_text(self.pressure_state, max_len=64)
        self.status = _sanitize_text(self.status, max_len=64)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "role": self.role,
            "model_id": self.model_id,
            "provider": self.provider,
            "local": self.local,
            "selection_reason": self.selection_reason,
            "rejected_candidates": [dict(c) for c in self.rejected_candidates],
            "fallback_used": self.fallback_used,
            "schema_valid": self.schema_valid,
            "latency_ms": self.latency_ms,
            "state_trace": list(self.state_trace),
            "pressure_state": self.pressure_state,
            "status": self.status,
        }


class RoutingTelemetryLedger:
    """Thread-safe bounded ledger of routing metadata events (never stores prompts or secrets)."""

    def __init__(self, max_events: int = 256) -> None:
        if max_events < 1:
            raise ValueError("max_events must be >= 1")
        self._max_events = int(max_events)
        self._lock = threading.RLock()
        self._events: Deque[RoutingEvent] = deque(maxlen=self._max_events)
        self._total_recorded: int = 0

    @property
    def max_events(self) -> int:
        return self._max_events

    def record(self, event: RoutingEvent) -> RoutingEvent:
        if not isinstance(event, RoutingEvent):
            raise TypeError("event must be a RoutingEvent instance")
        frozen_copy = RoutingEvent(**event.as_dict())
        with self._lock:
            self._events.append(frozen_copy)
            self._total_recorded += 1
        return frozen_copy

    def recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            items = list(self._events)[-limit:]
        return [ev.as_dict() for ev in items]

    def diagnostic_report(self) -> Dict[str, Any]:
        with self._lock:
            events = list(self._events)
            total_recorded = self._total_recorded

        buffered = len(events)
        local_count = sum(1 for e in events if e.local)
        cloud_count = buffered - local_count
        fallback_count = sum(1 for e in events if e.fallback_used)

        schema_checked = [e.schema_valid for e in events if e.schema_valid is not None]
        schema_valid_count = sum(1 for v in schema_checked if v)
        schema_invalid_count = len(schema_checked) - schema_valid_count

        status_counts = dict(Counter(e.status for e in events))
        role_counts = dict(Counter(e.role for e in events))
        model_counts = dict(Counter(e.model_id for e in events))
        pressure_counts = dict(Counter(e.pressure_state for e in events))

        latencies = sorted(e.latency_ms for e in events)
        if latencies:
            p95_idx = max(0, math.ceil(0.95 * len(latencies)) - 1)
            latency_summary: Dict[str, Optional[float]] = {
                "min": float(latencies[0]),
                "avg": round(sum(latencies) / len(latencies), 2),
                "p95": float(latencies[p95_idx]),
                "max": float(latencies[-1]),
            }
        else:
            latency_summary = {"min": None, "avg": None, "p95": None, "max": None}

        return {
            "total_recorded": total_recorded,
            "buffered_events": buffered,
            "max_events": self._max_events,
            "local_count": local_count,
            "cloud_count": cloud_count,
            "local_ratio": round(local_count / buffered, 4) if buffered else 0.0,
            "fallback_count": fallback_count,
            "fallback_rate": round(fallback_count / buffered, 4) if buffered else 0.0,
            "schema_valid_count": schema_valid_count,
            "schema_invalid_count": schema_invalid_count,
            "schema_pass_rate": (
                round(schema_valid_count / len(schema_checked), 4)
                if schema_checked
                else None
            ),
            "status_counts": status_counts,
            "role_counts": role_counts,
            "model_counts": model_counts,
            "pressure_state_counts": pressure_counts,
            "latency_ms": latency_summary,
        }

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
            self._total_recorded = 0


_TELEMETRY_LOCK = threading.Lock()
_TELEMETRY_SINGLETON: Optional[RoutingTelemetryLedger] = None


def get_routing_telemetry() -> RoutingTelemetryLedger:
    global _TELEMETRY_SINGLETON
    with _TELEMETRY_LOCK:
        if _TELEMETRY_SINGLETON is None:
            _TELEMETRY_SINGLETON = RoutingTelemetryLedger()
        return _TELEMETRY_SINGLETON


def reset_routing_telemetry() -> None:
    global _TELEMETRY_SINGLETON
    with _TELEMETRY_LOCK:
        if _TELEMETRY_SINGLETON is not None:
            _TELEMETRY_SINGLETON.reset()
        else:
            _TELEMETRY_SINGLETON = RoutingTelemetryLedger()


__all__ = [
    "RoutingEvent",
    "RoutingTelemetryLedger",
    "get_routing_telemetry",
    "reset_routing_telemetry",
]
