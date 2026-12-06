"""Visual state hashing & post-action transition verification (Stage 2.2).

Implements two core perception-to-verification primitives:
1. ``compute_ui_state_hash`` / ``verify_ui_state_unchanged``: deterministic
   SHA-256 fingerprint of a target macOS UI element/window at proposal time so
   high-risk desktop actions can detect focus-stealing popups or UI shifts
   (TOCTOU) before committing.
2. ``verify_visual_transition``: deterministic wrapper around
   :func:`jarvis.vision.diff.compare` producing an explicit verification verdict
   (``VERIFIED_CHANGED``, ``UNCHANGED``, or ``ERROR``).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Mapping, Optional, Tuple

from . import diff as vision_diff


def _norm_str(value: Any) -> str:
    return " ".join(str(value or "").strip().split()).lower()


def _norm_bounds(bounds: Any) -> Tuple[int, int, int, int]:
    """Quantize bounds to 4 px buckets to ignore sub-pixel Retina jitter."""
    if isinstance(bounds, Mapping):
        raw = (bounds.get("x", 0), bounds.get("y", 0), bounds.get("width", 0), bounds.get("height", 0))
    elif isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        raw = tuple(bounds)
    else:
        return (0, 0, 0, 0)
    out = []
    for v in raw:
        try:
            out.append(int(round(float(v) / 4.0) * 4))
        except (TypeError, ValueError):
            out.append(0)
    return (out[0], out[1], out[2], out[3])


def compute_ui_state_hash(
    *,
    bundle_id: str,
    window_title: str = "",
    element_role: str = "",
    element_label: str = "",
    bounds: Any = None,
    ocr_excerpt: str = "",
) -> str:
    """Compute a deterministic SHA-256 fingerprint of a UI target snapshot."""
    payload = {
        "bundle_id": _norm_str(bundle_id),
        "window_title": _norm_str(window_title),
        "element_role": _norm_str(element_role),
        "element_label": _norm_str(element_label),
        "bounds": list(_norm_bounds(bounds)),
        "ocr_excerpt": _norm_str(ocr_excerpt)[:200],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def verify_ui_state_unchanged(
    expected_hash: str,
    current_snapshot: Mapping[str, Any],
) -> Tuple[bool, str]:
    """Check whether the live UI target still matches the approved proposal hash."""
    if not expected_hash:
        return False, "missing expected UI state hash"
    actual_hash = compute_ui_state_hash(
        bundle_id=str(current_snapshot.get("bundle_id") or ""),
        window_title=str(current_snapshot.get("window_title") or ""),
        element_role=str(current_snapshot.get("element_role") or ""),
        element_label=str(current_snapshot.get("element_label") or ""),
        bounds=current_snapshot.get("bounds"),
        ocr_excerpt=str(current_snapshot.get("ocr_excerpt") or ""),
    )
    if actual_hash == expected_hash:
        return True, "UI target state hash verified unchanged"
    return False, (
        f"UI target shifted before commit (expected {expected_hash[:12]}, "
        f"observed {actual_hash[:12]}); action aborted for safety"
    )


def verify_visual_transition(
    before_path: str,
    after_path: str,
    *,
    min_changed_percent: float = 0.05,
    threshold: int = 24,
) -> Dict[str, Any]:
    """Verify whether an action produced a measurable visual state change."""
    res = vision_diff.compare(before_path, after_path, threshold=threshold)
    if not res.get("ok"):
        return {
            "verdict": "ERROR",
            "verified": False,
            "changed_percent": 0.0,
            "detail": res.get("error", "visual comparison failed"),
        }
    pct = float(res.get("changed_percent") or 0.0)
    if pct >= min_changed_percent:
        return {
            "verdict": "VERIFIED_CHANGED",
            "verified": True,
            "changed_percent": pct,
            "region": res.get("region"),
            "detail": res.get("summary", ""),
        }
    return {
        "verdict": "UNCHANGED",
        "verified": False,
        "changed_percent": pct,
        "region": res.get("region"),
        "detail": (
            f"Only {pct}% of pixels changed (below {min_changed_percent}% threshold); "
            "action outcome cannot be verified as changed."
        ),
    }


__all__ = [
    "compute_ui_state_hash",
    "verify_ui_state_unchanged",
    "verify_visual_transition",
]
