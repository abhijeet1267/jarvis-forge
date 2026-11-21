"""V2 end-to-end: a pronoun resolves only from a VERIFIED observation.

Drives the real ``JarvisCore`` and its real entity memory. The flag is exercised
by setting it on the instance's settings, which is the same object the
orchestrator reads at the two call sites.
"""

from __future__ import annotations

import pytest

from jarvis.config import Settings
from jarvis.core.models import CommandRequest, PlannedAction
from jarvis.core.orchestrator import JarvisCore
from jarvis.tools.base import fail, ok, unverified


@pytest.fixture
def core():
    return JarvisCore()


def _request(text: str = "close it", session: str = "s1") -> CommandRequest:
    return CommandRequest(text=text, session_id=session)


def test_flag_defaults_off():
    """The shipped default must be the old behaviour."""
    assert Settings().voice_operator_v2_enabled is False


def test_memory_exists_on_the_core(core):
    assert core.entity_memory is not None


def test_verified_open_is_remembered(core):
    core.settings.voice_operator_v2_enabled = True
    action = PlannedAction(tool="open_application", params={"app": "Calculator"})
    result = ok("open_application", "Calculator is open on your mac machine.",
                display_name="Calculator", verified=True)
    core._remember_verified_entity(action, result, _request("open Calculator"))

    from jarvis.voice.resolve import describe_resolution

    info = describe_resolution("close it", core.entity_memory, "s1", kind="app")
    assert info["resolved"] == "close Calculator"


def test_unverified_open_is_not_remembered(core):
    """A handler that could not confirm the app must not seed a later target."""
    core.settings.voice_operator_v2_enabled = True
    action = PlannedAction(tool="open_application", params={"app": "Calculator"})
    result = unverified("open_application", "told to open, could not confirm",
                        display_name="Calculator")
    core._remember_verified_entity(action, result, _request("open Calculator"))

    from jarvis.voice.resolve import describe_resolution

    assert describe_resolution("close it", core.entity_memory, "s1", kind="app")["resolved"] is None


def test_failed_open_is_not_remembered(core):
    core.settings.voice_operator_v2_enabled = True
    action = PlannedAction(tool="open_application", params={"app": "Calculator"})
    result = fail("open_application", "not installed", display_name="Calculator")
    core._remember_verified_entity(action, result, _request("open Calculator"))

    from jarvis.voice.resolve import describe_resolution

    assert describe_resolution("close it", core.entity_memory, "s1", kind="app")["resolved"] is None


def test_other_tools_are_not_recorded_as_apps(core):
    core.settings.voice_operator_v2_enabled = True
    action = PlannedAction(tool="list_files", params={})
    result = ok("list_files", "listed", display_name="Whatever", verified=True)
    core._remember_verified_entity(action, result, _request())

    from jarvis.voice.resolve import describe_resolution

    assert describe_resolution("close it", core.entity_memory, "s1", kind="app")["resolved"] is None


def test_session_isolation(core):
    core.settings.voice_operator_v2_enabled = True
    action = PlannedAction(tool="open_application", params={"app": "Calculator"})
    result = ok("open_application", "open", display_name="Calculator", verified=True)
    core._remember_verified_entity(action, result, _request(session="s1"))

    from jarvis.voice.resolve import describe_resolution

    assert describe_resolution("close it", core.entity_memory, "s2", kind="app")["resolved"] is None


def test_memory_fault_never_breaks_a_command(core):
    """A memory failure must not turn a successful command into a failure."""
    core.settings.voice_operator_v2_enabled = True

    class Boom:
        def record(self, *a, **k):
            raise RuntimeError("memory is broken")

    core.entity_memory = Boom()
    action = PlannedAction(tool="open_application", params={"app": "Calculator"})
    result = ok("open_application", "opened", display_name="Calculator", verified=True)
    core._remember_verified_entity(action, result, _request())  # must not raise


def test_pronoun_refusal_text_is_still_present_in_planner():
    """The refusal this feature extends must not have been deleted."""
    from jarvis.core import planner as planner_module

    with open(planner_module.__file__, "r", encoding="utf-8") as handle:
        text = handle.read()
    assert "Never infer a broad target from a vague pronoun" in text


def test_resolution_is_a_fallback_not_a_prepass(core):
    """A rule the planner already understands must not be rewritten away.

    Resolution used to run *before* planning and rewrite every pronoun. A
    pronoun is an ordinary English word, so sentences the rule chain handles
    correctly -- "did it work" (``current_task``), "cancel that"
    (``stop_task``), "what time is it" (``time``) -- had their pronoun
    substituted and were re-parsed into ``unknown``. Resolution must run only
    when the spoken sentence reached no goal on its own.
    """
    core.settings.voice_operator_v2_enabled = True
    core.entity_memory.record("s1", "app", "Finder", verified=True, evidence="process")

    for text, expected_intent in (
        ("did it work", "current_task"),
        ("did that work", "current_task"),
        ("cancel that", "stop_task"),
        ("stop this", "stop_task"),
        ("what time is it", "time"),
    ):
        plan = core._plan_with_entity_resolution(_request(text))
        assert plan.intent == expected_intent, (
            f"{text!r} was rewritten away from {expected_intent!r} to {plan.intent!r}")


def test_resolution_still_handles_a_bare_pronoun(core):
    """The case the feature exists for -- a pronoun the rules refuse -- resolves."""
    core.settings.voice_operator_v2_enabled = True
    core.entity_memory.record("s1", "app", "Finder", verified=True, evidence="process")

    plan = core._plan_with_entity_resolution(_request("close it"))
    assert plan.intent == "close_app"
    assert plan.actions and plan.actions[0].params.get("app") == "finder"


def test_fallback_off_leaves_pronoun_refused(core):
    """With the flag off, the same pronoun plan is the planner's own refusal."""
    core.settings.voice_operator_v2_enabled = False
    core.entity_memory.record("s1", "app", "Finder", verified=True, evidence="process")

    plan = core._plan_with_entity_resolution(_request("close it"))
    assert plan.intent == "unknown"
    assert plan.reply_kind == "not_understood"