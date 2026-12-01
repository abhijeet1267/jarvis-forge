"""A clean security assessment must not read as "this Mac is clean".

The tool reads what a READ-risk process can read: the XProtect signature version,
the Gatekeeper setting, quarantine records and launch agents. XProtect's
on-access scan results are not exposed by any public API, and no process or
code-signature analysis happens. So "nothing found" is a statement about a few
sources, not about the machine.

This was already worded well -- the message ends "That is not proof the Mac is
clean" and `limitations` spells out each gap -- but nothing tested it, so the
honesty could have been edited away without a failure anywhere.

The campaign's rule: never claim the machine is malware-free, and never let a
local model invent a detection. These tests pin the wording's *content*, not its
exact phrasing, so the text can be improved without breaking them.
"""

from __future__ import annotations

import asyncio

import pytest

@pytest.fixture()
def assessment():
    from jarvis.tools import build_default_registry
    from jarvis.tools.base import ToolContext

    handler = build_default_registry().handler("mac_security_assessment")
    return asyncio.run(handler(ToolContext(device_id="laptop_main")))

def test_the_assessment_says_it_is_not_proof_of_cleanliness(assessment):
    """The one claim that must never be lost."""
    message = (assessment.message or "").lower()
    limitations = " ".join(assessment.output.get("limitations") or []).lower()
    combined = message + " " + limitations

    assert "not proof" in combined or "does not prove" in combined, (
        "the assessment no longer disclaims being proof the Mac is clean")
    assert "free of malware" in combined or "nothing here proves" in combined, (
        "nothing states that a clean result is not a malware-free verdict")

def test_the_assessment_never_claims_a_full_scan(assessment):
    """It must not assert cleanliness -- a *disclaimer* that quotes the phrase
    is the opposite of an assertion, so a bare substring check would flag the
    very wording that keeps this honest."""
    import re

    text = ((assessment.message or "") + " " +
            " ".join(assessment.output.get("limitations") or [])).lower()

    for overclaim in ("full scan", "no malware found", "malware-free"):
        assert overclaim not in text, f"the assessment claims {overclaim!r}"

    # "the mac is clean" / "the system is clean" may appear only negated.
    for phrase in ("the mac is clean", "the system is clean"):
        for match in re.finditer(re.escape(phrase), text):
            before = text[max(0, match.start() - 40):match.start()]
            assert any(neg in before for neg in ("not proof", "is not", "never",
                                                 "does not prove", "n't")), (
                f"the assessment asserts {phrase!r} without disclaiming it: ...{before}{phrase}")

def test_the_assessment_names_what_it_could_not_read(assessment):
    """A limitation list that is empty would read as 'no limits'."""
    limitations = assessment.output.get("limitations") or []

    assert limitations, "the assessment reports no limitations at all"
    joined = " ".join(limitations).lower()
    # The two that matter most: on-access scanning is invisible here, and no
    # process/signature analysis happens.
    assert "on-access" in joined or "scan results" in joined
    assert "process" in joined or "code-signature" in joined

def test_the_assessment_changed_nothing(assessment):
    """It is READ-risk; it must not delete, quarantine or stop anything."""
    joined = " ".join(assessment.output.get("limitations") or []).lower()

    assert "no file was deleted" in joined or "no process was inspected" in joined
    spec = None
    from jarvis.tools import build_default_registry
    spec = build_default_registry().get("mac_security_assessment")
    assert spec is not None and int(spec.risk) == 0, (
        "the security assessment must stay a read-only tool")

def test_it_reports_which_sources_it_actually_read(assessment):
    """A finding with no listed source is a claim nobody can check."""
    sources = assessment.output.get("sources") or {}

    assert sources, "the assessment names no sources"
    assert "xprotect" in sources
    assert "gatekeeper" in sources
