"""The `/command` route must resolve a spoken decision -- and only when it can.

`test_voice_confirmation_resolves.py` covers what a bare "yes" means. This file
covers the route that acts on it, because the earlier defect was not in the
wording: it was that `/command` had no confirmation branch at all, so a spoken
"yes" from the desktop app reached the planner as an unrecognised command while
the approval it was answering stayed parked.

The cases that must NOT resolve are the important ones. A wrong approval runs a
consequential action, so the route has to refuse rather than guess.
"""

from __future__ import annotations

import asyncio
import importlib
from typing import Any, Dict, List, Optional

import pytest

api = importlib.import_module("jarvis.api.app")

class _Policy:
    def __init__(self, pending: List[Dict[str, Any]]) -> None:
        self._pending = pending

    def pending(self) -> List[Dict[str, Any]]:
        return self._pending

class _Core:
    """Records what the route asked it to do, and nothing else."""

    def __init__(self, pending: List[Dict[str, Any]]) -> None:
        self.policy = _Policy(pending)
        self.resolved: List[tuple] = []
        self.handled: List[Any] = []

    async def resolve_confirmation(self, confirmation_id, approve, session_id="",
                                   approver_surface=""):
        from jarvis.core.models import CommandResponse

        self.resolved.append((confirmation_id, approve, approver_surface))
        return CommandResponse(reply="done", session_id=session_id,
                               intent="confirm")

    async def handle(self, request):
        from jarvis.core.models import CommandResponse

        self.handled.append(request)
        return CommandResponse(reply="planned", session_id="s", intent="other")

def _body(text: str, source: str = "voice"):
    return api.CommandBody(text=text, device_id="laptop_main", source=source)

@pytest.fixture(autouse=True)
def _restore_get_core():
    """Never leak the stubbed `get_core` into later tests in the same pytest run."""
    original = api.get_core
    try:
        yield
    finally:
        api.get_core = original


def _run(core, body):
    """Call the route's own coroutine with `get_core` stubbed."""
    api.get_core = lambda: core  # type: ignore[assignment]
    return asyncio.run(api.command(body, None, None))

def _one_pending(cid: str = "CONF-abc") -> List[Dict[str, Any]]:
    return [{"confirmation_id": cid, "state": "pending"}]

class TestItResolves:
    def test_a_spoken_yes_approves_the_single_pending_confirmation(self):
        core = _Core(_one_pending())
        _run(core, _body("yes"))
        assert core.resolved == [("CONF-abc", True, "voice")]
        assert core.handled == [], "an approval must not also run as a command"

    def test_a_spoken_no_denies_it(self):
        core = _Core(_one_pending())
        _run(core, _body("no"))
        assert core.resolved == [("CONF-abc", False, "voice")]

    def test_the_wake_word_form_works(self):
        core = _Core(_one_pending())
        _run(core, _body("Hey Jarvis, confirm"))
        assert core.resolved == [("CONF-abc", True, "voice")]

class TestItRefusesToGuess:
    def test_two_pending_confirmations_make_yes_ambiguous(self):
        # Approving the wrong one runs a consequential action. The route must
        # fall through to the planner instead of picking.
        core = _Core([{"confirmation_id": "CONF-a", "state": "pending"},
                      {"confirmation_id": "CONF-b", "state": "pending"}])
        _run(core, _body("yes"))
        assert core.resolved == []
        assert len(core.handled) == 1, "it should be treated as an ordinary command"

    def test_nothing_pending_is_not_an_approval(self):
        core = _Core([])
        _run(core, _body("yes"))
        assert core.resolved == []
        assert len(core.handled) == 1

    def test_a_typed_command_never_resolves_a_confirmation(self):
        # Only the voice surface may resolve by utterance: a typed "yes" in the
        # chat box is indistinguishable from someone writing a word, and the
        # approval UI is the place for that decision.
        core = _Core(_one_pending())
        _run(core, _body("yes", source="desktop"))
        assert core.resolved == []
        assert len(core.handled) == 1

    def test_a_sentence_starting_with_yes_is_a_command(self):
        core = _Core(_one_pending())
        _run(core, _body("yes please open safari"))
        assert core.resolved == []
        assert len(core.handled) == 1
class TestTheStreamingRouteAlsoResolves:
    """Command Center posts to /command/stream, so approval must work there.

    This was the second half of the same defect: fixing only /command would
    leave the streaming screen -- the one people actually use -- unable to
    finish a spoken approval.
    """

    def test_a_spoken_yes_on_the_stream_emits_a_done_frame(self):
        core = _Core(_one_pending())
        api.get_core = lambda: core  # type: ignore[assignment]

        async def collect():
            frames = []
            async for chunk in api._event_stream("yes", "laptop_main", "", "voice"):
                frames.append(chunk)
            return frames

        frames = asyncio.run(collect())
        assert core.resolved == [("CONF-abc", True, "voice")]
        assert len(frames) == 1
        assert frames[0].startswith("event: done")
        assert "done" in frames[0]

    def test_a_typed_yes_on_the_stream_does_not_resolve(self):
        core = _Core(_one_pending())
        api.get_core = lambda: core  # type: ignore[assignment]

        async def collect():
            # The default source for the stream route is "stream", not voice.
            async for _ in api._event_stream("yes", "laptop_main", "", "stream"):
                pass

        # It falls through to core.handle_stream, which this stub does not
        # provide -- the assertion that matters is that nothing was resolved.
        try:
            asyncio.run(collect())
        except AttributeError:
            pass
        assert core.resolved == []
