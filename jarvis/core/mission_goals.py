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


def build_plan(text: str) -> Optional[Any]:
    """A typed plan for a recognised goal, or ``None`` to use the normal routes."""
    actions = note_goal(text)
    if not actions:
        return None
    body = next((a.params.get("value") for a in actions
                 if a.params.get("role") == "AXTextArea"), "")
    conditions = []
    if body:
        # The document's text area, read back and compared with what was asked
        # for. This is the condition that makes the mission able to say
        # "verified" -- and the one that keeps it honest when the text did not
        # land, because the comparison is on real content, not on "an element
        # exists".
        conditions.append({
            "condition_id": "C1",
            "statement": f"{SCRATCH_APP} holds exactly the requested text",
            "verifier": {"kind": "desktop_text", "application": SCRATCH_APP,
                         "keyword": "", "role": "AXTextArea",
                         "expected": body},
        })
    return _Plan(goal=(text or "").strip(), intent="scratch_note",
                 actions=actions, conditions=conditions)
