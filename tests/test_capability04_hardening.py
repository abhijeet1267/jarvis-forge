"""Focused regression tests for Capability 04 deep-fixing & optimization pass."""

from __future__ import annotations

import asyncio
import sys
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from jarvis.core.models import MemoryScope, utcnow
from jarvis.db.database import get_db
from jarvis.home.gateway import HomeAssistantTransport
from jarvis.memory.reconcile import MemoryReconciler
from jarvis.memory.store import MemoryStore
from jarvis.security.credential_store import CredentialStore, CredentialUnavailable
from jarvis.voice.stt import MacOSSpeechSTT, WhisperCppSTT


def test_credential_store_times_out_cleanly_without_hanging(tmp_path: Path):
    """F-01: A wedged macOS `security` CLI raises CredentialUnavailable instead of hanging."""
    slow_cli = tmp_path / "slow_security.sh"
    slow_cli.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    slow_cli.chmod(0o755)

    store = CredentialStore(tmp_path, prefix="test-timeout", use_cli=str(slow_cli))
    store.KEYCHAIN_TIMEOUT_SECONDS = 0.2

    with pytest.raises(CredentialUnavailable, match="timed out"):
        store.add_connection(
            connection_id="c1",
            service="ai_studio",
            endpoint="https://example.local",
            secret="super-secret-value-123",
        )


def test_whisper_cpp_stt_times_out_and_reaps_child(tmp_path: Path):
    """F-02: Hanging whisper.cpp subprocess is killed cleanly on timeout."""
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"RIFF....WAVE")

    backend = WhisperCppSTT()
    backend._binary = sys.executable
    backend.TRANSCRIBE_TIMEOUT_SECONDS = 0.2

    # Make the subprocess sleep longer than timeout by patching create_subprocess_exec
    real_exec = asyncio.create_subprocess_exec

    async def _slow_exec(*_args, **kwargs):
        return await real_exec(sys.executable, "-c", "import time; time.sleep(5)", **kwargs)

    async def _run():
        with patch("asyncio.create_subprocess_exec", side_effect=_slow_exec):
            return await backend.transcribe(audio)

    result = asyncio.run(_run())
    assert result.ok is False
    assert "timed out" in result.error.lower()


def test_macos_speech_stt_times_out_and_reaps_child(tmp_path: Path):
    """F-02: Hanging macOS speech helper subprocess is killed cleanly on timeout."""
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"RIFF....WAVE")

    backend = MacOSSpeechSTT()
    backend._binary = Path(sys.executable)
    backend.TRANSCRIBE_TIMEOUT_SECONDS = 0.2

    real_exec = asyncio.create_subprocess_exec

    async def _slow_exec(*_args, **kwargs):
        return await real_exec(sys.executable, "-c", "import time; time.sleep(5)", **kwargs)

    async def _run():
        with patch.object(backend, "_ensure_binary", return_value=Path(sys.executable)):
            with patch("asyncio.create_subprocess_exec", side_effect=_slow_exec):
                return await backend.transcribe(audio)

    result = asyncio.run(_run())
    assert result.ok is False
    assert "timed out" in result.error.lower()


def test_memory_store_indexes_and_batched_prune_expired():
    """F-03: Required indexes exist and batched prune_expired respects pinned & active rows."""
    store = MemoryStore()
    db = get_db()
    idx_names = {
        r["name"]
        for r in db.query(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='memories'"
        )
    }
    assert "idx_memories_created" in idx_names
    assert "idx_memories_supersedes" in idx_names
    assert "idx_memories_expires" in idx_names

    now = utcnow()
    past = now - timedelta(hours=2)
    future = now + timedelta(hours=2)

    exp1 = store.remember("expired temp note 1", scope=MemoryScope.SESSION, expires_at=past, index=False)
    exp2 = store.remember("expired temp note 2", scope=MemoryScope.TELEMETRY, expires_at=past, index=False)
    pinned_exp = store.remember(
        "pinned expired note", scope=MemoryScope.SESSION, expires_at=past, pinned=True, index=False
    )
    live = store.remember("live future note", scope=MemoryScope.SESSION, expires_at=future, index=False)

    removed = store.prune_expired(now=now)
    assert removed >= 2
    assert store.get(exp1.id, include_inactive=True) is None
    assert store.get(exp2.id, include_inactive=True) is None
    assert store.get(pinned_exp.id) is not None
    assert store.get(live.id) is not None


def test_memory_reconciler_memoizes_git_and_file_probes_per_pass():
    """F-04: MemoryReconciler probes git branch once and each unique file path once per pass."""
    store = MemoryStore()
    store.remember("Working on branch feature/alpha for release", scope=MemoryScope.PROJECT, index=False)
    store.remember("Deployed on branch feature/beta yesterday", scope=MemoryScope.PROJECT, index=False)
    store.remember("Created report at /tmp/vantage-memo-report.txt", scope=MemoryScope.SESSION, index=False)
    store.remember("Saved copy at /tmp/vantage-memo-report.txt", scope=MemoryScope.SESSION, index=False)

    git_calls = 0
    file_calls: list[str] = []

    def _probe_git(repo: str) -> str:
        nonlocal git_calls
        git_calls += 1
        return "main"

    def _probe_file(path: str) -> bool:
        file_calls.append(path)
        return False

    reconciler = MemoryReconciler(
        store=store, probe_file=_probe_file, probe_git_branch=_probe_git
    )
    report = reconciler.reconcile(repo_path="/tmp/fake-repo", apply=False)

    assert git_calls == 1
    assert file_calls.count("/tmp/vantage-memo-report.txt") == 1
    assert len(report.contradictions) >= 4


def test_home_assistant_transport_reuses_single_httpx_client():
    """F-05: HomeAssistantTransport opens one httpx.Client per send() for POST + GET."""
    post_resp = MagicMock(status_code=200)
    get_resp = MagicMock(status_code=200)
    get_resp.json.return_value = {"state": "on"}

    fake_client = MagicMock()
    fake_client.post.return_value = post_resp
    fake_client.get.return_value = get_resp

    cm = MagicMock()
    cm.__enter__.return_value = fake_client
    cm.__exit__.return_value = False

    transport = HomeAssistantTransport("http://ha.local:8123", "tok-123")
    with patch("httpx.Client", return_value=cm) as client_cls:
        res = transport.send("jarvis/home/study/desk_lamp/set", {"state": "on"})

    assert client_cls.call_count == 1
    assert res.delivered is True
    assert res.verified is True
