"""The one authoritative bundle-resolution contract (C8-31).

Campaign 7 found two `Vantage.app` trees with different revisions, and the
"fix" was to copy one onto the other. This module pins the resolver that
replaces that: one order, used by every package test and (via the env var) the
release scripts, so no consumer faces two disagreeing bundles.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from jarvis.release_bundle import FROZEN_ENV, resolve_bundle, require_bundle


def _fake_bundle(root: Path) -> Path:
    app = root / "Vantage.app"
    (app / "Contents" / "Resources").mkdir(parents=True)
    return app


def test_frozen_env_wins(tmp_path, monkeypatch):
    """An explicit frozen candidate always wins over the build directories."""
    frozen = _fake_bundle(tmp_path / "frozen")
    built = tmp_path / "repo" / "macos" / "Vantage" / "Vantage.app"
    (built / "Contents").mkdir(parents=True)
    monkeypatch.setenv(FROZEN_ENV, str(frozen))
    resolved = resolve_bundle(tmp_path / "repo")
    assert resolved == frozen


def test_built_location_precedes_root(tmp_path, monkeypatch):
    """macos/Vantage/Vantage.app (the build output) beats the historical root."""
    monkeypatch.delenv(FROZEN_ENV, raising=False)
    repo = tmp_path / "repo"
    built = repo / "macos" / "Vantage" / "Vantage.app"
    (built / "Contents").mkdir(parents=True)
    root = repo / "Vantage.app"
    (root / "Contents").mkdir(parents=True)
    assert resolve_bundle(repo) == built


def test_root_is_the_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv(FROZEN_ENV, raising=False)
    repo = tmp_path / "repo"
    root = repo / "Vantage.app"
    (root / "Contents").mkdir(parents=True)
    assert resolve_bundle(repo) == root


def test_none_when_absent(tmp_path, monkeypatch):
    monkeypatch.delenv(FROZEN_ENV, raising=False)
    assert resolve_bundle(tmp_path) is None
    with pytest.raises(FileNotFoundError):
        require_bundle(tmp_path)


def test_a_frozen_path_that_does_not_exist_is_ignored(tmp_path, monkeypatch):
    """A stale VANTAGE_FROZEN_BUNDLE must fall through, not fail the resolver."""
    monkeypatch.setenv(FROZEN_ENV, str(tmp_path / "nope.app"))
    repo = tmp_path / "repo"
    built = repo / "macos" / "Vantage" / "Vantage.app"
    (built / "Contents").mkdir(parents=True)
    assert resolve_bundle(repo) == built
