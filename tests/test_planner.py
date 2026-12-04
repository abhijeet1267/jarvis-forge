"""Tests for intent detection and planning."""

from __future__ import annotations

import pytest

from jarvis.core.planner import RulePlanner
from jarvis.tools import build_default_registry


@pytest.fixture(scope="module")
def planner() -> RulePlanner:
    return RulePlanner(build_default_registry())


def first_tool(plan) -> str:
    return plan.actions[0].tool if plan.actions else ""


@pytest.mark.parametrize(
    "text,expected_tool",
    [
        ("open VS Code", "open_application"),
        ("jarvis, open chrome", "open_application"),
        ("close terminal", "close_app"),
        ("what is my battery", "get_battery_status"),
        ("what time is it", "get_time"),
        ("take a screenshot", "take_screenshot"),
        ("find my report", "search_files"),
        ("check my car fuel", "get_car_telemetry"),
        ("give me today's location summary", "get_location_summary"),
        ("stop everything", "emergency_stop"),
        ("emergency stop", "emergency_stop"),
        ("list apps", "get_running_applications"),
        ("remember that my supervisor is Dr Rao", "remember_fact"),
        ("what did I work on yesterday", "search_memory"),
        ("compress /tmp/x", "compress_path"),
    ],
)
def test_intent_mapping(planner: RulePlanner, text: str, expected_tool: str) -> None:
    plan = planner.parse(text)
    assert first_tool(plan) == expected_tool, f"{text!r} -> {first_tool(plan)!r}"


@pytest.mark.parametrize(
    "text,expected_path",
    [
        # A recogniser emits no punctuation, so a dictated filename arrives as
        # the words it sounds like. Measured 2026-11-24: the literal form
        # routed and answered, the spoken form reached no capability at all.
        ("Jarvis, check whether voice test dot txt exists", "voice test.txt"),
        ("check whether voice-test.txt exists", "voice-test.txt"),
        ("check if the report dot pdf exists", "report.pdf"),
    ],
)
def test_a_dictated_filename_reaches_the_file_check(
    planner: RulePlanner, text: str, expected_path: str
) -> None:
    plan = planner.parse(text)
    assert first_tool(plan) == "check_path_exists", f"{text!r} was not routed"
    assert plan.actions[0].params.get("path") == expected_path


@pytest.mark.parametrize(
    "text",
    [
        # An extension word is the only thing that may become a dot. A sentence
        # with no file-shaped noun is a question about the system, not a file.
        "does my report look right",
        "check whether the backend exists",
        "does the scheduler work",
        # The direct form opens the rule on the bare verb, so a sentence that
        # merely says "check" must still reach nothing when it names no file.
        "check the weather",
        "what's the weather",
        "check my battery",
    ],
)
def test_a_sentence_without_a_file_is_not_a_file_check(
    planner: RulePlanner, text: str
) -> None:
    assert first_tool(planner.parse(text)) != "check_path_exists"


@pytest.mark.parametrize(
    "text,expected_path",
    [
        # Dictation drops "whether" (and often writes it as "weather"), so the
        # spoken sentence is "check <file> exists". Measured 2026-11-24: this
        # form reached nothing while "check whether <file> exists" routed.
        ("Jarvis check voice-test.txt exists", "voice-test.txt"),
        ("check weather voice-test.txt exists", "voice-test.txt"),
    ],
)
def test_a_direct_check_statement_reaches_the_file_check(
    planner: RulePlanner, text: str, expected_path: str
) -> None:
    plan = planner.parse(text)
    assert first_tool(plan) == "check_path_exists", f"{text!r} was not routed"
    assert plan.actions[0].params.get("path") == expected_path



