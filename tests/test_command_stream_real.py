"""Genuine provider streaming for ``/command/stream``.

What this suite exists to prevent is the failure the Lumina report named: the
endpoint waiting for a finished answer and then emitting chunks of it, which
looks like streaming on the wire but is not. A test that only counted `token`
frames cannot tell the two apart — a split-up completed string produces the same
frames.

So each test here asserts a property that *only* real streaming has:

* **Ordering.** A delta arrives before the final frame that contains its text,
  and the final frame is still authoritative and complete.
* **Increment.** Deltas are the provider's own pieces, in order, and join to
  exactly the answer — not word-splits of it.
* **Liveness.** The first delta is observed before the provider's last chunk is
  produced, proven with an event the fake provider sets and the test reads at
  the moment the first delta arrives.
* **No fabrication.** A non-conversational turn emits no `token` frames at all,
  and a provider that cannot stream falls back to exactly one final frame.
"""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Dict, List, Sequence

import pytest

from jarvis.core.orchestrator import JarvisCore


class _StreamingFake:
    """A provider that streams, recording when each piece left.

    Deliberately *not* a mock of the HTTP layer: the thing under test is the
    orchestrator's use of the provider contract — that it forwards pieces as
    they arrive and joins them into the final answer. A fake at this seam keeps
    the test honest about which call produced which frame.
    """

    name = "fake-streaming"

    def __init__(self, pieces: Sequence[str], *, delay: float = 0.0) -> None:
        self._pieces = list(pieces)
        self._delay = delay
        self.emitted: List[str] = []
        self.finished = asyncio.Event()

    def configured(self) -> bool:
        return True

    def supports_streaming(self) -> bool:
        return True

    async def stream_chat(self, system: str, user: str, *, model: str,
                          json_mode: bool = False,
                          history: Sequence[Dict[str, str]] = (),
                          timeout: float = 30.0) -> AsyncIterator[str]:
        for index, piece in enumerate(self._pieces):
            if self._delay:
                await asyncio.sleep(self._delay)
            self.emitted.append(piece)
            yield piece
            if index == len(self._pieces) - 1:
                self.finished.set()


class _NonStreamingFake(_StreamingFake):
    """Speaks the provider contract but refuses incremental output."""

    name = "fake-non-streaming"

    def supports_streaming(self) -> bool:
        return False


class _ToolPlan:
    """The planner's verdict for a sentence that reaches a tool, not a model."""

    direct_reply = None
    reply_kind = "action"


def _conversational_core(monkeypatch: pytest.MonkeyPatch,
                         provider: Any) -> JarvisCore:
    """A core whose planner says "this is conversation" and whose router hands
    back ``provider``, so ``handle_stream`` takes the streaming branch.

    Patching at `_plan_with_entity_resolution` and `router.route` is
    deliberately narrow: everything downstream (delta frames, the final frame,
    persistence) is the real implementation.

    `llm_enabled` is a derived property (`ai_enabled` and `effective_key`), not a
    settable field, so it is satisfied the way production satisfies it — by
    patching the two inputs it derives from rather than the verdict.
    """
    from jarvis.gateway import selection

    core = JarvisCore()
    monkeypatch.setattr(selection, "ai_enabled", lambda home=None: True)
    monkeypatch.setattr(selection, "effective_key",
                        lambda settings, provider_name: "test-key")

    class _Plan:
        direct_reply = "a plain answer"
        reply_kind = "smalltalk"

    monkeypatch.setattr(core, "_plan_with_entity_resolution", lambda request: _Plan())

    class _Choice:
        provider = "openai"
        model = "fake-model"

    monkeypatch.setattr(core.router, "route", lambda *a, **kw: _Choice())
    monkeypatch.setattr(type(core.router), "provider", provider, raising=False)
    monkeypatch.setattr(core, "_conversation_context",
                        lambda request, system: ("prompt", {}, []))

    async def _fixed_handle(request):
        """The ordinary path, standing in for a real tool-backed turn.

        Only the *fallback wiring* is under test here: that a provider which
        cannot stream, or breaks mid-stream, still ends on an authoritative
        final frame carrying this reply. The real `handle()` needs a live
        backend and a tool; patching it keeps the test about streaming.
        """
        from jarvis.core.orchestrator import CommandResponse
        return CommandResponse(session_id=request.session_id,
                               reply="the ordinary path answered",
                               intent="fallback")

    monkeypatch.setattr(core, "handle", _fixed_handle)
    return core


