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
from jarvis.voice.session import VoiceSession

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

# -- a file pronoun resolves to the file this conversation touched ----------

def _response_with(tool: str, output: dict):
    """A response carrying one successful action, as the turn would see it."""
    import types

    action = types.SimpleNamespace(ok=True, tool=tool, output=output)
    return types.SimpleNamespace(actions=[action])

def test_a_written_file_becomes_the_reference(tmp_path):
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.voice.session import VoiceSession

    session = VoiceSession(JarvisCore(), tts=None)
    target = str(tmp_path / "note.txt")

    session._track_file(_response_with("write_file", {"path": target}))

    assert session.last_file_path == target
    assert session.last_file_written is True

def test_a_read_file_is_a_reference_but_not_a_write(tmp_path):
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.voice.session import VoiceSession

    session = VoiceSession(JarvisCore(), tts=None)
    target = str(tmp_path / "note.txt")

    session._track_file(_response_with("read_file", {"path": target}))

    assert session.last_file_path == target
    assert session.last_file_written is False

def test_a_failed_action_does_not_become_a_reference(tmp_path):
    """A path a tool *tried* and failed to reach is not something to act on."""
    import types

    from jarvis.core.orchestrator import JarvisCore
    from jarvis.voice.session import VoiceSession

    session = VoiceSession(JarvisCore(), tts=None)
    action = types.SimpleNamespace(ok=False, tool="write_file",
                                   output={"path": str(tmp_path / "x.txt")})

    session._track_file(types.SimpleNamespace(actions=[action]))

    assert session.last_file_path == ""

def test_read_that_rewrites_to_the_shape_the_planner_accepts():
    """"read that /tmp/x" is not a sentence the read rule recognises."""
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.voice.session import VoiceSession

    session = VoiceSession(JarvisCore(), tts=None)
    session.last_file_path = "/tmp/x.txt"

    assert session._file_with_context("read that") == "read /tmp/x.txt"
    assert session._file_with_context("open it") == "open /tmp/x.txt"

def test_a_sentence_naming_its_own_target_is_left_alone():
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.voice.session import VoiceSession

    session = VoiceSession(JarvisCore(), tts=None)
    session.last_file_path = "/tmp/x.txt"

    assert session._file_with_context("read /tmp/other.txt") == "read /tmp/other.txt"

def test_no_reference_means_no_rewrite():
    """With nothing tracked, the sentence stands and its own refusal is honest."""
    from jarvis.core.orchestrator import JarvisCore
    from jarvis.voice.session import VoiceSession

    session = VoiceSession(JarvisCore(), tts=None)

    assert session._file_with_context("read that") == "read that"

# -- an artifact pronoun resolves to the artifact this turn produced --------

def test_a_named_asset_id_routes_to_the_stored_artifact(planner):
    intent = planner._open_artifact("open artifact ASSET-abc123",
                                    "open artifact ASSET-abc123")

    assert intent is not None
    assert intent.tool == "read_design_asset"
    assert intent.params == {"asset_id": "ASSET-abc123"}

def test_a_bare_artifact_pronoun_asks_instead_of_guessing(planner):
    """Asset ids are opaque; a filename guess would read the wrong artifact."""
    intent = planner._open_artifact("open that report", "open that report")

    assert intent is not None
    assert intent.tool == "" or not intent.params, "it must not invent an id"
    assert "Which artifact" in (intent.note or "")

def test_an_artifact_is_tracked_only_from_a_tool_result():
    import types

    from jarvis.core.orchestrator import JarvisCore
    from jarvis.voice.session import VoiceSession

    session = VoiceSession(JarvisCore(), tts=None)
    action = types.SimpleNamespace(ok=True, tool="write_research_brief",
                                   output={"asset_id": "ASSET-x1"})

    session._track_artifact(types.SimpleNamespace(actions=[action]))

    assert session.last_artifact_id == "ASSET-x1"

def test_a_failed_artifact_action_is_not_a_reference():
    import types

    from jarvis.core.orchestrator import JarvisCore
    from jarvis.voice.session import VoiceSession

    session = VoiceSession(JarvisCore(), tts=None)
    action = types.SimpleNamespace(ok=False, tool="write_research_brief",
                                   output={"asset_id": "ASSET-x1"})

    session._track_artifact(types.SimpleNamespace(actions=[action]))

    assert session.last_artifact_id == ""

def test_which_apps_are_running_observes_instead_of_listing(planner):
    """"which apps are running" asks what is running, not what could be launched.

    This test used to require `get_running_applications` for that phrasing --
    which answered "I know 16 applications on this machine", the catalogue.
    `get_app_status` observes each app's process and names the running ones.
    The catalogue question keeps the catalogue tool.
    """
    for phrase in ("which apps are running", "which applications are open"):
        intent = planner._list_apps(phrase, phrase)
        assert intent is not None, phrase
        assert intent.tool == "get_app_status", phrase

    for phrase in ("show apps", "list apps"):
        intent = planner._list_apps(phrase, phrase)
        assert intent is not None, phrase
        assert intent.tool == "get_running_applications", phrase

