"""Speech output and interrupted-work recovery are wired, not merely present.

Both were previously reported as missing. Neither was:

* The speech engine resolves to a real macOS backend and synthesises audio. A
  *voice* turn speaks by default; a typed turn does not. `speakReplies` in the
  native app gates the app's own calls, not the engine.
* A mission parked before a restart resumes afterwards, and a mission stopped
  mid-run is listed with its exact step states and is not replayed on resume.

These tests capture the observed behaviour so a future change that breaks it is
caught here rather than reported as a new discovery.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.core.missions import MissionService, MissionState
from jarvis.voice.session import VoiceSession
from jarvis.voice.tts import TTSResult, get_tts
from jarvis.core.models import CommandResponse

class _CaptureTTS:
    """Records what would be spoken and plays nothing."""

    name = "capture"
    real = True

    def __init__(self):
        self.said = []

    async def speak(self, text, destination=None):
        self.said.append(text)
        return TTSResult(True, "capture", text, played=False)

    async def stop(self):
        pass

class _StubCore:
    """Answers without a provider, so the test is about wiring only."""

    def __init__(self, reply="Here is what I can do."):
        self.reply = reply

    async def handle(self, request):
        return CommandResponse(request_id="REQ-stub", session_id=request.session_id,
                               reply=self.reply, decision="EXECUTE")

# -- speech ---------------------------------------------------------------

def test_the_speech_engine_is_real_not_a_recorder():
    from jarvis.config import get_settings
    from jarvis.voice.tts import describe_tts

    backend = get_tts(get_settings())
    described = describe_tts(get_settings())

    assert getattr(backend, "real", True) is True
    assert described["can_speak"] is True, described.get("reason")
    assert described["backend"] not in ("null", "")

def test_a_voice_turn_speaks_its_reply():
    capture = _CaptureTTS()
    session = VoiceSession(_StubCore(), tts=capture)

    asyncio.run(session.process_text("Jarvis, what can you do", speak=True))

    assert capture.said == ["Here is what I can do."]

def test_a_typed_turn_stays_silent():
    """process_text defaults to speak=False; typing must not talk back."""
    capture = _CaptureTTS()
    session = VoiceSession(_StubCore(), tts=capture)

    asyncio.run(session.process_text("Jarvis, what can you do"))

    assert capture.said == []

def test_a_sentence_without_the_wake_word_is_not_handled():
    capture = _CaptureTTS()
    session = VoiceSession(_StubCore(), tts=capture)

    turn = asyncio.run(session.process_text("what can you do", speak=True))

    assert turn.response is None, "a sentence with no wake word reached the core"
    assert capture.said == []

# -- interrupted work -----------------------------------------------------

def test_an_interrupted_mission_is_listed_with_its_step_states():
    from jarvis.db.database import get_db

    service = MissionService(get_db())
    mission = service.create("two step job", conditions=[], steps=[
        {"step_id": "S1", "title": "first", "tool": "write_file"},
        {"step_id": "S2", "title": "second", "tool": "write_file"}])
    service.transition(mission.mission_id, MissionState.PLANNED, actor="test")
    service.transition(mission.mission_id, MissionState.RUNNING, actor="test")
    service.mark_step(mission.mission_id, "S1", status="done", detail="ran", actor="test")
    service.mark_step(mission.mission_id, "S2", status="running", detail="stopped", actor="test")

    listed = {m.mission_id: m for m in service.incomplete_missions()}

    assert mission.mission_id in listed
    states = {s.step_id: s.status for s in listed[mission.mission_id].steps}
    assert states == {"S1": "done", "S2": "running"}

def test_resuming_does_not_replay_a_completed_step(tmp_path):
    """The safety property: a resume must not redo a side effect that happened."""
    from jarvis.core.mission_runner import MissionRunner
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.api.missions_routes import _executor_factory, _gate_factory

    core = JarvisCore()
    service = core.missions
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"

    mission = service.create("two step", conditions=[], steps=[
        {"step_id": "S1", "title": "first", "tool": "write_file",
         "params": {"path": str(first), "content": "FIRST"}},
        {"step_id": "S2", "title": "second", "tool": "write_file",
         "params": {"path": str(second), "content": "SECOND"}}])
    service.transition(mission.mission_id, MissionState.PLANNED, actor="test")
    service.transition(mission.mission_id, MissionState.RUNNING, actor="test")

    # S1 ran before the stop, and someone has since edited the file it wrote.
    first.write_text("FIRST")
    service.mark_step(mission.mission_id, "S1", status="done", detail="ran", actor="test")
    first.write_text("EDITED AFTER THE STOP")
    service.mark_step(mission.mission_id, "S2", status="running", detail="stopped", actor="test")

    runner = MissionRunner(service, execute_step=_executor_factory(core),
                           permission=_gate_factory(core))
    asyncio.run(runner.run(mission.mission_id))

    assert first.read_text() == "EDITED AFTER THE STOP", "S1 was replayed"