@pytest.mark.parametrize(
    "text,expected_title",
    [
        ('save the paper "Attention Is All You Need" to my library', "Attention Is All You Need"),
        ("add a paper called Deep Residual Learning", "Deep Residual Learning"),
        ('bookmark the paper "Transformers are Great"', "Transformers are Great"),
    ],
)
def test_a_named_paper_is_routed_to_add_paper(planner: RulePlanner, text: str,
                                              expected_title: str) -> None:
    """Saving a paper the user names reaches add_paper, not the research prompt.

    Measured before this: "save the paper «…» to my library" fell through to
    search_papers and answered "What should I research?" -- the capability existed
    but no phrasing reached it. A title is a value a sentence legitimately
    supplies, so it is routed; cite/extract/forget are NOT, because they need a
    system-issued PAPER-id a sentence cannot invent.
    """
    plan = planner.parse(text)
    assert first_tool(plan) == "add_paper", f"{text!r} -> {first_tool(plan)!r}"
    assert plan.actions[0].params.get("title") == expected_title


@pytest.mark.parametrize(
    "text,expected_tool",
    [
        ("research vector databases", "search_web"),
        ("find papers about graph neural networks", "search_papers"),
        ("add a paper about quantum computing", "search_papers"),  # no title -> search
        ("list my papers", "list_papers"),
    ],
)
def test_adding_a_paper_does_not_steal_the_neighbouring_routes(
    planner: RulePlanner, text: str, expected_tool: str
) -> None:
    """The new add-paper rule must not capture research/search/list phrasing."""
    assert first_tool(planner.parse(text)) == expected_tool, text



def test_wake_word_is_stripped(planner: RulePlanner) -> None:
    plan = planner.parse("Hey Jarvis, open VS Code")
    assert first_tool(plan) == "open_application"


def test_path_case_is_preserved(planner: RulePlanner) -> None:
    plan = planner.parse("delete /tmp/JarvisDemo/AMR_Report.pdf")
    assert plan.actions[0].params["path"] == "/tmp/JarvisDemo/AMR_Report.pdf"


def test_search_by_filename_with_extension(planner: RulePlanner) -> None:
    """'find nested.txt' must work, not only 'find my report'."""
    plan = planner.parse("find nested.txt in /tmp/somewhere")
    assert first_tool(plan) == "search_files"
    assert plan.actions[0].params["query"] == "nested.txt"
    assert plan.actions[0].params["directory"] == "/tmp/somewhere"


def test_search_preserves_filename_case(planner: RulePlanner) -> None:
    plan = planner.parse("find AMR_Report.pdf in /tmp/somewhere")
    assert plan.actions[0].params["query"] == "AMR_Report.pdf"


def test_search_treats_only_real_paths_as_directories(planner: RulePlanner) -> None:
    """'... in the AMR project' is a scope phrase, not a path.

    When the caller named no place, the plan carries no ``directory`` at all and
    the tool applies its own default. Putting ``~`` in the parameters instead
    made every ordinary search look like a request aimed at the home directory.
    """
    plan = planner.parse("find my report in the AMR project")
    assert "directory" not in plan.actions[0].params
    assert plan.actions[0].params["query"] == "report"


@pytest.mark.parametrize(
    "text,expected_tool",
    [
        ("what time is it", "get_time"),
        ("what is my battery", "get_battery_status"),
        ("take a screenshot", "take_screenshot"),
    ],
)
def test_search_rule_does_not_hijack_other_intents(
    planner: RulePlanner, text: str, expected_tool: str
) -> None:
    assert first_tool(planner.parse(text)) == expected_tool


def test_vague_delete_asks_for_clarification(planner: RulePlanner) -> None:
    plan = planner.parse("delete this")
    assert plan.actions == []
    assert plan.direct_reply


def test_unimplemented_capabilities_reply_honestly(planner: RulePlanner) -> None:
    # Email, calendar and transfer became real in v0.6/v0.7, home in v1.5, the car
    # in v1.7 and the watch in v1.8; what remains unimplemented must still say so
    # rather than pretending.
    for text in ("what is my phone battery",):
        plan = planner.parse(text)
        assert plan.actions == [], f"{text!r} must not produce actions"
        assert plan.direct_reply
        assert "not" in plan.direct_reply.lower()


def test_unknown_command_gets_guidance(planner: RulePlanner) -> None:
    plan = planner.parse("flibbertigibbet the wozzle")
    assert plan.intent == "unknown"
    assert plan.direct_reply


