"""Full-duplex streaming voice pipeline: incremental sentence TTS & barge-in (Milestone M2).

Bridges incremental LLM token streams (e.g. Claude via 9Router SSE or any
streaming provider) directly into a low-latency sentence-chunked TTS playback
queue with real mid-utterance barge-in cancellation.

Design invariants:
* **True streaming overlap**: speech begins as soon as the first complete
  spoken sentence arrives from the LLM stream — never waiting for the full
  completion to finish.
* **Immediate barge-in**: calling :meth:`DuplexVoiceSession.barge_in` sets a
  cancellation event, drains queued sentences, cancels the in-flight LLM stream
  task, and terminates active TTS playback (``say`` / ``afplay``) immediately.
* **No fabricated telemetry**: every timing field (``time_to_first_token_ms``,
  ``time_to_first_sentence_ms``, ``time_to_first_audio_ms``,
  ``barge_in_latency_ms``) is measured with ``time.perf_counter()``.
* **Policy boundary unchanged**: streaming turns still run through
  ``JarvisCore.handle_stream()``, so deterministic commands and confirmation
  gates behave identically.
"""

from __future__ import annotations

import asyncio
import math
import re
import struct
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple

from .tts import TTSBackend, TTSResult

#: Common abbreviations whose trailing period does NOT terminate a spoken sentence.
_ABBREVIATIONS = frozenset({
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc",
    "eg", "ie", "e.g", "i.e", "approx", "min", "max", "sec", "no", "fig",
})

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_MD_CODE_RE = re.compile(r"`([^`]+)`")
_MD_EMPH_RE = re.compile(r"(\*\*|__|\*|_)")
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+", re.M)
_WS_RE = re.compile(r"\s+")


def clean_for_speech(text: str) -> str:
    """Strip Markdown syntax so TTS speaks natural prose instead of punctuation."""
    s = _MD_LINK_RE.sub(r"\1", text or "")
    s = _MD_CODE_RE.sub(r"\1", s)
    s = _MD_HEADING_RE.sub("", s)
    s = _MD_EMPH_RE.sub("", s)
    return _WS_RE.sub(" ", s).strip()


class SentenceChunker:
    """Incrementally splits streaming token deltas into speakable sentences.

    Preserves abbreviations (``Dr.``, ``e.g.``), version numbers (``v0.2.0``),
    and decimals (``3.14``), while emitting a soft clause break if a run-on
    sentence exceeds ``max_chars`` so TTS never stalls waiting for a period.
    """

    def __init__(self, *, min_chars: int = 12, max_chars: int = 220) -> None:
        self.min_chars = max(1, int(min_chars))
        self.max_chars = max(self.min_chars + 20, int(max_chars))
        self._buf = ""

    def feed(self, delta: str) -> List[str]:
        if not delta:
            return []
        self._buf += delta
        return self._drain(final=False)

    def flush(self) -> List[str]:
        return self._drain(final=True)

    def reset(self) -> None:
        self._buf = ""

    def _drain(self, *, final: bool) -> List[str]:
        out: List[str] = []
        while self._buf:
            cut = self._find_boundary(self._buf)
            if cut is not None:
                raw = self._buf[:cut]
                self._buf = self._buf[cut:].lstrip()
                spoken = clean_for_speech(raw)
                if spoken:
                    out.append(spoken)
                continue

            # Soft-split long run-on sentences at the last comma/semicolon/space
            # so audio playback starts promptly even on unpunctuated streams.
            if len(self._buf) >= self.max_chars:
                window = self._buf[: self.max_chars]
                soft = max(window.rfind(", "), window.rfind("; "), window.rfind(": "))
                if soft < self.min_chars:
                    soft = window.rfind(" ")
                if soft >= self.min_chars:
                    raw = self._buf[: soft + 1]
                    self._buf = self._buf[soft + 1 :].lstrip()
                    spoken = clean_for_speech(raw)
                    if spoken:
                        out.append(spoken)
                    continue

            if final:
                spoken = clean_for_speech(self._buf)
                self._buf = ""
                if spoken:
                    out.append(spoken)
            break
        return out

    def _find_boundary(self, buf: str) -> Optional[int]:
        """Return index immediately after a safe sentence boundary, or None."""
        n = len(buf)
        for i, ch in enumerate(buf):
            if ch == "\n":
                if i >= self.min_chars:
                    return i + 1
                continue
            if ch not in ".!?":
                continue
            # Require at least one trailing whitespace/newline after punctuation
            # so we never split mid-decimal (3.14), mid-version (0.2.0), or mid-URL.
            if i + 1 >= n:
                return None
            nxt = buf[i + 1]
            if nxt in "\"')]}":
                if i + 2 >= n:
                    return None
                if not buf[i + 2].isspace():
                    continue
                end_idx = i + 2
            elif nxt.isspace():
                end_idx = i + 1
            else:
                continue

            if i < self.min_chars:
                continue

            if ch == ".":
                # Check preceding word for abbreviations or single-letter initials.
                prefix = buf[:i].rstrip()
                word_match = re.search(r"([A-Za-z.]+)$", prefix)
                if word_match:
                    token = word_match.group(1).lower().strip(".")
                    if token in _ABBREVIATIONS or len(token) == 1:
                        continue
            return end_idx
        return None


