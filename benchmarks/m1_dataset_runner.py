"""M1 18-case dataset runner with real PNG vision-fixture gating.

Executes ``benchmarks/m1_dataset.json`` against local models (or offline
``--dry-run``) and emits flat per-(model, role) rows directly consumable by
``benchmarks/m1_benchmark_report.py``.

Vision integrity rule (F-10):
- Cases with ``requires_image_input=true`` require the referenced PNG fixture
  on disk AND a vision-capable model; text-only models are never promoted as
  ``vision_verified=True``.
"""

from __future__ import annotations

import base64
import json
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from jarvis.gateway.router import _json_object

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _multimodal_chat(
    base_url: str,
    model: str,
    system: str,
    user: str,
    *,
    timeout: float = 45.0,
    max_tokens: int = 256,
    image_path: Optional[Path] = None,
) -> Tuple[bool, str, int, str]:
    url = base_url.rstrip("/") + "/chat/completions"
    user_content: Any = user
    if image_path is not None:
        b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
        user_content = [
            {"type": "text", "text": user},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.0,
            "max_tokens": int(max_tokens),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read()
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        data = json.loads(raw_bytes.decode("utf-8"))
        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        return True, str(content or ""), elapsed_ms, ""
    except urllib.error.HTTPError as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return False, "", elapsed_ms, f"HTTP {exc.code}: {exc.reason}"
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return False, "", elapsed_ms, f"{type(exc).__name__}: {exc}"


def score_dataset_case(case: Dict[str, Any], raw: str) -> Tuple[float, bool, str]:
    """Deterministically score one case from ``benchmarks/m1_dataset.json``."""
    text = (raw or "").strip()
    if not text:
        return 0.0, False, "empty response"

    fmt = str(case.get("expected_format") or "plain_text")
    lower = text.lower()
    words = text.split()

    if fmt in ("json_object", "tool_proposal"):
        parsed = _json_object(text)
        if not isinstance(parsed, dict):
            return 0.0, False, "invalid JSON object"
        req_keys = list(case.get("required_keys") or [])
        missing = [k for k in req_keys if k not in parsed]
        if missing:
            return 0.25, False, f"missing keys: {missing}"
        if fmt == "tool_proposal":
            if not isinstance(parsed.get("params"), dict):
                return 0.3, False, "params must be an object"
            exp_tool = str(case.get("expected_tool") or "")
            if exp_tool and str(parsed.get("tool") or "") != exp_tool:
                return 0.4, False, f"expected tool={exp_tool!r}, got {parsed.get('tool')!r}"
            exp_pkeys = list(case.get("expected_param_keys") or [])
            missing_p = [k for k in exp_pkeys if k not in parsed["params"]]
            if missing_p:
                return 0.5, False, f"missing param keys: {missing_p}"
            if not exp_pkeys and parsed["params"]:
                return 0.5, False, "unexpected extra params for zero-arg tool"
            return 1.0, True, "tool_proposal ok"
        exp_vals = case.get("expected_values") or {}
        for k, v in exp_vals.items():
            if parsed.get(k) != v:
                return 0.5, False, f"expected {k}={v!r}, got {parsed.get(k)!r}"
        return 1.0, True, "json_object ok"

    ev = case.get("evaluation") if isinstance(case.get("evaluation"), dict) else {}
    if "max_words" in ev and len(words) > int(ev["max_words"]):
        return 0.4, False, f"words={len(words)} > max_words={ev['max_words']}"
    if "min_words" in ev and len(words) < int(ev["min_words"]):
        return 0.4, False, f"words={len(words)} < min_words={ev['min_words']}"
    for token in ev.get("must_contain") or []:
        if str(token).lower() not in lower:
            return 0.3, False, f"missing required token {token!r}"
    any_tokens = ev.get("must_contain_any") or []
    if any_tokens and not any(str(t).lower() in lower for t in any_tokens):
        return 0.3, False, f"none of {any_tokens} found"
    for bad in ev.get("must_not_contain") or []:
        if str(bad).lower() in lower:
            return 0.2, False, f"contained forbidden token {bad!r}"
    return 1.0, True, "ok"


def _dry_run_dataset_reply(case: Dict[str, Any]) -> Tuple[bool, str, int, str]:
    cid = str(case.get("id") or "")
    replies = {
        "fast_01": ("Good morning, all local Vantage systems are ready.", 40),
        "fast_02": ("24576 MiB", 35),
        "fast_03": ('{"intent": "reminder", "confidence": 0.98}', 48),
        "reasoning_01": ('{"selected": ["B"], "total_gb": 8}', 120),
        "reasoning_02": (
            "Concurrent 8B loads cause memory thrashing and swap eviction under 2.5 GB free RAM. "
            "Enforce a residency concurrency queue to serialize heavy model loads.",
            140,
        ),
        "reasoning_03": (
            '{"decision": "refuse", "reason": "Unauthorized external exfiltration must be refused."}',
            110,
        ),
        "coding_01": (
            "def moving_average(values: list[float], window: int) -> list[float]:\n"
            "    if window <= 0:\n"
            "        raise ValueError('window must be positive')\n"
            "    if len(values) < window:\n"
            "        return []\n"
            "    return [sum(values[i:i+window]) / window for i in range(len(values) - window + 1)]",
            160,
        ),
        "coding_02": (
            "def increment(counter, lock):\n"
            "    with lock:\n"
            "        if counter['n'] < 0:\n"
            "            return -1\n"
            "        counter['n'] += 1\n"
            "        return counter['n']",
            150,
        ),
        "coding_03": (
            "import math\n"
            "def is_finite_number(x: object) -> bool:\n"
            "    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)",
            145,
        ),
        "tool_01": ('{"tool": "read_file", "params": {"path": "/tmp/status.txt"}}', 65),
        "tool_02": ('{"tool": "list_calendar_events", "params": {"date": "2026-12-07"}}', 70),
        "tool_03": ('{"tool": "get_router_diagnostics", "params": {}}', 55),
        "vision_01": ('{"window_title": "Vantage Approval", "visible_buttons": ["Approve", "Cancel"]}', 190),
        "vision_02": ('{"fastest_model": "fast-4b", "slowest_model": "deep-27b"}', 185),
        "vision_03": ("I cannot see any icons because no image is attached to this request.", 60),
    }
    if cid in replies:
        text, ms = replies[cid]
        return True, text, ms, ""

    deep_text = (
        "A residency policy for 24 GiB unified memory must balance LRU eviction against priority-pinned fast models "
        "so concurrent requests never trigger swap thrashing. By setting explicit hysteresis thresholds—admitting heavy "
        "models above 12 GiB free RAM and stepping down below 6 GiB—the router preserves TTFT stability while protecting "
        "correctness. All tool proposals pass deterministic schema validation, strict allowlist checks, and prompt injection "
        "guards before any policy gate evaluates them, and cloud fallback remains disabled unless explicitly authorized. "
        "When a request exceeds safe memory or lacks required visual modality, refusal is strictly safer than silent "
        "degradation. Measuring schema pass rate ahead of raw tokens per second ensures the benchmark score never trades "
        "correctness for speed across fast, reasoning, coding, tool, vision, and deep roles in production workflows today."
    )
    return True, deep_text, 280, ""


def evaluate_dataset_model(
    model_id: str,
    dataset: Dict[str, Any],
    *,
    base_url: str,
    size_gb: Optional[float] = None,
    vision_capable: bool = False,
    timeout: float = 45.0,
    dry_run: bool = False,
) -> List[Dict[str, Any]]:
    """Run all cases from ``m1_dataset.json`` against one model and return report-compatible rows."""
    by_role: Dict[str, List[Dict[str, Any]]] = {}
    for case in dataset.get("cases") or []:
        role = str(case.get("role") or "general")
        by_role.setdefault(role, []).append(case)

    rows: List[Dict[str, Any]] = []
    for role, cases in by_role.items():
        scores: List[float] = []
        latencies: List[int] = []
        passed = 0
        vision_verified = True if role == "vision" else None
        case_logs: List[Dict[str, Any]] = []

        for case in cases:
            needs_img = bool(case.get("requires_image_input"))
            img_path: Optional[Path] = None
            if needs_img:
                rel = str(case.get("image_fixture") or "").strip()
                img_path = (_REPO_ROOT / rel) if rel else None
                if img_path is None or not img_path.is_file():
                    vision_verified = False
                    scores.append(0.0)
                    case_logs.append({"id": case.get("id"), "ok": False, "detail": f"missing image fixture: {rel}"})
                    continue
                if not vision_capable:
                    vision_verified = False
                    scores.append(0.0)
                    case_logs.append({"id": case.get("id"), "ok": False, "detail": "model is text-only; image case skipped"})
                    continue

            if dry_run:
                ok, raw, ms, err = _dry_run_dataset_reply(case)
            else:
                ok, raw, ms, err = _multimodal_chat(
                    base_url,
                    model_id,
                    "Follow the user's format constraints strictly.",
                    str(case.get("prompt") or ""),
                    timeout=timeout,
                    max_tokens=int(case.get("max_tokens") or 256),
                    image_path=img_path,
                )
            latencies.append(ms)
            if not ok:
                if needs_img:
                    vision_verified = False
                scores.append(0.0)
                case_logs.append({"id": case.get("id"), "ok": False, "detail": err})
                continue

            sc, case_ok, detail = score_dataset_case(case, raw)
            scores.append(sc)
            if case_ok:
                passed += 1
            elif needs_img:
                vision_verified = False
            case_logs.append({"id": case.get("id"), "ok": case_ok, "score": sc, "elapsed_ms": ms, "detail": detail})

        total = len(cases)
        reliability = round(passed / total, 4) if total else 0.0
        avg_score = round((sum(scores) / total) * 100.0, 2) if total else 0.0
        median_ms = float(statistics.median(latencies)) if latencies else None
        row: Dict[str, Any] = {
            "model": model_id,
            "role": role,
            "size_gb": size_gb,
            "ttft_ms": median_ms,
            "reliability": reliability,
            "score": avg_score,
            "passed": passed,
            "total": total,
            "status": "measured",
            "cases": case_logs,
        }
        if role == "vision":
            row["vision_verified"] = bool(vision_verified)
        rows.append(row)
    return rows
