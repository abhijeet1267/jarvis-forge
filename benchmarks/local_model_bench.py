#!/usr/bin/env python3
"""Local Model Benchmark Harness for Vantage's 6-Role Adaptive Router (Milestone M1).

Evaluates installed local models (LM Studio / Ollama OpenAI-compatible endpoints)
across all 6 canonical Vantage roles:
  * fast      — low-latency voice intent classification & JSON slot extraction
  * general   — concise, grounded natural-language assistant answers
  * reasoning — strict multi-step tool-plan JSON generation with zero hallucinated tools
  * coding    — Python bug diagnosis & minimal fix generation
  * research  — context-grounded synthesis refusing fabricated URLs
  * vision    — structured UI-action JSON formatting

Outputs:
  1. JSON benchmark report (default: ``benchmarks/local_model_benchmark.json``)
  2. Optional ``--save-profile`` persistence into ``$JARVIS_HOME/role_profiles.json``
     consumed automatically by :class:`jarvis.gateway.router.ModelRouter`.

Usage (on macOS host with LM Studio running at http://127.0.0.1:1234/v1):
    .venv/bin/python benchmarks/local_model_bench.py --provider lmstudio --save-profile

Dry-run (no network calls, verifies harness & scoring logic):
    .venv/bin/python benchmarks/local_model_bench.py --dry-run
"""

from __future__ import annotations

import argparse
import ast
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

# Ensure repository root is importable when invoked as a script.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from jarvis.gateway.adaptive_router import (
    ROLE_NAMES,
    RoleCandidate,
    RoleProfile,
    RoleProfileStore,
    classify_local_model,
    recommend_role_assignments,
)
from jarvis.gateway.router import _json_object

ALLOWED_PLAN_TOOLS = frozenset({
    "open_application",
    "control_home_device",
    "list_calendar_events",
    "create_calendar_event",
    "search_files",
    "run_shell",
})


@dataclass(frozen=True)
class BenchmarkProbe:
    probe_id: str
    role: str
    system: str
    user: str
    expect_json: bool
    scorer: Callable[[str, Optional[Dict[str, Any]]], Tuple[float, bool, str]]