def test_planner_never_invents_tools(planner: RulePlanner) -> None:
    """Every emitted tool must exist in the registry."""
    samples = [
        "open VS Code",
        "find my report",
        "what is my battery",
        "check my car fuel",
        "remember that X",
        "stop everything",
    ]
    for text in samples:
        plan = planner.parse(text)
        for action in plan.actions:
            assert planner.tools.has(action.tool)


def test_general_question_reaches_model_when_llm_enabled(planner, monkeypatch):
    """When a model is configured, a general factual question must NOT be swallowed by
    the Wikipedia `ask_question` tool (which may be permission-revoked); it should fall
    through to the conversational model path (unrecognised → model)."""
    import jarvis.core.planner as planner_mod

    class _Settings:
        llm_enabled = True

    monkeypatch.setattr(planner_mod, "get_settings", lambda: _Settings())

    plan = planner.parse("what is the capital of France")
    # No ask_question action: the question is left for the model.
    assert [a.tool for a in plan.actions] == [], plan.actions
    assert plan.intent == "unknown", plan.intent


def test_general_question_uses_lookup_when_no_model(planner, monkeypatch):
    """Without a model, a general factual question still reaches the offline lookup."""
    import jarvis.core.planner as planner_mod

    class _Settings:
        llm_enabled = False

    monkeypatch.setattr(planner_mod, "get_settings", lambda: _Settings())

    plan = planner.parse("what is a train")
    assert [a.tool for a in plan.actions] == ["ask_question"], plan.actions


def test_schedule_meeting_routes_to_create_event_not_scheduler(planner):
    """Schedule a meeting/event/appointment must NOT be caught by the scheduler
    route. Without this gate, "schedule a meeting with Alice at 3pm" produced
    schedule_task or list_schedules instead of reaching _calendar."""
    for text in (
        "schedule a meeting with Alice tomorrow at 3pm",
        "book an appointment with the dentist",
    ):
        plan = planner.parse(text)
        tools = [a.tool for a in plan.actions]
        # Must NOT be schedule_task or list_schedules.
        assert "schedule_task" not in tools, f"{text!r} → {tools}"
        assert "list_schedules" not in tools, f"{text!r} → {tools}"
        # The intent must be calendar, not scheduler.
        assert plan.intent not in ("schedule_task", "list_schedules", "cancel_schedule",
                                    "pause_schedule", "resume_schedule"), f"{text!r} intent={plan.intent}"


def test_a_calendar_title_is_the_name_not_the_connective(planner):
    """The event title is what the person called it, not "called X" / "with Alice".

    The create-branch's first strip required the noun phrase to be present
    ("create a calendar event called Review"); the capture regex consumes an
    *optional* noun, so "schedule a meeting called LoopCheck" left "called
    LoopCheck", and "schedule a meeting with Alice" left "with Alice". The title
    must be just the name.
    """
    cases = {
        "schedule a meeting called LoopCheck tomorrow at 5pm": "LoopCheck",
        "book a meeting named Standup tomorrow at 9am": "Standup",
        "create a calendar event called Review on 2026-12-05 09:00": "Review",
        "create an event titled Sprint planning tomorrow at 3pm": "Sprint planning",
        # A person named in the request is the title, without the connective.
        "schedule a meeting with Alice tomorrow at 5pm": "Alice",
    }
    for text, expected in cases.items():
        plan = planner.parse(text)
        actions = [a for a in plan.actions if a.tool == "create_event"]
        assert actions, f"{text!r} did not create an event: {[a.tool for a in plan.actions]}"
        assert actions[0].params.get("title") == expected, (
            f"{text!r} -> title={actions[0].params.get('title')!r}, expected {expected!r}")


def test_a_calendar_request_with_no_name_still_asks(planner):
    """The connector-strip must not invent a title for a nameless request."""
    plan = planner.parse("schedule a meeting tomorrow at 5pm")
    assert not [a for a in plan.actions if a.tool == "create_event"], plan.actions
    assert "?" in (plan.clarification_question or ""), plan


