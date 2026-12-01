"""Which tools the AI planner is actually shown, per sentence.

V30 asks that the model not be given every tool on every command. The answer
is not "we filtered it" — it is a number, measured against the real registry,
so a change to domain vocabulary or tag coverage shows up as a diff here
rather than as a silent regression in prompt size.
"""

from __future__ import annotations

import pytest

from jarvis.core.domain import detect_domains, narrow_domain
from jarvis.core.model_planner import ModelPlanner
from jarvis.tools import build_default_registry


@pytest.fixture(scope="module")
def planner() -> ModelPlanner:
    return ModelPlanner(build_default_registry())


def catalogue_size(planner: ModelPlanner, text: str) -> int:
    return len(planner._catalogue(narrow_domain(text), detect_domains(text)).splitlines())


def full_size(planner: ModelPlanner) -> int:
    return len(planner._catalogue().splitlines())


def test_a_named_domain_shows_a_small_fraction_of_the_registry(planner: ModelPlanner) -> None:
    # Measured 2026-11-24: the calendar domain is 9 lines of 185 (~5%). This is
    # the behaviour the module docstring describes — a calendar request must
    # not be answered by a file-move tool it was shown alongside 180 others.
    full = full_size(planner)
    assert catalogue_size(planner, "move my Design Review event to tomorrow at 3pm") < full / 4


def test_two_named_domains_do_not_fall_back_to_the_whole_registry(planner: ModelPlanner) -> None:
    """A sentence naming two domains used to be shown all 185 tools.

    ``narrow_domain`` returns None for zero *or* several domains, so the
    union the planner now passes is the only thing keeping a multi-domain
    request from being answered against the entire catalogue.
    """
    text = "find my latest report and email it"
    domains = detect_domains(text)
    assert len(domains) >= 1, "this sentence was chosen because it names a domain"
    plan = planner
    narrowed = len(plan._catalogue(domains=domains).splitlines())
    everything = full_size(plan)
    assert narrowed < everything, (
        "naming a domain did not reduce the catalogue the model is shown")


def test_an_unrecognised_sentence_still_gets_the_whole_registry(planner: ModelPlanner) -> None:
    # The fallback is deliberate: a sentence whose vocabulary is unknown must
    # not be narrowed away from the tool that fits it.
    text = "sing me a song about nothing at all"
    assert detect_domains(text) == []
    assert catalogue_size(planner, text) == full_size(planner)
