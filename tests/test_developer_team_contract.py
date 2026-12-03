"""Contract guard for the Developer Team screen.

The measured gap this file defends against: ``jarvis/coding/agent_team.py`` can
run a mission's independent coding tasks as a concurrent, dependency-aware team
and report each task's state, changed files, diff and the observed peak
concurrency -- but there was **no** native UI that could launch a team. The only
macOS coding surface drove a single agent. ``DeveloperTeamView.swift`` is the
screen that reaches the team.

There is a ``/coding/team`` route on the backend and the view calls it; the
assertions here are cheap source-reading checks plus one route clamp test.
They exist to catch the "control that does nothing" regression: a button drawn
but whose action never reaches the route, or a fabricated sample run shown as
if real.

Run: ``.venv/bin/python -m pytest tests/test_developer_team_contract.py -q -p no:cacheprovider``
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEW = ROOT / "macos" / "Vantage" / "Sources" / "Views" / "DeveloperTeamView.swift"


def _source() -> str:
    assert VIEW.exists(), f"DeveloperTeamView.swift is missing at {VIEW}"
    return VIEW.read_text(encoding="utf-8")


def test_route_path_is_referenced():
    """The screen actually calls the team route it is built for."""
    src = _source()
    assert "/coding/team" in src, \
        "the /coding/team route is not referenced in DeveloperTeamView.swift"


def test_request_carries_the_documented_fields():
    """The POST body matches the contract: path, goal, tasks, max_concurrent.

    A route that expects four named fields and receives a request that builds
    only some of them fails every run with a 422. This pins the four field names
    the backend contract names.
    """
    src = _source()
    for field in ("path", "goal", "tasks", "max_concurrent"):
        # The request body is built from these properties; the contract names
        # them, so a rename that drops one is a silent 422 for every user.
        assert re.search(rf"\b{field}\b", src), \
            f"request field {field!r} is not present in the view"


def test_folder_picker_and_run_button_are_real_controls():
    """The project is chosen with an NSOpenPanel, and the run button calls the route.

    This is the "decorative control" guard for the two primary inputs: a real
    folder picker (not a hand-typed path that the view pretends to have chosen)
    and a run button whose action actually performs the POST.
    """
    src = _source()
    assert "NSOpenPanel()" in src, "the project folder must be chosen with an NSOpenPanel"
    assert "canChooseDirectories = true" in src, \
        "the open panel must allow choosing a directory (the project folder)"

    # The run control, by its label. The button is wired to `runTeam()` (the
    # action), and that function is where the POST lives. Binding the two names
    # is the real check -- the label can sit far above the function it calls.
    assert '"Run team"' in src, "expected a control labelled 'Run team'"
    assert "await runTeam()" in src, "the 'Run team' button must call runTeam()"
    func_start = src.find("func runTeam(")
    assert func_start != -1, "expected a runTeam(...) function"
    func_body = src[func_start: func_start + 1200]
    assert 'api.post("/coding/team"' in func_body, (
        "runTeam() does not POST to /coding/team; the button may do nothing")


def test_no_placeholder_or_fabricated_result():
    """No TODO stub, and no client-side sample run presented as real output."""
    src = _source()
    upper = src.upper()
    for marker in ("TODO", "FIXME", "XXX", "PLACEHOLDER_RESULT", "SAMPLE_RESULT",
                   "MOCKRESULT", "SAMPLEPATH"):
        assert marker not in upper, f"placeholder marker {marker!r} found in the view"

    # A team screen must never hardcode a fake task list or a fake result it
    # displays as though the backend produced it. The tasks it lists are the ones
    # it received, so the result is decoded from the response -- not declared.
    forbidden = [
        "let sampleTasks", "var sampleTasks", "let mockResult", "var mockResult",
        "let placeholderResult", "let fakeTasks",
    ]
    for needle in forbidden:
        assert needle not in src, f"fabricated-result declaration {needle!r} found"

    # The rendered task list comes from the decoded response, not an inline
    # literal list assembled in the view.
    assert re.search(r"result\.tasks", src), \
        "the shown task list must come from the decoded response (result.tasks)"


def test_error_state_exists_and_is_shown():
    """An error state must exist and be rendered, so a server error is not swallowed."""
    src = _source()

    # A declared error state...
    assert re.search(r"@State private var error: String\?", src), \
        "expected a String? error state property"
    # ...populated from a thrown error...
    assert "catch {" in src and "localizedDescription" in src, \
        "expected thrown errors to be caught and read into the error state"
    # ...and actually shown to the person.
    assert "Notice(kind: .error" in src, \
        "the error state must surface in a Notice(kind: .error, ...)"

    # A run the backend declined (ok: false) must be shown, not treated as
    # success. The view branches on ok and reads the reason.
    assert "answer.ok" in src, "the view must branch on the response's ok flag"
    assert "answer.reason" in src, "a declined run must surface the backend's reason"


def test_real_task_states_are_rendered_not_a_fake_progress_bar():
    """The list shows the engine's real states; there is no invented progress meter.

    A fake progress bar for work that has not happened is exactly what the brief
    forbids. The view must render the real per-task states the engine reports.
    """
    src = _source()
    for state in ("COMPLETED", "RUNNING", "FAILED", "BLOCKED", "CANCELLED"):
        assert state in src, f"the real task state {state!r} is never handled"
    # No fabricated determinate/indeterminate progress meter standing in for
    # team progress; the only ProgressView is the small in-flight spinner beside
    # the button, which is honest (a request IS in flight).
    assert "ProgressView(value:" not in src, \
        "a determinate progress bar would fabricate team progress"
def test_steppers_offer_no_more_than_the_route_accepts():
    """The UI range must equal what the route honours — measured drift, fixed.

    Measured 2026-12-04: the view offered ``Tasks: 1...10`` and ``Max
    concurrent: 1...5`` while ``/coding/team`` clamped to 6 and 4. A person who
    chose 10 silently got 6. The caps now live once in ``agent_team`` and the
    view names the same numbers; this test fails the moment either side moves.
    """
    from jarvis.coding.agent_team import MAX_TEAM_CONCURRENCY, MAX_TEAM_TASKS

    src = _source()
    assert re.search(rf"maxTasks\s*=\s*{MAX_TEAM_TASKS}\b", src), (
        f"DeveloperTeamView's maxTasks must equal MAX_TEAM_TASKS ({MAX_TEAM_TASKS})")
    assert re.search(rf"maxConcurrency\s*=\s*{MAX_TEAM_CONCURRENCY}\b", src), (
        f"DeveloperTeamView's maxConcurrency must equal MAX_TEAM_CONCURRENCY "
        f"({MAX_TEAM_CONCURRENCY})")
    assert "1...Self.maxTasks" in src, "the Tasks stepper must use the bounded range"
    assert "1...Self.maxConcurrency" in src, \
        "the Max concurrent stepper must use the bounded range"
    # The old hard-coded ranges must be gone from CODE; prose may name them.
    code = "\n".join(line for line in src.splitlines()
                     if not line.strip().startswith("//"))
    assert "1...10" not in code, "the stepper still offers up to 10 tasks the route clamps"
    assert "1...5" not in code, \
        "the concurrency stepper still offers a value the route clamps"
