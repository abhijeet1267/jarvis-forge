"""Regression tests from the Vantage 0.3.0 engineering audit.

Pins four audit invariants so they cannot regress:
1. Swift WakeWordService.swift and Python Settings.wake_words stay in exact parity.
2. build_app.py reads version/build from VERSION + RELEASE_MANIFEST.json (never stale 0.2.0).
3. build_app._write_build_provenance emits both BUILD_PROVENANCE.txt and BUILD_PROVENANCE.json
   with real git revision, version, bundle_id, and lockfile SHA-256.
4. RELEASE_MANIFEST.json never ships with git_commit == 'PLACEHOLDER'.
5. Live ToolRegistry has zero duplicate names, zero missing descriptions, and zero missing schemas.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import build_app
from jarvis.config import Settings
from jarvis.core.orchestrator import JarvisCore

REPO = Path(__file__).resolve().parents[1]


def test_swift_and_python_wake_word_exact_parity() -> None:
    swift_path = REPO / "macos" / "Vantage" / "Sources" / "Services" / "WakeWordService.swift"
    text = swift_path.read_text(encoding="utf-8")
    match = re.search(r"static let wakePhrases:\s*\[String\]\s*=\s*\[(.*?)\]", text, re.S)
    assert match is not None, "Could not locate wakePhrases array in WakeWordService.swift"
    swift_phrases = re.findall(r'"([^"]+)"', match.group(1))
    py_phrases = Settings.model_fields["wake_words"].default_factory()
    assert swift_phrases == py_phrases, (
        f"Swift/Python wake-word drift detected:\n"
        f"  Swift-only:  {sorted(set(swift_phrases) - set(py_phrases))}\n"
        f"  Python-only: {sorted(set(py_phrases) - set(swift_phrases))}"
    )


def test_build_app_version_matches_single_source_of_truth() -> None:
    version_txt = (REPO / "macos" / "Vantage" / "VERSION").read_text(encoding="utf-8").strip()
    plist = build_app.build_info_plist()
    assert plist["CFBundleShortVersionString"] == version_txt
    manifest = json.loads((REPO / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    assert plist["CFBundleVersion"] == str(manifest["build"])
    assert manifest["git_commit"] != "PLACEHOLDER"
    assert len(manifest["git_commit"]) >= 7


def test_build_app_emits_sealed_provenance_files(tmp_path: Path) -> None:
    payload = build_app._write_build_provenance(tmp_path, Path("/usr/bin/python3"))
    txt = (tmp_path / "BUILD_PROVENANCE.txt").read_text(encoding="utf-8")
    js = json.loads((tmp_path / "BUILD_PROVENANCE.json").read_text(encoding="utf-8"))
    version_txt = (REPO / "macos" / "Vantage" / "VERSION").read_text(encoding="utf-8").strip()
    assert f"version={version_txt}" in txt
    assert "revision=" in txt
    assert js["version"] == version_txt
    assert js["bundle_id"] == build_app.BUNDLE_ID
    assert js["schema"] == "vantage-build-provenance/1"
    assert js["lockfile_sha256"] and js["lockfile_sha256"] != "missing"
    assert payload["git_commit"] == js["git_commit"]


def test_tool_registry_completeness_invariants() -> None:
    core = JarvisCore()
    tools = list(core.tools.all())
    assert len(tools) >= 220
    names = [t.name for t in tools]
    assert len(names) == len(set(names)), "Duplicate tool name registered"
    for tool in tools:
        assert str(getattr(tool, "description", "") or "").strip(), f"Tool {tool.name} missing description"
        assert getattr(tool, "parameters", None) is not None, f"Tool {tool.name} missing parameter schema"
