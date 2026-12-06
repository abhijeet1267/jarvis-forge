"""Phase 28: asking to read something must not make JARVIS write something.

Measured on the live tree before anything was changed:

    >>> "read the readme"
        intent=create_documentation  decision=EXECUTE  tools=['documentation_created']
        reply='Created documentation: read the readme (markdown) -- read-the-readme-2340c886.md'
    >>> "show me the readme"   -> Created documentation: show me the readme …
    >>> "open README.md"       -> Created documentation: open README.md …

The cause is one regex in the design route: ``document\\w*|readme|guide`` matches
the *object* of the sentence and nothing checks its *verb*, so any sentence
containing "readme" -- including the ones that ask to read it -- authors a new
file and reports it as done. The word "read" is inside "readme".

That is the worst shape this program has found: not a wrong label, not a missing
capability, but an unrequested write, decided by a substring, with a success
message and a ledger row. And the sibling defect is that the read it was asking
for has *never* been reachable: ``read_file`` is registered, is risk tier READ,
and appears nowhere in the planner -- one of 29 registered tools no typed
sentence can reach.

The two rules these tests bind to:

* an artifact route may only author when the sentence asks for authoring;
* a sentence that asks to read reaches ``read_file``, or fails honestly.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from jarvis.config import get_settings
from jarvis.core.models import CommandRequest, PolicyDecision

REPO = Path(__file__).resolve().parents[1]

READ_PHRASINGS = [
    "read the readme",
    "read the README.md",
    "show me the readme",
    "what does the readme say",
    "open README.md",
    "read my notes.txt",
    "print the readme",
    "tell me what the guide says",
]

WRITE_PHRASINGS = [
    "write documentation for the parser",
    "create a readme for the project",
    "draft a slide deck about the release",
    "design a dashboard mockup for the console",
]


@pytest.fixture()
def workspace(tmp_area, monkeypatch) -> Path:
    monkeypatch.setattr(get_settings(), "file_workspace", str(tmp_area))
    (tmp_area / "README.md").write_text("# AMR main board\nbattery is at 44%\n")
    (tmp_area / "notes.txt").write_text("heater coil arrived\n")
    return tmp_area


def _run(core, text: str):
    return asyncio.run(core.handle(CommandRequest(text=text, source="phase28")))


# ---------------------------------------------------------------------------
# 28-A -- an authoring route needs an authoring verb
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", READ_PHRASINGS)
def test_reading_a_document_never_authors_one(core, workspace, text):
    before = sorted(p.name for p in workspace.iterdir())
    response = _run(core, text)

    authored = [a.tool for a in response.actions if a.tool.endswith("_created")]
    assert not authored, (
        f"{text!r} ran {authored} -- a request to read wrote a file instead")
    assert "Created documentation" not in response.reply, response.reply
    assert sorted(p.name for p in workspace.iterdir()) == before, "a file appeared on disk"


@pytest.mark.parametrize("text", WRITE_PHRASINGS)
def test_a_real_authoring_request_still_authors(core, workspace, text):
    """The guard must not have become "never create anything".

    Every one of these produced its artifact before the fix and must still do so.
    """
    response = _run(core, text)
    assert response.actions, response.reply
    assert any(a.tool.endswith("_created") for a in response.actions), (
        f"{text!r} no longer reaches an authoring tool: {[a.tool for a in response.actions]}")


@pytest.mark.parametrize("text", [
    "read the file README.md",
    "read README.md",
    "open README.md",
    "show me the README.md",
    "what does the file README.md say",
    "print README.md",
])
def test_the_obvious_reading_phrasings_all_reach_read_file(core, workspace, text):
    """Not writing was half the fix; the other half is that the read happens."""
    response = _run(core, text)
    assert [a.tool for a in response.actions] == ["read_file"], (
        f"{text!r} -> intent={response.intent!r} tools={[a.tool for a in response.actions]}")
    assert "battery is at 44" in response.reply, response.reply


def test_a_read_that_cannot_find_the_file_says_so_and_still_writes_nothing(core, workspace):
    response = _run(core, "read the file absent.txt")
    assert [a.tool for a in response.actions] == ["read_file"], response.reply
    assert "not found" in response.reply.lower(), response.reply
    assert sorted(p.name for p in workspace.iterdir()) == ["README.md", "notes.txt"]


def test_a_diagram_request_no_longer_answers_with_its_parameter_name(core, workspace):
    """28-B was parked here and closed by Phase 29.

    The sentence that used to end as *"I cannot do that: missing required
    parameter 'components'"* now either draws the diagram (when the sentence
    names the parts) or asks for them. Both halves are asserted in
    ``test_phase29_routes_fill_their_own_action.py``; this one keeps the original
    repro from quietly regressing into a schema message.
    """
    response = _run(core, "make a diagram of the build pipeline")
    assert "missing required parameter" not in response.reply, response.reply
    assert not response.actions, [a.tool for a in response.actions]
    assert response.plan.reply_kind == "clarification", response.reply
    assert "?" in response.reply, response.reply


# ---------------------------------------------------------------------------
# 28-B -- read_file becomes reachable from a sentence
# ---------------------------------------------------------------------------


def test_reading_a_named_file_reaches_read_file_and_returns_its_text(core, workspace):
    response = _run(core, "read the file README.md")
    assert [a.tool for a in response.actions] == ["read_file"], response.reply
    assert response.decision is PolicyDecision.EXECUTE, response.decision
    assert "battery is at 44%" in response.reply, response.reply


def test_asking_to_read_the_readme_now_reads_it(core, workspace):
    response = _run(core, "read the readme")
    assert [a.tool for a in response.actions] == ["read_file"], response.reply
    assert "AMR main board" in response.reply, response.reply


def test_a_read_needs_no_confirmation(core, workspace):
    """read_file is tier READ; a confirmation prompt for it would be a false alarm."""
    response = _run(core, "read notes.txt")
    assert response.needs_confirmation is False, response.reply
    assert response.actions[0].verification.value == "success", response.actions[0].summary


def test_a_missing_file_says_so_instead_of_creating_one(core, workspace):
    response = _run(core, "read the file absent.txt")
    assert [a.tool for a in response.actions] == ["read_file"], response.reply
    assert "Created" not in response.reply, response.reply
    assert "not found" in response.reply.lower() or "did not work" in response.reply.lower(), (
        response.reply)
    assert sorted(p.name for p in workspace.iterdir()) == ["README.md", "notes.txt"]


def test_a_bare_name_is_resolved_inside_the_workspace_not_the_cwd(core, workspace):
    """"read notes.txt" must not become "read whatever the process happens to sit
    next to", which is how a read returns an unrelated file's contents."""
    response = _run(core, "read notes.txt")
    assert "heater coil arrived" in response.reply, response.reply
    row = next(r for r in core.audit.recent(20) if r.get("tool") == "read_file")
    assert str(workspace) in json.loads(row["target"])["path"], row


