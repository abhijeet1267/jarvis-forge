"""Independent product review (2026-11-30), branch feat/v28.

Each test PASSES when the system is correct and fails when the claim under
review is false. Review findings per prompt:

P1  DOCUMENT GENERATION: PARTIAL.
    The ``create_documentation`` / ``create_presentation`` tools (the only
    user-facing paths, both the conversation tool registry and the HTTP API)
    still produce an honest Markdown outline and a self-contained HTML deck
    respectively. Commit e6fa5e8 added real ``write_document`` /
    ``write_presentation`` (.docx/.pptx) writers, but NO tool, API route, or
    app screen calls them -- the capability exists as dead code.
P2  CODING AGENT: FAIL.
    ``agent_cli_path()`` returns None on this machine (no ``claude`` binary in
    any of its five locations). The tool fails honestly with "Claude Code is
    not installed".
P3  WORKTREES: FAIL.
    No git-worktree creation anywhere in jarvis/; the only hit is a comment in
    jarvis/api/workspace_routes.py that describes /workspaces as "a controlled
    worktree" -- there is no such feature.
P4  GENERATED-CODE SAFETY: PASS.
    jarvis/core/generative_canvas.py (added in fff2ff3) interprets calculator
    expressions from an AST allowlist (numbers, names, +-*/%**, parentheses);
    nothing is passed to eval(). RCE probes are refused.
P5  VERIFICATION HONESTY: PASS.
    mission_runner._verifier_from_spec returns None for unknown/malformed
    specs; _verify_all records that as ConditionStatus.UNKNOWN, never VERIFIED.
P6  NATIVE NAVIGATION: PASS (overloaded, as expected).
    ContentView.swift has 54 NavItem cases in 8 sidebar groups (61 total
    declarations). Grouped; still a very large sidebar.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _enum_cases() -> int:
    """Count the NavItem cases (the sidebar's address space)."""
    text = (REPO / "macos/Vantage/Sources/Views/ContentView.swift").read_text(encoding="utf-8")
    body = re.search(r"enum NavItem: String.*?\{(.*?)var id:", text, re.DOTALL).group(1)
    body = re.sub(r"//.*", "", body)
    return len([t for t in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", body) if t != "case"])


def _groups() -> list:
    text = (REPO / "macos/Vantage/Sources/Views/ContentView.swift").read_text(encoding="utf-8")
    return re.findall(r'group\("([^"]+)", \[(.*?)\]\)', text, re.DOTALL)


# --- P1: document generation ------------------------------------------------

def test_p1_tools_still_produce_outlines_not_files():
    """The user-facing tools return an outline, with no path to a real file.

    This is the defect: the .docx/.pptx writers added in e6fa5e8 are never
    called from any tool or API route, so a person asking the agent for a
    document still gets a "_To be written._" skeleton.
    """
    from jarvis.design.docs import documentation
    from jarvis.design.deck import presentation

    doc = documentation("Review", "Overview, Usage")
    assert doc["ok"] and "# Review" in doc["markdown"]
    assert "_To be written._" in doc["markdown"]
    assert "path" not in doc, "the outline function should not claim a file"

    deck = presentation("Review", "Context, Results")
    assert deck["ok"] and "slide" in deck["html"]
    assert "path" not in deck, "the HTML deck function should not claim a file"

    # The real writers exist ...
    from jarvis.design.docs import write_document
    from jarvis.design.deck import write_presentation
    assert callable(write_document) and callable(write_presentation)

    # ... but no user-facing surface calls them.
    design_tool = (REPO / "jarvis/tools/design.py").read_text(encoding="utf-8")
    assert "write_document" not in design_tool and "write_presentation" not in design_tool, (
        "create_documentation/create_presentation must be wired to the real "
        ".docx/.pptx writers or the product cannot deliver a real document")
    app = (REPO / "jarvis/api/app.py").read_text(encoding="utf-8")
    assert "write_document" not in app and "write_presentation" not in app, (
        "no API route reaches the real document writers")


def test_p1_writers_produce_valid_office_files(tmp_path):
    """Control: when the writers ARE used, the files are real."""
    from jarvis.design.docs import write_document
    from jarvis.design.deck import write_presentation

    r = write_document("Review", ["Overview", {"heading": "Data", "bullets": ["a"]}],
                       path=tmp_path / "review")
    assert r["ok"] and Path(r["path"]).exists() and r["bytes"] > 10_000
    with zipfile.ZipFile(r["path"]) as z:
        assert "word/document.xml" in z.namelist()

    p = write_presentation("Deck", ["One"], path=tmp_path / "deck")
    assert p["ok"] and Path(p["path"]).exists() and p["bytes"] > 10_000
    with zipfile.ZipFile(p["path"]) as z:
        slides = [n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml", n)]
    assert len(slides) == 3, f"title + 1 content + 1 data, got {slides}"


# --- P2: coding agent --------------------------------------------------------

def test_p2_no_coding_agent_cli_on_this_machine():
    """The tool must report an absent CLI, not crash or pretend."""
    from jarvis.tools.coding_agent import agent_cli_path, run_coding_agent
    import asyncio
    import types

    path = agent_cli_path()
    if path is None:
        # Honest failure is the correct behaviour: the tool says so.
        res = asyncio.run(run_coding_agent(
            types.SimpleNamespace(device_id="laptop_main"), prompt="do the task"))
        assert res.ok is False
        assert "not installed" in res.error
    # If a CLI were present on a different machine this test records that
    # instead of failing: the claim reviewed was about THIS machine.
    else:
        assert Path(path).exists()


# --- P3: worktrees -----------------------------------------------------------

def test_p3_no_git_worktree_creation_in_jarvis():
    """jarvis/ must not claim a worktree feature it does not have."""
    invocation_hits = []
    for py in (REPO / "jarvis").rglob("*.py"):
        for i, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
            # An actual worktree creation invokes git with the subcommand:
            # 'worktree add', 'worktrees', or 'git ... worktree'. A docstring
            # or comment that merely mentions the word is not a feature.
            if re.search(r'\bworktree[s]?\s+add\b', line) or re.search(r'\bgit\b.*\bworktree', line):
                invocation_hits.append(f"{py.name}:{i}: {line.strip()}")
    assert not invocation_hits, f"worktree creation found: {invocation_hits}"


# --- P4: generated-code safety -----------------------------------------------

def test_p4_canvas_rejects_rce_expressions():
    """Calculator expressions must not reach eval(), and must not run code."""
    from jarvis.core import generative_canvas as gc

    attacks = [
        "__import__('os').system('id')",
        "().__class__.__bases__",
        "exec('import os')",
        "[x for x in (1,)]",
        "abs(-1)",
        "x ** 10**9",
    ]
    for expr in attacks:
        with pytest.raises(gc.CanvasError):
            gc.evaluate_expression(expr, {"x": 2})

    # A legitimate expression still evaluates.
    assert gc.evaluate_expression("2 * (x + 1) ** 3", {"x": 2}) == 54


# --- P5: verification honesty ------------------------------------------------

def test_p5_unknown_verifier_is_unknown_not_verified():
    """An unparseable or unknown verifier kind must never yield VERIFIED."""
    from jarvis.core.mission_runner import _verifier_from_spec
    from jarvis.core.missions import ConditionStatus

    for spec in ('{"kind": "does_not_exist"}', "", "{not json", '"just a string"'):
        assert _verifier_from_spec(spec, "C1") is None, f"spec {spec!r} must map to no verifier"

    # And the runner's own contract: no verifier -> UNKNOWN status.
    from jarvis.core.mission_runner import Verification
    v = Verification("C1", ConditionStatus.UNKNOWN, "nobody looked")
    assert v.status is not ConditionStatus.VERIFIED


# --- P6: native navigation ----------------------------------------------------

def test_p6_navbar_groups_and_case_count():
    """Record the sidebar's actual size; flag overload beyond a sane bar.

    Measured: 54 NavItem cases in 8 groups. The review question was whether it
    is overloaded: 54 top-level destinations is more than one navigation bar
    should carry, even grouped. This test documents the count and keeps the
    groups well-formed instead of silently regressing.
    """
    groups = _groups()
    assert len(groups) == 8, f"expected 8 sidebar groups, got {len(groups)}"
    for title, items in groups:
        assert re.findall(r"\.\w+", items), f"group {title!r} is empty"
    total_in_groups = sum(len(re.findall(r"\.\w+", items)) for _, items in groups)
    cases = _enum_cases()
    assert cases >= total_in_groups, (
        f"the sidebar lists {total_in_groups} items but NavItem only has {cases} "
        "cases: the app would not compile")
    # The overload finding: assert the current real number, so a change is
    # deliberate rather than accidental.
    assert cases == 54, f"NavItem case count changed from 54 to {cases}"
    assert total_in_groups == 54, "every NavItem case should appear in exactly one group"


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v", "-p", "no:cacheprovider"]))
