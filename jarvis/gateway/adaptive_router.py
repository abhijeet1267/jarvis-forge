"""Adaptive 6-role local model router & benchmark profile store (Milestone M1).

Maps Vantage's 6 model roles (``fast``, ``general``, ``reasoning``, ``coding``,
``research``, ``vision``) to the best *actually installed* and *memory-fitting*
local models on Apple Silicon (e.g., 24 GB unified memory), combining:

1. **Measured benchmark evidence** (``$JARVIS_HOME/role_profiles.json`` written by
   ``benchmarks/local_model_bench.py``): score, JSON validity, schema pass rate,
   and p50/p95 latency. Verified measurements always outrank heuristics.
2. **Deterministic hardware-fit heuristics** when no fresh benchmark exists:
   parses model size (GB), parameter class (B), and architecture capability hints
   (vision, coding, reasoning) while strictly excluding embedding models from
   chat roles.
3. **3-tier memory & thermal step-down**:
   * ``thermal_state in ("serious", "critical")`` or ``free_memory_gb < 6.0``:
     steps down heavy roles (``reasoning``, ``coding``, ``research``) to ``fast``.
   * ``6.0 <= free_memory_gb < 10.0`` (or model size exceeds ``free_memory_gb - 2.5``):
     steps down oversized heavy models (e.g. 16 GB 27B) to the highest-ranked
     mid-tier candidate that fits in RAM instead of thrashing unified memory.
   * Healthy-route awareness: skips any candidate currently marked
     ``HEALTH_UNHEALTHY`` or ``model_not_found`` in :mod:`jarvis.gateway.route_health`.

Honesty & safety invariants:
* Never invents benchmark scores or hardware telemetry.
* Never modifies policy gates or execution authority — routing only selects
  which model answers a prompt.
* Never touches ``main`` config or external cloud providers unless a profile was
  explicitly saved for that provider.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .route_health import HEALTH_UNHEALTHY, compute_state, get_route_health

#: Canonical 6 model roles supported by Vantage's ModelRouter.
ROLE_NAMES: Tuple[str, ...] = (
    "fast",
    "general",
    "reasoning",
    "coding",
    "research",
    "vision",
)

#: Heavy roles eligible for memory/thermal step-down.
HEAVY_ROLES = frozenset({"reasoning", "coding", "research"})

#: Schema version for persisted role profiles.
PROFILE_SCHEMA = "vantage-role-profiles/1"

#: Default TTL for benchmark-verified role profiles (14 days).
PROFILE_TTL_SECONDS = 14 * 24 * 3600

#: Minimum OS RAM headroom reserved when recommending a local model.
DEFAULT_OS_HEADROOM_GB = 4.0

#: Minimum headroom required above a model's known size during active routing.
ACTIVE_FIT_HEADROOM_GB = 2.5

_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(TB|GB|MB|KB)\s*$", re.I)
_PARAMS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([BMK])\b", re.I)

_VISION_HINTS = (
    "vision",
    "-vl",
    "_vl",
    "vl-",
    "pixtral",
    "llava",
    "minicpm-v",
    "internvl",
    "molmo",
    "gemma-4",
    "gemma4",
    "gemma-3",
    "gemma3",
    "qwen2.5-vl",
    "qwen3-vl",
)
_CODING_HINTS = (
    "coder",
    "codestral",
    "codegemma",
    "starcoder",
    "devstral",
    "deepseek-coder",
    "qwen2.5-coder",
    "qwen3-coder",
)
_REASONING_HINTS = (
    "r1",
    "qwq",
    "reason",
    "think",
    "distill",
    "o1",
    "o3",
    "o4",
)
_EMBEDDING_HINTS = (
    "embed",
    "bge-",
    "e5-",
    "nomic-embed",
    "mxbai-embed",
    "gte-",
)


def parse_size_gb(raw: Any) -> Optional[float]:
    """Parse a human size string (e.g. '5.78 GB', '84.11 MB') into GiB."""
    if isinstance(raw, (int, float)) and raw > 0:
        return round(float(raw), 3)
    text = str(raw or "").strip()
    if not text:
        return None
    m = _SIZE_RE.match(text)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).upper()
    if unit == "TB":
        return round(val * 1024.0, 3)
    if unit == "GB":
        return round(val, 3)
    if unit == "MB":
        return round(val / 1024.0, 4)
    if unit == "KB":
        return round(val / (1024.0 ** 2), 6)
    return None


def parse_params_b(raw: Any, model_id: str = "") -> Optional[float]:
    """Parse parameter count in billions (e.g. '9B' -> 9.0, '1.7B' -> 1.7)."""
    for source in (str(raw or ""), str(model_id or "")):
        m = _PARAMS_RE.search(source)
        if not m:
            continue
        val = float(m.group(1))
        unit = m.group(2).upper()
        if unit == "B":
            return round(val, 2)
        if unit == "M":
            return round(val / 1000.0, 4)
        if unit == "K":
            return round(val / 1_000_000.0, 6)
    return None


@dataclass(frozen=True)
class LocalModelSpec:
    """Normalized metadata for one installed local model."""

    model_id: str
    kind: str = "llm"
    params_b: Optional[float] = None
    size_gb: Optional[float] = None
    arch: str = ""
    loaded: bool = False
    is_embedding: bool = False
    vision_capable: bool = False
    coding_specialized: bool = False
    reasoning_specialized: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return {
            "model_id": self.model_id,
            "kind": self.kind,
            "params_b": self.params_b,
            "size_gb": self.size_gb,
            "arch": self.arch,
            "loaded": self.loaded,
            "is_embedding": self.is_embedding,
            "vision_capable": self.vision_capable,
            "coding_specialized": self.coding_specialized,
            "reasoning_specialized": self.reasoning_specialized,
        }


def classify_local_model(entry: Dict[str, Any]) -> LocalModelSpec:
    """Normalize an inventory row from ``list_local_models()`` into a LocalModelSpec."""
    model_id = str(entry.get("id") or entry.get("model_id") or "").strip()
    kind = str(entry.get("kind") or "llm").strip().lower()
    arch = str(entry.get("arch") or "").strip().lower()
    hay = f"{model_id.lower()} {arch}"

    is_embedding = kind == "embedding" or any(h in hay for h in _EMBEDDING_HINTS)
    vision_capable = (not is_embedding) and any(h in hay for h in _VISION_HINTS)
    coding_specialized = (not is_embedding) and any(h in hay for h in _CODING_HINTS)
    reasoning_specialized = (not is_embedding) and any(h in hay for h in _REASONING_HINTS)

    size_gb = parse_size_gb(entry.get("size_gb") if "size_gb" in entry else entry.get("size"))
    params_b = parse_params_b(entry.get("params"), model_id)
    if size_gb is None and params_b is not None:
        # Conservative Q4/Q5 estimate (~0.65 GB per billion parameters) only when
        # the runtime did not report disk size.
        size_gb = round(params_b * 0.65, 2)

    return LocalModelSpec(
        model_id=model_id,
        kind="embedding" if is_embedding else kind,
        params_b=params_b,
        size_gb=size_gb,
        arch=arch,
        loaded=bool(entry.get("loaded", False)),
        is_embedding=is_embedding,
        vision_capable=vision_capable,
        coding_specialized=coding_specialized,
        reasoning_specialized=reasoning_specialized,
    )


@dataclass
class RoleCandidate:
    """One ranked model candidate for a role, with provenance of how it was ranked."""

    model: str
    source: str  # "benchmark" | "heuristic"
    score: float
    size_gb: Optional[float] = None
    p50_ms: Optional[int] = None
    json_valid_rate: Optional[float] = None
    schema_pass_rate: Optional[float] = None
    memory_fit: bool = True
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "model": self.model,
            "source": self.source,
            "score": round(float(self.score), 4),
            "size_gb": self.size_gb,
            "p50_ms": self.p50_ms,
            "json_valid_rate": self.json_valid_rate,
            "schema_pass_rate": self.schema_pass_rate,
            "memory_fit": self.memory_fit,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> Optional["RoleCandidate"]:
        if not isinstance(raw, dict):
            return None
        model = str(raw.get("model") or "").strip()
        if not model:
            return None
        return cls(
            model=model,
            source=str(raw.get("source") or "heuristic"),
            score=float(raw.get("score") or 0.0),
            size_gb=parse_size_gb(raw.get("size_gb")),
            p50_ms=int(raw["p50_ms"]) if raw.get("p50_ms") is not None else None,
            json_valid_rate=(
                float(raw["json_valid_rate"])
                if raw.get("json_valid_rate") is not None
                else None
            ),
            schema_pass_rate=(
                float(raw["schema_pass_rate"])
                if raw.get("schema_pass_rate") is not None
                else None
            ),
            memory_fit=bool(raw.get("memory_fit", True)),
            reason=str(raw.get("reason") or ""),
        )


@dataclass
class RoleProfile:
    """Persisted 6-role routing profile for one provider."""

    provider_id: str
    roles: Dict[str, List[RoleCandidate]] = field(default_factory=dict)
    updated_at: float = 0.0
    total_memory_gb: Optional[float] = None
    source: str = "benchmark"  # "benchmark" | "heuristic"
    schema: str = PROFILE_SCHEMA

    def is_fresh(self, *, ttl: float = PROFILE_TTL_SECONDS, now: Optional[float] = None) -> bool:
        if self.updated_at <= 0:
            return False
        current = time.time() if now is None else now
        return (current - self.updated_at) < ttl

    def candidates_for(self, role: str) -> List[RoleCandidate]:
        return list(self.roles.get(role) or [])

    def primary_for(self, role: str) -> Optional[RoleCandidate]:
        cands = self.roles.get(role) or []
        return cands[0] if cands else None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "schema": self.schema,
            "provider_id": self.provider_id,
            "source": self.source,
            "updated_at": self.updated_at,
            "total_memory_gb": self.total_memory_gb,
            "roles": {
                role: [c.as_dict() for c in cands]
                for role, cands in self.roles.items()
            },
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> Optional["RoleProfile"]:
        if not isinstance(raw, dict):
            return None
        provider_id = str(raw.get("provider_id") or "").strip().lower()
        if not provider_id:
            return None
        roles_raw = raw.get("roles") or {}
        roles: Dict[str, List[RoleCandidate]] = {}
        if isinstance(roles_raw, dict):
            for role in ROLE_NAMES:
                entries = roles_raw.get(role) or []
                parsed = [RoleCandidate.from_dict(item) for item in entries]
                roles[role] = [c for c in parsed if c is not None]
        return cls(
            provider_id=provider_id,
            roles=roles,
            updated_at=float(raw.get("updated_at") or 0.0),
            total_memory_gb=parse_size_gb(raw.get("total_memory_gb")),
            source=str(raw.get("source") or "benchmark"),
            schema=str(raw.get("schema") or PROFILE_SCHEMA),
        )


def profile_path(home: Optional[Path] = None) -> Path:
    """Path to the persisted 6-role profile JSON under JARVIS_HOME."""
    if home is None:
        from ..config import get_settings

        home = get_settings().home
    return Path(home) / "role_profiles.json"


class RoleProfileStore:
    """Read/write store for benchmark-backed 6-role profiles."""

    def __init__(self, home: Optional[Path] = None) -> None:
        self.home = Path(home) if home is not None else None

    @property
    def path(self) -> Path:
        return profile_path(self.home)

    def load(self, provider_id: Optional[str] = None) -> Optional[RoleProfile]:
        p = self.path
        if not p.is_file():
            return None
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        # Support either single-provider profile or multi-provider map {"providers": {...}}
        if "providers" in raw and isinstance(raw["providers"], dict):
            target = (provider_id or "").strip().lower()
            if not target:
                return None
            sub = raw["providers"].get(target)
            return RoleProfile.from_dict(sub) if isinstance(sub, dict) else None
        prof = RoleProfile.from_dict(raw)
        if prof is None:
            return None
        if provider_id and prof.provider_id != provider_id.strip().lower():
            return None
        return prof

    def save(self, profile: RoleProfile) -> Path:
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        existing: Dict[str, Any] = {}
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("providers"), dict):
                    existing = dict(loaded["providers"])
                elif isinstance(loaded, dict) and loaded.get("provider_id"):
                    existing[str(loaded["provider_id"]).lower()] = loaded
            except Exception:
                existing = {}
        existing[profile.provider_id.lower()] = profile.as_dict()
        payload = {
            "schema": PROFILE_SCHEMA,
            "updated_at": time.time(),
            "providers": existing,
        }
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, p)
        return p


def _safe_ram_budget_gb(
    free_memory_gb: Optional[float],
    total_memory_gb: Optional[float],
) -> Optional[float]:
    """Maximum local model size (GiB) that can load without thrashing unified memory."""
    if isinstance(free_memory_gb, (int, float)) and free_memory_gb > 0:
        return round(max(1.5, float(free_memory_gb) - DEFAULT_OS_HEADROOM_GB), 2)
    if isinstance(total_memory_gb, (int, float)) and total_memory_gb > 0:
        # On a 24 GB Mac, leave ~35% for macOS + Vantage + KV cache.
        return round(max(2.0, float(total_memory_gb) * 0.65), 2)
    return None


def _heuristic_role_score(role: str, spec: LocalModelSpec, budget_gb: Optional[float]) -> Tuple[float, str]:
    """Deterministic role fitness score in [0, 1] when benchmark scores are absent."""
    size = spec.size_gb
    params = spec.params_b or 7.0
    fits = True if (budget_gb is None or size is None) else (size <= budget_gb)
    fit_penalty = 0.0 if fits else -0.45

    if role == "fast":
        # Prefer small, low-latency models (<= 4B) and already-loaded models.
        if params <= 3.5:
            base = 0.92
            note = f"compact {params:g}B model ideal for low-latency routing"
        elif params <= 10.0:
            base = 0.72
            note = f"mid-size {params:g}B fallback for fast role"
        else:
            base = 0.38
            note = f"large {params:g}B model (higher latency for fast role)"
        if spec.loaded:
            base += 0.05
        return max(0.0, min(1.0, base + fit_penalty)), note

    if role == "general":
        # Sweet spot on 24 GB Apple Silicon: 7B–14B balanced instruct models.
        if 6.5 <= params <= 14.5:
            base = 0.90
            note = f"balanced {params:g}B model fits interactive general tasks"
        elif params > 14.5:
            base = 0.78
            note = f"high-capacity {params:g}B model (heavier footprint)"
        else:
            base = 0.65
            note = f"compact {params:g}B model"
        if spec.loaded:
            base += 0.04
        return max(0.0, min(1.0, base + fit_penalty)), note

    if role == "coding":
        base = 0.70
        if spec.coding_specialized:
            base += 0.22
            note = f"coding-specialized {params:g}B model"
        elif params >= 20.0:
            base = 0.86
            note = f"high-capacity {params:g}B model for code generation"
        elif params >= 8.0:
            base = 0.78
            note = f"capable {params:g}B general/coding model"
        else:
            base = 0.50
            note = f"compact {params:g}B fallback for coding"
        return max(0.0, min(1.0, base + fit_penalty)), note

    if role == "reasoning":
        if params >= 20.0:
            base = 0.90
            note = f"large {params:g}B model for multi-step planning"
        elif params >= 8.0:
            base = 0.80
            note = f"mid-tier {params:g}B model for planning"
        else:
            base = 0.48
            note = f"compact {params:g}B fallback"
        if spec.reasoning_specialized:
            base = min(0.98, base + 0.07)
            note += " (reasoning/distill tuned)"
        return max(0.0, min(1.0, base + fit_penalty)), note

    if role == "research":
        if params >= 12.0:
            base = 0.88
            note = f"high-context {params:g}B model for synthesis"
        elif params >= 7.0:
            base = 0.78
            note = f"mid-tier {params:g}B model for synthesis"
        else:
            base = 0.50
            note = f"compact {params:g}B fallback"
        return max(0.0, min(1.0, base + fit_penalty)), note

    if role == "vision":
        if spec.vision_capable:
            base = 0.92
            note = f"vision-capable {params:g}B model"
        else:
            base = 0.20
            note = "no vision modality detected (text-only fallback)"
        return max(0.0, min(1.0, base + fit_penalty)), note

    return max(0.0, min(1.0, 0.5 + fit_penalty)), "default fallback"


def recommend_role_assignments(
    inventory: Dict[str, Any],
    *,
    provider_id: str = "lmstudio",
    benchmark_profile: Optional[RoleProfile] = None,
) -> RoleProfile:
    """Build a ranked 6-role RoleProfile from local inventory + optional benchmarks.

    Embedding models are strictly excluded. When a fresh ``benchmark_profile``
    contains measured scores for an installed model, those verified scores take
    precedence over heuristics while still honoring live memory fit.
    """
    raw_models = inventory.get("models") or []
    specs = [
        classify_local_model(m)
        for m in raw_models
        if isinstance(m, dict) and (m.get("id") or m.get("model_id"))
    ]
    chat_specs = [s for s in specs if not s.is_embedding]
    by_id = {s.model_id: s for s in chat_specs}

    free_gb = inventory.get("free_memory_gb")
    total_gb = inventory.get("total_memory_gb")
    budget_gb = _safe_ram_budget_gb(free_gb, total_gb)

    fresh_bench = (
        benchmark_profile
        if (benchmark_profile is not None and benchmark_profile.is_fresh())
        else None
    )

    roles: Dict[str, List[RoleCandidate]] = {}
    for role in ROLE_NAMES:
        candidates: List[RoleCandidate] = []
        seen: set[str] = set()

        # 1. Verified benchmark candidates that are actually installed.
        if fresh_bench is not None:
            for cand in fresh_bench.candidates_for(role):
                if cand.model not in by_id:
                    continue
                spec = by_id[cand.model]
                size_gb = cand.size_gb if cand.size_gb is not None else spec.size_gb
                fits = True if (budget_gb is None or size_gb is None) else (size_gb <= budget_gb)
                candidates.append(
                    RoleCandidate(
                        model=cand.model,
                        source="benchmark",
                        score=cand.score,
                        size_gb=size_gb,
                        p50_ms=cand.p50_ms,
                        json_valid_rate=cand.json_valid_rate,
                        schema_pass_rate=cand.schema_pass_rate,
                        memory_fit=fits,
                        reason=cand.reason or f"benchmark score={cand.score:.2f}",
                    )
                )
                seen.add(cand.model)

        # 2. Remaining installed chat models ranked deterministically by heuristic.
        for spec in chat_specs:
            if spec.model_id in seen:
                continue
            score, note = _heuristic_role_score(role, spec, budget_gb)
            fits = True if (budget_gb is None or spec.size_gb is None) else (spec.size_gb <= budget_gb)
            candidates.append(
                RoleCandidate(
                    model=spec.model_id,
                    source="heuristic",
                    score=score,
                    size_gb=spec.size_gb,
                    memory_fit=fits,
                    reason=note if fits else f"{note}; exceeds safe RAM budget ({budget_gb} GB)",
                )
            )

        # Sort: memory-fitting first, then benchmark before heuristic at similar score,
        # then highest score, then lower latency / smaller footprint as tie-breaker.
        candidates.sort(
            key=lambda c: (
                1 if c.memory_fit else 0,
                1 if c.source == "benchmark" else 0,
                c.score,
                -(c.p50_ms or 0) if c.p50_ms is not None else 0,
                -(c.size_gb or 0.0),
            ),
            reverse=True,
        )
        roles[role] = candidates

    return RoleProfile(
        provider_id=provider_id.strip().lower() or "lmstudio",
        roles=roles,
        updated_at=time.time(),
        total_memory_gb=parse_size_gb(total_gb),
        source="benchmark" if fresh_bench is not None else "heuristic",
    )


DEFAULT_9ROUTER_CLAUDE_ROLES: Dict[str, Tuple[str, ...]] = {
    "fast": ("claude-haiku-4-5", "claude-sonnet-4-6"),
    "general": ("claude-sonnet-4-6", "claude-haiku-4-5"),
    "reasoning": ("claude-opus-4-6", "claude-sonnet-4-6", "claude-haiku-4-5"),
    "coding": ("claude-sonnet-4-6", "claude-opus-4-6", "claude-haiku-4-5"),
    "research": ("claude-opus-4-6", "claude-sonnet-4-6"),
    "vision": ("claude-sonnet-4-6", "claude-opus-4-6"),
}


def build_9router_claude_profile(
    *,
    prefix: str = "",
    overrides: Optional[Dict[str, str]] = None,
) -> RoleProfile:
    """Build a 6-role Claude API routing profile served through the local 9Router gateway."""
    clean_prefix = (prefix or "").strip()
    if clean_prefix and not clean_prefix.endswith("/"):
        clean_prefix += "/"
    override_map = {
        str(k).strip().lower(): str(v).strip()
        for k, v in (overrides or {}).items()
        if str(v or "").strip()
    }

    def _qualify(model_id: str) -> str:
        if not clean_prefix or "/" in model_id:
            return model_id
        return f"{clean_prefix}{model_id}"

    roles: Dict[str, List[RoleCandidate]] = {}
    for role in ROLE_NAMES:
        ordered: List[str] = []
        if role in override_map:
            ordered.append(_qualify(override_map[role]))
        for default_model in DEFAULT_9ROUTER_CLAUDE_ROLES[role]:
            qualified = _qualify(default_model)
            if qualified not in ordered:
                ordered.append(qualified)
        roles[role] = [
            RoleCandidate(
                model=model_id,
                source="preset",
                score=round(max(0.5, 0.98 - idx * 0.05), 4),
                memory_fit=True,
                reason=(
                    f"9router claude {role} primary"
                    if idx == 0
                    else f"9router claude {role} fallback #{idx}"
                ),
            )
            for idx, model_id in enumerate(ordered)
        ]

    return RoleProfile(
        provider_id="9router",
        roles=roles,
        updated_at=time.time(),
        total_memory_gb=None,
        source="preset",
    )


def _is_candidate_unhealthy(provider_id: str, model: str) -> Tuple[bool, str]:
    """Return (True, reason) if RouteHealthRegistry marks this route dead/unhealthy."""
    if not model:
        return False, ""
    try:
        entry = get_route_health().snapshot(provider_id, model)
    except Exception:
        return False, ""
    err_cat = str(entry.get("last_error_category") or "")
    if err_cat in ("model_not_found", "route_unavailable"):
        last_fail = entry.get("last_failure_at") or 0
        last_ok = entry.get("last_success_at") or 0
        if last_fail >= last_ok:
            return True, err_cat
    state = compute_state(entry, configured=True)
    if state == HEALTH_UNHEALTHY:
        return True, "route_unhealthy"
    return False, ""


def select_adaptive_candidate(
    role: str,
    profile: Optional[RoleProfile],
    *,
    provider_id: str,
    pressure_snapshot: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], str]:
    """Pick the best healthy, memory-fitting model from ``profile`` for ``role``.

    Returns ``(model_id, reason_note)`` or ``(None, "")`` if no adaptive choice
    applies (leaving the caller's static configuration intact).
    """
    if profile is None or not profile.is_fresh():
        return None, ""
    candidates = profile.candidates_for(role)
    if not candidates:
        return None, ""

    snap = pressure_snapshot or {}
    free_gb = snap.get("free_memory_gb")
    max_active_gb: Optional[float] = None
    if isinstance(free_gb, (int, float)) and free_gb > 0:
        max_active_gb = max(1.5, float(free_gb) - ACTIVE_FIT_HEADROOM_GB)

    skipped_reasons: List[str] = []
    for idx, cand in enumerate(candidates):
        unhealthy, health_reason = _is_candidate_unhealthy(provider_id, cand.model)
        if unhealthy:
            skipped_reasons.append(f"skipped {cand.model} ({health_reason})")
            continue
        if (
            role in HEAVY_ROLES
            and max_active_gb is not None
            and cand.size_gb is not None
            and cand.size_gb > max_active_gb
        ):
            skipped_reasons.append(
                f"stepped down {cand.model} ({cand.size_gb:.1f} GB > {max_active_gb:.1f} GB headroom)"
            )
            continue
        note_parts = [f"adaptive({cand.source})"]
        if idx > 0 and skipped_reasons:
            note_parts.append("; ".join(skipped_reasons))
        return cand.model, "; ".join(note_parts)

    # All candidates either unhealthy or oversized: fall back to the smallest
    # healthy candidate (or fast role primary) rather than returning a dead route.
    for fallback_role in ("general", "fast"):
        for cand in profile.candidates_for(fallback_role):
            unhealthy, _ = _is_candidate_unhealthy(provider_id, cand.model)
            if not unhealthy:
                note = "; ".join(skipped_reasons) if skipped_reasons else f"fallback->{fallback_role}"
                return cand.model, f"adaptive_fallback({fallback_role}); {note}"

    return None, ""


__all__ = [
    "ROLE_NAMES",
    "HEAVY_ROLES",
    "PROFILE_SCHEMA",
    "PROFILE_TTL_SECONDS",
    "DEFAULT_9ROUTER_CLAUDE_ROLES",
    "LocalModelSpec",
    "RoleCandidate",
    "RoleProfile",
    "RoleProfileStore",
    "parse_size_gb",
    "parse_params_b",
    "classify_local_model",
    "recommend_role_assignments",
    "build_9router_claude_profile",
    "select_adaptive_candidate",
    "profile_path",
]