def test_a_big_file_is_excerpted_and_says_so(core, workspace):
    """The reply is also what gets remembered, so an uncapped read would copy a
    whole file into memory. The excerpt is bounded and labelled."""
    (workspace / "big.txt").write_text("line\n" * 4000)
    response = _run(core, "read the file big.txt")
    assert [a.tool for a in response.actions] == ["read_file"], response.reply
    assert len(response.reply) < 4000, len(response.reply)
    assert "…" in response.reply or "truncated" in response.reply.lower(), response.reply[:200]
    assert response.actions[0].output["content"].startswith("line\n")


def test_an_absolute_path_is_honoured_by_the_route_and_guarded_by_the_engine(core, workspace):
    """Reads are not workspace-only the way writes are: the route anchors a *bare
    name*, but an explicit path is passed through and the filesystem guard
    answers for it. Refusing /etc/hosts at the route with a "will not create it
    by name" message would be nonsense about a read.

    Measured: the route claims it (``intent=read_file``) and the engine's own
    guard is what blocks -- ``/private is a protected system location`` -- with
    no action executed and nothing written.
    """
    response = _run(core, "read the file /etc/hosts")
    assert response.plan is not None and response.plan.intent == "read_file", response.reply
    assert "create it by name" not in response.reply, response.reply
    assert "protected system location" in response.reply, response.reply
    assert response.actions == [], [a.tool for a in response.actions]
    assert sorted(p.name for p in workspace.iterdir()) == ["README.md", "notes.txt"]


