"""Grounded multimodal screen & browser workflow engine (Milestone M3).

Unifies macOS Accessibility trees, OCR text boxes, and browser DOM snapshots
into a single canonical observation model, grounds natural-language UI targets
without ever inventing coordinates, and runs verified multi-step workflows
through Vantage's trust architecture:

    Observe -> Ground -> Admit (ControlTower + Policy) -> Execute -> Verify

Non-negotiable invariants:
* **Never invent a target**: ambiguous ties or low-confidence matches return
  ``ambiguous`` / ``not_found`` with candidate details instead of guessing.
* **Prefer semantic handles**: Accessibility elements and DOM selectors outrank
  raw OCR pixel coordinates when confidence is comparable.
* **Window-bound clicks**: every desktop click carries ``expect_window_id`` when
  known so a window shift between observation and execution aborts safely.
* **Independent verification**: every mutating step captures ``before_hash`` and
  ``after_hash`` (plus optional post-conditions like ``expect_text`` or
  ``expect_url_contains``) and reports ``verified=False`` when no expected
  change was observed.
* **Human takeover & policy respected**: mutating steps check ``ControlTower``
  and an optional policy gate before touching the desktop or browser.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_WS_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9]+")

#: Canonical role synonyms so "button", "btn", "AXButton" match cleanly.
_ROLE_SYNONYMS: Dict[str, str] = {
    "axbutton": "button",
    "button": "button",
    "btn": "button",
    "axlink": "link",
    "link": "link",
    "a": "link",
    "axtextfield": "input",
    "axtextarea": "input",
    "input": "input",
    "textarea": "input",
    "field": "input",
    "textbox": "input",
    "axcheckbox": "checkbox",
    "checkbox": "checkbox",
    "axtab": "tab",
    "tab": "tab",
    "axmenuitem": "menuitem",
    "menuitem": "menuitem",
    "menu": "menuitem",
    "axstatictext": "text",
    "text": "text",
    "ocr": "text",
}

#: Grounding source priority bonus (semantic handles beat raw pixel OCR).
_SOURCE_PRIORITY: Dict[str, float] = {
    "accessibility": 0.06,
    "dom": 0.06,
    "ocr": 0.0,
}


def _norm(text: str) -> str:
    return _WS_RE.sub(" ", str(text or "").strip().lower())


def _tokens(text: str) -> List[str]:
    return _TOKEN_RE.findall(_norm(text))


def normalize_role(raw: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "", str(raw or "").lower())
    return _ROLE_SYNONYMS.get(key, key or "element")


@dataclass(frozen=True)
class GroundedElement:
    """One observable UI element from Accessibility, browser DOM, or OCR."""

    element_id: str
    source: str  # "accessibility" | "dom" | "ocr"
    role: str
    label: str
    value: str = ""
    bounds: Optional[Tuple[float, float, float, float]] = None  # (x, y, w, h)
    window_id: Optional[int] = None
    application: str = ""
    selector: str = ""
    enabled: bool = True

    @property
    def center(self) -> Optional[Tuple[float, float]]:
        if self.bounds is None:
            return None
        x, y, w, h = self.bounds
        return (round(x + w / 2.0, 1), round(y + h / 2.0, 1))

    def as_dict(self) -> Dict[str, Any]:
        return {
            "element_id": self.element_id,
            "source": self.source,
            "role": self.role,
            "label": self.label,
            "value": self.value,
            "bounds": list(self.bounds) if self.bounds is not None else None,
            "center": list(self.center) if self.center is not None else None,
            "window_id": self.window_id,
            "application": self.application,
            "selector": self.selector,
            "enabled": self.enabled,
        }


@dataclass
class GroundedObservation:
    """Unified snapshot of screen + browser state at a point in time."""

    surface: str  # "desktop" | "browser" | "hybrid"
    application: str = ""
    window_id: Optional[int] = None
    url: str = ""
    title: str = ""
    elements: List[GroundedElement] = field(default_factory=list)
    captured_at: float = field(default_factory=time.time)
    state_hash: str = ""

    def __post_init__(self) -> None:
        if not self.state_hash:
            self.state_hash = compute_observation_hash(self)

    def all_text(self) -> str:
        parts = [self.title, self.url]
        for el in self.elements:
            if el.label:
                parts.append(el.label)
            if el.value:
                parts.append(el.value)
        return " ".join(p for p in parts if p)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "surface": self.surface,
            "application": self.application,
            "window_id": self.window_id,
            "url": self.url,
            "title": self.title,
            "element_count": len(self.elements),
            "elements": [e.as_dict() for e in self.elements],
            "captured_at": self.captured_at,
            "state_hash": self.state_hash,
        }


def compute_observation_hash(obs: GroundedObservation) -> str:
    """Deterministic structural SHA-256 fingerprint of an observation's UI state."""
    canonical = {
        "surface": obs.surface,
        "application": _norm(obs.application),
        "window_id": obs.window_id,
        "url": obs.url.strip(),
        "title": _norm(obs.title),
        "elements": [
            (
                e.source,
                e.role,
                _norm(e.label),
                _norm(e.value),
                e.selector,
                e.enabled,
                tuple(round(v, 0) for v in e.bounds) if e.bounds else None,
            )
            for e in obs.elements
        ],
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _parse_bounds(raw: Any) -> Optional[Tuple[float, float, float, float]]:
    if raw is None:
        return None
    if isinstance(raw, dict):
        try:
            x = float(raw.get("x", raw.get("left", 0)))
            y = float(raw.get("y", raw.get("top", 0)))
            w = float(raw.get("w", raw.get("width", 0)))
            h = float(raw.get("h", raw.get("height", 0)))
            if w > 0 and h > 0:
                return (x, y, w, h)
        except (TypeError, ValueError):
            return None
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            x, y, w, h = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
            if w > 0 and h > 0:
                return (x, y, w, h)
        except (TypeError, ValueError):
            return None
    return None


def _flatten_ax_nodes(
    nodes: Sequence[Dict[str, Any]],
    *,
    application: str,
    window_id: Optional[int],
    out: List[GroundedElement],
) -> None:
    for node in nodes:
        if not isinstance(node, dict):
            continue
        label = str(
            node.get("title")
            or node.get("label")
            or node.get("description")
            or node.get("help")
            or ""
        ).strip()
        value = str(node.get("value") or "").strip()
        role = normalize_role(str(node.get("role") or node.get("subrole") or "element"))
        bounds = _parse_bounds(node.get("frame") or node.get("bounds"))
        if label or value:
            out.append(
                GroundedElement(
                    element_id=f"ax_{len(out) + 1}",
                    source="accessibility",
                    role=role,
                    label=label or value,
                    value=value,
                    bounds=bounds,
                    window_id=node.get("window_id", window_id),
                    application=str(node.get("application") or application),
                    enabled=bool(node.get("enabled", True)),
                )
            )
        children = node.get("children")
        if isinstance(children, list) and children:
            _flatten_ax_nodes(children, application=application, window_id=window_id, out=out)


def build_observation(
    *,
    application: str = "",
    window_id: Optional[int] = None,
    url: str = "",
    title: str = "",
    ax_tree: Optional[Sequence[Dict[str, Any]]] = None,
    dom_elements: Optional[Sequence[Dict[str, Any]]] = None,
    ocr_boxes: Optional[Sequence[Dict[str, Any]]] = None,
) -> GroundedObservation:
    """Assemble a canonical :class:`GroundedObservation` from any mix of sources."""
    elements: List[GroundedElement] = []

    if ax_tree:
        _flatten_ax_nodes(ax_tree, application=application, window_id=window_id, out=elements)

    for idx, item in enumerate(dom_elements or (), start=1):
        if not isinstance(item, dict):
            continue
        label = str(
            item.get("aria_label")
            or item.get("label")
            or item.get("text")
            or item.get("placeholder")
            or ""
        ).strip()
        if not label and not item.get("selector"):
            continue
        elements.append(
            GroundedElement(
                element_id=f"dom_{idx}",
                source="dom",
                role=normalize_role(str(item.get("role") or item.get("tag") or "element")),
                label=label or str(item.get("selector") or ""),
                value=str(item.get("value") or ""),
                bounds=_parse_bounds(item.get("bbox") or item.get("bounds")),
                window_id=window_id,
                application=application or "browser",
                selector=str(item.get("selector") or ""),
                enabled=bool(item.get("enabled", True)),
            )
        )

    for idx, box in enumerate(ocr_boxes or (), start=1):
        if not isinstance(box, dict):
            continue
        text = str(box.get("text") or "").strip()
        if not text:
            continue
        elements.append(
            GroundedElement(
                element_id=f"ocr_{idx}",
                source="ocr",
                role="text",
                label=text,
                bounds=_parse_bounds(box.get("bbox") or box.get("bounds")),
                window_id=window_id,
                application=application,
                enabled=True,
            )
        )

    has_desktop = any(e.source in ("accessibility", "ocr") for e in elements)
    has_browser = bool(url) or any(e.source == "dom" for e in elements)
    if has_desktop and has_browser:
        surface = "hybrid"
    elif has_browser:
        surface = "browser"
    else:
        surface = "desktop"

    return GroundedObservation(
        surface=surface,
        application=application,
        window_id=window_id,
        url=url,
        title=title,
        elements=elements,
    )


@dataclass
class GroundingMatch:
    """Result of grounding a natural-language target query against an observation."""

    status: str  # "grounded" | "ambiguous" | "not_found"
    query: str
    target: Optional[GroundedElement] = None
    confidence: float = 0.0
    candidates: List[Dict[str, Any]] = field(default_factory=list)
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "query": self.query,
            "target": self.target.as_dict() if self.target else None,
            "confidence": round(self.confidence, 4),
            "candidates": list(self.candidates),
            "reason": self.reason,
        }


