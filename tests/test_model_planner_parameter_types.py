"""A model proposal whose parameter types are wrong is refused, not coerced.

`ToolRegistry.validate_params` checks that required names are present and that no
unknown names are sent; it has never checked whether a value has the declared
*type*. Measured on the real registry:

    params = {"name": {"x": 1}, "schedule": ["a", "b"], "action": 42, ...}
    validate_params("schedule_task", params) == []

`schedule_task` declares every one of those as a string. A wrong-typed value that
passes validation reaches the handler, which either raises or coerces it into
something the person never asked for, and the plan that runs is not the plan the
model proposed.

The check lives in the model path rather than in the registry: the rule planner's
extractions are trusted, and tightening the shared check would change behaviour
that path depends on. This file pins the model side.
"""

from __future__ import annotations

import pytest

from jarvis.core.model_planner import ModelPlanner
from jarvis.tools import build_default_registry


@pytest.fixture()
def planner():
    return ModelPlanner(build_default_registry())


def _payload(**params):
    return {"tool": "schedule_task", "params": params, "reason": "asked for it"}


def test_a_wrong_typed_parameter_is_refused(planner):
    plan = planner._action_plan(
        "schedule something",
        _payload(name={"x": 1}, schedule=["a", "b"], action=42),
    )

    assert plan.actions == [], "a wrong-typed proposal must not become an action"
    assert plan.needs_clarification, plan.reply_kind
    assert "schedule" in (plan.clarification_question or "")


def test_a_correctly_typed_parameter_is_still_accepted(planner):
    """The check must not refuse an ordinary, well-formed proposal."""
    plan = planner._action_plan(
        "schedule something",
        _payload(name="tea", schedule="in 5 minutes", action="reminder",
                 message="tea is ready"),
    )

    # Whether this particular action is *allowed* is the permission engine's
    # business; what this asserts is that the parameter check did not refuse it.
    assert plan.reply_kind != "clarification" or "declared a" not in (
        plan.clarification_question or "")


def test_a_null_parameter_is_the_handlers_default_not_a_wrong_type(planner):
    """An explicit null asks for a default; it is not a type mismatch."""
    plan = planner._action_plan(
        "schedule something",
        _payload(name="tea", schedule="in 5 minutes", action="reminder",
                 message=None),
    )

    assert "declared a" not in (plan.clarification_question or "")


def test_the_shared_registry_check_is_unchanged(planner):
    """The rule path keeps the behaviour it was written against.

    Pinned deliberately: if someone later moves the type check into the registry,
    this test fails and they have to decide, rather than discovering it as a
    changed rule-planner behaviour.
    """
    assert planner.tools.validate_params(
        "schedule_task",
        {"name": {"x": 1}, "schedule": ["a", "b"], "action": 42},
    ) == []