"""Deterministic tests for the measured model-capability registry (P9).

Everything except the single live test is proven **offline**: time is injected
via ``now=`` and evidence is pre-seeded, so ``choose_model`` is reproducible with
no server and no clock dependency.

The live test at the bottom is **skip-honest**: if nothing is listening on
``127.0.0.1:1234`` it skips (a real prerequisite is absent); if the server is up
it records the real identity facts. It does not assert the port *must* be up.

Identity note (measured 2026-12-01): ``127.0.0.1:1234`` is **LM Studio**
(``/api/v0/models`` returns LM Studio-native fields; listener is
``/Applications/LM Studio.app/Contents/MacOS/LM Studio``). It is not an AI Studio
``vantage_contract`` endpoint; Vantage reaches it via
:mod:`jarvis.interop.local_openai`.
"""

from __future__ import annotations

import json
import urllib.request

import pytest

from jarvis.interop.capability_registry import (
    SERVER_IDENTITY,
    CapabilityRegistry,
    ModelChoice,
    choose_model,
    parse_size_billions,
)

MODELS = ["mist-8b", "qwen3.8-9b-distill", "qwen3.8-27b-mlx"]


# ---------------------------------------------------------------------------
# Signature / parsing
# ---------------------------------------------------------------------------

def test_parse_size_billions():
    assert parse_size_billions("mist-8b") == 8.0
    assert parse_size_billions("qwen3.8-27b-mlx") == 27.0
    assert parse_size_billions("gemma-4-12b-it-heretic") == 12.0
    assert parse_size_billions("text-embedding-nomic-embed-text-v1.5") is None
    assert parse_size_billions("") is None


def test_choice_is_a_str_two_way():
    reg = CapabilityRegistry()
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert isinstance(choice, str)
    assert isinstance(choice, ModelChoice)
    assert choice == choice.model_id
    assert str(choice) == choice.model_id


# ---------------------------------------------------------------------------
# 1. Explicit model is honoured verbatim (even if it is not the best guess)
# ---------------------------------------------------------------------------

def test_explicit_model_is_honoured_even_if_unusable():
    reg = CapabilityRegistry()
    reg.mark_unusable("qwen3.8-27b-mlx", reason="operator disabled")
    choice = choose_model(MODELS, task="coding", now=1000.0,
                          requested="qwen3.8-27b-mlx", registry=reg)
    assert choice.model_id == "qwen3.8-27b-mlx"
    assert choice.explicit is True


def test_explicit_model_wins_over_recent_success():
    reg = CapabilityRegistry()
    reg.record("mist-8b", task="coding", inference_ok=True, now=900.0)
    choice = choose_model(MODELS, task="coding", now=1000.0,
                          requested="qwen3.8-27b-mlx", registry=reg)
    assert choice.model_id == "qwen3.8-27b-mlx"


# ---------------------------------------------------------------------------
# 2. Cooldown: a cooling model is skipped when a good one exists
# ---------------------------------------------------------------------------

def test_cooldown_model_skipped_when_good_exists():
    reg = CapabilityRegistry(cooldown_seconds=300.0)
    # The 27B just failed inference 10s ago.
    reg.record("qwen3.8-27b-mlx", task="coding", inference_ok=False,
               failure_reason="timeout", now=990.0)
    # The 8B has recent success.
    reg.record("mist-8b", task="coding", inference_ok=True, now=995.0)
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert choice.model_id == "mist-8b"
    assert choice.in_cooldown is False
    assert choice.degraded is False


def test_cooldown_expires_and_model_returns_to_pool():
    reg = CapabilityRegistry(cooldown_seconds=300.0)
    reg.record("mist-8b", task="coding", inference_ok=True, now=900.0)
    reg.record("qwen3.8-27b-mlx", task="coding", inference_ok=False, now=990.0)
    # 400s later the 27B's cooldown has elapsed; it is usable again.
    assert reg.in_cooldown("qwen3.8-27b-mlx", now=1391.0) is False
    choice = choose_model(["qwen3.8-27b-mlx", "mist-8b"], task="math",
                          now=1391.0, registry=reg)
    # size heuristic for "math" prefers the larger, and nothing is cooling.
    assert choice.model_id == "qwen3.8-27b-mlx"
    assert choice.degraded is False


def test_later_success_clears_cooldown():
    reg = CapabilityRegistry(cooldown_seconds=300.0)
    reg.record("mist-8b", task="coding", inference_ok=False, now=990.0)
    reg.record("mist-8b", task="coding", inference_ok=True, now=995.0)
    assert reg.in_cooldown("mist-8b", now=996.0) is False


# ---------------------------------------------------------------------------
# 3. Only a cooling model exists -> chosen but flagged (never silently)
# ---------------------------------------------------------------------------

def test_only_cooldown_model_is_chosen_but_flagged():
    reg = CapabilityRegistry(cooldown_seconds=300.0)
    reg.record("qwen3.8-27b-mlx", task="coding", inference_ok=False, now=990.0)
    choice = choose_model(["qwen3.8-27b-mlx"], task="coding", now=1000.0,
                          registry=reg)
    assert choice.model_id == "qwen3.8-27b-mlx"
    assert choice.in_cooldown is True
    assert choice.degraded is True


def test_all_models_cooling_picks_best_on_size_and_flags():
    reg = CapabilityRegistry(cooldown_seconds=300.0)
    for m in MODELS:
        reg.record(m, task="coding", inference_ok=False, now=990.0)
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert choice.degraded is True
    assert choice.in_cooldown is True
    # coding prefers smaller -> mist-8b
    assert choice.model_id == "mist-8b"


