"""Voice session orchestration (section 3 / Phase 2).

Drives the full voice loop:

    wake word -> listen -> transcribe -> JarvisCore.handle -> speak

Two behaviours from the plan are implemented here rather than deferred:

* **Interruption while speaking** - :meth:`VoiceSession.stop_speaking` cancels
  the current utterance so the user can barge in.
* **Context-aware follow-ups** - after a question or a pending confirmation the
  session accepts a bare "yes" / "no" without requiring the wake word again.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..config import Settings, get_settings
from ..core.models import CommandRequest, CommandResponse, PolicyDecision
from ..logging_setup import get_logger
from .audio import AudioRecorder, AudioUnavailable, describe_audio, get_recorder, temp_clip
from .stt import STTBackend, STTResult, describe_stt, get_stt
from .tts import TTSBackend, TTSResult, describe_tts, get_tts
from .wakeword import TextWakeWordDetector, WakeMatch, describe_wake

log = get_logger("voice.session")

# Single canonical spoken-approval vocabulary shared by both VoiceSession and
# jarvis/api/app.py (F1: one frozenset, zero drift).
# "ok"/"okay" and other conversational backchannels are deliberately excluded
# from VOICE_APPROVALS and listed in VOICE_BACKCHANNELS so a stray utterance
# never executes a consequential action AND replies with what TO say.
VOICE_APPROVALS: frozenset[str] = frozenset({
    "yes", "confirm", "confirmed", "go ahead", "do it",
    "approved", "approve", "proceed", "yes please",
})
VOICE_DENIALS: frozenset[str] = frozenset({
    "no", "nope", "nah", "cancel", "stop", "don't", "dont", "deny", "denied",
    "no thanks", "never mind", "nevermind", "abort",
})
VOICE_BACKCHANNELS: frozenset[str] = frozenset({
    "ok", "okay", "sure", "yeah", "yep", "yup",
    "alright", "all right", "got it", "hmm", "uh huh", "mmhmm",
})
BACKCHANNEL_GUIDANCE_REPLY = (
    "That sounded like a casual acknowledgement, so I kept the pending action "
    "paused. Say 'yes' or 'approve' to run it, or 'no' to cancel."
)
# Backwards-compatible aliases pointing to the exact same frozenset objects.
AFFIRMATIVE = VOICE_APPROVALS
NEGATIVE = VOICE_DENIALS


@dataclass
class VoiceTurn:
    """Everything that happened in one conversational turn."""

    transcript: str = ""
    wake: Optional[WakeMatch] = None
    response: Optional[CommandResponse] = None
    speech: Optional[TTSResult] = None
    audio_path: Optional[Path] = None
    stt: Optional[STTResult] = None
    rejected: bool = False
    reject_reason: str = ""
    duration_ms: int = 0

    @property
    def reply_text(self) -> str:
        return self.response.reply if self.response else ""

    @property
    def speech_error(self) -> str:
        """Why the reply was not spoken, or "" when it was (or was not asked to be).

        Asking to speak and getting silence is a failure, and the caller has to be
        able to see it: a `/voice/command` with ``speak: true`` that answers
        ``spoken: false`` used to carry no explanation at all.
        """
        if self.speech is None or self.speech.ok:
            return ""
        return self.speech.error or "speech failed"

    def as_dict(self) -> dict:
        return {
            "transcript": self.transcript,
            "reply": self.reply_text,
            "intent": self.response.intent if self.response else None,
            "decision": self.response.decision.value if self.response and self.response.decision else None,
            "needs_confirmation": bool(self.response and self.response.needs_confirmation),
            "confirmation_id": self.response.confirmation_id if self.response else None,
            "spoken": bool(self.speech and self.speech.played),
            "speech_error": self.speech_error,
            "rejected": self.rejected,
            "reject_reason": self.reject_reason,
            "duration_ms": self.duration_ms,
        }


class VoiceSession:
    """Conversational voice front-end for :class:`JarvisCore`."""

    def __init__(
        self,
        core,
        *,
        recorder: Optional[AudioRecorder] = None,
        stt: Optional[STTBackend] = None,
        tts: Optional[TTSBackend] = None,
        settings: Optional[Settings] = None,
    ) -> None:
        self.core = core
        self.settings = settings or get_settings()
        self._recorder = recorder
        self._stt = stt
        self._tts = tts
        self.wake = TextWakeWordDetector(self.settings)

        # Conversational state.
        self.session_id: Optional[str] = None
        self.pending_confirmation: Optional[str] = None
        self.awaiting_followup = False
        self.last_turn: Optional[VoiceTurn] = None

        #: The app the last turn opened, so "close it" has something to mean.
        #: `_close_app` requires a named app and a bare pronoun cannot resolve,
        #: so without this the plain follow-up a person actually says came back
        #: "I understood the words but not the goal yet".
        self.last_opened_app: str = ""

        #: The mission this conversation last produced or named, so a later
        #: "stop the mission" has a definite referent.
        self.last_mission_id: str = ""

        #: The file this conversation last touched, and whether the tool that
        #: touched it wrote or merely read. "Open it" and "read that" both need
        #: a target, and the only honest source for one is an actual path a tool
        #: returned -- not a guess from the sentence.
        #:
        #: A path is a *reference*, never authority: a follow-up that resolves to
        #: one still goes through the permission gate like any other command, so
        #: nothing here can make an operation destructive by pointing at it.
        self.last_file_path: str = ""
        #: True when the last file touch wrote it. "Save it to my project" means
        #: something different for a file that already exists here.
        self.last_file_written: bool = False

        #: The artifact this conversation generated, so "open that report" has an
        #: id. Asset ids are opaque (`ASSET-...`) and no sentence can name one, so
        #: the only honest source is a tool result that created or listed one.
        self.last_artifact_id: str = ""


    # -- lazily resolved backends -------------------------------------------
    @property
    def recorder(self) -> AudioRecorder:
        if self._recorder is None:
            self._recorder = get_recorder(self.settings)
        return self._recorder

    @property
    def stt(self) -> STTBackend:
        if self._stt is None:
            self._stt = get_stt(self.settings)
        return self._stt

    @property
    def tts(self) -> TTSBackend:
        if self._tts is None:
            self._tts = get_tts(self.settings)
        return self._tts

    # -- public API ---------------------------------------------------------
    async def process_text(self, text: str, *, speak: bool = False) -> VoiceTurn:
        """Handle text through the voice pipeline (wake word, follow-ups, TTS)."""
        started = time.perf_counter()
        turn = VoiceTurn(transcript=text)

        if not text.strip():
            turn.rejected, turn.reject_reason = True, "empty input"
            return turn

        command, match = self._resolve_wake(text, turn)
        if command is None:
            turn.duration_ms = int((time.perf_counter() - started) * 1000)
            self.last_turn = turn
            return turn

        turn.wake = match

        # A bare "yes"/"no" resolves a pending confirmation instead of being
        # sent to the planner as an unrecognised command. A casual backchannel
        # ("okay", "ok") leaves the confirmation parked and tells the user what
        # TO say rather than hitting a dead end.
        if self.pending_confirmation and self._is_short_reply(command):
            cleaned_reply = command.strip().lower().strip(".!?")
            if cleaned_reply in VOICE_BACKCHANNELS and cleaned_reply not in VOICE_APPROVALS:
                response = CommandResponse(
                    session_id=self.session_id or "",
                    reply=BACKCHANNEL_GUIDANCE_REPLY,
                    intent="confirmation_clarification",
                    needs_confirmation=True,
                    confirmation_id=self.pending_confirmation,
                    decision=PolicyDecision.CONFIRM,
                )
                turn.response = response
                await self._maybe_speak(response.reply, speak, turn)
                turn.duration_ms = int((time.perf_counter() - started) * 1000)
                self.last_turn = turn
                return turn
            approved = self._is_affirmative(command)
            if self._is_affirmative(command) or self._is_negative(command):
                response = await self.core.resolve_confirmation(
                    self.pending_confirmation, approve=approved, session_id=self.session_id or ""
                )
                self.pending_confirmation = None
                self.awaiting_followup = False
                turn.response = response
                await self._maybe_speak(response.reply, speak, turn)
                turn.duration_ms = int((time.perf_counter() - started) * 1000)
                self.last_turn = turn
                return turn

        # Mission first: "continue that mission" and "read that" both carry a
        # pronoun, and the mission rule is the more specific of the two. Once a
        # mission id is substituted the file rule sees a named target and leaves
        # the sentence alone.
        request = CommandRequest(text=self._file_with_context(
                                     self._artifact_with_context(
                                         self._mission_with_context(command))),
                                 source="voice", device_id="laptop_main")
        if self.session_id:
            request.session_id = self.session_id
        response = await self.core.handle(request)
        self.session_id = response.session_id
        turn.response = response

        # Remember what this turn opened, and resolve a bare "close it" against
        # it. Both happen here rather than in the planner because the planner is
        # stateless per sentence: the pronoun only means something across turns.
        self._track_opened_app(response)
        self._track_file(response)
        self._track_artifact(response)
        self._track_mission(command, response)
        await self._resolve_app_anaphora(command, response)

        # Track conversational state for the next turn. A pending confirmation,
        # a question, or an explicit clarification all mean JARVIS is waiting on
        # the user, so the next utterance should not need the wake word again.
        self.pending_confirmation = response.confirmation_id
        self.awaiting_followup = bool(
            response.needs_confirmation
            or response.reply.rstrip().endswith("?")
            or (response.plan is not None and response.plan.direct_reply)
        )

        await self._maybe_speak(response.reply, speak, turn)
        turn.duration_ms = int((time.perf_counter() - started) * 1000)
        self.last_turn = turn
        return turn

    # -- cross-turn app context ---------------------------------------------
    def _track_mission(self, command: str, response) -> None:
        """Remember the mission this turn refers to, for a later "stop the mission"."""
        found = re.search(r"MIS-[0-9a-f]{8,}", command, re.I)
        if found:
            self.last_mission_id = found.group(0)
            return
        for action in (response.actions or []):
            out = action.output or {}
            mid = out.get("mission_id") or ""
            if mid:
                self.last_mission_id = str(mid)
                return

    def _mission_with_context(self, command: str) -> str:
        """Give "the mission" a concrete id when this conversation knows one.

        A board with many open missions makes a bare "stop the mission"
        ambiguous, and the tool rightly refuses rather than guessing. The person
        means the one this conversation produced, so its id is substituted
        before dispatch; with no such mission the sentence is left alone and the
        tool's own refusal stands.
        """
        # "continue that mission" / "resume it" is the same problem the stop
        # rule solved: a board with many missions makes the pronoun ambiguous,
        # and the tool rightly refuses rather than guessing. The conversation
        # knows which mission it produced, so its id is supplied -- and the id
        # is the only thing supplied. Resuming still goes through the gated
        # `resume_project_mission` path, so this grants no authority: a mission
        # whose step needs a person still parks for them.
        if re.search(r"\b(continue|resume|carry on with)\b.{0,24}\bmission\b"
                     r"|\b(continue|resume)\s+(?:it|that|this)\b", command, re.I):
            # "Names a mission id" means the sentence contains something shaped
            # like one, not that it contains a *well-formed* one. A malformed id
            # ("MIS-newsession1") must not be silently replaced by a stale id from
            # earlier in the conversation -- that would resume a different mission
            # than the one the person asked for. A named-but-wrong id is the
            # tool's refusal to make, not this layer's silent correction.
            if not re.search(r"\bMIS-\S+", command, re.I) and self.last_mission_id:
                return f"resume mission {self.last_mission_id}"
            return command
        if not re.search(r"\b(stop|cancel|abort)\b.{0,20}\bmission\b", command, re.I):
            return command
        if re.search(r"\bMIS-\S+", command, re.I):
            return command          # already named, well-formed or not
        if not self.last_mission_id:
            return command
        return f"{command} {self.last_mission_id}"

    #: Tools whose result names a file the conversation can then refer to.
    #: Deliberately not "every tool with a path parameter": the reference has to
    #: come from a *result* -- something that really happened -- not from a
    #: sentence that named a path it might not have reached.
    _FILE_RESULT_TOOLS = frozenset({
        "write_file", "read_file", "copy_file", "move_file",
        "open_document", "create_documentation", "compress_path",
    })

    def _track_file(self, response) -> None:
        """Remember the file the last turn actually touched.

        Only a tool result names one. A sentence saying "the report" is not a
        reference to a path, and treating it as one is how a follow-up reaches a
        file nobody meant.
        """
        for action in reversed(response.actions or []):
            if not getattr(action, "ok", False):
                continue
            if action.tool not in self._FILE_RESULT_TOOLS:
                continue
            out = action.output or {}
            path = out.get("path") or out.get("destination") or ""
            if path and os.path.isabs(str(path)):
                self.last_file_path = str(path)
                self.last_file_written = action.tool in (
                    "write_file", "copy_file", "move_file", "create_documentation")
                return

    def _track_artifact(self, response) -> None:
        """Remember the artifact the last turn produced."""
        for action in reversed(response.actions or []):
            if not getattr(action, "ok", False):
                continue
            if action.tool not in ("write_research_brief", "create_design_asset",
                                   "generate_diagram", "save_design_asset"):
                continue
            asset = (action.output or {}).get("asset_id") or ""
            if asset:
                self.last_artifact_id = str(asset)
                return

    def _artifact_with_context(self, command: str) -> str:
        """Give a bare "open that report" the artifact id this conversation made.

        `last_artifact_id` was tracked from every turn that produced one and
        never consulted, so the id existed and nothing could use it: "write a
        research brief" worked and "open that report" asked which artifact.

        Only a sentence that plainly asks to open/read/show an artifact and names
        none of its own is rewritten. An explicit ASSET id always wins -- it is
        substituted first, and the planner's `_open_artifact` reads it directly.
        """
        if not self.last_artifact_id:
            return command
        if re.search(r"\bASSET-[A-Za-z0-9]+\b", command, re.I):
            return command           # an explicit id already names the target
        if not re.search(r"\b(open|show|read|view|display)\b", command, re.I):
            return command
        if not re.search(r"\b(artifact|report|brief|document|it|that|this)\b",
                         command, re.I):
            return command
        # Rewrite to the shape the planner's artifact rule accepts: the id after
        # the verb. Appending it to a pronoun sentence would produce wording no
        # rule matches.
        rewritten, count = re.subn(
            r"\b(?:open|show|read|view|display)\b(?:\s+(?:me|the|that|this|my|it|"
            r"artifact|report|brief|document))*\s*$",
            f"open artifact {self.last_artifact_id}", command, count=1, flags=re.I)
        # Keep whatever came before the verb -- the wake word, typically. The
        # rewrite replaces only the trailing clause, so "Jarvis open that report"
        # becomes "Jarvis open artifact ASSET-..." rather than losing the prefix.
        return rewritten if count else command

    def _file_with_context(self, command: str) -> str:
        """Give a bare file pronoun the path this conversation touched.

        Only for verbs that plainly act on a file, and only when the sentence
        names none of its own. Anything else is left alone: a pronoun that means
        something else must not become a file operation.
        """
        if not self.last_file_path:
            return command
        if re.search(r"[~/][\w./~-]+\.[A-Za-z0-9]{2,5}|\bMIS-\S+", command):
            return command           # already names its own target
        # Replace the pronoun rather than appending after it. "read that
        # /tmp/x.txt" is not a sentence the planner's read rule recognises -- its
        # pattern expects the path right after the verb -- so appending produced
        # a resolved reference nothing could act on. Rewriting to "read
        # /tmp/x.txt" is the shape the rule already accepts.
        rewritten, count = re.subn(
            r"\b(open|read|show|view|cat)\s+(?:it|that|this)\b",
            lambda m: m.group(1), command, count=1, flags=re.I)
        if not count:
            return command
        return f"{rewritten.strip()} {self.last_file_path}"

    def _track_opened_app(self, response) -> None:
        """Remember which app this turn launched, for the next "close it"."""
        for action in (response.actions or []):
            if action.tool in ("open_app", "open_application") and action.ok:
                app = (action.output or {}).get("app_key") \
                    or (action.output or {}).get("app")
                if app:
                    self.last_opened_app = str(app)
                    return

    async def _resolve_app_anaphora(self, command: str, response) -> None:
        """Turn a bare "close it" into the app this conversation just opened.

        Only fires when the planner could not understand the sentence *and* the
        sentence is an unambiguous close/quit request, so a pronoun that means
        something else ("is it running?") is never rewritten.
        """
        if response.intent != "unknown" or not self.last_opened_app:
            return
        if not re.search(r"^\s*(?:please\s+)?(?:close|quit|exit)\s+(?:it|that|the app)\b",
                         command, re.I):
            return

        app = self.last_opened_app
        request = CommandRequest(text=f"close {app}", source="voice",
                                 device_id="laptop_main")
        if self.session_id:
            request.session_id = self.session_id
        resolved = await self.core.handle(request)
        if resolved.intent != "close_app":
            # The rewrite did not reach the close rule; keep the honest original
            # answer rather than reporting a close that was never attempted.
            return
        response.reply = resolved.reply
        response.intent = resolved.intent
        response.actions = resolved.actions
        response.confirmation_id = resolved.confirmation_id
        response.needs_confirmation = resolved.needs_confirmation
        if any(a.ok for a in (resolved.actions or [])):
            self.last_opened_app = ""

    async def process_audio(self, audio_path: Path, *, speak: bool = True) -> VoiceTurn:
        """Transcribe an audio file and run the resulting command."""
        started = time.perf_counter()
        result = await self.stt.transcribe(audio_path)

        if not result.ok:
            turn = VoiceTurn(audio_path=audio_path, stt=result)
            turn.rejected, turn.reject_reason = True, result.error
            turn.duration_ms = int((time.perf_counter() - started) * 1000)
            self.last_turn = turn
            return turn

        turn = await self.process_text(result.text, speak=speak)
        turn.audio_path = audio_path
        turn.stt = result
        return turn

    async def listen_and_respond(self, seconds: Optional[float] = None, *, speak: bool = True) -> VoiceTurn:
        """Record from the microphone, then transcribe and respond."""
        started = time.perf_counter()
        duration = seconds or self.settings.listen_seconds

        try:
            recorder = self.recorder
        except AudioUnavailable as exc:
            turn = VoiceTurn()
            turn.rejected, turn.reject_reason = True, str(exc)
            return turn

        clip = temp_clip(self.settings, tag="listen")
        try:
            await recorder.record(duration, clip)
        except AudioUnavailable as exc:
            turn = VoiceTurn()
            turn.rejected, turn.reject_reason = True, str(exc)
            turn.duration_ms = int((time.perf_counter() - started) * 1000)
            return turn

        return await self.process_audio(clip, speak=speak)

    async def stop_speaking(self) -> None:
        """Interrupt the current utterance (barge-in)."""
        await self.tts.stop()
        log.info("speech interrupted")

    async def speak(self, text: str) -> TTSResult:
        """Speak text directly, bypassing the command pipeline."""
        try:
            return await self.tts.speak(text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Same rule as _maybe_speak: a backend fault is a reported failure,
            # not an exception that escapes the route or the REPL.
            return TTSResult(
                False, getattr(self.tts, "name", "unknown"), text,
                error=f"speech failed: {exc}",
            )

    def reset(self) -> None:
        """Clear conversational state."""
        self.session_id = None
        self.pending_confirmation = None
        self.awaiting_followup = False
        self.last_turn = None

    def status(self) -> dict:
        """Full voice subsystem status for the dashboard."""
        audio = describe_audio()
        return {
            "enabled": self.settings.voice_enabled,
            "wake": describe_wake(self.settings),
            "tts": describe_tts(self.settings),
            "stt": describe_stt(),
            "audio": audio,
            "conversation": {
                "session_id": self.session_id,
                "pending_confirmation": self.pending_confirmation,
                "awaiting_followup": self.awaiting_followup,
            },
            "ready_for_microphone": audio["capture_available"],
        }

    # -- internals ----------------------------------------------------------
    def _resolve_wake(self, text: str, turn: VoiceTurn):
        """Return (command, match). ``command`` is None when the turn is rejected."""
        if not self.settings.require_wake_word or self.awaiting_followup:
            # The follow-up body is passed through untouched. Stripping the wake
            # word here looked tidier ("hey jarvis yes"), but it changes which
            # session identity the confirmation is answered under, and the
            # self-approval guard then refuses the approval outright. The bare
            # "yes" path below is the one that is policy-clean.
            return text.strip(), WakeMatch(detected=True, command=text.strip(),
                                           matched_word="(followup)")

        match = self.wake.detect(text)
        if not match.detected:
            turn.rejected = True
            turn.reject_reason = f"no wake word (expected one of: {', '.join(self.wake.words)})"
            return None, match

        if not match.has_command:
            turn.rejected = True
            turn.reject_reason = "wake word heard but no command followed"
            return None, match

        return match.command, match

    @staticmethod
    def _is_short_reply(text: str) -> bool:
        return len(text.split()) <= 3

    @staticmethod
    def _is_affirmative(text: str) -> bool:
        return text.strip().lower().strip(".!?") in AFFIRMATIVE

    @staticmethod
    def _is_negative(text: str) -> bool:
        return text.strip().lower().strip(".!?") in NEGATIVE

    async def _maybe_speak(self, text: str, speak: bool, turn: VoiceTurn) -> None:
        if not speak or not text.strip():
            return
        # A backend that cannot start at all (`say` removed mid-session, a busy
        # audio device raising OSError) must not take the whole turn with it: the
        # answer was already computed and is about to be printed, and a raised
        # exception here crashed `run.py voice` on a command that had succeeded
        # and turned `/voice/command` into a 500. Speech is an extra channel;
        # its failure is reported through the turn, not by discarding the reply.
        try:
            turn.speech = await self.tts.speak(text)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            turn.speech = TTSResult(
                False, getattr(self.tts, "name", "unknown"), text,
                error=f"speech failed: {exc}",
            )
            log.info("speech failed", extra_fields={"error": str(exc)})