def test_email_search_is_not_captured_by_file_search(planner):
    """Find/search emails must route to email tools, not search_files."""
    for text in (
        "Find emails about project proposal",
        "search email for the invoice",
        "search my email for the budget",
    ):
        plan = planner.parse(text)
        tools = [a.tool for a in plan.actions]
        assert "search_files" not in tools, f"{text!r} → {tools}"
        assert plan.intent not in ("search_files",), f"{text!r} intent={plan.intent}"


def test_planner_collision_matrix_no_domain_steals_from_another(planner):
    """No domain may capture a sentence that belongs to another domain.

    This guard pins the routing for the ambiguous sentences that previously
    collided (schedule+meeting → scheduler, find+emails → files). Each test
    sentence must route to the correct tool; every pair must produce different
    outcomes. A test that shows both routes yielding the SAME tool indicates
    a collision, not a fix.
    """
    MATRIX = {
        # --- calendar / scheduler boundary ---
        "schedule a meeting with Alice at 3pm": "create_event",   # was schedule_task
        "schedule a daily briefing":           "daily_briefing",  # briefing is scheduler
        "remind me every morning at 8":        "schedule_task",
        "what are my schedules":               "list_schedules",
        # --- email / file-search boundary ---
        "find emails about project proposal":  "search_email",    # was search_files
        "search email for the budget":         "search_email",
        "find my report":                      "search_files",
        "search for budget.xlsx":              "search_web",      # "search for" → web
        # --- email verbs that must reach email ---
        "read my email from Alice":            "search_email",
        "summarize my inbox":                  "summarize_email",
        "check my unread emails":              "search_email",
        # --- calendar verbs that must reach calendar ---
        "what do I have tomorrow":             "list_events",
        "create an event tomorrow at 5pm":     "create_event",
    }
    for text, expected in MATRIX.items():
        plan = planner.parse(text)
        tools = [a.tool for a in plan.actions]
        actual = tools[0] if tools else plan.intent
        assert actual == expected, f"{text!r} → {actual!r}, expected {expected!r}"

# ---------------------------------------------------------------------------
# "what's on my X" asks about X, not about the screen
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text,expected_tool",
    [
        # The regression: `_vision`'s gate read the bare phrase "what's on my"
        # as a screen reference, and it runs before the calendar, scheduler,
        # planner and clipboard rules -- so every one of these took a
        # screenshot and answered with screen text instead.
        ("what's on my calendar", "list_events"),
        ("what's on my schedule", "list_schedules"),
        ("what's on my plate", "plan_day"),
        ("what's on my clipboard", "read_clipboard"),
        ("what is on my clipboard", "read_clipboard"),
        ("whats on my clipboard", "read_clipboard"),
        ("what's in my clipboard", "read_clipboard"),
    ],
)
def test_whats_on_my_x_asks_about_x_not_the_screen(
    planner: RulePlanner, text: str, expected_tool: str
) -> None:
    plan = planner.parse(text)
    assert first_tool(plan) == expected_tool, f"{text!r} -> {first_tool(plan)!r}"


@pytest.mark.parametrize(
    "text",
    [
        "what's on my screen",
        "whats on my screen",
        "what's on the screen",
        "what's on my display",
        "what's on my desktop",
        "what's on my monitor",
        "what is on my screen right now",
    ],
)
def test_a_question_that_names_the_screen_still_reaches_vision(
    planner: RulePlanner, text: str
) -> None:
    """The guard must not have become "never look at the screen"."""
    plan = planner.parse(text)
    assert first_tool(plan) == "capture_screen", f"{text!r} -> {first_tool(plan)!r}"


def test_copying_to_my_clipboard_is_not_a_file_copy(planner: RulePlanner) -> None:
    """"my clipboard" is the same object as "the clipboard"."""
    plan = planner.parse("copy hello to my clipboard")
    assert first_tool(plan) == "write_clipboard", first_tool(plan)

    # A real file copy still reaches copy_file.
    assert first_tool(planner.parse("copy report.txt to /tmp")) == "copy_file"


# ---------------------------------------------------------------------------
# Paper / research tools routed from ordinary language
# ---------------------------------------------------------------------------
_PAPER = "PAPER-abc123def456"


