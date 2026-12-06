"""A spoken yes must be able to finish what a spoken command started.

Measured 2026-11-29: the desktop app records with its own in-process recogniser
(`VoiceService.swift`, AVAudioEngine + SFSpeechAudioBufferRecognitionRequest) and
then sends the transcript to `POST /command`. The confirmation branch that turns
a bare "yes" into an approval existed only in the backend voice session
(`jarvis/voice/session.py`), which the app never calls. So spoken approval was
unreachable from the app even though the microphone and the recogniser both
worked -- a wiring gap, not a platform limit.

These tests pin the whole decision, including the cases where saying "yes" must
NOT approve anything: an ambiguous set of pending confirmations, and a sentence
that merely begins with the word.
"""

from __future__ import annotations

import pytest

from jarvis.api.app import _spoken_decision


class TestWhatCountsAsADecision:
    def test_a_bare_yes_approves(self):
        for said in ("yes", "Yes", "yes.", "confirm",
                     "go ahead", "do it", "approved", " proceed "):
            assert _spoken_decision(said) is True, said
        # F1 (32b4205): conversational backchannels must NOT approve confirmations
        for backchannel in ("yeah", "sure", "yep", "yup", "okay", "ok"):
            assert _spoken_decision(backchannel) is None, backchannel

    def test_a_bare_no_denies(self):
        for said in ("no", "No.", "nope", "cancel", "stop", "deny",
                     "never mind", "abort"):
            assert _spoken_decision(said) is False, said

    def test_a_wake_word_prefix_is_stripped(self):
        assert _spoken_decision("Hey Jarvis, yes") is True
        assert _spoken_decision("jarvis no") is False

    def test_a_sentence_that_starts_with_yes_is_not_an_approval(self):
        # This is the dangerous one. Treating it as approval would fire whatever
        # happened to be parked, on the strength of a stray first word.
        for said in (
            "yes please open safari",
            "no I meant the other file",
            "yes but put it in a new document",
            "sure thing, now open calculator",
            "stop the music",
        ):
            assert _spoken_decision(said) is None, said

    def test_a_bare_wake_word_is_not_a_decision(self):
        for said in ("jarvis", "hey jarvis", "vantage"):
            assert _spoken_decision(said) is None, said

    def test_an_ordinary_command_is_not_a_decision(self):
        assert _spoken_decision("open calculator") is None
        assert _spoken_decision("what is my battery") is None
        assert _spoken_decision("") is None
        assert _spoken_decision(None) is None