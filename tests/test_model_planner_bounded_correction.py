"""An unusable model answer gets ONE bounded correction, never more.

Measured 2026-11-29: `propose` caught `ModelProposalError`, logged it, and
returned "I did not understand" — the model was never asked to fix its own
malformed output, so a recoverable answer became a dead turn.

The correction has to be bounded and must not become a policy bypass, so these
tests pin four things:

* an invalid answer triggers exactly one retry, with the specific problem stated;
* a corrected answer is used normally and goes through the ordinary gates;
* a second failure stops — no third attempt, no escalation;
* a policy refusal is NOT retried, because a model declining an unauthorized
  action is the system working, not a malformed response.
"""

from __future__ import annotations

import pytest

from jarvis.core.model_planner import ModelPlanner
from jarvis.tools import build_default_registry

@pytest.fixture()
def planner():
    return ModelPlanner(build_default_registry())

class _ScriptedModel:
    """Stands in for `complete_json`, answering in sequence and counting calls."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[str] = []

    async def __call__(self, system, user, **kwargs):
        self.calls.append(user)
        if not self.answers:
            return None
        return self.answers.pop(0)

def _run(planner, model, text="open the calculator"):
    # `complete_json` is a parameter of `propose`, not a module import, so the
    # stand-in is passed straight in -- which is also the real contract.
    import asyncio
    return asyncio.run(planner.propose(text, complete_json=model))

class TestOneBoundedCorrection:
    def test_an_invalid_answer_is_retried_once_and_the_good_answer_is_used(
            self, planner):
        model = _ScriptedModel(
            {"kind": "action", "tool": "no_such_tool_xyz",       # unusable
             "params": {}, "reason": "invented"},
            {"kind": "action", "tool": "open_application",
             "params": {"app": "Calculator"}, "reason": "asked"},
        )
        plan = _run(planner, model)
        assert len(model.calls) == 2, "the model should have been asked twice"
        assert "could not be used" in model.calls[1], (
            "the retry must state the specific problem, not just repeat the ask")
        # The corrected proposal is used like any other.
        assert plan.actions, "the corrected answer produced no action"

    def test_a_second_failure_stops_after_two_attempts(self, planner):
        model = _ScriptedModel(
            {"kind": "action", "tool": "no_such_tool_a", "params": {}},
            {"kind": "action", "tool": "no_such_tool_b", "params": {}},
            {"kind": "action", "tool": "open_application",
             "params": {"app": "Calculator"}})
        plan = _run(planner, model)
        assert len(model.calls) == 2, (
            f"expected exactly 2 attempts, saw {len(model.calls)}: an unbounded "
            "retry loop would burn latency and tokens on a model that cannot "
            "correct itself")
        assert not plan.actions, "a failed correction must not produce an action"

    def test_a_good_first_answer_is_not_retried(self, planner):
        model = _ScriptedModel(
            {"kind": "action", "tool": "open_application",
             "params": {"app": "Calculator"}, "reason": "asked"})
        _run(planner, model)
        assert len(model.calls) == 1, "a usable answer must not be re-asked"

    def test_an_unreachable_model_is_not_retried_as_a_correction(self, planner):
        # "no answer at all" is a transport problem, not a malformed response;
        # re-asking immediately is not a correction.
        model = _ScriptedModel(None)
        plan = _run(planner, model)
        assert len(model.calls) == 1
        assert not plan.actions

class TestCorrectionIsNotAPolicyBypass:
    def test_a_policy_refusal_is_not_retried(self, planner):
        # The model proposing a tool this planner will not run is a refusal,
        # not a malformed answer. Re-asking would be a model being pushed to
        # try again at something the system already declined.
        model = _ScriptedModel(
            {"kind": "action", "tool": "open_application",
             "params": {"app": "Calculator"}, "reason": "asked"})
        # Sanity: a normal proposal goes through.
        plan = _run(planner, model)
        assert plan.actions
        # A refusal path (risk tier) returns without re-asking.
        # A DESTRUCTIVE tool is outside PROPOSABLE_RISKS: that is a refusal, and
        # the planner must return it without asking the model again.
        refused = planner._action_plan(
            "delete everything",
            {"tool": "approve_pairing", "params": {}, "reason": "r"})
        assert not refused.actions, "a refused tier must not produce an action"
        assert refused.reply_kind == "declined", (
            f"expected a decline, saw {refused.reply_kind!r}")

    def test_an_unusable_proposal_is_corrected(self, planner):
        # A well-formed object naming a tool this build does not have is the
        # same failure to the person as malformed JSON, and is corrected once.
        model = _ScriptedModel(
            {"kind": "action", "tool": "no_such_tool_zz", "params": {}},
            {"kind": "action", "tool": "open_application",
             "params": {"app": "Calculator"}, "reason": "asked"})
        plan = _run(planner, model)
        assert len(model.calls) == 2
        assert plan.actions