@pytest.mark.parametrize(
    "text,expected_tool,param_key,expected_value",
    [
        # A research note is free text the sentence supplies.
        ("remember this research note that attention scales better",
         "add_research_note", "claim", "attention scales better"),
        # The id-bearing tools route only when the sentence carries a PAPER-id.
        (f"forget the saved paper {_PAPER}", "forget_paper", "paper_id", _PAPER),
        (f"extract the methods from {_PAPER}", "extract_paper_methods", "paper_id", _PAPER),
        (f"extract the datasets from {_PAPER}", "extract_paper_datasets", "paper_id", _PAPER),
        (f"extract the limitations of {_PAPER}", "extract_paper_limitations",
         "paper_id", _PAPER),
        (f"link {_PAPER} to my AMR project", "link_paper_to_project", "paper_id", _PAPER),
    ],
)
def test_paper_tools_route_from_ordinary_language(
    planner: RulePlanner, text: str, expected_tool: str, param_key: str, expected_value: str
) -> None:
    plan = planner.parse(text)
    assert first_tool(plan) == expected_tool, f"{text!r} -> {first_tool(plan)!r}"
    assert plan.actions[0].params.get(param_key) == expected_value


@pytest.mark.parametrize(
    "text",
    [
        "forget the paper",
        "drop the saved paper",
        "extract the methods from the paper",
        "extract the datasets from the paper",
        "extract the limitations of the paper",
        f"link the paper to my AMR project",
    ],
)
def test_a_paper_tool_without_an_id_asks_for_it(planner: RulePlanner, text: str) -> None:
    """No PAPER-id in the sentence must clarify, never invent an id or act."""
    plan = planner.parse(text)
    assert plan.actions == [], f"{text!r} produced actions: {[a.tool for a in plan.actions]}"
    note = (plan.clarification_question or plan.direct_reply or "").lower()
    assert "paper-" in note or "id" in note, f"{text!r} -> {note!r}"


def test_link_keeps_the_named_project(planner: RulePlanner) -> None:
    plan = planner.parse(f"link {_PAPER} to my AMR project")
    assert plan.actions[0].params.get("project_id") == "AMR"


@pytest.mark.parametrize(
    "text,expected_tool",
    [
        ("research vector databases", "search_web"),
        ("find papers about graph neural networks", "search_papers"),
        ("papers on diffusion models", "search_papers"),
        ("list my papers", "list_papers"),
        ("show my saved papers", "list_papers"),
        (f"cite {_PAPER}", "cite_paper"),
    ],
)
def test_paper_tool_routes_do_not_steal_neighbours(
    planner: RulePlanner, text: str, expected_tool: str
) -> None:
    """The new routes must not capture research/search/list/cite phrasing."""
    assert first_tool(planner.parse(text)) == expected_tool, text


@pytest.mark.parametrize(
    "text",
    [
        "what is my next paper",
        "what is my next paper DBMS",
        "which paper should I read next",
    ],
)
def test_a_question_about_a_paper_is_not_a_shelf_count(
    planner: RulePlanner, text: str
) -> None:
    """"what is my next paper" asks about content, not the size of the library.

    The list route used to be `\\b(list|show|what)\\b.*\\b(papers?)\\b`, and that
    `.*` matched the whole sentence, so this question answered "6 reference(s)
    stored." from the rules path — no model, no memory. It must now decline and
    let the conversational path answer.
    """
    plan = planner.parse(text)
    assert first_tool(plan) != "list_papers", text
    assert first_tool(plan) != "search_papers", text


def test_a_persistence_word_does_not_steal_a_memory_store(planner: RulePlanner) -> None:
    """"the workspace persistence bug" is an ordinary word, not a host query."""
    plan = planner.parse("remember that the workspace persistence bug is fixed today")
    assert first_tool(plan) == "remember_fact", first_tool(plan)
    # The genuine host-persistence question still routes to the status read.
    plan = planner.parse("does vantage keep running when I close the window?")
    assert first_tool(plan) == "get_host_persistence_status", first_tool(plan)


