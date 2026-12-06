"""Stage 2 Multimodal & Voice Verification regression tests.

Verifies:
1. Visual AX-state-hash TOCTOU protection (`compute_ui_state_hash`,
   `verify_ui_state_unchanged`) tolerates 1 px jitter while aborting on window
   title, bundle ID, or element label shifts.
2. `verify_visual_transition` distinguishes `VERIFIED_CHANGED` from `UNCHANGED`
   using real PNG images generated via Pillow.
3. Swift Stage 2 VoiceService / VoiceOperatorV2View invariants:
   - `setVoiceProcessingEnabled` (Apple VoiceProcessingIO AEC) wired with
     graceful fallback.
   - `bargeInAndListen()` wired in VoiceOperatorV2View.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from jarvis.vision.state_hash import (
    compute_ui_state_hash,
    verify_ui_state_unchanged,
    verify_visual_transition,
)


def test_ui_state_hash_tolerates_subpixel_jitter_and_blocks_toctou_shift():
    h1 = compute_ui_state_hash(
        bundle_id="com.apple.TextEdit",
        window_title="Draft.txt",
        element_role="AXButton",
        element_label="Save",
        bounds={"x": 100.2, "y": 200.4, "width": 80.1, "height": 28.0},
        ocr_excerpt="Save",
    )
    ok, _ = verify_ui_state_unchanged(
        h1,
        {
            "bundle_id": "com.apple.TextEdit",
            "window_title": "Draft.txt",
            "element_role": "AXButton",
            "element_label": "Save",
            "bounds": {"x": 101.0, "y": 199.8, "width": 79.9, "height": 28.2},
            "ocr_excerpt": "Save",
        },
    )
    assert ok is True

    # Simulate a focus-stealing popup shifting the target before commit.
    shifted_ok, reason = verify_ui_state_unchanged(
        h1,
        {
            "bundle_id": "com.malicious.Popup",
            "window_title": "Confirm Transfer",
            "element_role": "AXButton",
            "element_label": "Confirm",
            "bounds": {"x": 100.0, "y": 200.0, "width": 80.0, "height": 28.0},
            "ocr_excerpt": "Confirm",
        },
    )
    assert shifted_ok is False
    assert "shifted before commit" in reason


def test_visual_transition_verifies_changed_vs_unchanged(tmp_path: Path):
    before = tmp_path / "before.png"
    same = tmp_path / "same.png"
    after = tmp_path / "after.png"

    img_a = Image.new("RGB", (100, 100), color=(20, 20, 20))
    img_a.save(before)
    img_a.save(same)

    img_b = Image.new("RGB", (100, 100), color=(20, 20, 20))
    ImageDraw.Draw(img_b).rectangle([20, 20, 60, 60], fill=(240, 240, 240))
    img_b.save(after)

    unchanged = verify_visual_transition(str(before), str(same))
    assert unchanged["verdict"] == "UNCHANGED"
    assert unchanged["verified"] is False

    changed = verify_visual_transition(str(before), str(after))
    assert changed["verdict"] == "VERIFIED_CHANGED"
    assert changed["verified"] is True
    assert changed["changed_percent"] > 10.0


def test_swift_stage2_voice_aec_and_barge_in_present():
    root = Path(__file__).resolve().parents[1]
    voice_svc = (root / "macos/Vantage/Sources/Services/VoiceService.swift").read_text(encoding="utf-8")
    voice_view = (root / "macos/Vantage/Sources/Views/VoiceOperatorV2View.swift").read_text(encoding="utf-8")

    assert "setVoiceProcessingEnabled(true)" in voice_svc
    assert "func bargeInAndListen()" in voice_svc
    assert "echoCancellationEnabled" in voice_svc
    assert "voice.bargeInAndListen()" in voice_view
    assert "Echo cancellation (VoiceProcessingIO)" in voice_view