async def _collect(core: JarvisCore, text: str = "hello there"):
    from jarvis.core.orchestrator import CommandRequest
    return [event async for event in core.handle_stream(CommandRequest(text=text))]


def test_deltas_arrive_before_the_final_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ordering property: every delta precedes the final frame."""
    pieces = ["Hel", "lo", " wor", "ld"]
    provider = _StreamingFake(pieces)
    core = _conversational_core(monkeypatch, provider)

    events = asyncio.run(_collect(core))

    kinds = [kind for kind, _ in events]
    assert "final" in kinds, f"no final frame: {kinds}"
    final_at = kinds.index("final")
    delta_positions = [i for i, kind in enumerate(kinds) if kind == "delta"]
    assert delta_positions, f"streaming produced no deltas: {kinds}"
    assert max(delta_positions) < final_at, (
        f"a delta arrived after the final frame: {kinds}")

    deltas = [payload["text"] for kind, payload in events if kind == "delta"]
    assert deltas == pieces, (
        f"deltas are not the provider's own pieces in order: {deltas!r}")

    final = events[final_at][1]
    assert final.get("reply") == "Hello world", (
        f"the final reply is not the joined deltas: {final.get('reply')!r}")


def test_first_delta_lands_before_the_provider_finishes(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Liveness: the first delta is handed over while the provider is still
    producing. A completed-answer-then-chunk implementation cannot pass this —
    its first token only exists after the provider has finished."""
    pieces = ["one ", "two ", "three"]
    provider = _StreamingFake(pieces, delay=0.02)
    core = _conversational_core(monkeypatch, provider)

    async def run() -> bool:
        from jarvis.core.orchestrator import CommandRequest
        saw_first_before_finish = False
        async for kind, payload in core.handle_stream(CommandRequest(text="hi")):
            if kind == "delta" and not provider.finished.is_set():
                saw_first_before_finish = True
                break
        return saw_first_before_finish

    assert asyncio.run(run()), (
        "the first delta only appeared after the provider had produced "
        "everything — that is a completed answer being replayed, not streaming")
    assert len(provider.emitted) < len(pieces), (
        "the provider had already emitted every piece when the first delta "
        "was seen")


def test_a_non_streaming_provider_falls_back_to_one_final_frame(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """No fabricated tokens when the provider cannot stream."""
    provider = _NonStreamingFake(["should ", "not ", "appear"])
    core = _conversational_core(monkeypatch, provider)

    events = asyncio.run(_collect(core))

    kinds = [kind for kind, _ in events]
    assert "delta" not in kinds, (
        f"a non-streaming provider produced delta frames: {kinds}")
    assert kinds.count("final") == 1, f"expected exactly one final frame: {kinds}"
    assert provider.emitted == [], (
        "the provider was asked to stream after reporting it cannot")


def test_streaming_failure_falls_back_rather_than_erroring(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A provider that breaks mid-stream still yields an authoritative answer.

    The alternative — surfacing a bare exception — would lose the reply a
    non-streaming caller would have received, so the fallback is part of the
    contract, not a convenience.
    """
    class _Breaking(_StreamingFake):
        async def stream_chat(self, system: str, user: str, *, model: str,
                              json_mode: bool = False,
                              history: Sequence[Dict[str, str]] = (),
                              timeout: float = 30.0) -> AsyncIterator[str]:
            yield "partial"
            raise RuntimeError("upstream dropped the connection")

    provider = _Breaking([])
    core = _conversational_core(monkeypatch, provider)

    events = asyncio.run(_collect(core))

    kinds = [kind for kind, _ in events]
    assert kinds[-1] == "final", f"the last frame was not final: {kinds}"


def test_no_tokens_for_a_deterministic_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tool-backed turn has no model prose to stream, so it must not invent any.

    This is the guard against the exact regression that was measured before real
    streaming existed: splitting a finished reply into word-sized chunks.
    """
    core = JarvisCore()
    monkeypatch.setattr(core, "_plan_with_entity_resolution", lambda request: _ToolPlan())

    async def _fixed_handle(request):
        from jarvis.core.orchestrator import CommandResponse
        return CommandResponse(session_id=request.session_id,
                               reply="Battery is 82%.",
                               intent="battery")

    monkeypatch.setattr(core, "handle", _fixed_handle)

    events = asyncio.run(_collect(core, text="what is my battery"))

    kinds = [kind for kind, _ in events]
    assert "delta" not in kinds, f"a deterministic turn emitted deltas: {kinds}"
    assert kinds.count("final") == 1, f"expected one final frame: {kinds}"
