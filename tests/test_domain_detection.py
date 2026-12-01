"""Domain detection reaches the tools that actually carry the tag.

Two measured gaps drove this:

* `"open Safari"` -- the canonical Vantage command -- detected **no domain**, so
  the single most common sentence fell back to all 185 proposable tools. The
  `app` words were all nouns about applications, never the verb that acts on
  one.
* 32 tools carry the `system` tag and **no domain named it**, so every system
  request (battery, machine health, malware) was unnarrowed too.

The rule kept here is that a wrong narrowing is worse than no narrowing: it
hides the right tool. So every test below that adds narrowing has a paired case
asserting the ambiguous sentence still narrows to nothing.
"""

from __future__ import annotations

import pytest

from jarvis.core.domain import detect_domains, narrow_domain

# -- the two gaps, closed --------------------------------------------------

@pytest.mark.parametrize("sentence", [
    "open Safari",
    "launch Chrome",
    "quit Terminal",
    "switch to Finder",
])
def test_a_verb_plus_a_known_app_narrows_to_app(sentence):
    assert detect_domains(sentence) == ["app"]
    assert narrow_domain(sentence) == "app"

@pytest.mark.parametrize("sentence", [
    "check my battery",
    "check my mac for malware",
    "my mac is slow",
    "my computer is running slow",
])
def test_system_requests_reach_the_system_domain(sentence):
    assert detect_domains(sentence) == ["system"]
    assert narrow_domain(sentence) == "system"

# -- and the cases that must NOT narrow ------------------------------------

def test_open_a_document_is_not_an_app_request():
    """`open` alone is not evidence; the name it acts on decides."""
    assert detect_domains("open the README") == []

def test_naming_an_app_without_a_verb_is_not_a_launch_request():
    assert detect_domains("Safari is slow") == []

def test_a_generic_slowness_is_not_the_machine():
    """'slow wifi' must not pull in battery and process tools."""
    assert detect_domains("the wifi is slow") == []

def test_system_and_storage_stay_disjoint():
    """A word in two domains narrows to neither, which is a regression."""
    assert detect_domains("how much disk space") == ["storage"]

# -- narrowing still refuses to guess --------------------------------------

def test_two_domains_narrow_to_none():
    """A spanning request keeps the full catalogue rather than hiding half."""
    assert detect_domains("check my battery and open Safari") == ["system", "app"]
    assert narrow_domain("check my battery and open Safari") is None

def test_no_domain_narrows_to_none():
    assert narrow_domain("what is the weather") is None

def test_the_calendar_case_that_started_all_this_still_works():
    assert narrow_domain("move my Design Review event to tomorrow at 3pm") == "calendar"

# -- the catalogue actually shrinks ----------------------------------------

def test_the_narrowed_catalogue_is_much_smaller_than_the_full_one():
    from jarvis.core.model_planner import ModelPlanner
    from jarvis.tools import build_default_registry

    planner = ModelPlanner(build_default_registry())

    def size(sentence):
        return planner._catalogue(narrow_domain(sentence) or "",
                                  detect_domains(sentence)).count("\n") + 1

    full = size("what is the weather")
    assert size("open Safari") < full / 10, "an app request was not narrowed"
    assert size("check my battery") < full / 5, "a system request was not narrowed"

def test_the_system_domain_reaches_the_battery_tool():
    """Narrowing must not merely shrink the list; it must keep the right tool."""
    from jarvis.core.model_planner import ModelPlanner
    from jarvis.tools import build_default_registry

    planner = ModelPlanner(build_default_registry())
    catalogue = planner._catalogue("system", ["system"])

    assert "get_battery_status" in catalogue
    assert "get_machine_snapshot" in catalogue
