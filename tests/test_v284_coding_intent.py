"""The product's headline sentence reached no capability at all.

"Fix the failing feature in this project" is the workflow the whole product is
about, and it routed to `unknown`: it names no agent, and the existing `_coding`
rule needs a code noun that "project" is not. Every tool needed to do the work was
registered and correctly gated -- `propose_code_fix` (LOW, read-only),
`apply_code_fix` (EXTERNAL, confirmed), `run_workspace_tests`, `search_code` --
with nothing routing to the first of them.

The route goes to the *proposer*, not the applier: proposing returns a diff and
writes nothing, so a spoken sentence cannot change a file by itself. Applying stays
a separate, confirmation-gated step.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def planner():
    from jarvis.core.orchestrator import JarvisCore

    return JarvisCore().planner


@pytest.mark.parametrize("sentence", [
    "fix the failing feature in this project",
    "fix the failing test",
    "repair the broken build",
    "resolve the error in the tests",
])
def test_a_fix_request_reaches_the_proposer(planner, sentence):
    plan = planner.parse(sentence)
    assert plan.intent == "propose_code_fix", (
        f"{sentence!r} routed to {plan.intent!r}; the product's headline request "
        "must reach the coding proposer")
    assert plan.actions and plan.actions[0].tool == "propose_code_fix"


def test_the_route_proposes_and_does_not_apply(planner):
    """A spoken sentence must not be able to change a file by itself."""
    plan = planner.parse("fix the failing feature in this project")
    tool = plan.actions[0].tool
    assert tool == "propose_code_fix"
    assert tool != "apply_code_fix", (
        "routing a sentence straight to apply would let speech write files")


def test_the_proposer_is_registered_and_read_only():
    """A route to an unregistered or confirmation-gated proposer is a dead end."""
    from jarvis.tools import build_default_registry

    registry = build_default_registry()
    assert "propose_code_fix" in registry.names()
    spec = registry.get("propose_code_fix")
    assert not spec.requires_confirmation, "proposing is a read; it must not need approval"
    assert spec.risk.name == "LOW", f"propose_code_fix is {spec.risk}, expected LOW"
    applied = registry.get("apply_code_fix")
    assert applied.requires_confirmation, "applying a change must ask first"


def test_fix_requests_did_not_steal_neighbouring_routes(planner):
    """Widening a rule must not capture sentences that already worked."""
    assert planner.parse("list the files").intent == "list_directory"
    assert planner.parse("what time is it").intent == "time"
    assert planner.parse("open Calculator").intent == "open_app"
    assert planner.parse("what changed in this project").intent == "laptop_center_project_status"

def test_a_prompt_request_is_not_a_fix_request(planner):
    """Regression caught by the existing cockpit suite.

    "build me an agent prompt to fix the bug" contains a fix verb and a bug noun,
    so the fix rule captured it -- while the cockpit rule that actually owns this
    phrasing runs later in the chain and never got the chance. A prompt is not a
    patch.
    """
    plan = planner.parse("build me an agent prompt to fix the bug")
    assert plan.intent == "laptop_center_agent_prompt", (
        f"a prompt request was captured by {plan.intent!r}")

@pytest.mark.parametrize("sentence", [
    "ask claude to fix the failing tests",
    "have the coding agent fix the broken build",
])
def test_a_named_agent_still_reaches_the_coding_agent(planner, sentence):
    """Second regression, caught by the Phase 39 suite.

    A sentence that names a coding agent is a request for *that agent*. The fix
    rule caught these because they also carry a fix verb and a bug noun, and the
    more specific request has to win.
    """
    plan = planner.parse(sentence)
    assert plan.intent == "run_coding_agent", (
        f"a sentence naming an agent was captured by {plan.intent!r}")