def ground_target(
    observation: GroundedObservation,
    query: str,
    *,
    role: str = "",
    min_confidence: float = 0.55,
    ambiguity_margin: float = 0.08,
) -> GroundingMatch:
    """Ground ``query`` to a single unambiguous element, or refuse honestly.

    Never invents coordinates. If two distinct elements score within
    ``ambiguity_margin`` of each other (and are not the same underlying control
    seen via both Accessibility and OCR), returns ``status="ambiguous"``.
    """
    clean_query = _norm(query)
    if not clean_query:
        return GroundingMatch("not_found", query, reason="target query was empty")

    wanted_role = normalize_role(role) if role else ""
    q_tokens = _tokens(clean_query)
    # Infer role hint from trailing noun (e.g. "Approve button" -> label "approve", role "button").
    if not wanted_role and len(q_tokens) >= 2 and q_tokens[-1] in _ROLE_SYNONYMS:
        wanted_role = _ROLE_SYNONYMS[q_tokens[-1]]
        q_label_tokens = q_tokens[:-1]
    else:
        q_label_tokens = q_tokens
    q_label = " ".join(q_label_tokens)

    scored: List[Tuple[float, GroundedElement]] = []
    for el in observation.elements:
        if not el.enabled:
            continue
        el_label = _norm(el.label)
        el_tokens = set(_tokens(el_label))
        if not el_label:
            continue

        if el_label == q_label or el_label == clean_query:
            base = 0.94
        elif q_label and q_label in el_label:
            # Prefer tighter matches over long paragraphs containing the word.
            ratio = min(1.0, len(q_label) / max(1, len(el_label)))
            base = 0.74 + 0.16 * ratio
        elif q_label_tokens:
            overlap = sum(1 for t in q_label_tokens if t in el_tokens) / len(q_label_tokens)
            base = 0.72 * overlap
        else:
            base = 0.0

        if base <= 0.0:
            continue

        role_bonus = 0.0
        if wanted_role:
            if el.role == wanted_role:
                role_bonus = 0.08
            elif el.source == "ocr":
                role_bonus = -0.04
            else:
                role_bonus = -0.10

        score = max(0.0, min(1.0, base + role_bonus + _SOURCE_PRIORITY.get(el.source, 0.0)))
        if score >= min_confidence:
            scored.append((score, el))

    if not scored:
        return GroundingMatch(
            "not_found",
            query,
            reason=f"No UI element matched {query!r} in the current observation.",
        )

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_candidates = [
        {"confidence": round(s, 4), **el.as_dict()}
        for s, el in scored[:5]
    ]

    best_score, best_el = scored[0]
    if len(scored) >= 2:
        second_score, second_el = scored[1]
        # Treat a semantic element + OCR duplicate of the same text as ONE target
        # (semantic wins), not an ambiguity.
        same_control = (
            best_el.source != second_el.source
            and _norm(best_el.label) == _norm(second_el.label)
            and best_el.source in ("accessibility", "dom")
        )
        if not same_control and (best_score - second_score) < ambiguity_margin:
            return GroundingMatch(
                "ambiguous",
                query,
                confidence=best_score,
                candidates=top_candidates,
                reason=(
                    f"Ambiguous target {query!r}: {best_el.label!r} ({best_el.element_id}) "
                    f"and {second_el.label!r} ({second_el.element_id}) tied closely."
                ),
            )

    return GroundingMatch(
        "grounded",
        query,
        target=best_el,
        confidence=best_score,
        candidates=top_candidates,
        reason=f"Grounded {query!r} to {best_el.source} {best_el.role} {best_el.label!r}.",
    )


