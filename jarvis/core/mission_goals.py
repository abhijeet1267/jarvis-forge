"""Deterministic typed missions for a small set of recognised desktop goals.

Why this exists
---------------
The rules planner deliberately refuses to compose a *consequential* action into
an inline compound plan. That refusal is right: the inline path runs actions one
after another with no approval boundary between them, so admitting a
``DESTRUCTIVE`` step there would bypass the confirmation the tool declares.

But refusing to *compose* is not the same as refusing to *plan*. This module
produces a typed action list for a recognised goal and hands it to the mission
engine through ``run_as_mission`` -- the same path Mission Control uses, with the
same policy gate and the same per-step confirmation. Nothing here grants a
permission, lowers a risk tier, or runs an action itself.

It recognises one goal today: building a scratch note and proving its contents.
That is the shape the owner asked for, and it is deliberately narrow -- an
unrecognised sentence returns ``None`` and takes the ordinary routes.

The verification condition is the point
---------------------------------------
A mission is only "verified" when its declared success condition is measured.
For this goal that condition is *the document holds exactly the requested text*,
read back by ``desktop_set_element_value``, which names the field and re-reads it
rather than posting keystrokes at whatever happens to have focus.
"""

from __future__ import annotations

import re
from typing import Any, List, Optional

#: The suggested editor. Resolved through the app registry, so a machine without
#: TextEdit fails at the resolve step with a readable reason rather than here.
SCRATCH_APP = "TextEdit"

#: Guard against a mission that would carry an unbounded payload.
MAX_NOTE_CHARS = 500


class _Action:
    """The shape ``steps_for`` reads: tool, params, reason."""

    __slots__ = ("tool", "params", "reason")

    def __init__(self, tool: str, params: dict, reason: str) -> None:
        self.tool = tool
        self.params = params
        self.reason = reason

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"_Action({self.tool!r}, {self.params!r})"


class _Plan:
    """The shape the orchestrator reads: actions, goal, intent, conditions."""

    __slots__ = ("goal", "intent", "actions", "planner", "conditions")

    def __init__(self, goal: str, intent: str, actions: List[_Action],
                 conditions: Optional[List[dict]] = None) -> None:
        self.goal = goal
        self.intent = intent
        self.actions = actions
        self.planner = "deterministic_goal"
        # What proves this goal. The mission runner reads these, so the verdict
        # can be `verified` instead of `executed-but-unverifiable`.
        self.conditions = list(conditions or [])

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"_Plan({self.intent!r}, {len(self.actions)} actions)"


#: "make a note saying X", "type X into a new document", "create a temporary
#: document containing X". The payload is captured, never invented: if the
#: sentence does not name the text, this declines and the ordinary routes
#: handle it (usually by asking).
_NOTE_TARGET = r"(?:a\s+)?(?:new\s+|temporary\s+|scratch\s+|temp\s+)*" \
               r"(?:textedit\s+)?(?:document|note|file|memo)"
#: How the text is introduced. "type X" is as common as "containing X", and the
#: V29 sentence uses both ("create ... document, type X, and verify the text"),
#: so the verb form has to be one of the separators or the goal is missed
#: entirely -- measured: the exact sentence from the brief returned None until
#: this included `type`.
_NOTE_PAYLOAD = (r"(?:containing|contain|that\s+says|saying|with\s+the\s+text|"
                 r"with\s+text|reading|type|write|enter)\s+"
                 r"[\"“']?(?P<body>.+?)[\"”']?\s*$")

_NOTE_GOAL = re.compile(
    rf"\b(?:create|make|open|write|type|put|add|drop|save)\b.*?{_NOTE_TARGET}.*?{_NOTE_PAYLOAD}",
    re.I | re.S)

#: Phrases that mean "and then show me it worked". Their presence is what makes
#: the readback a *required* condition rather than an optional extra.
_VERIFY_HINT = re.compile(
    r"\b(?:verify|check|confirm|prove|make\s+sure|read\s+it\s+back)\b", re.I)


