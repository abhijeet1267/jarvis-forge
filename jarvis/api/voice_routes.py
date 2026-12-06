"""Routes for the voice pipeline (status, text command, TTS, STT, interrupt, reset).

Extracted from ``jarvis/api/app.py`` (Phase 4 modularization). Every route is
protected via ``require_auth`` injected by ``app.py``, and ``get_voice_fn`` is
passed as a lazy resolver so there are no circular imports.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable, Dict

from fastapi import APIRouter, Depends, File, UploadFile

from .schemas import VoiceTextBody


def build_router(get_voice_fn: Callable[[], Any], require_auth) -> APIRouter:
    router = APIRouter(prefix="/voice", tags=["voice"],
                       dependencies=[Depends(require_auth)])

    @router.get("/status")
    async def voice_status() -> Dict[str, Any]:
        """Report every voice subsystem and whether it can actually run here."""
        return await asyncio.to_thread(get_voice_fn().status)

    @router.post("/command")
    async def voice_command(body: VoiceTextBody) -> Dict[str, Any]:
        """Run text through the *voice* pipeline: wake word, follow-ups, optional TTS."""
        session = get_voice_fn()
        previous = session.settings.require_wake_word
        if body.require_wake is not None:
            session.settings.require_wake_word = body.require_wake
        try:
            turn = await session.process_text(body.text, speak=body.speak)
        finally:
            session.settings.require_wake_word = previous
        return turn.as_dict()

    @router.post("/speak")
    async def voice_speak(body: VoiceTextBody) -> Dict[str, Any]:
        """Synthesise text to speech and report where the audio landed."""
        session = get_voice_fn()
        result = await session.speak(body.text)
        backend = session.tts
        real = bool(getattr(backend, "real", True))
        return {
            "ok": result.ok,
            "can_speak": real,
            "backend": result.backend,
            "played": result.played,
            "audio_path": str(result.audio_path) if result.audio_path else None,
            "error": result.error,
            "duration_ms": result.duration_ms,
            "reason": "" if real else "this backend records text and plays nothing",
        }

    @router.post("/transcribe")
    async def voice_transcribe(file: UploadFile = File(...)) -> Dict[str, Any]:
        """Transcribe an uploaded audio file."""
        session = get_voice_fn()
        suffix = Path(file.filename or "clip.wav").suffix or ".wav"
        target = session.settings.voice_path / "captures" / f"upload_{int(asyncio.get_event_loop().time() * 1000)}{suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(await file.read())

        result = await session.stt.transcribe(target)
        if getattr(session.stt, "real", True) is False:
            from ..voice.stt import ears_advice

            result = type(result)(
                False, result.backend, confidence=0.0, error=ears_advice(),
                meta={"can_listen": False, "saved": str(target)})
        return {
            "ok": result.ok,
            "backend": result.backend,
            "text": result.text,
            "confidence": result.confidence,
            "error": result.error,
            "duration_ms": result.duration_ms,
            "state": getattr(session.stt, "state", "untested"),
            "can_listen": getattr(session.stt, "state", "untested") == "proven",
        }

    @router.post("/duplex/stream")
    async def voice_duplex_stream(body: VoiceTextBody):
        """Full-duplex streaming voice turn: incremental token SSE + pipelined sentence TTS."""
        import json as _json
        from fastapi.responses import StreamingResponse
        from ..core.models import CommandRequest
        from ..voice.duplex import DuplexVoiceSession

        session = get_voice_fn()
        duplex = getattr(session, "_duplex", None)
        if duplex is None:
            duplex = DuplexVoiceSession(session.tts)
            session._duplex = duplex

        req = CommandRequest(text=body.text, source="voice")

        async def _sse():
            def _frame(event: str, payload: Dict[str, Any]) -> str:
                return f"event: {event}\ndata: {_json.dumps(payload, default=str)}\n\n"

            async for ev, payload in duplex.stream_events(
                session.core.handle_stream(req),
                speak=bool(body.speak),
            ):
                yield _frame(ev, payload)

        return StreamingResponse(
            _sse(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/interrupt")
    async def voice_interrupt() -> Dict[str, Any]:
        """Stop the current utterance (barge-in) across classic and full-duplex voice."""
        session = get_voice_fn()
        duplex = getattr(session, "_duplex", None)
        duplex_interrupted = False
        if duplex is not None:
            duplex_interrupted = await duplex.barge_in()
        await session.stop_speaking()
        return {"ok": True, "interrupted": True, "duplex_interrupted": duplex_interrupted}

    @router.post("/reset")
    async def voice_reset() -> Dict[str, Any]:
        """Clear conversational state."""
        get_voice_fn().reset()
        return {"ok": True}

    return router