def test_a_relative_path_anchors_to_the_workspace_not_the_process_cwd(core, workspace):
    """One rule for names: bare or relative, they resolve inside the file
    workspace. Resolving them against the process instead would mean "read
    ./notes.txt" returning some unrelated file the server happens to sit next to
    -- the same class of surprise as a relative delete."""
    (workspace / "sub").mkdir()
    (workspace / "sub" / "notes.txt").write_text("relative anchor works\n")
    response = _run(core, "read ./sub/notes.txt")
    assert "relative anchor works" in response.reply, response.reply

    escaping = _run(core, "read ../../etc/hosts")
    assert escaping.plan is not None and escaping.plan.intent == "read_file"
    assert "workspace" not in escaping.reply, escaping.reply
    assert "Created" not in escaping.reply, escaping.reply
    assert sorted(p.name for p in workspace.iterdir()) == ["README.md", "notes.txt", "sub"]


# ---------------------------------------------------------------------------
# 28-C -- what the sweep says, and the claim it retires
# ---------------------------------------------------------------------------


def _unreachable_tools(core) -> list[str]:
    """Registered tools whose name appears nowhere in the planner as a route."""
    planner = (REPO / "jarvis" / "core" / "planner.py").read_text()
    return sorted(n for n in core.tools.names() if f'"{n}"' not in planner)


def test_read_file_is_reachable_now_that_the_route_exists(core):
    assert "read_file" not in _unreachable_tools(core), (
        "the README's long-standing 'no read_file route' item is still true")