# ---------------------------------------------------------------------------
# A name containing "and" is one target, not two requests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text,expected_path",
    [
        ("does sand and stone.txt exist", "sand and stone.txt"),
        ("does Research and Development.pdf exist", "Research and Development.pdf"),
        ("check whether notes and drafts.txt exists", "notes and drafts.txt"),
    ],
)
def test_an_existence_question_about_a_two_word_name_asks_about_the_whole_name(
        planner, text, expected_path):
    """The filename regex stopped at the last space-separated token.

    "does sand and stone.txt exist" asked about ``stone.txt``: the words before
    the last space were dropped, so the answer was about a file the person never
    named. The stem now allows spaces while staying anchored to the verb, so the
    first noun word begins the match and the extension ends it.
    """
    plan = planner.parse(text)

    assert first_tool(plan) == "check_path_exists"
    assert plan.actions[0].params["path"] == expected_path

def test_a_research_word_inside_a_filename_is_not_a_research_request(planner):
    """"does Research and Development.pdf exist" answered about DuckDuckGo.

    ``_research`` runs before the file rules and matches the bare word
    "research", so a filename containing it was routed to a web search. A name
    with a real extension is a file question; the exemption requires both the
    extension and the absence of an "about/on" topic phrase, so "research
    vector databases" still researches.
    """
    plan = planner.parse("does Research and Development.pdf exist")

    assert first_tool(plan) == "check_path_exists"
    assert plan.actions[0].params["path"] == "Research and Development.pdf"

    # ...and genuine research is untouched.
    assert first_tool(planner.parse("research vector databases")) == "search_web"
    assert first_tool(planner.parse("find papers about diffusion models")) == "search_papers"

@pytest.mark.parametrize(
    "text,expected_name",
    [
        ("read Design and Testing.pdf", "Design and Testing.pdf"),
        ("read the file called Design and Testing.pdf", "Design and Testing.pdf"),
    ],
)
def test_reading_a_file_whose_name_contains_spaces(planner, text, expected_name):
    """`_READ_FILE` needed the name to touch the verb, so a spaced name matched
    nothing and the sentence fell through to "I understood the words but not the
    goal". The spaced form is accepted only when the name ends in a real
    extension -- otherwise "read that and tell me" would become a filename.
    """
    plan = planner.parse(text)

    assert first_tool(plan) == "read_file"
    assert plan.actions[0].params["path"].endswith(expected_name)
    # The filler word is not part of the name.
    assert "called" not in plan.actions[0].params["path"]

@pytest.mark.parametrize(
    "text",
    ["read that and tell me", "open the door and close it", "what does that mean"],
)
def test_an_ordinary_sentence_is_not_read_as_a_spaced_filename(planner, text):
    """The negative control for the spaced-name rule."""
    plan = planner.parse(text)

    assert first_tool(plan) not in ("read_file", "check_path_exists")


# ---------------------------------------------------------------------------
# A filename's "and" is not a second request
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        "does sand and stone.txt exist",
        "does Research and Development.pdf exist",
        "read Design and Testing.pdf",
    ],
)
def test_a_filename_does_not_produce_a_phantom_unhandled_clause(planner, text):
    """"does sand and stone.txt exist" answered correctly and then said:

        And I did not do that part: "stone.txt exist"

    The filename rule had already declined to split the sentence on "and",
    because the conjunction belongs to a name -- and then the disclosure path
    reported the same "and" as an unhandled second request. That invented a
    clause the person never spoke and asked them to repeat it. The disclosure
    now consults the same name test the splitter uses, so the two agree.
    """
    plan = planner.parse(text)

    assert getattr(plan, "unhandled", None) == []

def test_a_genuine_conjunction_still_discloses_the_part_it_could_not_do(planner):
    """The negative control: suppressing the filename case must not silence the
    honest disclosure for a clause that really is a second request."""
    plan = planner.parse("check the time and make a sandwich")

    assert first_tool(plan) == "get_time"
    assert any("sandwich" in clause for clause in getattr(plan, "unhandled", []))

def test_a_read_only_compound_still_runs_both_halves(planner):
    plan = planner.parse("check battery and storage")

    assert [a.tool for a in plan.actions] == ["get_battery_status", "check_storage"]
    assert getattr(plan, "unhandled", None) == []