# ---------------------------------------------------------------------------
# 4. Never pick an unusable model when a usable one exists
# ---------------------------------------------------------------------------

def test_unusable_model_never_chosen_when_usable_exists():
    reg = CapabilityRegistry()
    reg.mark_unusable("mist-8b", reason="loadable=False")
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert choice.model_id != "mist-8b"
    assert choice.degraded is False


def test_unloadable_flag_makes_model_unusable():
    reg = CapabilityRegistry()
    reg.record("mist-8b", loadable=False, now=1000.0)
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert choice.model_id == "qwen3.8-9b-distill"  # next smallest usable


def test_only_unusable_models_returns_flagged():
    reg = CapabilityRegistry()
    reg.mark_unusable("mist-8b", reason="disabled")
    choice = choose_model(["mist-8b"], task="coding", now=1000.0, registry=reg)
    assert choice.model_id == "mist-8b"
    assert choice.degraded is True
    assert choice.in_cooldown is False


# ---------------------------------------------------------------------------
# 5. Recent success beats a blind size hint
# ---------------------------------------------------------------------------

def test_recent_success_beats_size_hint():
    reg = CapabilityRegistry()
    # Coding heuristic alone would choose the 8B; but the 9B has recent success.
    reg.record("qwen3.8-9b-distill", task="coding", inference_ok=True, now=999.0)
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert choice.model_id == "qwen3.8-9b-distill"
    assert choice.degraded is False


def test_stale_success_does_not_count_as_recent():
    reg = CapabilityRegistry(success_horizon_seconds=60.0)
    # Success 10 minutes ago is outside the 60s horizon for this task.
    reg.record("qwen3.8-9b-distill", task="coding", inference_ok=True, now=400.0)
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    # Falls back to size heuristic -> mist-8b.
    assert choice.model_id == "mist-8b"


def test_most_recent_success_wins_among_evidenced():
    reg = CapabilityRegistry()
    reg.record("mist-8b", task="coding", inference_ok=True, now=950.0)
    reg.record("qwen3.8-9b-distill", task="coding", inference_ok=True, now=999.0)
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert choice.model_id == "qwen3.8-9b-distill"  # more recent


# ---------------------------------------------------------------------------
# 6. No evidence -> predictable size-aware fallback
# ---------------------------------------------------------------------------

def test_no_evidence_coding_prefers_smaller():
    reg = CapabilityRegistry()
    choice = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert choice.model_id == "mist-8b"
    assert choice.degraded is False
    assert "size heuristic" in choice.reason


def test_no_evidence_general_prefers_larger():
    reg = CapabilityRegistry()
    choice = choose_model(MODELS, task="reasoning", now=1000.0, registry=reg)
    assert choice.model_id == "qwen3.8-27b-mlx"


def test_no_evidence_with_unknown_sizes_is_stable_order():
    reg = CapabilityRegistry()
    unknown = ["zeta-model", "alpha-model"]
    choice = choose_model(unknown, task="coding", now=1000.0, registry=reg)
    # Unknown sizes rank by id; deterministic, alphabetical.
    assert choice.model_id == "alpha-model"


def test_deterministic_repeat_calls_identical():
    reg = CapabilityRegistry()
    reg.record("qwen3.8-9b-distill", task="coding", inference_ok=True, now=999.0)
    a = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    b = choose_model(MODELS, task="coding", now=1000.0, registry=reg)
    assert a.model_id == b.model_id


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

def test_accepts_objects_with_id_attribute():
    class M:
        def __init__(self, i):
            self.id = i
    choice = choose_model([M("mist-8b"), M("qwen3.8-27b-mlx")],
                          task="coding", now=1000.0)
    assert choice.model_id == "mist-8b"


def test_empty_model_list_raises():
    with pytest.raises(ValueError):
        choose_model([], task="coding", now=1000.0)


def test_duplicates_collapsed():
    reg = CapabilityRegistry()
    choice = choose_model(["mist-8b", "mist-8b"], task="coding", now=1000.0,
                          registry=reg)
    assert choice.model_id == "mist-8b"


# ---------------------------------------------------------------------------
# Live, skip-honest: record the REAL identity of 127.0.0.1:1234
# ---------------------------------------------------------------------------

_MODELS_URL = "http://127.0.0.1:1234/api/v0/models"


def _probe_native_models():
    """Return decoded JSON from LM Studio's native API, or None if unreachable."""
    try:
        with urllib.request.urlopen(_MODELS_URL, timeout=4) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - a probe must not raise
        return None


def test_live_server_identity_is_lm_studio():
    """Skip-honest: if :1234 is down, skip; else record the real identity facts."""
    payload = _probe_native_models()
    if payload is None:
        pytest.skip("nothing listening on 127.0.0.1:1234 (LM Studio not running)")

    models = payload.get("data", [])
    assert models, "LM Studio native API returned no models"

    # LM Studio's native /api/v0/models carries per-model management fields that
    # a bare OpenAI-compatible server does not: type / state / quantization.
    sample = models[0]
    identifying_keys = {"type", "state", "quantization"}.intersection(sample)
    assert identifying_keys, (
        "server responded but lacks LM Studio-native model fields; "
        f"identity unknown. keys={sorted(sample)}")

    # Record what was actually seen (printed for the operator; not a pass/fail).
    loaded = [m.get("id") for m in models if m.get("state") == "loaded"]
    print(f"\n[live] SERVER_IDENTITY={SERVER_IDENTITY!r}; "
          f"{len(models)} models advertised; loaded={loaded}")
    assert SERVER_IDENTITY == "LM Studio"
