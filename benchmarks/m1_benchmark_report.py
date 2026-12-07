#!/usr/bin/env python3
"""M1 Benchmark Report Generator for Vantage Local Intelligence Engine.

Reads raw benchmark JSON results produced by ``benchmarks/local_model_bench.py``
(or any compatible M1 benchmark runner) and renders a reproducible Markdown
report with:
- Hardware & inference runtime summary (with top-level ``provider`` fallback)
- Per-model latency, throughput, reliability, score, and memory footprint
  (mapping ``size_gb``, ``memory_gb``, and ``vram_gb``)
- Measured per-role routing recommendations (excluding empty/zero-metric rows
  so unmeasured models are never promoted via imputed defaults)
- Fraction-safe rate formatting strictly in ``[0.0, 1.0]``
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


M1_ROLES: Tuple[str, ...] = ("fast", "reasoning", "coding", "tool", "vision", "deep")


def _as_finite_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    try:
        f = float(str(value).strip())
        return f if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None


def format_rate(value: Any) -> str:
    """Format a [0.0, 1.0] fraction as a percentage string.

    Strictly rejects out-of-range values rather than silently multiplying
    percentages > 1.0 by 100.
    """
    f = _as_finite_float(value)
    if f is None:
        return "n/a"
    if f < 0.0 or f > 1.0:
        return f"invalid({f:.2f})"
    return f"{f * 100.0:.1f}%"


def _fmt_num(value: Any, suffix: str = "", decimals: int = 1) -> str:
    f = _as_finite_float(value)
    if f is None:
        return "n/a"
    return f"{f:.{decimals}f}{suffix}"


def _extract_memory_gb(entry: Dict[str, Any]) -> Optional[float]:
    for key in ("size_gb", "memory_gb", "vram_gb", "ram_gb"):
        val = _as_finite_float(entry.get(key))
        if val is not None and val >= 0.0:
            return val
    return None


def _extract_reliability(entry: Dict[str, Any]) -> Optional[float]:
    """Return measured reliability in [0.0, 1.0], or None if unmeasured.

    Never imputes 0.5 for empty metric dicts (F-09 remediation).
    """
    for key in ("reliability", "pass_rate", "schema_pass_rate", "success_rate"):
        val = _as_finite_float(entry.get(key))
        if val is not None and 0.0 <= val <= 1.0:
            return val
    passed = _as_finite_float(entry.get("passed"))
    total = _as_finite_float(entry.get("total"))
    if passed is not None and total is not None and total > 0.0 and 0.0 <= passed <= total:
        return passed / total
    return None


def _has_measured_metrics(entry: Dict[str, Any]) -> bool:
    """True only when at least one substantive runtime metric was recorded."""
    if not isinstance(entry, dict) or not entry:
        return False
    metric_keys = (
        "score",
        "reliability",
        "pass_rate",
        "schema_pass_rate",
        "success_rate",
        "ttft_ms",
        "latency_ms",
        "p50_ms",
        "tok_s",
        "tokens_per_sec",
        "passed",
    )
    return any(_as_finite_float(entry.get(k)) is not None for k in metric_keys)


def _compute_rank_score(entry: Dict[str, Any]) -> Optional[float]:
    """Compute a transparent correctness-first score for ranking measured rows.

    Returns None for unmeasured rows so they are excluded from recommendations.
    """
    if not _has_measured_metrics(entry):
        return None
    explicit_score = _as_finite_float(entry.get("score"))
    if explicit_score is not None:
        return explicit_score
    rel = _extract_reliability(entry)
    if rel is None:
        # Correctness-first rule: cannot rank without a measured reliability or score
        return None
    tok_s = _as_finite_float(entry.get("tokens_per_sec")) or _as_finite_float(entry.get("tok_s")) or 0.0
    speed_bonus = min(tok_s / 100.0, 0.25)
    return round(rel * 100.0 + speed_bonus * 10.0, 3)


def _normalize_entries(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = payload.get("results") or payload.get("models") or []
    if isinstance(raw, dict):
        out: List[Dict[str, Any]] = []
        for model_id, metrics in raw.items():
            if isinstance(metrics, dict):
                row = dict(metrics)
                row.setdefault("model", model_id)
                out.append(row)
        return out
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, dict)]
    return []


def render_report(payload: Dict[str, Any]) -> str:
    """Render a complete Markdown report from a benchmark JSON payload."""
    hw = payload.get("hardware") if isinstance(payload.get("hardware"), dict) else {}
    runtime = payload.get("runtime") if isinstance(payload.get("runtime"), dict) else {}
    provider = (
        runtime.get("provider")
        or payload.get("provider")
        or runtime.get("name")
        or "unknown"
    )
    endpoint = runtime.get("endpoint") or payload.get("endpoint") or "not recorded"
    generated_at = payload.get("generated_at") or payload.get("timestamp") or "unrecorded"

    lines: List[str] = [
        "# Vantage M1 Local Intelligence Benchmark Report",
        "",
        f"- **Generated**: `{generated_at}`",
        f"- **Inference Runtime**: `{provider}` (`{endpoint}`)",
    ]
    if hw:
        cpu = hw.get("cpu") or hw.get("chip") or "unknown"
        cores = hw.get("cores") or hw.get("physical_cores") or "n/a"
        ram_gb = hw.get("total_memory_gb") or hw.get("ram_gb") or "n/a"
        avail_gb = hw.get("available_memory_gb") or "n/a"
        lines.append(
            f"- **Hardware**: `{cpu}` ({cores} cores, {ram_gb} GiB total, {avail_gb} GiB available)"
        )

    entries = _normalize_entries(payload)
    lines.extend([
        "",
        "## Measured Model Matrix",
        "",
        "| Model | Role | Memory (GB) | TTFT (ms) | Tok/s | Reliability | Score | Status |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ])

    if not entries:
        lines.append("| *(no measured models)* | — | — | — | — | — | — | unmeasured |")
    else:
        for row in entries:
            model = str(row.get("model") or row.get("model_id") or "unknown")
            role = str(row.get("role") or "general")
            mem_gb = _extract_memory_gb(row)
            ttft = row.get("ttft_ms") if row.get("ttft_ms") is not None else row.get("latency_ms")
            tok_s = row.get("tokens_per_sec") if row.get("tokens_per_sec") is not None else row.get("tok_s")
            rel = _extract_reliability(row)
            score = _as_finite_float(row.get("score"))
            measured = _has_measured_metrics(row)
            status = str(row.get("status") or ("measured" if measured else "unmeasured"))
            lines.append(
                f"| `{model}` | `{role}` | {_fmt_num(mem_gb, decimals=2)} "
                f"| {_fmt_num(ttft, decimals=1)} | {_fmt_num(tok_s, decimals=1)} "
                f"| {format_rate(rel)} | {_fmt_num(score, decimals=2)} | {status} |"
            )

    lines.extend([
        "",
        "## Per-Role Recommendations (Measured Only)",
        "",
        "| Role | Recommended Model | Score | Reliability | Basis |",
        "|---|---|---:|---:|---|",
    ])

    for role in M1_ROLES:
        candidates: List[Tuple[float, Dict[str, Any]]] = []
        for row in entries:
            row_role = str(row.get("role") or "").strip().lower()
            if row_role and row_role != role:
                continue
            if role == "vision" and row.get("vision_verified") is False:
                continue
            rank_score = _compute_rank_score(row)
            if rank_score is None:
                continue
            candidates.append((rank_score, row))

        if not candidates:
            lines.append(
                f"| `{role}` | *(none — run live benchmark)* | n/a | n/a | no measured candidate |"
            )
            continue

        candidates.sort(key=lambda item: item[0], reverse=True)
        best_score, best = candidates[0]
        best_model = str(best.get("model") or best.get("model_id") or "unknown")
        best_rel = _extract_reliability(best)
        basis = "explicit benchmark score" if _as_finite_float(best.get("score")) is not None else "reliability-first composite"
        lines.append(
            f"| `{role}` | `{best_model}` | {best_score:.2f} | {format_rate(best_rel)} | {basis} |"
        )

    lines.append("")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render a Markdown report from Vantage M1 benchmark JSON output."
    )
    parser.add_argument("input_json", type=Path, help="Path to benchmark results JSON file")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Optional output Markdown path (defaults to stdout)",
    )
    args = parser.parse_args(argv)

    if not args.input_json.exists():
        print(f"Error: input file not found: {args.input_json}", file=sys.stderr)
        return 2

    payload = json.loads(args.input_json.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        print("Error: benchmark JSON root must be an object", file=sys.stderr)
        return 2

    report = render_report(payload)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
