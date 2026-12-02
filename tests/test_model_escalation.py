"""Cross-model escalation is a last resort, bounded, and never a bypass.

The planner asks one model for a structured proposal and, if the answer is
unusable, asks that same model once to correct it. Before escalation existed,
a second failure ended the turn. ``ModelPlanner.propose(..., escalate=...)``
lets the caller offer a *different* completion callable after that.

Escalation is a place where a permission boundary could erode, so these tests
pin the rules rather than the placement:

* it fires only after the first answer *and* the bounded correction both fail;
* it fires at most once, with a non-empty reason drawn from the real failure;
* the escalated answer is validated exactly like the first, and is not retried;
* a policy refusal produces zero escalations -- a denial is not a failure to
  escalate around;
* with no ``escalate`` (or one that returns ``None``) behaviour is unchanged.

No network and no provider config: ``complete_json`` and ``escalate`` are both
parameters, so every "model" here is a scripted stub.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.core.model_planner import ModelPlanner
from jarvis.tools import build_default_registry


@pytest.fixture()
def planner():
    return ModelPlanner(build_default_registry())


class _ScriptedModel:
    """Stands in for `complete_json`: answers in sequence, counting calls."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[str] = []

    async def __call__(self, system, user, **kwargs):
        self.calls.append(user)
        if not self.answers:
            return None
        return self.answers.pop(0)


class _ScriptedEscalator:
    """Stands in for `escalate`: records reasons, returns a scripted callable.

    ``response`` is either ``None`` (no stronger model available) or the
    ``complete_json``-like stub to hand back.
    """

    def __init__(self, response=None):
        self.response = response
        self.reasons: list[str] = []

    async def __call__(self, reason):
        self.reasons.append(reason)
        return self.response


_GOOD = {"kind": "action", "tool": "open_application",
         "params": {"app": "Calculator"}, "reason": "asked"}
_BAD = {"kind": "action", "tool": "no_such_tool_xyz", "params": {},
        "reason": "invented"}
_REFUSED = {"kind": "action", "tool": "approve_pairing", "params": {},
            "reason": "risky"}


def _run(planner, model, *, escalate=None, text="open the calculator"):
    return asyncio.run(
        planner.propose(text, complete_json=model, escalate=escalate))


class TestEscalationFiresAfterTwoFailures:
    def test_unusable_then_failed_correction_escalates_once_with_a_reason(
            self, planner):
        primary = _ScriptedModel(_BAD, _BAD)
        stronger = _ScriptedModel(_GOOD)
        escalate = _ScriptedEscalator(stronger)

        _run(planner, primary, escalate=escalate)

        assert len(primary.calls) == 2, (
            "the primary model should have been asked once, then corrected "
            "once -- escalation is not a substitute for the correction")
        assert len(escalate.reasons) == 1, (
            f"escalate must be called exactly once, saw {len(escalate.reasons)}")
        assert escalate.reasons[0].strip(), "the reason must not be empty"
        assert "no_such_tool_xyz" in escalate.reasons[0], (
            "the reason should name the concrete problem, not a generic "
            f"'failed': {escalate.reasons[0]!r}")

    def test_a_good_escalated_answer_is_used(self, planner):
        primary = _ScriptedModel(_BAD, _BAD)
        stronger = _ScriptedModel(_GOOD)
        escalate = _ScriptedEscalator(stronger)

        plan = _run(planner, primary, escalate=escalate)

        assert plan.actions, "the escalated model's valid answer was not used"
        assert plan.actions[0].tool == "open_application"
        assert plan.actions[0].params == {"app": "Calculator"}
        assert len(stronger.calls) == 1, (
            "the escalated model gets exactly one attempt")

    def test_an_unreachable_primary_model_escalates(self, planner):
        # "No answer at all" is a transport failure the correction path does
        # not retry; escalation is offered it, with a reason that says so.
        primary = _ScriptedModel(None)
        escalate = _ScriptedEscalator(_ScriptedModel(_GOOD))

        plan = _run(planner, primary, escalate=escalate)

        assert plan.actions, "an escalated answer after model-unavailable was not used"
        assert escalate.reasons == ["model unavailable"]


class TestEscalationIsBoundedAndNotABypass:
    def test_a_failed_escalated_answer_is_rejected_with_no_third_attempt(
            self, planner):
        primary = _ScriptedModel(_BAD, _BAD)
        stronger = _ScriptedModel(_BAD)
        escalate = _ScriptedEscalator(stronger)

        plan = _run(planner, primary, escalate=escalate)

        assert not plan.actions, "an unusable escalated answer must not produce an action"
        # The reply names the gap truthfully: `_BAD` proposes a tool this build
        # does not have, so the terminal kind is `capability_missing` (naming
        # `no_such_tool_xyz`), not the vaguer `not_understood`. The escalation
        # contract this test protects is the *bounding* below, not the wording.
        assert plan.reply_kind == "capability_missing"
        assert len(escalate.reasons) == 1, "escalation must not loop"
        # Primary tried twice (ask + correction), escalated once; nothing else.
        assert len(stronger.calls) == 1

    def test_a_policy_refusal_never_escalates(self, planner):
        # A refused *risk tier* is a usable answer that the downstream gate
        # declines. Escalating here would be asking a stronger model to
        # override a policy decision, which is the bypass this forbids.
        primary = _ScriptedModel(_REFUSED)
        escalate = _ScriptedEscalator(_ScriptedModel(_GOOD))

        plan = _run(planner, primary, escalate=escalate)

        assert plan.reply_kind == "declined", (
            f"expected the refusal to stand, saw {plan.reply_kind!r}")
        assert not plan.actions
        assert escalate.reasons == [], (
            "a policy refusal must produce ZERO escalation calls, saw "
            f"{escalate.reasons!r}")
        assert len(primary.calls) == 1, "a refusal must not be re-asked either"

    def test_a_usable_escalated_risky_proposal_is_still_refused(self, planner):
        # The escalated model has no more authority: a DESTRUCTIVE proposal
        # is declined by the same downstream gate that would decline it from
        # the primary model.
        primary = _ScriptedModel(_BAD, _BAD)
        escalate = _ScriptedEscalator(_ScriptedModel(_REFUSED))

        plan = _run(planner, primary, escalate=escalate)

        assert not plan.actions, "an escalated risky proposal must not run"
        assert plan.reply_kind == "declined"


class TestNoEscalationAvailableIsUnchangedBehaviour:
    def test_escalate_returning_none_keeps_the_original_failure(self, planner):
        primary = _ScriptedModel(_BAD, _BAD)
        escalate = _ScriptedEscalator(None)  # no stronger model configured

        plan = _run(planner, primary, escalate=escalate)

        assert len(escalate.reasons) == 1
        assert not plan.actions
        assert plan.reply_kind == "capability_missing"
        assert "no_such_tool_xyz" in plan.direct_reply

    def test_no_escalate_parameter_behaves_as_before(self, planner):
        primary = _ScriptedModel(_BAD, _BAD)

        plan = _run(planner, primary)  # escalate defaults to None

        assert not plan.actions
        assert plan.reply_kind == "capability_missing"
        assert len(primary.calls) == 2, "the correction still happens"

    def test_a_good_first_answer_never_escalates(self, planner):
        primary = _ScriptedModel(_GOOD)
        escalate = _ScriptedEscalator(_ScriptedModel(_BAD))

        plan = _run(planner, primary, escalate=escalate)

        assert plan.actions
        assert len(primary.calls) == 1, "a usable first answer must not be re-asked"
        assert escalate.reasons == [], "a usable first answer must not escalate"