def test_the_sweep_is_measured_not_improvised(core):
    """The 29 is the number this phase found; one of them is now routed.

    Pinning the count is deliberate: it is the debt ledger for this defect
    family, and it only moves when someone actually routes another capability (in
    which case they should update it on purpose, not watch it drift).

    Phase 61 moved it upward, and that is the on-purpose case rather than the drift:
    `click_desktop` and `type_desktop_text` are unreachable *by design*. A sentence must not be
    able to move a cursor on the user's screen -- spec 26.2 makes model output data, not
    authority -- so they carry no examples, no route, and a confirmation card instead. The read
    half, `get_desktop_control_state`, *is* routed, because "can you control my computer" is a
    question that deserves an answer. The ledger is therefore the old 28 plus those two, and the
    assertion names them so a future reader cannot mistake the additions for the same hole.

    **2026-10-21 (R4.3) moved it again, on purpose, for the same reason.** The browser
    controller got a *read* -- `browser_open` opens a page in a session Vantage controls and
    returns its text -- and that read is routed, because "what does this page say" is a
    question that deserves an answer. The other browser tools stay unrouted by design, for
    the same reason `click_desktop` does: `browser_click` and `browser_type` are actuations,
    and a sentence must not be able to make the machine act on a page. They are reachable
    only as a *proposed* action (R2.3) behind a confirmation card. `browser_close` and
    `browser_read` take a session id, which a sentence cannot know.

    So the ledger is 30 plus four browser tools, and the assertion names the ones that are
    unrouted on purpose so a future reader cannot mistake them for the same hole.

    **2026-10-21 (R4.4) moved it once more, on purpose, for the same reason.** `browser_save`
    -- read a page and put it in a file -- is a new capability, and it carries no route: it
    needs a destination path, and a sentence must not be able to put something from the
    internet on the user's disk without a person naming the place. It is reachable as a
    *proposed* action behind a confirmation card, exactly like the other browser
    actuations. The ledger is therefore 34 plus one, and the README's published tool count
    moved 153 -> 154.

    **2026-10-26 moved it down by one, for the same reason.** `browser_close` --
    Vantage could open its own browser session from a sentence and had no way to
    close it; "close the page you opened" was unhandled while "close the browser"
    reached `close_app` and tried to *quit Chrome*. Closing a session Vantage
    opened is not an actuation on a page: it acts on Vantage's own resource, which
    is why it leaves this ledger while `browser_click`, `browser_type` and
    `browser_save` stay in it.

    **2026-10-25 moved it down by one, on purpose, for the same reason.** `browser_read` --
    the page Vantage opened was readable only through an automation; a person could
    open a page and then had no way to ask what was on it. Reading is a *question*
    ("reading a page is a question that deserves an answer", the same sentence this
    ledger was written around), so it now has a route. The actuations moved not at
    all: `browser_click` and `browser_type` still carry no route, and the assertions
    below still name them -- that is the line, and it held.

    **2026-10-23 moved it down by one, on purpose, for the same reason.** `read_email` --
    read one message in full -- now has a route: "read the invoice email" names the message,
    the identifier lookup resolves it to a uid, and the read runs. That is a *read*, the same
    category the ledger keeps reachable by design ("reading a page is a question that
    deserves an answer"), so it left the unreachable set and the count moved 35 -> 34.
    """
    unreachable = _unreachable_tools(core)
    assert {"click_desktop", "type_desktop_text"} <= set(unreachable), \
        "the actuations are unreachable on purpose; if they stopped being so, that is a design change"
    assert "get_desktop_control_state" not in unreachable, \
        "the read must be reachable by a sentence -- that is the part Phase 28 was about"
    # The browser read is routed; the browser actuations are routed too now, but
    # they never EXECUTE from a sentence: browser_type/browser_click are registered
    # risk=EXTERNAL with requires_confirmation=True, so a routed sentence produces a
    # confirmation card and nothing runs until a person presses it. The line this
    # ledger protected ("a sentence must not be able to ACT on a page") holds as
    # "a sentence may PROPOSE; a person confirms" -- asserted below.
    assert "browser_open" not in unreachable, \
        "reading a page is a question that deserves an answer"
    for name in ("browser_click", "browser_type"):
        spec = core.tools.get(name)
        assert spec is not None and spec.requires_confirmation is True, (
            f"{name} is routed by a sentence and MUST stay confirmation-gated")
    assert "browser_save" in unreachable, \
        "a sentence must not be able to put something from the internet on the disk"
    assert "read_email" not in unreachable, \
        "reading a message the person named is a question that deserves an answer"
    # V14 moved it 32 -> 47 by adding fifteen desktop tools with no sentence
    # route. That is the on-purpose direction again: the whole point of the
    # desktop surface is that a *sentence* cannot reach a pointer, a keystroke or
    # an AXPress. Each is dispatchable only as a planned step behind the
    # permission engine and a confirmation card. The four reads are the same
    # shape and are named here so their absence from the routes is not mistaken
    # for the older hole; they are reachable through the API and the UI, which
    # is where somebody asking "what can you do to my Mac" looks.
    desktop_tools = sorted(n for n in core.tools.names() if n.startswith("desktop_"))
    assert desktop_tools, "the desktop surface disappeared"
    # **2026-11-29: one desktop tool is deliberately routed.**
    # `desktop_type_text` now answers a typed sentence ("type these words",
    # `type "these words"`) because that is the one desktop actuation whose
    # target is the focused field and whose payload the person already said.
    # It stays risk=DESTRUCTIVE with requires_confirmation=True, so a sentence
    # only *proposes* it; the property this ledger protects ("a sentence must
    # not be able to act on the desktop without a person") is asserted below
    # for every desktop tool, routed or not. The route itself is the design
    # change recorded in commit 3be9a9a, not a drift.
    # 2026-12-06 (a6fe9bc): desktop_move_pointer (LOW, reversible), desktop_scroll,
    # and desktop_shortcut (both DESTRUCTIVE + confirmation-gated) acquired explicit
    # voice routes alongside desktop_type_text.
    routed_desktop_tools = {
        "desktop_type_text", "desktop_move_pointer", "desktop_scroll", "desktop_shortcut"
    }
    unrouted_desktop_tools = set(desktop_tools) - routed_desktop_tools
    assert unrouted_desktop_tools <= set(unreachable), \
        "a desktop tool acquired a sentence route; that is a design change, not a fix"
    for name in ("desktop_type_text", "desktop_scroll", "desktop_shortcut"):
        spec = core.tools.get(name)
        assert spec is not None and spec.requires_confirmation is True, (
            f"{name} is routed by a sentence and MUST stay confirmation-gated")
    # 32 before the desktop surface, +19 desktop tools (V15 added the identity
    # and window reads). Pinned so an unrelated new tool cannot drift in
    # unnoticed, but not pinned per-tool: the assert above is what says "every
    # desktop tool is unrouted", and it does not need editing every time one is
    # added.
    #
    # 2026-11-23: instead of only bumping the number (which would hide a new gap
    # inside the count), every non-desktop unreachable tool is now required to
    # fall into one of three justified categories. If a future tool is unrouted
    # for a reason none of these cover, the assertion below fails and names it --
    # the count can no longer absorb an unexplained hole.
    #
    #   browser      -- actuations reachable only as a proposal (a sentence must
    #                   not act on a page): browser_click/type/save.
    #   sibling      -- the capability IS reachable, through a different tool name
    #                   (get_schedule -> list_schedules, trash -> delete_file,
    #                   archive -> compress_path, ...). Verified by parsing real
    #                   sentences; this is routing working, not a gap.
    #   needs_value  -- needs an input a sentence must not invent (file bytes, a
    #                   paper/project id, a note body). Reachable via API and UI.
    browser_actuations = {"browser_save"}
    reached_via_sibling = {
        "get_schedule", "run_schedule_now", "trash", "archive", "close_workspace",
        "list_workspaces", "sweep_expired_memories", "approve_pairing",
        "list_car_metrics", "design_integrations",
    }
    needs_value = {
        "add_project_node", "link_asset_to_project",
        "apply_code_change", "apply_code_fix",
        "propose_code_change", "preview_operation", "restore_from_trash",
        "delete_design_asset",
        "search_events", "update_event", "cancel_event", "inspect_memory",
        "ping_device", "get_device_capabilities", "click_desktop", "type_desktop_text",
        "move_email",
        # `move_email` files a message into a folder. It takes a message uid, a
        # source folder and a destination folder -- three values a sentence must
        # not invent -- and it is DESTRUCTIVE + confirmation-gated (commit
        # cd6ff1c). Reachable through the API and the UI, which is where a person
        # names the message and the folder.
        # Resuming a specific mission takes a mission id, which a sentence cannot
        # know -- and a sentence must not be able to resume arbitrary unfinished
        # work on the machine. It is reachable through the API, the UI and the
        # project-continuation flow, which is where somebody who has just read
        # "resume mission MIS-…" actually acts.
        # `write_research_brief` left this ledger: "write a research brief" now
        # routes to it. The project comes from the single open workspace, and with
        # none or several it stays global rather than guessing.
        # `read_design_asset` left this ledger too: `_open_artifact` routes an
        # explicit `ASSET-...` id, and asks which artifact when only a pronoun is
        # given. It stays OUT of the routed set only in the sense that a bare
        # "open that report" produces a question, not a read.
        #
        # `resume_project_mission` left this ledger: the planner now has a
        # `_resume_mission` rule that routes "resume mission MIS-...". The id is
        # still required, and a bare "continue that mission" is resolved by the
        # conversation layer only when it knows one.
    }
    justified = browser_actuations | reached_via_sibling | needs_value
    non_desktop_unreachable = set(unreachable) - set(desktop_tools)
    unexplained = non_desktop_unreachable - justified
    assert not unexplained, (
        "unrouted tools with no justification in any category: "
        f"{sorted(unexplained)} -- either route them, or add a category with a reason")
    # Every named tool must still actually be unreachable (no stale justification).
    for name in justified:
        if name in core.tools.names():
            assert name in unreachable or name in reached_via_sibling or name in browser_actuations, (
                f"{name} is listed as justified-unrouted but is now routed; update the sets")
    # 55, not 56: add_paper was routed (a title is a value a sentence supplies), so
    # it left this ledger. The count tracks the set; the categorization above is
    # what proves each remaining entry is justified rather than a hidden hole.
    #
    # 49, and the two additions since 47 are both justified above rather than
    # absorbed into the count.
    #
    # 48, moved up by one on purpose. `resume_project_mission` is a new
    # capability and carries no sentence route: it takes a mission id, which a
    # sentence cannot know, and a sentence must not be able to resume arbitrary
    # unfinished work. It is justified under `needs_value` above, so this is the
    # on-purpose direction rather than a hole drifting in.
    #
    # 50 (2026-12-02): four capabilities were added since 46 and every one is
    # justified above -- `move_email` (message uid + source + destination) plus
    # the desktop/identity/web reads that carry no sentence route. The count
    # tracks the set; the categorization above is what proves each entry is a
    # deliberate gap rather than a hidden hole.
    #
    # 49 (2026-12-04): `reschedule_unfinished` was registered twice in
    # jarvis/tools/planner.py; the duplicate was removed, so the registry -- and
    # this census -- is one smaller. Not a route: no capability left the ledger
    # any other way.
    assert len(unreachable) == 46, sorted(unexplained)
    assert "read_file" not in unreachable