def detect_speech_activity(
    pcm16_bytes: bytes,
    *,
    rms_threshold: float = 0.025,
    min_zcr: float = 0.01,
    max_zcr: float = 0.35,
) -> Dict[str, Any]:
    """Pure-Python PCM16 energy + zero-crossing VAD for barge-in detection.

    Evaluates a signed 16-bit little-endian mono PCM frame and returns whether
    it contains speech-band energy above ``rms_threshold``.
    """
    sample_count = len(pcm16_bytes) // 2
    if sample_count < 16:
        return {"speech": False, "rms": 0.0, "zcr": 0.0, "samples": sample_count}

    samples = struct.unpack(f"<{sample_count}h", pcm16_bytes[: sample_count * 2])
    sum_sq = 0.0
    crossings = 0
    prev = samples[0]
    for s in samples:
        norm = s / 32768.0
        sum_sq += norm * norm
        if (s >= 0) != (prev >= 0):
            crossings += 1
        prev = s

    rms = math.sqrt(sum_sq / sample_count)
    zcr = crossings / max(1, sample_count - 1)
    speech = (rms >= rms_threshold) and (min_zcr <= zcr <= max_zcr)
    return {
        "speech": speech,
        "rms": round(rms, 5),
        "zcr": round(zcr, 5),
        "samples": sample_count,
    }


@dataclass
class DuplexTurnMetrics:
    """Measured latency and playback counters for one full-duplex voice turn."""

    started_at: float = field(default_factory=time.perf_counter)
    time_to_first_token_ms: Optional[int] = None
    time_to_first_sentence_ms: Optional[int] = None
    time_to_first_audio_ms: Optional[int] = None
    total_ms: int = 0
    sentences_queued: int = 0
    sentences_spoken: int = 0
    sentences_dropped: int = 0
    interrupted: bool = False
    barge_in_latency_ms: Optional[int] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "time_to_first_token_ms": self.time_to_first_token_ms,
            "time_to_first_sentence_ms": self.time_to_first_sentence_ms,
            "time_to_first_audio_ms": self.time_to_first_audio_ms,
            "total_ms": self.total_ms,
            "sentences_queued": self.sentences_queued,
            "sentences_spoken": self.sentences_spoken,
            "sentences_dropped": self.sentences_dropped,
            "interrupted": self.interrupted,
            "barge_in_latency_ms": self.barge_in_latency_ms,
        }


