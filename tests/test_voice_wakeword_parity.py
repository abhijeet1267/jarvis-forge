"""Wake-word parity regression tests across Python Settings, TextWakeWordDetector,
RulePlanner, and native macOS WakeWordService.swift."""

from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.config import Settings
from jarvis.core.planner import RulePlanner
from jarvis.tools import build_default_registry
from jarvis.voice.wakeword import TextWakeWordDetector


@pytest.mark.parametrize(
    "transcript,expected_cmd",
    [
        ("advantage open safari", "open safari"),
        ("hey advantage open safari", "open safari"),
        ("ok advantage check storage", "check storage"),
        ("okay advantage what time is it", "what time is it"),
        ("hey vantage open safari", "open safari"),
        ("hey jarvis check storage", "check storage"),
    ],
)
def test_python_wakeword_detector_matches_all_advantage_and_existing_aliases(
    transcript: str, expected_cmd: str
):
    detector = TextWakeWordDetector(Settings())
    match = detector.detect(transcript)
    assert match.detected is True
    assert match.command.lower() == expected_cmd


@pytest.mark.parametrize(
    "phrase",
    [
        "advantage check storage",
        "hey advantage check storage",
        "ok advantage check storage",
        "okay advantage check storage",
        "hey vantage check storage",
        "hey jarvis check storage",
    ],
)
def test_rule_planner_strips_all_wake_aliases_cleanly(phrase: str):
    planner = RulePlanner(build_default_registry())
    plan = planner.parse(phrase)
    assert plan.actions and plan.actions[0].tool == "check_storage"


def test_swift_wakeword_service_contains_aligned_phrases_and_word_boundary_guard():
    swift_path = Path("macos/Vantage/Sources/Services/WakeWordService.swift")
    src = swift_path.read_text(encoding="utf-8")
    for expected in (
        '"okay advantage"',
        '"hey advantage"',
        '"ok advantage"',
        '"advantage"',
        '"hey vantage"',
        '"hey jarvis"',
        '"advantage stop"',
        "wordBoundaryRange",
        "shouldTriggerWake",
    ):
        assert expected in src, f"Expected {expected} in WakeWordService.swift"
