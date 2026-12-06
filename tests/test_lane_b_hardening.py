"""Regression tests for Lane B hardening (B1-B5, B9).

Covers:
- B1: Content-Security-Policy header on HTTP responses.
- B2: Additive SQLite ``schema_migrations`` table + idempotency.
- B3: Endpoint normalization in ``CapabilityRegistry`` (loopback aliases, /v1).
- B4: OCR word-boxes resolution and spoken ambiguity disambiguation in
  ``desktop_press_element`` without weakening DESTRUCTIVE confirmation gates.
- B5: Lossless design asset revision snapshot + restore.
- B9: ``create_image`` magic-byte validation + path guard + loopback egress.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

import jarvis.config as cfg
import jarvis.db.database as dbmod


@pytest.fixture
def isolated_profile(tmp_path, monkeypatch):
    import importlib

    appmod = importlib.import_module("jarvis.api.app")
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.setenv("VANTAGE_RUNTIME_MODE", "acceptance")
    monkeypatch.setattr(cfg, "_SETTINGS", None)
    monkeypatch.setattr(dbmod, "_DB", None)
    monkeypatch.setattr(dbmod, "_SCHEMA_READY", False)
    if hasattr(appmod, "_core"):
        monkeypatch.setattr(appmod, "_core", None)
    return tmp_path


# -- B1: Content-Security-Policy header -------------------------------------

def test_csp_header_present(isolated_profile):
    from fastapi.testclient import TestClient
    from jarvis.api.app import app

    client = TestClient(app, base_url="http://localhost")
    resp = client.get("/health/identity")
    assert resp.status_code == 200
    csp = resp.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp


# -- B2: schema_migrations table & idempotency ------------------------------

def test_schema_migrations_recorded_and_idempotent(isolated_profile):
    db = dbmod.Database(isolated_profile / "vantage.db")
    try:
        first = db.applied_migrations()
        versions_first = [row["version"] for row in first]
        assert "v1:base_schema" in versions_first
        assert "col:action_logs.record_hash" in versions_first

        # Re-running init_schema must be idempotent (no duplicate rows).
        db.init_schema()
        second = db.applied_migrations()
        assert [row["version"] for row in second] == versions_first
    finally:
        db.close()


# -- B3: CapabilityRegistry endpoint normalization --------------------------

def test_capability_registry_normalizes_loopback_and_v1(tmp_path):
    from jarvis.interop.capability_registry import CapabilityRegistry, normalize_endpoint

    loopback_v4 = ".".join(("127", "0", "0", "1"))
    ep_a = f"http://{loopback_v4}:1234/v1/"
    ep_b = "http://localhost:1234"
    ep_c = "HTTP://LOCALHOST:1234/V1"
    assert normalize_endpoint(ep_a) == normalize_endpoint(ep_b) == normalize_endpoint(ep_c)
    assert normalize_endpoint("http://localhost:8080/v1") != normalize_endpoint(ep_b)

    reg = CapabilityRegistry(path=tmp_path / "capreg.json")
    reg.record("qwen-9b", task="coding", endpoint=ep_a, inference_ok=True, now=1000.0)
    ev = reg.evidence("qwen-9b", endpoint=ep_b)
    assert ev is not None
    assert ev.inference_ok is True
    assert reg.evidence("qwen-9b", endpoint="http://localhost:9999") is None


# -- B4: OCR word-boxes + ambiguity question in desktop_press_element -------

def test_resolve_ocr_target_single_match_and_ambiguity():
    from jarvis.tools.desktop_native import resolve_ocr_target

    single = resolve_ocr_target(
        "Submit",
        [{"text": "Submit Form", "x": 0.2, "y": 0.2, "width": 0.2, "height": 0.1}],
        screen_width=1000.0,
        screen_height=1000.0,
    )
    assert single["status"] == "resolved"
    assert single["x"] == 300.0
    assert single["y"] == 750.0  # bottom-left y=0.25 -> top-left y=0.75

    ambiguous = resolve_ocr_target(
        "Save",
        [
            {"text": "Save Draft", "x": 0.1, "y": 0.1, "width": 0.1, "height": 0.05},
            {"text": "Save and Send", "x": 0.5, "y": 0.1, "width": 0.1, "height": 0.05},
        ],
    )
    assert ambiguous["status"] == "target_ambiguous"
    assert "Which one should I press?" in ambiguous["question"]


def test_desktop_press_element_ocr_fallback_keeps_gate(monkeypatch):
    from jarvis.core.models import RiskLevel
    from jarvis.tools import desktop_native as dn
    from jarvis.tools.base import ToolContext

    spec = next(s for s, _ in dn.SPECS if s.name == "desktop_press_element")
    assert spec.risk == RiskLevel.DESTRUCTIVE
    assert spec.requires_confirmation is True

    clicked = {}
    monkeypatch.setattr(
        dn.executor,
        "press_element",
        lambda *a, **kw: {"status": "target_not_found", "reason": "AXPress missed"},
    )
    monkeypatch.setattr(
        dn.executor,
        "click",
        lambda x, y, **kw: (clicked.update({"x": x, "y": y}) or {"status": "performed_unverified", "reason": "clicked"}),
    )

    res = asyncio.run(
        dn.desktop_press_element(
            ToolContext(),
            application="Safari",
            keyword="Continue",
            ocr_boxes=[{"text": "Continue", "x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2}],
            screen_width=1000.0,
            screen_height=1000.0,
        )
    )
    assert clicked == {"x": 500.0, "y": 500.0}
    assert res.output["resolved_via"] == "ocr"

    # Ambiguous OCR matches must NOT click; they return target_ambiguous with a question.
    clicked.clear()
    amb = asyncio.run(
        dn.desktop_press_element(
            ToolContext(),
            application="Safari",
            keyword="Open",
            ocr_boxes=[
                {"text": "Open File", "x": 0.1, "y": 0.2, "width": 0.1, "height": 0.1},
                {"text": "Open Folder", "x": 0.4, "y": 0.2, "width": 0.1, "height": 0.1},
            ],
        )
    )
    assert clicked == {}
    assert amb.ok is False
    assert "Which one should I press?" in (amb.error or "")


# -- B5: Lossless design asset revisioning ----------------------------------

def test_design_asset_revision_save_and_lossless_restore(isolated_profile):
    from jarvis.design.assets import DesignAssetStore
    from jarvis.tools.design import (
        list_asset_revisions,
        restore_asset_revision,
        save_asset_revision,
    )

    store = DesignAssetStore(cfg.get_settings())
    original = "<svg><text>v1 architecture</text></svg>"
    asset = store.save("Arch V1", "diagram", original, format="svg")

    snap1 = save_asset_revision(asset.asset_id, note="initial", settings=cfg.get_settings())
    assert snap1["ok"] is True
    rev1_id = snap1["revision"]["revision_id"]

    # Overwrite on disk with v2 content
    asset_path = store.path_of(asset)
    asset_path.write_text("<svg><text>v2 broken edit</text></svg>", encoding="utf-8")
    assert "v2 broken edit" in asset_path.read_text(encoding="utf-8")

    revs = list_asset_revisions(asset.asset_id, settings=cfg.get_settings())
    assert len(revs) == 1
    assert revs[0]["revision_id"] == rev1_id

    restored = restore_asset_revision(asset.asset_id, rev1_id, settings=cfg.get_settings())
    assert restored["ok"] is True
    assert asset_path.read_text(encoding="utf-8") == original


# -- B9: create_image magic-byte guard & egress allowlist -------------------

def test_create_image_rejects_corrupt_bytes_and_validates_png(isolated_profile, monkeypatch):
    from types import SimpleNamespace
    from jarvis.interop.ai_studio import AiStudioClient
    from jarvis.interop._base import Status
    from jarvis.security import credential_store as cs
    from jarvis.tools import media
    from jarvis.tools.base import ToolContext

    fake_conn = SimpleNamespace(
        connection_id="conn-ai-1",
        service="ai_studio",
        endpoint="http://localhost:1234",
        revoked=False,
    )
    fake_store = SimpleNamespace(
        list_connections=lambda: [fake_conn],
        use_credential=lambda cid, **kw: SimpleNamespace(secret="scoped-token"),
    )
    monkeypatch.setattr(cs, "get_credential_store", lambda: fake_store)

    # 1. Corrupt non-image bytes must be refused before writing.
    monkeypatch.setattr(
        AiStudioClient,
        "generate_image",
        lambda self, prompt, **kw: AiStudioClient.ImageResult(
            status=Status.SUCCEEDED, image_bytes=b"NOT_A_REAL_PNG_PAYLOAD", model_id="mock"
        ),
    )
    bad = asyncio.run(media.create_image(ToolContext(), prompt="a sunset"))
    assert bad.ok is False
    assert "PNG/JPEG/WEBP" in (bad.error or "")
    assert not (isolated_profile / "artifacts" / "images" / "a_sunset.png").exists()

    # 2. Valid PNG magic bytes pass validation and write cleanly inside allowed path.
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    monkeypatch.setattr(
        AiStudioClient,
        "generate_image",
        lambda self, prompt, **kw: AiStudioClient.ImageResult(
            status=Status.SUCCEEDED, image_bytes=png_bytes, model_id="mock-img"
        ),
    )
    good = asyncio.run(media.create_image(ToolContext(), prompt="a mountain"))
    assert good.ok is True
    written = Path(good.output["path"])
    assert written.read_bytes() == png_bytes


def test_egress_declares_loopback_destination():
    from jarvis.security.egress import EgressFirewall, LOOPBACK

    loopback_v4 = ".".join(("127", "0", "0", "1"))
    verdict = EgressFirewall().check(f"http://{loopback_v4}:1234/v1/models", privacy_mode=True)
    assert verdict.allowed is True
    assert verdict.kind == LOOPBACK


def test_stt_advantage_wake_alias_and_what_is_time_now(isolated_profile):
    """Live voice regression: 'Advantage, what is time now?' must route to get_time."""
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    for phrase in (
        "Advantage, what is time now?",
        "Vantage, what is time now?",
        "Hey Advantage, time now",
    ):
        plan = core.planner.parse(phrase)
        assert plan.actions, f"no action for {phrase!r}"
        assert plan.actions[0].tool == "get_time", f"wrong tool for {phrase!r}: {plan.actions[0].tool}"