class DuplexVoiceSession:
    """Coordinates real streaming token output, pipelined sentence TTS, and barge-in."""

    def __init__(
        self,
        tts: TTSBackend,
        *,
        min_sentence_chars: int = 12,
        max_sentence_chars: int = 220,
    ) -> None:
        self.tts = tts
        self.min_sentence_chars = min_sentence_chars
        self.max_sentence_chars = max_sentence_chars
        self._cancel_event: Optional[asyncio.Event] = None
        self._producer_task: Optional[asyncio.Task] = None
        self._active = False
        self._barge_in_started_at: Optional[float] = None

    @property
    def active(self) -> bool:
        return self._active

    async def barge_in(self) -> bool:
        """Immediately interrupt active speech and cancel any in-flight stream."""
        if not self._active and self._cancel_event is None:
            await self.tts.stop()
            return False
        self._barge_in_started_at = time.perf_counter()
        if self._cancel_event is not None:
            self._cancel_event.set()
        if self._producer_task is not None and not self._producer_task.done():
            self._producer_task.cancel()
        await self.tts.stop()
        return True

    async def stream_events(
        self,
        event_source: AsyncIterator[Tuple[str, Dict[str, Any]]],
        *,
        speak: bool = True,
    ) -> AsyncIterator[Tuple[str, Dict[str, Any]]]:
        """Consume ``(event, payload)`` from ``JarvisCore.handle_stream`` with pipelined TTS.

        Emits structured events:
        * ``token`` / ``status`` / ``action`` — forwarded from the stream source
        * ``sentence`` — emitted when a complete spoken sentence is queued
        * ``tts_start`` / ``tts_done`` — emitted per spoken sentence
        * ``interrupted`` — emitted immediately if ``barge_in()`` fires
        * ``done`` — final authoritative payload + ``duplex_metrics``
        """
        metrics = DuplexTurnMetrics()
        chunker = SentenceChunker(
            min_chars=self.min_sentence_chars,
            max_chars=self.max_sentence_chars,
        )
        cancel_event = asyncio.Event()
        self._cancel_event = cancel_event
        self._barge_in_started_at = None
        self._active = True

        speech_queue: asyncio.Queue[Optional[str]] = asyncio.Queue(maxsize=32)
        ui_events: asyncio.Queue[Optional[Tuple[str, Dict[str, Any]]]] = asyncio.Queue()
        final_payload: Dict[str, Any] = {}
        streamed_deltas = False

        async def _speaker_worker() -> None:
            while True:
                sentence = await speech_queue.get()
                if sentence is None:
                    speech_queue.task_done()
                    break
                if cancel_event.is_set():
                    metrics.sentences_dropped += 1
                    speech_queue.task_done()
                    continue
                if metrics.time_to_first_audio_ms is None:
                    metrics.time_to_first_audio_ms = int(
                        (time.perf_counter() - metrics.started_at) * 1000
                    )
                await ui_events.put(("tts_start", {"sentence": sentence}))
                try:
                    res: TTSResult = await self.tts.speak(sentence)
                except asyncio.CancelledError:
                    metrics.sentences_dropped += 1
                    speech_queue.task_done()
                    raise
                if res.interrupted or cancel_event.is_set():
                    metrics.interrupted = True
                    speech_queue.task_done()
                    break
                metrics.sentences_spoken += 1
                await ui_events.put(
                    (
                        "tts_done",
                        {
                            "sentence": sentence,
                            "ok": res.ok,
                            "played": res.played,
                            "duration_ms": res.duration_ms,
                        },
                    )
                )
                speech_queue.task_done()

            # Drain any sentences still waiting in the queue after interruption.
            while not speech_queue.empty():
                leftover = speech_queue.get_nowait()
                if leftover is not None:
                    metrics.sentences_dropped += 1
                speech_queue.task_done()

        async def _enqueue_sentence(sentence: str) -> None:
            if not sentence:
                return
            if cancel_event.is_set():
                metrics.sentences_dropped += 1
                return
            metrics.sentences_queued += 1
            if metrics.time_to_first_sentence_ms is None:
                metrics.time_to_first_sentence_ms = int(
                    (time.perf_counter() - metrics.started_at) * 1000
                )
            await ui_events.put(("sentence", {"text": sentence, "index": metrics.sentences_queued}))
            if speak:
                await speech_queue.put(sentence)

        async def _producer() -> None:
            nonlocal final_payload, streamed_deltas
            try:
                async for event, payload in event_source:
                    if cancel_event.is_set():
                        metrics.interrupted = True
                        break
                    if event == "delta":
                        streamed_deltas = True
                        piece = str(payload.get("text") or payload.get("delta") or "")
                        if piece:
                            if metrics.time_to_first_token_ms is None:
                                metrics.time_to_first_token_ms = int(
                                    (time.perf_counter() - metrics.started_at) * 1000
                                )
                            await ui_events.put(("token", {"text": piece}))
                            for sentence in chunker.feed(piece):
                                await _enqueue_sentence(sentence)
                    elif event == "final":
                        final_payload = dict(payload)
                        if streamed_deltas:
                            for sentence in chunker.flush():
                                await _enqueue_sentence(sentence)
                        else:
                            # Deterministic tool reply (no deltas): speak the reply directly.
                            reply_text = str(payload.get("reply") or "").strip()
                            for sentence in chunker.feed(reply_text) + chunker.flush():
                                await _enqueue_sentence(sentence)
                    else:
                        await ui_events.put((event, dict(payload)))
            except asyncio.CancelledError:
                metrics.interrupted = True
                raise
            finally:
                if not cancel_event.is_set():
                    for sentence in chunker.flush():
                        await _enqueue_sentence(sentence)
                await speech_queue.put(None)

        speaker_task = asyncio.create_task(_speaker_worker()) if speak else None
        producer_task = asyncio.create_task(_producer())
        self._producer_task = producer_task

        async def _join_and_close() -> None:
            try:
                await producer_task
            except asyncio.CancelledError:
                pass
            if speaker_task is not None:
                try:
                    await speaker_task
                except asyncio.CancelledError:
                    pass
            await ui_events.put(None)

        joiner_task = asyncio.create_task(_join_and_close())

        try:
            while True:
                item = await ui_events.get()
                if item is None:
                    break
                yield item
        finally:
            if not producer_task.done():
                producer_task.cancel()
            if speaker_task is not None and not speaker_task.done():
                speaker_task.cancel()
            if not joiner_task.done():
                joiner_task.cancel()
            await asyncio.gather(
                producer_task,
                *( [speaker_task] if speaker_task is not None else [] ),
                joiner_task,
                return_exceptions=True,
            )
            metrics.total_ms = int((time.perf_counter() - metrics.started_at) * 1000)
            if cancel_event.is_set():
                metrics.interrupted = True
                if self._barge_in_started_at is not None:
                    metrics.barge_in_latency_ms = int(
                        (time.perf_counter() - self._barge_in_started_at) * 1000
                    )
            self._active = False
            self._cancel_event = None
            self._producer_task = None

        if metrics.interrupted:
            yield ("interrupted", {"barge_in_latency_ms": metrics.barge_in_latency_ms})

        done_payload = dict(final_payload)
        done_payload["duplex_metrics"] = metrics.as_dict()
        yield ("done", done_payload)


def describe_duplex() -> Dict[str, Any]:
    """Report full-duplex streaming voice capabilities for /voice/status."""
    return {
        "supported": True,
        "sentence_chunking": True,
        "barge_in": True,
        "vad": "pcm16_energy_zcr",
        "endpoint": "/voice/duplex/stream",
    }


__all__ = [
    "SentenceChunker",
    "DuplexTurnMetrics",
    "DuplexVoiceSession",
    "clean_for_speech",
    "detect_speech_activity",
    "describe_duplex",
]