# ---------------------------------------------------------------------------
# "Which are running" is an observation, not an inventory
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    ["which applications are running?",
     "which apps are open",
     "what applications are running"],
)
def test_asking_what_is_running_observes_instead_of_listing(planner, text):
    """"which applications are running" answered "I know 16 applications".

    That is the catalogue -- what JARVIS could launch -- not what is running.
    `get_app_status` observes each app's process; `list_apps` returns the
    registry. The route sent every "which apps" question to the catalogue, so
    the one thing the person asked for was the one thing not answered.
    """
    plan = planner.parse(text)

    assert first_tool(plan) == "get_app_status"

@pytest.mark.parametrize(
    "text",
    ["list my apps", "show apps", "what applications do you know", "available apps"],
)
def test_asking_what_is_available_still_lists_the_catalogue(planner, text):
    """The negative control: the catalogue question must not become an observation."""
    plan = planner.parse(text)

    assert first_tool(plan) == "get_running_applications"

@pytest.mark.parametrize(
    "text",
    ["does this file exist?", "does that exist", "is it there", "does the file exist"],
)
def test_an_existence_question_with_no_name_asks_which_file(planner, text):
    """"does this file exist" answered "No — exist is not in <home>".

    The pronoun has no referent in the sentence, and the filler-word skip let
    the word "exist" itself be captured as the filename -- a confident answer
    about a file nobody named. A tracked file from a previous turn is rewritten
    to its path by the voice session before the planner sees it, so a bare
    pronoun here really is unresolved.
    """
    plan = planner.parse(text)

    assert plan.actions == []
    assert "Which file" in (plan.direct_reply or "")


def test_a_directory_listing_never_targets_the_process_cwd(planner, monkeypatch):
    """An empty file_workspace must still yield a real path, never ``''``.

    Measured 2026-12-02: a fresh profile had ``file_workspace=''`` and the
    planner handed ``list_directory`` a ``path`` of ``Path('').resolve()`` -- but
    more importantly the empty string itself reached the registry, which rejected
    it as "missing required parameter 'path'". An unset workspace still falls
    back to the process CWD (the documented behaviour `_selected_workspace`
    relies on), but it must be a resolved absolute path, never the empty string.
    """
    from jarvis.config import get_settings

    monkeypatch.setattr(get_settings(), "file_workspace", "", raising=False)
    plan = planner.parse("list the files")

    assert first_tool(plan) == "list_directory"
    path = plan.actions[0].params["path"]
    assert path, "list_directory was handed an empty path"
    assert path.startswith("/"), f"expected an absolute path, got {path!r}"

def test_restore_from_trash_is_not_routed_to_delete(planner: RulePlanner) -> None:
    """The delete rule matched the word "trash" inside "restore from trash".

    Found by the tool audit (2026-12-04): the probe routed "restore from trash
    /tmp/x" to ``delete_file`` -- the exact opposite of the request. The card the
    user confirms would have said "delete".
    """
    plan = planner.parse("restore from trash /tmp/JarvisDemo/AMR_Report.pdf")
    assert "delete" not in str(plan.intent), plan.intent
    assert not any("delete" in a.tool for a in plan.actions), \
        [(a.tool, a.params) for a in plan.actions]

def test_a_plain_delete_is_still_a_delete(planner: RulePlanner) -> None:
    plan = planner.parse("delete /tmp/JarvisDemo/AMR_Report.pdf")
    assert "delete" in str(plan.intent)

def test_run_home_routine_reaches_the_home_tool(planner: RulePlanner) -> None:
    """"run home routine goodnight" must not become a program called `home`.

    Found by the tool audit (2026-12-04): the anchored ``^run <word>`` rule ran
    first, so the request became ``run_allowlisted_command(command="home")``.
    The allowlist failed it closed, so nothing unsafe ran -- but the home tool it
    named was never reached.
    """
    plan = planner.parse("run home routine goodnight")
    assert first_tool(plan) == "run_home_routine"
    assert plan.actions[0].params["routine"] == "goodnight"

def test_an_ordinary_run_command_is_not_stolen_by_the_home_rule(planner: RulePlanner) -> None:
    plan = planner.parse("run foo")
    assert first_tool(plan) == "run_allowlisted_command"
