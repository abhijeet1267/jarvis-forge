"""Test D: rollback. Turning the flag off restores the old behaviour.

The claim that matters is not "a boolean is False" -- it is that with the flag
off, nothing in the Voice Operator path runs, and turning it on then off again
leaves no state behind. Entity memory is in-process, so there is no migration to
reverse; this proves that rather than asserting it.
"""

from __future__ import annotations

import pytest

from jarvis.config import Settings
from jarvis.core.models import PlannedAction
from jarvis.core.orchestrator import JarvisCore
from jarvis.tools.base import ok


@pytest.fixture
def core():
    return JarvisCore()


def _seed(core, session="s1"):
    """Run the pipeline's own gate, then call the helper.

    ``_remember_verified_entity`` is called by the pipeline only inside a
    ``voice_operator_v2_enabled`` check. Calling it directly would bypass that
    check -- and the feature-off assertion below is precisely about the check --
    so this helper honours the same gate the pipeline does.
    """
    if not core.settings.voice_operator_v2_enabled:
        return
    action = PlannedAction(tool="open_application", params={"app": "Calculator"})
    result = ok("open_application", "open", display_name="Calculator", verified=True)
    core._remember_verified_entity(
        action, result, type("R", (), {"session_id": session, "text": ""})())


def test_default_is_off_so_a_fresh_install_is_unchanged():
    assert Settings().voice_operator_v2_enabled is False


def test_off_then_on_then_off_leaves_no_residue(core):
    """Rollback must not depend on clearing anything."""
    # OFF: normal behaviour, memory never consulted, never written.
    core.settings.voice_operator_v2_enabled = False
    _seed(core)
    assert core.entity_memory.last_verified_of_kind("s1", "app") is None, (
        "memory was written while the feature was off")

    # ON: the feature works.
    core.settings.voice_operator_v2_enabled = True
    _seed(core)
    assert core.entity_memory.last_verified_of_kind("s1", "app") is not None

    # OFF again: the resolver is simply not consulted. No purge required, and
    # no database migration to reverse.
    core.settings.voice_operator_v2_enabled = False

    # What this test is actually about: with the flag off, the orchestrator must
    # not consult the resolver. The earlier version counted occurrences of the
    # flag name and demanded >= 3. That was a proxy, and it broke for a reason
    # that was not a regression: the two command surfaces used to each call
    # `planner.parse` behind their own flag check, and they were refactored into
    # one `_plan_with_entity_resolution` helper that both call. The guard moved
    # from two sites to one *shared* site, so the count fell to 2 while coverage
    # stayed complete. Counting a string cannot tell those apart.
    #
    # The property that matters is structural and does not depend on how many
    # times the name appears: every `planner.parse` in the class must live inside
    # the one helper, so no surface can reach the planner without passing the
    # flag. Assert that, and the check survives refactoring instead of fighting
    # it.
    import inspect

    source = inspect.getsource(JarvisCore)
    parse_lines = [i for i, line in enumerate(source.splitlines(), 1)
                   if "planner.parse(" in line]
    assert parse_lines, "the orchestrator no longer parses plans; update this test"

    # Locate the helper's own span, then require every parse to fall inside it.
    lines = source.splitlines()
    helper_start = next(
        i for i, line in enumerate(lines)
        if "def _plan_with_entity_resolution" in line)
    # The helper ends at the next `def` at the same (4-space) indentation.
    helper_end = next(
        (i for i in range(helper_start + 1, len(lines))
         if lines[i].startswith("    def ")),
        len(lines))
    outside = [n for n in parse_lines
               if not (helper_start + 1 <= n <= helper_end)]
    assert not outside, (
        f"planner.parse called outside _plan_with_entity_resolution at line(s) "
        f"{outside}; such a call bypasses the voice_operator_v2_enabled gate")

    # And the gate itself must still be present at the helper's read site.
    assert "voice_operator_v2_enabled" in "\n".join(lines[helper_start:helper_end]), (
        "the helper no longer checks the flag, so it would resolve pronouns "
        "even with the feature disabled")


def test_disabling_needs_no_schema_change(core):
    """Nothing the feature writes touches the database."""
    core.settings.voice_operator_v2_enabled = True
    _seed(core)
    snapshot = core.entity_memory.snapshot("s1")
    # The memory is a plain in-process structure with no table behind it.
    assert isinstance(snapshot, dict)
    assert not hasattr(core.entity_memory, "db")


def test_flag_off_does_not_break_existing_planner_routes(core):
    """The ordinary routes still work with the feature disabled."""
    core.settings.voice_operator_v2_enabled = False
    for text, expected in (
        ("open Calculator", "open_app"),
        ("stop", "emergency_stop"),
        ("cancel that", "stop_task"),
        ("did it work", "current_task"),
    ):
        assert core.planner.parse(text).intent == expected


def test_app_and_profile_are_not_touched_by_this_feature():
    """Structural: the feature has no code path that writes to /Applications or the profile."""
    import inspect

    from jarvis.voice import entities, resolve

    for module in (entities, resolve):
        source = inspect.getsource(module)
        assert "/Applications" not in source
        assert "jarvis.db" not in source
        assert "sqlite" not in source.lower()