def test_asking_about_apps_does_not_open_one(planner):
    """A listing question must not become a launch."""
    intent = planner._list_apps("which apps are running", "which apps are running")

    assert intent is not None and intent.tool != "open_application"

def test_a_read_only_bare_and_sentence_runs_both_halves():
    """"check my battery and storage" now answers both.

    It previously ran one route and disclosed the omission. The conjunction is
    split now because the guard is the risk of every clause, not the word "and":
    nothing above READ may appear in either half.
    """
    import asyncio

    from jarvis.core.models import CommandRequest
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    response = asyncio.run(core.handle(CommandRequest(
        text="Jarvis, check my battery and storage", source="native",
        device_id="laptop_main", session_id="compound")))

    tools = [a.tool for a in response.actions]
    assert tools == ["get_battery_status", "check_storage"], tools
    assert "did not do that part" not in response.reply

def test_a_bare_and_never_splits_a_consequential_request():
    """The reason the split was narrowed in the first place must still hold."""
    import asyncio

    from jarvis.core.models import CommandRequest
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    response = asyncio.run(core.handle(CommandRequest(
        text="Jarvis, check my battery and delete my files", source="native",
        device_id="laptop_main", session_id="mixed")))

    tools = [a.tool for a in response.actions]
    assert "delete_file" not in tools, f"a mixed-risk sentence was split: {tools}"
    assert tools == ["get_battery_status"]

def test_a_filename_containing_and_is_one_target(tmp_path):
    """\"Research and Development.pdf\" is a name, not two requests."""
    from jarvis.core.planner import RulePlanner
    from jarvis.tools import build_default_registry

    planner = RulePlanner(build_default_registry())
    plan = planner.parse("Jarvis, open Research and Development.pdf")

    tools = [a.tool for a in plan.actions]
    assert len(tools) <= 1, f"a filename was split on its \"and\": {tools}"

def test_a_plain_sentence_gains_no_false_disclosure():
    import asyncio

    from jarvis.core.models import CommandRequest
    from jarvis.core.orchestrator import JarvisCore

    core = JarvisCore()
    response = asyncio.run(core.handle(CommandRequest(
        text="Jarvis, check my battery", source="native",
        device_id="laptop_main", session_id="plain")))

    assert "did not do that part" not in response.reply

def test_why_is_my_mac_slow_answers_without_a_model(planner):
    """"Why is my Mac slow" needed an LLM to read two READ tools."""
    intent = planner._slow_mac("why is my mac slow", "why is my mac slow")

    assert intent is not None
    assert intent.tool == "system_status", (
        "the rule names one tool; the process list is added as its companion")

def test_slow_mac_gathers_both_sides_of_the_answer():
    """Load says the machine is busy; the process list says what is busy."""
    from jarvis.core.planner import RulePlanner
    from jarvis.tools import build_default_registry

    planner = RulePlanner(build_default_registry())
    plan = planner.parse("Jarvis, why is my mac slow")

    assert [a.tool for a in plan.actions] == ["system_status", "laptop_processes"]

def test_an_unrelated_sentence_is_not_a_slow_mac_question(planner):
    assert planner._slow_mac("open Safari", "open Safari") is None


# ---------------------------------------------------------------------------
# "open that report" resolves the artifact the conversation produced
# ---------------------------------------------------------------------------

class _ArtifactSession:
    """The rewrite alone -- no orchestrator, no browser, no file system."""

    _artifact_with_context = VoiceSession._artifact_with_context

    def __init__(self, artifact_id: str) -> None:
        self.last_artifact_id = artifact_id

@pytest.mark.parametrize(
    "said,expected",
    [
        ("open that report", "open artifact ASSET-abc123"),
        ("open it", "open artifact ASSET-abc123"),
        ("show me that artifact", "open artifact ASSET-abc123"),
        ("read the report", "open artifact ASSET-abc123"),
        # The wake word is part of the sentence and is kept; only the clause
        # naming the artifact is rewritten.
        ("Jarvis open that report", "Jarvis open artifact ASSET-abc123"),
    ],
)
def test_a_follow_up_resolves_to_the_tracked_artifact(said, expected):
    """"open that report" asked which artifact, though the id was known.

    `last_artifact_id` was set by every turn that produced an artifact and never
    read, so the reference existed and nothing consumed it. The rewrite puts it
    in the shape the planner's artifact rule accepts.
    """
    session = _ArtifactSession("ASSET-abc123")

    assert session._artifact_with_context(said) == expected

def test_an_explicit_asset_id_is_never_overwritten():
    """A typed id is the person's own words and outranks what we remember."""
    session = _ArtifactSession("ASSET-tracked")

    assert (session._artifact_with_context("open artifact ASSET-explicit999")
            == "open artifact ASSET-explicit999")

@pytest.mark.parametrize(
    "said",
    ["write a research brief for this project", "what is my battery",
     "open Safari", "check my storage"],
)
def test_an_unrelated_sentence_is_left_alone(said):
    """The rewrite must not turn every sentence into an artifact read."""
    session = _ArtifactSession("ASSET-abc123")

    assert session._artifact_with_context(said) == said

def test_with_no_tracked_artifact_the_sentence_is_unchanged():
    session = _ArtifactSession("")

    assert session._artifact_with_context("open that report") == "open that report"