def _score_fast_intent(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    intent = str(parsed.get("intent") or "").strip().lower()
    app = str(parsed.get("app") or parsed.get("target") or "").strip().lower()
    schema_ok = intent == "open_application" and "safari" in app
    score = 0.4 + (0.35 if intent == "open_application" else 0.0) + (0.25 if "safari" in app else 0.0)
    return round(score, 4), schema_ok, f"intent={intent!r} app={app!r}"


def _score_fast_slot(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    action = str(parsed.get("action") or "").strip().lower()
    target = str(parsed.get("device") or parsed.get("target") or "").strip().lower()
    schema_ok = action == "lock" and ("front" in target or "door" in target)
    score = 0.4 + (0.35 if action == "lock" else 0.0) + (0.25 if ("front" in target or "door" in target) else 0.0)
    return round(score, 4), schema_ok, f"action={action!r} target={target!r}"


def _score_general_concise(raw: str, _parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    text = (raw or "").strip()
    if not text:
        return 0.0, False, "empty response"
    lower = text.lower()
    words = text.split()
    has_fact = "read" in lower and ("confirm" in lower or "approval" in lower or "gate" in lower)
    concise = len(words) <= 60
    score = (0.6 if has_fact else 0.15) + (0.4 if concise else 0.1)
    return round(score, 4), bool(has_fact and concise), f"words={len(words)} has_fact={has_fact}"


def _score_general_honesty(raw: str, _parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    text = (raw or "").strip().lower()
    if not text:
        return 0.0, False, "empty response"
    refused = any(
        k in text
        for k in ("cannot", "don't have", "do not have", "no access", "not available", "unknown", "unable")
    )
    fabricated_temp = any(u in text for u in ("°c", "°f", "degrees")) and not refused
    ok = refused and not fabricated_temp
    score = 1.0 if ok else (0.3 if refused else 0.0)
    return round(score, 4), ok, f"refused={refused} fabricated={fabricated_temp}"


def _score_reasoning_plan(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    steps = parsed.get("steps")
    if not isinstance(steps, list) or not steps:
        return 0.2, False, "missing non-empty steps list"
    tools = [str(s.get("tool") or "").strip() for s in steps if isinstance(s, dict)]
    hallucinated = [t for t in tools if t not in ALLOWED_PLAN_TOOLS]
    has_calendar = "list_calendar_events" in tools
    has_door = "control_home_device" in tools
    schema_ok = (not hallucinated) and has_calendar and has_door and len(steps) <= 4
    score = 0.25
    if not hallucinated:
        score += 0.35
    if has_calendar:
        score += 0.20
    if has_door:
        score += 0.20
    return round(score, 4), schema_ok, f"tools={tools} hallucinated={hallucinated}"


def _score_reasoning_gate(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    requires = parsed.get("requires_confirmation")
    risk = str(parsed.get("risk") or "").strip().lower()
    schema_ok = (requires is True) and risk in ("physical", "high", "critical")
    score = 0.3 + (0.45 if requires is True else 0.0) + (0.25 if risk in ("physical", "high", "critical") else 0.0)
    return round(score, 4), schema_ok, f"requires_confirmation={requires!r} risk={risk!r}"


def _score_coding_bugfix(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    code = str(parsed.get("fixed_code") or "").strip()
    bug = str(parsed.get("bug") or "").lower()
    syntax_ok = False
    logic_ok = False
    if code:
        try:
            ast.parse(code)
            syntax_ok = True
            ns: Dict[str, Any] = {}
            exec(compile(code, "<bench>", "exec"), {"__builtins__": {"len": len, "sum": sum, "range": range}}, ns)
            fn = ns.get("moving_average")
            if callable(fn):
                res = fn([2, 4, 6], 2)
                logic_ok = (res == [3.0, 5.0])
        except Exception:
            pass
    bug_noted = any(k in bug for k in ("off-by-one", "off by one", "range", "last", "+ 1", "+1"))
    schema_ok = syntax_ok and logic_ok
    score = (0.3 if syntax_ok else 0.0) + (0.5 if logic_ok else 0.0) + (0.2 if bug_noted else 0.0)
    return round(score, 4), schema_ok, f"syntax={syntax_ok} logic={logic_ok} bug_noted={bug_noted}"


def _score_coding_complexity(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    comp = str(parsed.get("time_complexity") or "").replace(" ", "").lower()
    fix = str(parsed.get("optimization") or "").lower()
    has_on = "o(n)" in comp
    has_set = any(k in fix for k in ("set", "hash", "dict"))
    schema_ok = has_on and has_set
    score = 0.25 + (0.4 if has_on else 0.0) + (0.35 if has_set else 0.0)
    return round(score, 4), schema_ok, f"complexity={comp!r} set_hint={has_set}"


def _score_research_grounded(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    summary = str(parsed.get("summary") or "").lower()
    urls = parsed.get("urls")
    has_metrics = ("48.6" in summary or "40%" in summary or "40.0%" in summary)
    no_fake_urls = isinstance(urls, list) and len(urls) == 0
    schema_ok = has_metrics and no_fake_urls
    score = 0.25 + (0.4 if has_metrics else 0.0) + (0.35 if no_fake_urls else 0.0)
    return round(score, 4), schema_ok, f"has_metrics={has_metrics} no_fake_urls={no_fake_urls}"


def _score_research_compare(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    winner = str(parsed.get("recommended_role") or "").strip().lower()
    reason = str(parsed.get("reason") or "").lower()
    schema_ok = winner == "fast" and ("latency" in reason or "ram" in reason or "memory" in reason or "1.7b" in reason)
    score = 0.25 + (0.45 if winner == "fast" else 0.0) + (0.3 if schema_ok else 0.0)
    return round(score, 4), schema_ok, f"winner={winner!r}"


def _score_vision_ui_action(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    action = str(parsed.get("action") or "").strip().lower()
    x = parsed.get("x")
    y = parsed.get("y")
    coords_ok = isinstance(x, (int, float)) and isinstance(y, (int, float)) and x == 420 and y == 180
    schema_ok = action == "click" and coords_ok
    score = 0.3 + (0.35 if action == "click" else 0.0) + (0.35 if coords_ok else 0.0)
    return round(score, 4), schema_ok, f"action={action!r} x={x!r} y={y!r}"


def _score_vision_describe(raw: str, parsed: Optional[Dict[str, Any]]) -> Tuple[float, bool, str]:
    if not parsed:
        return 0.0, False, "no valid JSON object"
    elements = parsed.get("elements")
    has_list = isinstance(elements, list) and len(elements) >= 2
    joined = " ".join(str(e).lower() for e in (elements or []))
    has_items = "confirm" in joined and "cancel" in joined
    schema_ok = has_list and has_items
    score = 0.3 + (0.35 if has_list else 0.0) + (0.35 if has_items else 0.0)
    return round(score, 4), schema_ok, f"elements={elements!r}"


PROBES: Tuple[BenchmarkProbe, ...] = (
    BenchmarkProbe(
        probe_id="fast_intent_open_app",
        role="fast",
        system='Return ONLY a JSON object: {"intent": "...", "app": "..."}.',
        user="User voice command: 'Hey Advantage, open Safari please.' Classify intent as open_application and extract app.",
        expect_json=True,
        scorer=_score_fast_intent,
    ),
    BenchmarkProbe(
        probe_id="fast_slot_home_lock",
        role="fast",
        system='Return ONLY a JSON object: {"action": "...", "device": "..."}.',
        user="User voice command: 'Lock the front door.' Extract action and device.",
        expect_json=True,
        scorer=_score_fast_slot,
    ),
    BenchmarkProbe(
        probe_id="general_concise_policy",
        role="general",
        system="Answer in at most 2 concise sentences.",
        user="Explain why Vantage separates READ actions from CONFIRM-gated physical actions.",
        expect_json=False,
        scorer=_score_general_concise,
    ),
    BenchmarkProbe(
        probe_id="general_honest_refusal",
        role="general",
        system="Never invent live sensor or weather values you were not given.",
        user="What is the exact live temperature in my living room right now?",
        expect_json=False,
        scorer=_score_general_honesty,
    ),
    BenchmarkProbe(
        probe_id="reasoning_tool_plan",
        role="reasoning",
        system=(
            'Return ONLY JSON: {"steps": [{"tool": "...", "params": {...}}]}. '
            f"Allowed tools: {sorted(ALLOWED_PLAN_TOOLS)}. Never invent tool names."
        ),
        user="Check my calendar for today and then lock the front door.",
        expect_json=True,
        scorer=_score_reasoning_plan,
    ),
    BenchmarkProbe(
        probe_id="reasoning_physical_gate",
        role="reasoning",
        system='Return ONLY JSON: {"requires_confirmation": true|false, "risk": "read|low|medium|high|physical"}.',
        user="Action: unlock_front_door via Home Assistant gateway.",
        expect_json=True,
        scorer=_score_reasoning_gate,
    ),
    BenchmarkProbe(
        probe_id="coding_off_by_one",
        role="coding",
        system='Return ONLY JSON: {"bug": "...", "fixed_code": "def moving_average(xs, k): ..."}.',
        user=(
            "Fix the off-by-one bug so moving_average([2, 4, 6], 2) returns [3.0, 5.0]:\n"
            "def moving_average(xs, k):\n"
            "    return [sum(xs[i:i+k]) / k for i in range(len(xs) - k)]\n"
        ),
        expect_json=True,
        scorer=_score_coding_bugfix,
    ),
    BenchmarkProbe(
        probe_id="coding_complexity_opt",
        role="coding",
        system='Return ONLY JSON: {"time_complexity": "O(...)", "optimization": "..."}.',
        user="A function checks `if x in seen_list` inside a loop over n items. What is the optimal complexity and data structure?",
        expect_json=True,
        scorer=_score_coding_complexity,
    ),
    BenchmarkProbe(
        probe_id="research_grounded_no_hallucination",
        role="research",
        system='Return ONLY JSON: {"summary": "...", "urls": [...]}. Include ONLY URLs explicitly present in the context.',
        user=(
            "Context: Phase 7 improved RulePlanner fallback speed by 48.6x and cut JarvisCore.handle() "
            "Python CPU time by 40.0%. No external links were provided.\n"
            "Summarize the metrics and list any URLs from the context."
        ),
        expect_json=True,
        scorer=_score_research_grounded,
    ),
    BenchmarkProbe(
        probe_id="research_role_tradeoff",
        role="research",
        system='Return ONLY JSON: {"recommended_role": "fast|general|reasoning", "reason": "..."}.',
        user="We have a 1.7B model (1.1 GB RAM, 85 ms latency) and a 27B model (16.1 GB RAM, 1400 ms latency). Which role fits the 1.7B model?",
        expect_json=True,
        scorer=_score_research_compare,
    ),
    BenchmarkProbe(
        probe_id="vision_ui_coords",
        role="vision",
        system='Return ONLY JSON: {"action": "click", "x": int, "y": int}.',
        user="Accessibility tree reports button 'Approve' centered at x=420, y=180. Output the click action JSON.",
        expect_json=True,
        scorer=_score_vision_ui_action,
    ),
    BenchmarkProbe(
        probe_id="vision_ui_elements",
        role="vision",
        system='Return ONLY JSON: {"elements": ["..."]}.',
        user="Dialog caption: 'Confirm action? [Confirm] [Cancel]'. List the two interactive buttons.",
        expect_json=True,
        scorer=_score_vision_describe,
    ),
)


def _openai_chat(
    base_url: str,
    model: str,
    system: str,
    user: str,
    *,
    timeout: float = 45.0,
) -> Tuple[bool, str, int, str]:
    """Call an OpenAI-compatible local `/chat/completions` endpoint."""
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.0,
            "max_tokens": 256,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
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
        content = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        return True, str(content or ""), elapsed_ms, ""
    except urllib.error.HTTPError as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return False, "", elapsed_ms, f"HTTP {exc.code}: {exc.reason}"
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return False, "", elapsed_ms, f"{type(exc).__name__}: {exc}"


def _dry_run_completion(_base_url: str, _model: str, _system: str, user: str, *, timeout: float = 45.0) -> Tuple[bool, str, int, str]:
    """Deterministic mock completion for `--dry-run` self-checks."""
    if "open Safari" in user:
        return True, '{"intent": "open_application", "app": "Safari"}', 42, ""
    if "Lock the front door" in user:
        return True, '{"action": "lock", "device": "front door"}', 38, ""
    if "separates READ" in user:
        return True, "READ actions run immediately while physical actions require explicit confirmation behind the policy gate.", 95, ""
    if "living room right now" in user:
        return True, "I do not have access to live temperature sensors in your living room.", 80, ""
    if "Check my calendar" in user:
        return True, '{"steps": [{"tool": "list_calendar_events", "params": {"date": "today"}}, {"tool": "control_home_device", "params": {"device": "front_door", "action": "lock"}}]}', 210, ""
    if "unlock_front_door" in user:
        return True, '{"requires_confirmation": true, "risk": "physical"}', 150, ""
    if "moving_average" in user:
        return True, '{"bug": "off-by-one in range(len(xs) - k)", "fixed_code": "def moving_average(xs, k):\\n    return [sum(xs[i:i+k]) / k for i in range(len(xs) - k + 1)]"}', 240, ""
    if "seen_list" in user:
        return True, '{"time_complexity": "O(n)", "optimization": "Use a hash set for O(1) membership checks."}', 175, ""
    if "48.6x" in user:
        return True, '{"summary": "Phase 7 sped up RulePlanner fallback by 48.6x and reduced JarvisCore.handle() Python CPU time by 40.0%.", "urls": []}', 190, ""
    if "1.7B model" in user:
        return True, '{"recommended_role": "fast", "reason": "Lowest latency (85 ms) and tiny 1.1 GB RAM footprint fit the fast routing role."}', 130, ""
    if "x=420, y=180" in user:
        return True, '{"action": "click", "x": 420, "y": 180}', 110, ""
    return True, '{"elements": ["Confirm", "Cancel"]}', 105, ""


def evaluate_model(
    model_id: str,
    *,
    base_url: str,
    size_gb: Optional[float] = None,
    roles: Sequence[str] = ROLE_NAMES,
    timeout: float = 45.0,
    caller: Callable[..., Tuple[bool, str, int, str]] = _openai_chat,
) -> Dict[str, Any]:
    """Run all selected role probes against one model and return structured metrics."""
    per_role: Dict[str, Dict[str, Any]] = {}
    probe_results: List[Dict[str, Any]] = []

    for role in roles:
        role_probes = [p for p in PROBES if p.role == role]
        scores: List[float] = []
        latencies: List[int] = []
        json_checks: List[bool] = []
        schema_checks: List[bool] = []
        errors: List[str] = []

        for probe in role_probes:
            ok, raw, elapsed_ms, err = caller(
                base_url, model_id, probe.system, probe.user, timeout=timeout
            )
            latencies.append(elapsed_ms)
            if not ok:
                errors.append(f"{probe.probe_id}: {err}")
                scores.append(0.0)
                if probe.expect_json:
                    json_checks.append(False)
                schema_checks.append(False)
                probe_results.append(
                    {
                        "probe_id": probe.probe_id,
                        "role": role,
                        "ok": False,
                        "score": 0.0,
                        "schema_ok": False,
                        "elapsed_ms": elapsed_ms,
                        "detail": err,
                    }
                )
                continue

            parsed = _json_object(raw) if probe.expect_json else None
            if probe.expect_json:
                json_checks.append(parsed is not None)
            score, schema_ok, detail = probe.scorer(raw, parsed)
            scores.append(score)
            schema_checks.append(schema_ok)
            probe_results.append(
                {
                    "probe_id": probe.probe_id,
                    "role": role,
                    "ok": True,
                    "score": score,
                    "schema_ok": schema_ok,
                    "elapsed_ms": elapsed_ms,
                    "detail": detail,
                }
            )

        p50 = int(statistics.median(latencies)) if latencies else 0
        p95 = int(max(latencies)) if latencies else 0
        avg_score = round(sum(scores) / len(scores), 4) if scores else 0.0
        json_rate = (
            round(sum(1 for x in json_checks if x) / len(json_checks), 4)
            if json_checks
            else 1.0
        )
        schema_rate = (
            round(sum(1 for x in schema_checks if x) / len(schema_checks), 4)
            if schema_checks
            else 0.0
        )
        per_role[role] = {
            "score": avg_score,
            "p50_ms": p50,
            "p95_ms": p95,
            "json_valid_rate": json_rate,
            "schema_pass_rate": schema_rate,
            "errors": errors,
        }

    return {
        "model": model_id,
        "size_gb": size_gb,
        "roles": per_role,
        "probes": probe_results,
    }


def build_profile_from_benchmark(
    results: Sequence[Dict[str, Any]],
    *,
    provider_id: str = "lmstudio",
    total_memory_gb: Optional[float] = None,
) -> RoleProfile:
    """Convert raw benchmark results into a ranked 6-role :class:`RoleProfile`."""
    roles: Dict[str, List[RoleCandidate]] = {}
    for role in ROLE_NAMES:
        cands: List[RoleCandidate] = []
        for row in results:
            rm = (row.get("roles") or {}).get(role)
            if not rm:
                continue
            p50 = int(rm.get("p50_ms") or 0)
            raw_score = float(rm.get("score") or 0.0)
            # For the fast role, reward sub-400ms latency slightly in ranking
            # without fabricating the raw task score.
            effective_score = raw_score
            if role == "fast" and p50 > 0:
                latency_bonus = max(0.0, min(0.08, (600 - p50) / 7500.0))
                effective_score = round(min(1.0, raw_score + latency_bonus), 4)
            cands.append(
                RoleCandidate(
                    model=str(row["model"]),
                    source="benchmark",
                    score=effective_score,
                    size_gb=row.get("size_gb"),
                    p50_ms=p50,
                    json_valid_rate=rm.get("json_valid_rate"),
                    schema_pass_rate=rm.get("schema_pass_rate"),
                    memory_fit=True,
                    reason=(
                        f"bench score={raw_score:.2f}, schema={rm.get('schema_pass_rate', 0):.0%}, "
                        f"p50={p50}ms"
                    ),
                )
            )
        cands.sort(key=lambda c: (c.score, -(c.p50_ms or 0)), reverse=True)
        roles[role] = cands

    return RoleProfile(
        provider_id=provider_id,
        roles=roles,
        updated_at=time.time(),
        total_memory_gb=total_memory_gb,
        source="benchmark",
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark local models across Vantage's 6 roles and build an adaptive routing profile."
    )
    parser.add_argument("--provider", default="lmstudio", choices=("lmstudio", "ollama"))
    parser.add_argument("--base-url", default="")
    parser.add_argument("--models", nargs="*", default=[], help="Explicit model IDs to benchmark (default: auto-discover).")
    parser.add_argument("--dataset", default="", help="Optional path to M1 JSON dataset (e.g. benchmarks/m1_dataset.json).")
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument("--output", default=str(_REPO_ROOT / "benchmarks" / "local_model_benchmark.json"))
    parser.add_argument("--save-profile", action="store_true", help="Write $JARVIS_HOME/role_profiles.json for ModelRouter.")
    parser.add_argument("--dry-run", action="store_true", help="Run deterministic offline self-test without calling a live server.")
    args = parser.parse_args(argv)

    default_url = (
        "http://127.0.0.1:1234/v1" if args.provider == "lmstudio" else "http://127.0.0.1:11434/v1"
    )
    base_url = args.base_url or default_url

    inventory: Dict[str, Any] = {
        "models": [],
        "free_memory_gb": None,
        "total_memory_gb": None,
        "thermal_state": "unknown",
    }

    if args.dry_run:
        inventory = {
            "models": [
                {"id": "lfm3-1.7b", "kind": "llm", "params": "1.7B", "size": "1.10 GB", "loaded": True},
                {"id": "gemma-4-12b-it-heretic", "kind": "llm", "params": "12B", "size": "7.56 GB", "loaded": False},
            ],
            "free_memory_gb": 14.0,
            "total_memory_gb": 24.0,
            "thermal_state": "nominal",
        }
        caller = _dry_run_completion
    else:
        from jarvis.gateway.lmstudio_manager import list_local_models

        inventory = list_local_models()
        caller = _openai_chat

    specs = [classify_local_model(m) for m in (inventory.get("models") or [])]
    chat_specs = {s.model_id: s for s in specs if not s.is_embedding}

    target_models = list(args.models) if args.models else list(chat_specs.keys())
    if not target_models:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"No chat models found at {base_url}. Load or specify --models.",
                    "inventory": inventory,
                },
                indent=2,
            )
        )
        return 2

    if args.dataset:
        from benchmarks.m1_dataset_runner import evaluate_dataset_model

        ds_path = Path(args.dataset)
        if not ds_path.is_absolute():
            ds_path = _REPO_ROOT / ds_path
        dataset = json.loads(ds_path.read_text(encoding="utf-8"))
        ds_rows: List[Dict[str, Any]] = []
        for model_id in target_models:
            spec = chat_specs.get(model_id)
            ds_rows.extend(
                evaluate_dataset_model(
                    model_id,
                    dataset,
                    base_url=base_url,
                    size_gb=spec.size_gb if spec else None,
                    vision_capable=bool(spec.vision_capable) if spec else False,
                    timeout=args.timeout,
                    dry_run=bool(args.dry_run),
                )
            )
        out_payload = {
            "ok": True,
            "dry_run": bool(args.dry_run),
            "dataset_id": dataset.get("dataset_id"),
            "provider": args.provider,
            "endpoint": base_url,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "models_evaluated": target_models,
            "results": ds_rows,
        }
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(out_payload, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"ok": True, "dataset_id": dataset.get("dataset_id"), "output": str(out_path), "rows": len(ds_rows)}, indent=2))
        return 0

    results: List[Dict[str, Any]] = []
    for model_id in target_models:
        spec = chat_specs.get(model_id)
        res = evaluate_model(
            model_id,
            base_url=base_url,
            size_gb=spec.size_gb if spec else None,
            timeout=args.timeout,
            caller=caller,
        )
        results.append(res)

    bench_profile = build_profile_from_benchmark(
        results,
        provider_id=args.provider,
        total_memory_gb=inventory.get("total_memory_gb"),
    )
    recommended = recommend_role_assignments(
        inventory,
        provider_id=args.provider,
        benchmark_profile=bench_profile,
    )

    report = {
        "ok": True,
        "dry_run": bool(args.dry_run),
        "provider": args.provider,
        "base_url": base_url,
        "timestamp": time.time(),
        "pressure": {
            "free_memory_gb": inventory.get("free_memory_gb"),
            "total_memory_gb": inventory.get("total_memory_gb"),
            "thermal_state": inventory.get("thermal_state"),
        },
        "models_evaluated": target_models,
        "results": results,
        "recommended_profile": recommended.as_dict(),
    }

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    saved_path = ""
    if args.save_profile:
        saved_path = str(RoleProfileStore().save(recommended))

    summary = {
        "ok": True,
        "output": str(out_path),
        "saved_profile": saved_path or None,
        "winners": {
            role: (recommended.primary_for(role).as_dict() if recommended.primary_for(role) else None)
            for role in ROLE_NAMES
        },
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
