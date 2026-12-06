"""Milestone M2 tests: Full-Duplex Streaming Voice, SentenceChunker, and Barge-In."""

from __future__ import annotations

import asyncio
import math
import struct
from typing import Any, AsyncIterator, Dict, List, Tuple

import pytest
from fastapi.testclient import TestClient

from jarvis.api.app import app
from jarvis.security.auth import TOKEN_HEADER, get_token_store
from jarvis.voice.duplex import (
    DuplexVoiceSession,
    SentenceChunker,
    clean_for_speech,
    describe_duplex,
    detect_speech_activity,
)
from jarvis.voice.tts import TTSBackend, TTSResult


def test_sentence_chunker_preserves_abbreviations_decimals_and_strips_markdown():
    chunker = SentenceChunker(min_chars=10, max_chars=120)
    deltas = [
        "Dr. Smith checked ",
        "**v0.2.0** at 3.14 seconds. ",
        "See [the report](https://example.com) for details! ",
        "Final trailing clause",
    ]
    emitted: List[str] = []
    for d in deltas:
        emitted.extend(chunker.feed(d))
    emitted.extend(chunker.flush())

    assert emitted == [
        "Dr. Smith checked v0.2.0 at 3.14 seconds.",
        "See the report for details!",
        "Final trailing clause",
    ]
    assert clean_for_speech("### **Title** with `code`") == "Title with code"


class _PipelinedTTS(TTSBackend):
    """Test TTS backend that records timing and honors real async stop() barge-in."""

    name = "test_pipelined"

    def __init__(self, *, speak_delay: float = 0.05) -> None:
        super().__init__()
        self.speak_delay = speak_delay
        self.spoken: List[str] = []
        self.started_event = asyncio.Event()
        self._stop_event = asyncio.Event()

    def available(self) -> bool:
        return True

    async def synthesize(self, text: str, destination=None) -> TTSResult:
        return TTSResult(True, self.name, text)

    async def speak(self, text: str, destination=None) -> TTSResult:
        self._stop_event.clear()
        self.started_event.set()
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=self.speak_delay)
            return TTSResult(True, self.name, text, played=True, interrupted=True, duration_ms=5)
        except asyncio.TimeoutError:
            self.spoken.append(text)
            return TTSResult(
                True,
                self.name,
                text,
                played=True,
                interrupted=False,
                duration_ms=int(self.speak_delay * 1000),
            )

    async def stop(self) -> None:
        self._stop_event.set()


@pytest.mark.asyncio
async def test_duplex_voice_overlaps_tts_with_streaming_llm_tokens():
    tts = _PipelinedTTS(speak_delay=0.02)
    duplex = DuplexVoiceSession(tts, min_sentence_chars=8)
    first_sentence_spoken_before_stream_end = False

    async def fake_stream() -> AsyncIterator[Tuple[str, Dict[str, Any]]]:
        nonlocal first_sentence_spoken_before_stream_end
        yield ("delta", {"text": "First sentence is ready now. "})
        await asyncio.sleep(0.05)
        first_sentence_spoken_before_stream_end = len(tts.spoken) >= 1
        yield ("delta", {"text": "Second sentence arrives later."})
        yield ("final", {"reply": "First sentence is ready now. Second sentence arrives later."})

    events = [ev async for ev in duplex.stream_events(fake_stream(), speak=True)]
    names = [name for name, _ in events]

    assert first_sentence_spoken_before_stream_end is True
    assert tts.spoken == [
        "First sentence is ready now.",
        "Second sentence arrives later.",
    ]
    assert "tts_start" in names and "tts_done" in names and names[-1] == "done"
    metrics = events[-1][1]["duplex_metrics"]
    assert metrics["sentences_spoken"] == 2
    assert metrics["sentences_dropped"] == 0
    assert metrics["interrupted"] is False
    assert metrics["time_to_first_token_ms"] is not None
    assert metrics["time_to_first_audio_ms"] is not None


@pytest.mark.asyncio
async def test_duplex_voice_barge_in_cancels_tts_and_drops_remaining_sentences():
    tts = _PipelinedTTS(speak_delay=2.0)
    duplex = DuplexVoiceSession(tts, min_sentence_chars=8)

    async def slow_stream() -> AsyncIterator[Tuple[str, Dict[str, Any]]]:
        yield ("delta", {"text": "This first sentence is long enough to start speaking. "})
        yield ("delta", {"text": "This second sentence should be dropped on barge-in. "})
        await asyncio.sleep(1.0)
        yield ("delta", {"text": "This third sentence should never be spoken."})
        yield ("final", {"reply": "done"})

    collected: List[Tuple[str, Dict[str, Any]]] = []

    async def _consume():
        async for ev in duplex.stream_events(slow_stream(), speak=True):
            collected.append(ev)

    task = asyncio.create_task(_consume())
    await asyncio.wait_for(tts.started_event.wait(), timeout=1.0)
    interrupted = await duplex.barge_in()
    assert interrupted is True
    await asyncio.wait_for(task, timeout=1.0)

    names = [name for name, _ in collected]
    assert "interrupted" in names
    assert names[-1] == "done"
    metrics = collected[-1][1]["duplex_metrics"]
    assert metrics["interrupted"] is True
    assert metrics["sentences_spoken"] == 0
    assert metrics["sentences_dropped"] >= 1
    assert metrics["barge_in_latency_ms"] is not None
    assert metrics["barge_in_latency_ms"] < 500


def test_pcm16_vad_distinguishes_silence_from_speech_band_signal():
    silence = struct.pack("<320h", *([0] * 320))
    res_silent = detect_speech_activity(silence)
    assert res_silent["speech"] is False
    assert res_silent["rms"] == 0.0

    samples = [int(12000 * math.sin(2 * math.pi * 400 * i / 16000)) for i in range(320)]
    tone = struct.pack("<320h", *samples)
    res_speech = detect_speech_activity(tone)
    assert res_speech["speech"] is True
    assert res_speech["rms"] > 0.2
    assert describe_duplex()["barge_in"] is True


def test_voice_duplex_stream_and_interrupt_api_routes():
    token = get_token_store().token()
    headers = {TOKEN_HEADER: token}
    client = TestClient(app, base_url="http://localhost")

    r_stream = client.post(
        "/voice/duplex/stream",
        json={"text": "what time is it", "speak": False},
        headers=headers,
    )
    assert r_stream.status_code == 200
    assert "event: done" in r_stream.text
    assert "duplex_metrics" in r_stream.text

    r_int = client.post("/voice/interrupt", headers=headers)
    assert r_int.status_code == 200
    assert r_int.json()["interrupted"] is True
