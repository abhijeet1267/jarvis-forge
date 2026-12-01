"""Asking about the page itself must reach the page, not the model.

Measured defect: "what is this page called" routed to `ask_question`, which has no
browser session in hand, so the model answered with a dictionary definition of the
phrase. The controller could always answer (`page_title`, `current_url`); neither
had a tool, so there was nothing to route to. `browser_page_info` is that tool.

The distinction these tests protect: a question about the page's *identity* (title,
address) is `browser_page_info`; a question about the page's *content* stays
`browser_read`. Collapsing them would either lose the title or start dumping body
text when someone asked for a URL.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def planner():
    from jarvis.core.orchestrator import JarvisCore

    return JarvisCore().planner


@pytest.mark.parametrize("sentence", [
    "what is this page called",
    "what is the title of this page",
    "which website am i on",
    "give me the url",
    "what is the url",
])
def test_identity_questions_route_to_page_info(planner, sentence):
    plan = planner.parse(sentence)
    assert plan.intent == "browser_page_info", (
        f"{sentence!r} routed to {plan.intent!r}; a page-identity question must not "
        "fall through to the model, which answers it with a dictionary definition")
    assert plan.actions and plan.actions[0].tool == "browser_page_info"


@pytest.mark.parametrize("sentence", [
    "read this page",
    "what does this page say",
])
def test_content_questions_stay_on_read(planner, sentence):
    """The identity rule must not swallow the read route."""
    plan = planner.parse(sentence)
    assert plan.intent == "browser_read", (
        f"{sentence!r} routed to {plan.intent!r}; a content question is still a read")


def test_page_info_is_a_registered_read_only_tool():
    """A route to a tool nobody registered is the dead-end this project keeps removing."""
    from jarvis.tools import build_default_registry

    registry = build_default_registry()
    assert "browser_page_info" in registry.names()
    spec = next(s for s in registry.all() if s.name == "browser_page_info")
    assert not spec.requires_confirmation, "reading a title must not need approval"
    assert spec.risk.name == "READ", f"page info is {spec.risk}, expected READ"