def note_goal(text: str) -> Optional[List[_Action]]:
    """Actions for "create a scratch note containing <text>", or ``None``.

    Returns the typed list; the caller runs it through the mission engine, which
    is what applies approval. Returning actions is not authorising them.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    match = _NOTE_GOAL.search(raw)
    if match is None:
        return None

    body = (match.group("body") or "").strip().strip("\"'“”")
    # A trailing instruction is not payload: "containing X and verify it" names
    # the text X, not the sentence about verifying. The leading comma matters --
    # "document, type X, and verify the text" captured "X," and the comma would
    # have been typed into the document.
    body = re.split(r"[,\s]+and\s+(?:then\s+)?(?:verify|check|confirm|make\s+sure)\b",
                    body, maxsplit=1, flags=re.I)[0]
    # A trailing clause can also arrive with no "and": "… saying X, make sure the
    # wording is right." The instruction is still not part of the note.
    body = re.split(r"[,\s]+(?:and\s+)?(?:make\s+sure|verify|check|confirm)\b",
                    body, maxsplit=1, flags=re.I)[0]
    body = body.strip().strip(",;:").strip()
    if not body or len(body) > MAX_NOTE_CHARS:
        return None

    # "a note called report.txt" names a *file*, which is a different tool with
    # a different risk. Leave it to the file routes.
    if re.search(r"\b(?:called|named|titled)\b", match.group(0), re.I):
        return None

    actions = [
        _Action("open_application", {"app": SCRATCH_APP},
                f"Open {SCRATCH_APP} so a document can exist"),
        # cmd+n is how TextEdit creates a document; without it the app can sit on
        # its document browser with nowhere for text to go.
        _Action("desktop_shortcut", {"modifiers": ["cmd"], "key": "n",
                                     "expect_app": SCRATCH_APP},
                "Create a new blank document"),
        # Named-field write, not a keystroke at whatever has focus: it refuses a
        # secure or non-text field and re-reads the value afterwards.
        #
        # The element is named by ROLE, not by text. A document's text area has
        # no name of its own -- TextEdit's is an AXTextArea whose value is the
        # document -- so an empty keyword matched nothing and the step failed
        # with ok=False. Measured: adding role="AXTextArea" made the same call
        # return verified=SUCCESS with the document holding exactly the
        # requested text.
        _Action("desktop_set_element_value",
                {"application": SCRATCH_APP, "keyword": "", "role": "AXTextArea",
                 "value": body},
                f"Write the requested text into the new document"),
    ]
    return actions


def wants_verification(text: str) -> bool:
    """Whether the sentence asked for the result to be checked."""
    return bool(_VERIFY_HINT.search(text or ""))


def compile_goal(goal: dict, text: str = "") -> Optional[Any]:
    """Compile a validated goal into the existing typed mission plan.

    One compiler, two producers: the deterministic recogniser below and the
    local model's semantic interpreter both hand a goal here. That is what keeps
    a model-produced goal from being a different, weaker kind of plan -- it
    becomes the same three steps with the same condition, gated by the same
    policy and confirmations.

    The goal carries no authority. It names a family and the words; the steps,
    their risk tiers and their confirmation requirements all come from the tool
    registry, not from the caller.
    """
    family = str((goal or {}).get("goal") or "")
    body = str((goal or {}).get("content") or "").strip()
    app = str((goal or {}).get("application") or SCRATCH_APP).strip() or SCRATCH_APP
    if family != "create_scratch_note" or not body or len(body) > MAX_NOTE_CHARS:
        return None
    # Only TextEdit is a supported target this build can verify; a goal naming
    # another editor is refused rather than silently retargeted.
    if app.lower() != SCRATCH_APP.lower():
        return None

    actions = [
        _Action("open_application", {"app": SCRATCH_APP},
                f"Open {SCRATCH_APP} so a document can exist"),
        _Action("desktop_shortcut", {"modifiers": ["cmd"], "key": "n",
                                     "expect_app": SCRATCH_APP},
                "Create a new blank document"),
        _Action("desktop_set_element_value",
                {"application": SCRATCH_APP, "keyword": "", "role": "AXTextArea",
                 "value": body},
                "Write the requested text into the new document"),
    ]
    conditions = [{
        "condition_id": "C1",
        "statement": f"{SCRATCH_APP} holds exactly the requested text",
        "verifier": {"kind": "desktop_text", "application": SCRATCH_APP,
                     "keyword": "", "role": "AXTextArea", "expected": body},
    }]
    return _Plan(goal=(text or body).strip(), intent="scratch_note",
                 actions=actions, conditions=conditions)


def build_plan(text: str) -> Optional[Any]:
    """A typed plan for a recognised goal, or ``None`` to use the normal routes."""
    actions = note_goal(text)
    if not actions:
        return None
    body = next((a.params.get("value") for a in actions
                 if a.params.get("role") == "AXTextArea"), "")
    if not body:
        return None
    return compile_goal({"goal": "create_scratch_note", "application": SCRATCH_APP,
                         "content": body, "verify_content": True}, text)


#: The goal families this build can compile. A model naming anything else is
#: refused rather than approximated -- an unsupported goal is a truthful "I
#: cannot", not a guess at a nearby one.
SUPPORTED_GOALS = ("create_scratch_note",)

#: The exact keys a goal proposal may carry. Anything else is rejected, so a
#: model cannot smuggle in `approved`, `risk`, `tool_calls` or a file path and
#: have it silently ignored or, worse, honoured later by another reader.
GOAL_FIELDS = frozenset({"goal", "application", "content", "document_scope",
                         "verify_content"})

_GOAL_SYSTEM = (
    "You turn a person's request into ONE small JSON object. Reply with JSON "
    "only, no prose, no code fences.\n"
    "Allowed shape:\n"
    '  {"goal": "create_scratch_note", "application": "TextEdit", '
    '"content": "<the exact words to put in the note>", '
    '"document_scope": "new_temporary_document", "verify_content": true}\n'
    "Rules:\n"
    "- `goal` must be one of: " + ", ".join(SUPPORTED_GOALS) + ".\n"
    "- `content` is the words the person wants written, quoted from their "
    "request exactly. Never invent or paraphrase them. Do not include any "
    "instruction about checking or verifying.\n"
    "- Use this goal ONLY when the person asks for words to be written into a "
    "note or document. If they ask to be reminded later, to remember a fact, "
    "to schedule something, to email someone, or anything else, reply with "
    '{"goal": "unsupported"}.\n'
    "- Never add fields of your own.\n"
)


def _clean_goal(payload: Any) -> Optional[dict]:
    """Validate a model's goal proposal, or return ``None``.

    Strict on purpose. The model is interpreting *what was asked*; it is not
    choosing tools, risk tiers or permissions. Anything outside the declared
    shape is a refusal -- an unknown key is not ignored, because a later reader
    could honour it, and a plausible-looking goal is not repaired into a
    supported one.
    """
    if not isinstance(payload, dict):
        return None
    goal = str(payload.get("goal") or "").strip()
    if goal not in SUPPORTED_GOALS:
        return None
    unknown = {k for k in payload if k not in GOAL_FIELDS}
    if unknown:
        return None
    content = payload.get("content")
    if not isinstance(content, str):
        return None
    content = content.strip()
    if not content or len(content) > MAX_NOTE_CHARS:
        return None
    app = payload.get("application", SCRATCH_APP)
    if not isinstance(app, str) or app.strip().lower() != SCRATCH_APP.lower():
        return None
    scope = payload.get("document_scope", "new_temporary_document")
    if not isinstance(scope, str) or scope != "new_temporary_document":
        return None
    verify = payload.get("verify_content", True)
    if not isinstance(verify, bool):
        return None
    return {"goal": goal, "application": SCRATCH_APP, "content": content,
            "document_scope": scope, "verify_content": verify}


async def interpret(complete_json, text: str, timeout: float = 25.0):
    """Ask the local model what goal this sentence expresses.

    Returns ``(goal_dict, error)``. ``error`` is ``""`` when the model answered
    and its answer validated; otherwise it names what actually went wrong, so
    the caller can report "the model proposed something I will not run" rather
    than the catch-all "provider unavailable".
    """
    if complete_json is None:
        return None, "no model configured"
    try:
        raw = await complete_json(_GOAL_SYSTEM, text, task_type="planning",
                                  timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a provider timeout is an answer about transport
        # A transport timeout/error must be reported as "the model could not
        # answer", never propagated as a 500 from the request path. This mirrors
        # `_advise_from_model`'s own except on the conversation call.
        return None, f"the model could not be reached ({type(exc).__name__})"
    if raw is None:
        return None, "the model did not answer"
    goal = _clean_goal(raw)
    if goal is None:
        # One bounded correction: say what was wrong, once. A model that
        # returns the same shape twice is not going to converge, and retrying
        # harder is how a planner becomes a source of surprise.
        try:
            retry = await complete_json(
                _GOAL_SYSTEM,
                f"{text}\n\nYour previous answer was not a valid goal object. "
                "Reply with JSON only, using exactly the declared fields.",
                task_type="planning", timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            return None, f"the model could not be reached ({type(exc).__name__})"
        goal = _clean_goal(retry) if retry is not None else None
        if goal is None:
            return None, "the model did not produce a goal this build supports"
    return goal, ""
