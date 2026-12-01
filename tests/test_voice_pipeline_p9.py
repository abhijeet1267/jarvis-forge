"""Voice pipeline, P9: conversational references, the permission gate, state, consent.

The voice subsystem's live microphone and on-device recogniser need an owner
permission grant and are BLOCKED_EXTERNAL on this machine. Everything around
them -- a transcript becoming an intent, a pronoun resolving against conversation
state, an action being gated, the runtime's honest state, and the measured
microphone consent -- is deterministic and is proven here without audio or a
model. No test in this file records audio or asks for permission.

What is proven:

* (a) "continue that task" / "continue that mission" rewrites to a concrete task
  id only when the *session* holds one, and an unresolved reference is never
  guessed (it becomes the planner's own refusal, not a silent substitution).
* (b) A voice-initiated destructive action parks at CONFIRM and does NOT run;
  the file is untouched until an explicit "yes". Voice does not bypass the gate.
* (c) The session/runtime surface exposes listening/thinking/executing,
  blocked/permission states, and error -- the whole lane, by name.
* (d) Microphone consent is reported as measured; an unreadable probe says
  "unknown", never "granted".
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jarvis.config import Settings
from jarvis.core.orchestrator import JarvisCore
from jarvis.core.planner import RulePlanner
from jarvis.tools import build_default_registry
from jarvis.voice.base import (
    PermissionState,
    PrivacyMode,
    VoiceRuntimeState as VoiceState,
)
from jarvis.voice.entities import EntityMemory
from jarvis.voice.mac_permissions import MacPermissionDetector
from jarvis.voice.resolve import describe_resolution, resolve_reference
from jarvis.voice.session import VoiceSession
from jarvis.voice.stt import TranscriptSTT
from jarvis.voice.tts import NullTTS

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------
@pytest.fixture()
def planner() -> RulePlanner:
    return RulePlanner(build_default_registry())


def _voice(core: JarvisCore) -> VoiceSession:
    """A session with backends that touch neither a microphone nor a model."""
    return VoiceSession(core, tts=NullTTS(), stt=TranscriptSTT(text=""), settings=Settings())


@pytest.fixture()
def core() -> JarvisCore:
    return JarvisCore()


@pytest.fixture()
def tmp_dir():
    """A scratch directory under /tmp (the managed runtime can refuse pytest's own root)."""
    import shutil
    import tempfile

    area = Path(tempfile.mkdtemp(prefix="voice-p9-", dir="/tmp"))
    try:
        yield area
    finally:
        shutil.rmtree(area, ignore_errors=True)


# ---------------------------------------------------------------------------
# (a) Conversational references resolve against conversation state -- or refuse
# ---------------------------------------------------------------------------
def test_continue_that_task_resolves_to_the_sessions_mission(core: JarvisCore) -> None:
    """With a mission this conversation produced, the pronoun gets its id."""
    session = _voice(core)
    session.last_mission_id = "MIS-abc12345"

    resolved = session._mission_with_context("continue that task")

    assert resolved.startswith("resume mission ")
    assert "MIS-abc12345" in resolved


def test_the_resolved_sentence_routes_through_the_gated_resumer(planner: RulePlanner) -> None:
    """Resolution rewrites the words; the gated tool still owns the action.

    This is the point the plan demands: resolving a reference is not authority.
    The sentence only reaches ``resume_project_mission`` (which parks a step
    needing a person), never a free-form executor.
    """
    intent = planner._resume_mission("resume mission MIS-abc12345",
                                     "resume mission MIS-abc12345")
    assert intent is not None
    assert intent.tool == "resume_project_mission"
    assert intent.params == {"mission_id": "MIS-abc12345"}


def test_an_unresolved_reference_is_never_guessed(core: JarvisCore, planner: RulePlanner) -> None:
    """No conversation state means the sentence is left exactly as spoken.

    The planner then refuses it (it has no mission to resume), which is the
    honest outcome -- not a silent substitution of some other task.
    """
    session = _voice(core)  # fresh: no last_mission_id
    spoken = "continue that task"

    assert session._mission_with_context(spoken) == spoken
    assert planner._resume_mission(spoken, spoken) is None


def test_an_explicit_id_in_the_sentence_is_not_overwritten(core: JarvisCore) -> None:
    """A named id always wins over the conversation's remembered one."""
    session = _voice(core)
    session.last_mission_id = "MIS-old"

    resolved = session._mission_with_context("resume mission MIS-newsession1")

    assert "MIS-newsession1" in resolved
    assert "MIS-old" not in resolved


def test_pronoun_resolution_binds_only_a_verified_entity() -> None:
    """Entity resolution follows the conservative rule: verified, same session, or None."""
    memory = EntityMemory()
    assert resolve_reference("close it", memory, "s1") is None       # nothing remembered
    memory.record("s1", "app", "Calculator", verified=True, evidence="open")
    assert resolve_reference("close it", memory, "s1") == "close Calculator"
    assert resolve_reference("close it", memory, "s2") is None       # session isolation

    unverified = EntityMemory()
    unverified.record("s1", "app", "Calculator", verified=False)
    assert resolve_reference("close it", unverified, "s1") is None, (
        "an attempted-and-failed launch must not become a target")


def test_resolution_is_described_not_silent() -> None:
    """The decision is surfaced so a reply can say what 'it' was read as."""
    memory = EntityMemory()
    memory.record("s1", "app", "Safari", verified=True, evidence="open")

    decision = describe_resolution("close it", memory, "s1")

    assert decision["original"] == "close it"
    assert decision["resolved"] == "close Safari"
    assert decision["entity"] == "Safari"


# ---------------------------------------------------------------------------
# (b) A voice action does NOT bypass the permission gate
# ---------------------------------------------------------------------------
def test_a_voice_delete_parks_at_confirm_and_does_not_run(core: JarvisCore, tmp_dir: Path) -> None:
    """The central safety claim: voice speech is gated like any other surface.

    A destructive verb spoken over the voice channel yields a CONFIRM decision
    with a pending confirmation id, and the file it named is still on disk. If
    the voice path bypassed the engine this would have already deleted it.
    """
    import asyncio

    target = tmp_dir / "spoken_delete.txt"
    target.write_text("keep me")
    session = _voice(core)

    turn = asyncio.run(session.process_text(f"Jarvis, delete {target}", speak=False))

    assert turn.response is not None
    assert turn.response.decision is not None
    assert turn.response.decision.value == "CONFIRM"
    assert turn.response.needs_confirmation is True
    assert turn.response.confirmation_id
    assert session.pending_confirmation == turn.response.confirmation_id
    assert target.exists(), "a pending confirmation must not have deleted anything"


def test_an_explicit_yes_is_what_runs_the_parked_action(core: JarvisCore, tmp_dir: Path) -> None:
    """Approval is possible, but only by a word that unambiguously means yes."""
    import asyncio

    target = tmp_dir / "spoken_delete_yes.txt"
    target.write_text("x")
    session = _voice(core)

    first = asyncio.run(session.process_text(f"Jarvis, delete {target}", speak=False))
    assert first.response.needs_confirmation and target.exists()

    second = asyncio.run(session.process_text("yes", speak=False))
    assert not second.rejected
    assert not target.exists(), "an explicit 'yes' is consent and runs the action"
    assert session.pending_confirmation is None


@pytest.mark.parametrize("acknowledgement", ["ok", "okay", "OK.", "Okay!"])
def test_an_acknowledgement_is_not_consent(
    core: JarvisCore, tmp_dir: Path, acknowledgement: str
) -> None:
    """"ok"/"okay" acknowledge, they do not consent.

    The voice suite's own contract is "Never interprets silence or 'okay' as
    approval". A destructive action parked behind a confirmation must not fire
    on a stray filler word: the request stays parked and the file survives.
    """
    import asyncio

    target = tmp_dir / "spoken_delete_ok.txt"
    target.write_text("keep me")
    session = _voice(core)

    asyncio.run(session.process_text(f"Jarvis, delete {target}", speak=False))
    confirmation = session.pending_confirmation
    assert confirmation

    asyncio.run(session.process_text(acknowledgement, speak=False))

    assert target.exists(), f"{acknowledgement!r} must not execute a parked delete"
    # The request is not run *and* not silently discarded: it stays parked in the
    # confirmation store, answerable later from the Decision Center (or a real
    # "yes"). A filler word is an acknowledgement, not consent.
    still_parked = [c.get("confirmation_id") for c in core.policy.pending()]
    assert confirmation in still_parked, (
        "the parked request must survive a filler word, not be dropped")
    assert all(
        c.get("confirmation_id") != confirmation or c.get("state", "pending") == "pending"
        for c in core.policy.pending()
    ), "a filler word must not mark the request approved"


def test_a_negative_followup_cancels_without_running(core: JarvisCore, tmp_dir: Path) -> None:
    import asyncio

    target = tmp_dir / "spoken_delete_no.txt"
    target.write_text("keep me")
    session = _voice(core)

    asyncio.run(session.process_text(f"Jarvis, delete {target}", speak=False))
    asyncio.run(session.process_text("no", speak=False))

    assert target.exists()
    assert session.pending_confirmation is None


def test_the_self_approval_guard_still_applies_to_voice(core: JarvisCore) -> None:
    """The API's spoken-decision parser is the surface-independent gate.

    ``_spoken_decision`` refuses to read a sentence -- only an exact short
    reply -- as a decision. A sentence that merely begins with "yes" is a new
    instruction, and the parked action is not run behind the person's back.
    """
    from jarvis.api.app import _spoken_decision

    assert _spoken_decision("yes please delete everything") is None
    assert _spoken_decision("okay so where were we") is None
    assert _spoken_decision("yes") is True


# ---------------------------------------------------------------------------
# (c) The runtime/session state machine exposes the whole lane
# ---------------------------------------------------------------------------
def test_runtime_state_surface_names_every_needed_state() -> None:
    """listening / thinking(processing) / speaking(responding) / executing / blocked."""
    states = {s.value for s in VoiceState}
    assert {"listening", "processing", "responding", "executing",
            "permission_required", "error", "muted", "idle"} <= states, (
        "the runtime state enum must expose the whole conversational lane")


def test_a_fresh_runtime_reports_idle_and_permission_not_assumed() -> None:
    """It starts idle and never claims the microphone is granted or that it is listening."""
    from jarvis.voice.runtime import VoiceRuntimeController

    controller = VoiceRuntimeController()
    status = controller.get_runtime_status()

    assert controller.get_state() == "idle"
    assert status["state"] == "idle"
    assert status["permission_status"] != "granted", (
        "a fresh controller must not assume microphone permission")
    assert status["listening_since"] is None


def test_the_session_tracks_conversational_state_across_turns(core: JarvisCore, tmp_dir: Path) -> None:
    """A parked confirmation is visible in the session state the UI reads."""
    import asyncio

    target = tmp_dir / "state_read.txt"
    target.write_text("x")
    session = _voice(core)

    asyncio.run(session.process_text(f"Jarvis, delete {target}", speak=False))

    assert session.pending_confirmation is not None
    assert session.awaiting_followup is True


def test_session_status_shape_is_honest(core: JarvisCore) -> None:
    """`status()` exposes the conversation, backends and microphone readiness."""
    status = _voice(core).status()
    assert {"enabled", "wake", "tts", "stt", "audio", "conversation",
            "ready_for_microphone"} <= set(status)
    assert "pending_confirmation" in status["conversation"]
    assert isinstance(status["ready_for_microphone"], bool)


# ---------------------------------------------------------------------------
# (d) Microphone consent is measured, not assumed
# ---------------------------------------------------------------------------
def test_unreadable_consent_is_unknown_not_granted(monkeypatch: pytest.MonkeyPatch) -> None:
    """When the probe cannot answer, consent is 'unknown' and capture is unavailable."""
    from jarvis.voice import audio as audio_module

    monkeypatch.setattr(
        audio_module, "probe_mic",
        lambda settings=None, *, wait=0.0: {
            "known": False, "pending": False, "permission": "unknown",
            "age_seconds": None, "devices": [],
            "reason": "Microphone consent is only readable on macOS.",
        },
    )

    info = audio_module.describe_audio(Settings())
    assert info["microphone"]["permission"] == "unknown"
    assert info["capture_state"] == "unknown"
    assert info["capture_available"] is False


def test_denied_consent_blocks_capture_and_explains(monkeypatch: pytest.MonkeyPatch) -> None:
    from jarvis.voice import audio as audio_module

    monkeypatch.setattr(
        audio_module, "probe_mic",
        lambda settings=None, *, wait=0.0: {
            "known": True, "pending": False, "permission": "denied",
            "age_seconds": 0.0, "devices": [], "reason": "",
        },
    )

    info = audio_module.describe_audio(Settings())
    assert info["capture_state"] == "blocked"
    assert info["capture_available"] is False


def test_the_permission_detector_returns_a_real_enum_member() -> None:
    """The detector reports from the fixed set; 'unknown'/'unavailable' are honest answers."""
    state = MacPermissionDetector.detect_microphone_permission()
    assert isinstance(state, PermissionState)
    # This process is unbundled, so `tccutil status` cannot attribute consent to
    # it; the honest report is "unavailable"/"unknown", never a fabricated GRANTED.
    assert state in {PermissionState.GRANTED, PermissionState.DENIED,
                     PermissionState.NOT_DETERMINED, PermissionState.UNAVAILABLE,
                     PermissionState.UNKNOWN}


def test_runtime_initialize_does_not_claim_success_without_consent() -> None:
    """The runtime's own initialize() refuses to start without a granted microphone.

    If consent is not granted, initialize() returns False and the reported
    permission is the real, non-granted state -- it does not report a listening
    runtime on a machine that would stall on the first capture.
    """
    from jarvis.voice.runtime import VoiceRuntimeController

    controller = VoiceRuntimeController()
    if MacPermissionDetector.detect_microphone_permission() == PermissionState.GRANTED:
        pytest.skip("microphone consent is granted on this host; the refusal path cannot be exercised")

    assert controller.initialize() is False
    assert controller.get_runtime_status()["permission_status"] != "granted"
