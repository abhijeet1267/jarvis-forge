"""Regression tests from the Vantage 0.3.0 engineering audit & Apple compliance hardening.

Pins five release/audit invariants so they cannot regress:
1. Swift WakeWordService.swift and Python Settings.wake_words stay in exact parity.
2. build_app.py and scripts/build_native_bundle.py enforce Apple-compliant numeric
   CFBundleVersion (1-3 period-separated integers; never a Git SHA or letters).
3. build_app._write_build_provenance emits both BUILD_PROVENANCE.txt and
   BUILD_PROVENANCE.json with real git revision, version, build, bundle_id, and
   lockfile SHA-256.
4. RELEASE_MANIFEST.json never ships with git_commit == 'PLACEHOLDER' or non-numeric build.
5. Live ToolRegistry has zero duplicate names, zero missing descriptions, and zero
   missing schemas.
"""

from __future__ import annotations

import json
import plistlib
import re
from pathlib import Path

import pytest

import build_app
from jarvis.config import Settings
from jarvis.core.orchestrator import JarvisCore
from scripts import build_native_bundle

REPO = Path(__file__).resolve().parents[1]
APPLE_CFBUNDLE_RE = re.compile(r"^\d+(?:\.\d+){0,2}$")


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


@pytest.mark.parametrize(
    "bad_value",
    [
        "",
        "   ",
        "2233ef0",
        "8528c87",
        "3a",
        "v3",
        "0.3.0-rc1",
        "1-2",
        "1_2",
        "1.2.3.4",
        ".3",
        "3.",
    ],
)
def test_apple_cfbundleversion_validator_rejects_invalid_values(bad_value: str) -> None:
    with pytest.raises(ValueError):
        build_native_bundle.validate_bundle_version(bad_value)
    with pytest.raises(ValueError):
        build_app._validate_apple_bundle_version(bad_value)


@pytest.mark.parametrize("good_value", ["1", "3", "3.0", "3.0.1"])
def test_apple_cfbundleversion_validator_accepts_numeric_values(good_value: str) -> None:
    assert build_native_bundle.validate_bundle_version(good_value) == good_value
    assert build_app._validate_apple_bundle_version(good_value) == good_value


def test_build_app_version_matches_single_source_of_truth() -> None:
    version_txt = (REPO / "macos" / "Vantage" / "VERSION").read_text(encoding="utf-8").strip()
    manifest = json.loads((REPO / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    expected_build = str(manifest["build"])
    assert APPLE_CFBUNDLE_RE.match(expected_build), f"Non-compliant build in manifest: {expected_build!r}"

    plist = build_app.build_info_plist()
    assert plist["CFBundleShortVersionString"] == version_txt
    assert plist["CFBundleVersion"] == expected_build
    assert APPLE_CFBUNDLE_RE.match(str(plist["CFBundleVersion"]))

    # Source Info.plist template must also be Apple-compliant and synced
    src_plist = plistlib.loads((REPO / "macos" / "Vantage" / "Resources" / "Info.plist").read_bytes())
    assert src_plist["CFBundleShortVersionString"] == version_txt
    assert src_plist["CFBundleVersion"] == expected_build
    assert APPLE_CFBUNDLE_RE.match(str(src_plist["CFBundleVersion"]))

    # Native bundle build_number() must agree
    assert build_native_bundle.build_number() == expected_build
    assert manifest["git_commit"] != "PLACEHOLDER"
    assert len(manifest["git_commit"]) >= 7


def test_native_bundle_plist_and_dual_provenance_when_present() -> None:
    app = REPO / "macos" / "Vantage" / "Vantage.app"
    if not app.is_dir():
        pytest.skip("native bundle not present")
    version_txt = (REPO / "macos" / "Vantage" / "VERSION").read_text(encoding="utf-8").strip()
    manifest = json.loads((REPO / "RELEASE_MANIFEST.json").read_text(encoding="utf-8"))
    expected_build = str(manifest["build"])

    plist = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert plist["CFBundleShortVersionString"] == version_txt
    assert plist["CFBundleVersion"] == expected_build
    assert APPLE_CFBUNDLE_RE.match(str(plist["CFBundleVersion"]))

    res = app / "Contents" / "Resources"
    txt = (res / "BUILD_PROVENANCE.txt").read_text(encoding="utf-8")
    js = json.loads((res / "BUILD_PROVENANCE.json").read_text(encoding="utf-8"))
    assert f"version={version_txt}" in txt
    assert f"build={expected_build}" in txt
    assert js["version"] == version_txt
    assert js["build"] == expected_build
    assert f"revision={js['revision']}" in txt
    assert js["lockfile_sha256"] and js["lockfile_sha256"] != "missing"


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