@dataclass(frozen=True)
class WorkflowStep:
    """One declarative step in a grounded screen/browser workflow."""

    action: str  # "observe" | "click" | "type" | "assert"
    target: str = ""
    role: str = ""
    text: str = ""
    expect_state_changed: bool = True
    expect_text: str = ""
    expect_url_contains: str = ""
    expect_element_gone: str = ""


@dataclass
class StepReceipt:
    """Auditable execution & verification receipt for one workflow step."""

    step_index: int
    action: str
    target: str
    status: str  # "verified" | "unverified" | "blocked" | "ambiguous" | "not_found" | "dry_run" | "failed"
    verified: bool
    grounded: Optional[Dict[str, Any]] = None
    before_hash: str = ""
    after_hash: str = ""
    detail: str = ""
    duration_ms: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "step_index": self.step_index,
            "action": self.action,
            "target": self.target,
            "status": self.status,
            "verified": self.verified,
            "grounded": self.grounded,
            "before_hash": self.before_hash,
            "after_hash": self.after_hash,
            "detail": self.detail,
            "duration_ms": self.duration_ms,
        }


def _verify_postconditions(
    step: WorkflowStep,
    before: GroundedObservation,
    after: GroundedObservation,
) -> Tuple[bool, str]:
    """Independently check whether the expected UI outcome was actually observed."""
    reasons: List[str] = []
    ok = True

    if step.expect_text:
        if _norm(step.expect_text) not in _norm(after.all_text()):
            ok = False
            reasons.append(f"expected text {step.expect_text!r} not observed after action")

    if step.expect_url_contains:
        if _norm(step.expect_url_contains) not in _norm(after.url):
            ok = False
            reasons.append(f"expected URL containing {step.expect_url_contains!r}, got {after.url!r}")

    if step.expect_element_gone:
        still_there = ground_target(after, step.expect_element_gone, min_confidence=0.75)
        if still_there.status == "grounded":
            ok = False
            reasons.append(f"element {step.expect_element_gone!r} is still present after action")

    if step.expect_state_changed and not (
        step.expect_text or step.expect_url_contains or step.expect_element_gone
    ):
        if before.state_hash == after.state_hash:
            ok = False
            reasons.append("UI state_hash did not change after action")

    if ok:
        return True, "post-action UI state verified"
    return False, "; ".join(reasons)


