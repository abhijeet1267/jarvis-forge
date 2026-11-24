"""A follow-up can name the mission this conversation produced.

"Continue that mission" is a pronoun. On a board with several open missions it is
ambiguous, and the tool is right to refuse rather than guess -- so the
conversation supplies the id it knows, and the planner routes a sentence that
names one.

Two things are deliberately *not* done here:
* the pronoun is never resolved to a mission from another session;
* supplying the id grants no authority -- resuming goes through the gated
  `resume_project_mission`, so a step needing a person still parks.
"""

from __future__ import annotations

import pytest

from jarvis.core.planner import RulePlanner
from jarvis.tools import build_default_registry

@pytest.fixture()
def planner():
    return RulePlanner(build_default_registry())

def test_a_named_mission_resumes_through_the_gated_tool(planner):
    intent = planner._resume_mission("resume mission MIS-abc12345",
                                     "resume mission MIS-abc12345")

    assert intent is not None
    assert intent.tool == "resume_project_mission"
    assert intent.params == {"mission_id": "MIS-abc12345"}

def test_continue_that_mission_alone_is_not_routed(planner):
    """Without an id the sentence is ambiguous; the conversation supplies one."""
    assert planner._resume_mission("continue that mission", "continue that mission") is None

def test_the_rule_does_not_fire_on_an_unrelated_sentence(planner):
    assert planner._resume_mission("open Safari", "open Safari") is None
    assert planner._resume_mission("write a file called a.txt", "write a file called a.txt") is None

def test_the_conversation_substitutes_the_mission_it_produced():
    """The pronoun is resolved from this session's own history, not a global one."""
    from jarvis.voice.session import VoiceSession
    from jarvis.core.orchestrator import JarvisCore

    session = VoiceSession(JarvisCore(), tts=None)
    session.last_mission_id = "MIS-fromthisconv"

    resolved = session._mission_with_context("continue that mission")

    assert "MIS-fromthisconv" in resolved
    assert resolved.startswith("resume mission")

def test_a_second_session_resolves_nothing():
    """Session isolation: a fresh conversation has no mission to continue."""
    from jarvis.voice.session import VoiceSession
    from jarvis.core.orchestrator import JarvisCore

    fresh = VoiceSession(JarvisCore(), tts=None)

    assert fresh._mission_with_context("continue that mission") == "continue that mission"

def test_an_explicitly_named_mission_is_not_overwritten():
    """If the sentence already names one, the conversation must not replace it."""
    from jarvis.voice.session import VoiceSession
    from jarvis.core.orchestrator import JarvisCore

    session = VoiceSession(JarvisCore(), tts=None)
    session.last_mission_id = "MIS-old"

    resolved = session._mission_with_context("resume mission MIS-newsession1")

    assert "MIS-newsession1" in resolved
    assert "MIS-old" not in resolved