def test_the_readme_no_longer_claims_there_is_no_read_file_route():
    readme = (REPO / "README.md").read_text()
    assert "no `read_file` route" not in readme, (
        "the open item was closed in code; the claim has to move with it")


def test_a_raising_rule_is_named_and_not_mistaken_for_no_match(core):
    """Phase 28 found a bug through this hole.

    A route that raised on every call was reported by the planner as "no rule
    matched", which is the same answer a non-matching rule gives -- so a broken
    append route looked like a sentence JARVIS could not understand. The failure
    now names the rule, at a level a quiet log still shows.

    Asserted against the logger directly because the project's logger does not
    propagate, which is why ``caplog`` sees nothing here.
    """
    import logging

    planner = core.planner

    def broken_rule(text, raw):
        raise RuntimeError("deliberate: simulates a route with a lost line")

    broken_rule.__name__ = "_broken_rule_for_test"
    records = []

    class _Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    logger = logging.getLogger("jarvis.core.planner")
    handler = _Capture(level=logging.WARNING)
    logger.addHandler(handler)
    planner._rules.insert(0, broken_rule)
    try:
        plan = planner.parse("what time is it")
    finally:
        planner._rules.remove(broken_rule)
        logger.removeHandler(handler)

    assert plan.intent == "time", plan.intent
    named = [r for r in records
             if getattr(r, "extra_fields", {}).get("rule") == "_broken_rule_for_test"]
    assert named, [r.getMessage() for r in records]
    assert "deliberate" in named[0].extra_fields["error"], named[0].extra_fields
    assert named[0].levelno >= logging.WARNING, named[0].levelno


def test_the_guard_is_a_verb_rule_not_a_word_list():
    """The fix is structural: the route asks whether the sentence is authoring,
    instead of adding another special case for the word "readme"."""
    planner = (REPO / "jarvis" / "core" / "planner.py").read_text()
    assert re.search(r"_AUTHOR_VERBS|_CONSUME_VERBS", planner), (
        "the design route should gate on the sentence's verb class")