class GroundedWorkflowRunner:
    """Runs multi-step Observe -> Ground -> Gate -> Act -> Verify workflows."""

    def __init__(
        self,
        *,
        observer: Callable[[], GroundedObservation],
        actor: Callable[[str, GroundedElement, str], Dict[str, Any]],
        admit_fn: Optional[Callable[[str], None]] = None,
        policy_fn: Optional[Callable[[WorkflowStep, GroundedElement], Tuple[bool, str]]] = None,
    ) -> None:
        self.observer = observer
        self.actor = actor
        self.admit_fn = admit_fn
        self.policy_fn = policy_fn

    def run(
        self,
        steps: Sequence[WorkflowStep],
        *,
        dry_run: bool = False,
        max_reground_retries: int = 1,
    ) -> Dict[str, Any]:
        receipts: List[StepReceipt] = []
        started_all = time.perf_counter()

        for idx, step in enumerate(steps):
            t0 = time.perf_counter()
            before = self.observer()

            if step.action == "observe":
                receipts.append(
                    StepReceipt(
                        step_index=idx,
                        action=step.action,
                        target=step.target,
                        status="verified",
                        verified=True,
                        before_hash=before.state_hash,
                        after_hash=before.state_hash,
                        detail=f"Observed {len(before.elements)} UI element(s) on {before.surface}.",
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )
                )
                continue

            if step.action == "assert":
                ok, detail = _verify_postconditions(step, before, before)
                receipts.append(
                    StepReceipt(
                        step_index=idx,
                        action=step.action,
                        target=step.target,
                        status="verified" if ok else "unverified",
                        verified=ok,
                        before_hash=before.state_hash,
                        after_hash=before.state_hash,
                        detail=detail,
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )
                )
                if not ok:
                    break
                continue

            # Ground target (with bounded re-observe retry if not found on first snapshot).
            match = ground_target(before, step.target, role=step.role)
            attempts = 0
            while match.status == "not_found" and attempts < max_reground_retries:
                attempts += 1
                before = self.observer()
                match = ground_target(before, step.target, role=step.role)

            if match.status != "grounded" or match.target is None:
                receipts.append(
                    StepReceipt(
                        step_index=idx,
                        action=step.action,
                        target=step.target,
                        status=match.status,
                        verified=False,
                        grounded=match.as_dict(),
                        before_hash=before.state_hash,
                        after_hash=before.state_hash,
                        detail=match.reason,
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )
                )
                break

            if dry_run:
                receipts.append(
                    StepReceipt(
                        step_index=idx,
                        action=step.action,
                        target=step.target,
                        status="dry_run",
                        verified=False,
                        grounded=match.as_dict(),
                        before_hash=before.state_hash,
                        after_hash=before.state_hash,
                        detail=f"Dry-run grounded {step.action} on {match.target.label!r} ({match.target.source}).",
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )
                )
                continue

            # ControlTower takeover / pause admission check.
            if self.admit_fn is not None:
                try:
                    self.admit_fn(step.action)
                except Exception as exc:
                    receipts.append(
                        StepReceipt(
                            step_index=idx,
                            action=step.action,
                            target=step.target,
                            status="blocked",
                            verified=False,
                            grounded=match.as_dict(),
                            before_hash=before.state_hash,
                            after_hash=before.state_hash,
                            detail=f"Blocked by ControlTower: {exc}",
                            duration_ms=int((time.perf_counter() - t0) * 1000),
                        )
                    )
                    break

            # Policy gate check.
            if self.policy_fn is not None:
                allowed, reason = self.policy_fn(step, match.target)
                if not allowed:
                    receipts.append(
                        StepReceipt(
                            step_index=idx,
                            action=step.action,
                            target=step.target,
                            status="blocked",
                            verified=False,
                            grounded=match.as_dict(),
                            before_hash=before.state_hash,
                            after_hash=before.state_hash,
                            detail=reason or "Blocked by policy gate",
                            duration_ms=int((time.perf_counter() - t0) * 1000),
                        )
                    )
                    break

            # Execute grounded action.
            try:
                act_res = self.actor(step.action, match.target, step.text) or {}
            except Exception as exc:
                receipts.append(
                    StepReceipt(
                        step_index=idx,
                        action=step.action,
                        target=step.target,
                        status="failed",
                        verified=False,
                        grounded=match.as_dict(),
                        before_hash=before.state_hash,
                        after_hash=before.state_hash,
                        detail=f"Execution error: {exc}",
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )
                )
                break

            if act_res.get("ok") is False or act_res.get("status") in ("error", "refused", "failed"):
                receipts.append(
                    StepReceipt(
                        step_index=idx,
                        action=step.action,
                        target=step.target,
                        status="failed",
                        verified=False,
                        grounded=match.as_dict(),
                        before_hash=before.state_hash,
                        after_hash=before.state_hash,
                        detail=str(act_res.get("error") or act_res.get("reason") or "action failed"),
                        duration_ms=int((time.perf_counter() - t0) * 1000),
                    )
                )
                break

            # Independent post-action observation & verification.
            after = self.observer()
            verified, v_detail = _verify_postconditions(step, before, after)
            receipts.append(
                StepReceipt(
                    step_index=idx,
                    action=step.action,
                    target=step.target,
                    status="verified" if verified else "unverified",
                    verified=verified,
                    grounded=match.as_dict(),
                    before_hash=before.state_hash,
                    after_hash=after.state_hash,
                    detail=v_detail,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                )
            )
            if not verified:
                break

        all_ok = len(receipts) == len(steps) and all(
            r.verified or (dry_run and r.status == "dry_run") for r in receipts
        )
        return {
            "ok": all_ok,
            "dry_run": dry_run,
            "steps_total": len(steps),
            "steps_completed": len(receipts),
            "total_ms": int((time.perf_counter() - started_all) * 1000),
            "receipts": [r.as_dict() for r in receipts],
        }


__all__ = [
    "GroundedElement",
    "GroundedObservation",
    "GroundingMatch",
    "WorkflowStep",
    "StepReceipt",
    "GroundedWorkflowRunner",
    "normalize_role",
    "compute_observation_hash",
    "build_observation",
    "ground_target",
]
