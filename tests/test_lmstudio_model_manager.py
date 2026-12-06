"""Tests for LM Studio / AI Studio local model manager (list, load, unload, server)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jarvis.api.app import app
from jarvis.gateway import lmstudio_manager as mgr
from jarvis.security.auth import TOKEN_HEADER, get_token_store

SAMPLE_LMS_LS = """You have 11 models, taking up 85.60 GB of disk space.

LLM                                               PARAMS      ARCH             SIZE        DEVICE
gemma-4-12b-it-heretic                            12B         gemma4           7.56 GB     Local
lfm3-1.7b                                         1.7B        lfm3             1.10 GB     Local
qwen3.8-9b-distill                                9B          qwen35           5.78 GB     Local
qwen3.8-27b-mlx                                   27B         qwen3_5          16.08 GB    Local

EMBEDDING                               PARAMS    ARCH          SIZE        DEVICE
text-embedding-nomic-embed-text-v1.5              Nomic BERT    84.11 MB    Local
"""


def test_parse_lms_ls_tabular_real_output():
    models = mgr.parse_lms_ls_output(SAMPLE_LMS_LS)
    ids = [m["id"] for m in models]
    assert ids == [
        "gemma-4-12b-it-heretic",
        "lfm3-1.7b",
        "qwen3.8-9b-distill",
        "qwen3.8-27b-mlx",
        "text-embedding-nomic-embed-text-v1.5",
    ]
    emb = next(m for m in models if m["id"] == "text-embedding-nomic-embed-text-v1.5")
    assert emb["kind"] == "embedding"
    assert emb["size"] == "84.11 MB"


def test_load_and_unload_local_model_verify_state_and_reject_injection(monkeypatch):
    loaded = set()

    monkeypatch.setattr(mgr, "find_lms_binary", lambda: "/Users/test/.lmstudio/bin/lms")

    class _FakeRuntime:
        reachable = True
        base_url = "http://localhost:1234/v1"
        detail = "LM Studio running"

        @property
        def models(self):
            return sorted(loaded)

    monkeypatch.setattr(mgr, "detect_runtime", lambda *a, **kw: _FakeRuntime())
    monkeypatch.setattr(
        mgr,
        "read_system_pressure",
        lambda: {"free_memory_gb": 12.5, "total_memory_gb": 24.0, "thermal_state": "nominal"},
    )

    def fake_run(args, *, timeout=15.0):
        if args[:1] == ["ls"]:
            return 0, SAMPLE_LMS_LS, ""
        if args[:1] == ["ps"]:
            return 0, "\n".join(sorted(loaded)), ""
        if args[:1] == ["load"]:
            loaded.add(args[1])
            return 0, "Loaded", ""
        if args == ["unload", "--all"]:
            loaded.clear()
            return 0, "Unloaded all", ""
        if args[:1] == ["unload"]:
            loaded.discard(args[1])
            return 0, "Unloaded", ""
        return 0, "", ""

    monkeypatch.setattr(mgr, "_run_lms", fake_run)

    # Reject shell injection characters.
    bad = mgr.load_local_model("qwen3.8-9b-distill; rm -rf /")
    assert bad["ok"] is False
    assert "Invalid model identifier" in bad["detail"]

    # Load model -> verified loaded.
    res_load = mgr.load_local_model("qwen3.8-9b-distill")
    assert res_load["ok"] is True
    assert res_load["loaded"] is True
    assert "qwen3.8-9b-distill" in res_load["inventory"]["loaded_models"]

    # Unload single model -> verified unloaded.
    res_unload = mgr.unload_local_model("qwen3.8-9b-distill")
    assert res_unload["ok"] is True
    assert res_unload["loaded"] is False
    assert res_unload["inventory"]["loaded_models"] == []

    # Load two, then unload all.
    mgr.load_local_model("lfm3-1.7b")
    mgr.load_local_model("text-embedding-nomic-embed-text-v1.5")
    res_all = mgr.unload_local_model(unload_all=True)
    assert res_all["ok"] is True
    assert res_all["inventory"]["loaded_models"] == []


def test_local_models_api_routes(monkeypatch):
    monkeypatch.setattr(
        mgr,
        "list_local_models",
        lambda: {
            "lms_installed": True,
            "lms_path": "/Users/test/.lmstudio/bin/lms",
            "server_running": True,
            "base_url": "http://localhost:1234/v1",
            "loaded_models": ["qwen3.8-9b-distill"],
            "models": [
                {
                    "id": "qwen3.8-9b-distill",
                    "kind": "llm",
                    "params": "9B",
                    "arch": "qwen35",
                    "size": "5.78 GB",
                    "loaded": True,
                }
            ],
            "free_memory_gb": 11.2,
            "total_memory_gb": 24.0,
            "thermal_state": "nominal",
            "detail": "ok",
        },
    )
    monkeypatch.setattr(
        mgr,
        "load_local_model",
        lambda m: {"ok": True, "model": m, "loaded": True, "detail": f"Loaded {m}"},
    )
    monkeypatch.setattr(
        mgr,
        "unload_local_model",
        lambda m="", unload_all=False: {
            "ok": True,
            "model": "--all" if unload_all else m,
            "loaded": False,
            "detail": "Unloaded",
        },
    )

    token = get_token_store().token()
    headers = {TOKEN_HEADER: token, "Sec-Fetch-Site": "same-origin"}
    client = TestClient(app, base_url="http://localhost")

    r_list = client.get("/ai/local-models", headers=headers)
    assert r_list.status_code == 200
    assert r_list.json()["loaded_models"] == ["qwen3.8-9b-distill"]

    r_load = client.post("/ai/local-models/load", json={"model": "lfm3-1.7b"}, headers=headers)
    assert r_load.status_code == 200
    assert r_load.json()["loaded"] is True

    r_unload = client.post("/ai/local-models/unload", json={"all": True}, headers=headers)
    assert r_unload.status_code == 200
    assert r_unload.json()["ok"] is True


def test_swift_interop_view_exposes_local_model_load_unload_controls():
    root = Path(__file__).resolve().parents[1]
    view = (root / "macos/Vantage/Sources/Views/InteropConnectionsView.swift").read_text(encoding="utf-8")
    api = (root / "macos/Vantage/Sources/APIClient/APIClient.swift").read_text(encoding="utf-8")

    assert "/ai/local-models" in api
    assert "func loadLocalModel(" in api
    assert "func unloadLocalModel(" in api
    assert "Local AI Studio & LM Studio Models" in view
    assert "Unload All" in view


def test_lms_ps_overrides_jit_v1_models_list_for_loaded_state(monkeypatch):
    """LM Studio /v1/models lists all JIT-loadable models; lms ps is authoritative."""
    monkeypatch.setattr(mgr, "find_lms_binary", lambda: "/Users/test/.lmstudio/bin/lms")

    class _FakeRuntime:
        reachable = True
        base_url = "http://localhost:1234/v1"
        detail = "LM Studio running"
        models = ["gemma-4-12b-it-heretic", "lfm3-1.7b", "qwen3.8-9b-distill"]

    monkeypatch.setattr(mgr, "detect_runtime", lambda *a, **kw: _FakeRuntime())
    monkeypatch.setattr(
        mgr,
        "read_system_pressure",
        lambda: {"free_memory_gb": 14.0, "total_memory_gb": 24.0, "thermal_state": "nominal"},
    )

    def fake_run(args, *, timeout=15.0):
        if args[:1] == ["ls"]:
            return 0, SAMPLE_LMS_LS, ""
        if args[:1] == ["ps"]:
            return 0, '[{"identifier": "qwen3.8-9b-distill"}]', ""
        return 0, "", ""

    monkeypatch.setattr(mgr, "_run_lms", fake_run)
    inv = mgr.list_local_models()
    assert inv["loaded_models"] == ["qwen3.8-9b-distill"]
    by_id = {m["id"]: m["loaded"] for m in inv["models"]}
    assert by_id["qwen3.8-9b-distill"] is True
    assert by_id["gemma-4-12b-it-heretic"] is False
    assert by_id["lfm3-1.7b"] is False
