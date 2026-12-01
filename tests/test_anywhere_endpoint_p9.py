"""The /context/transform endpoint: the backend door the Anywhere panel calls.

This file proves the three things the route is responsible for -- validation,
the privacy boundary, and calling the real transform through an injectable
router -- and nothing that ``jarvis/context/selected.py`` already owns. The
module's own behaviour (fencing, nonce, truncation inside the text cap, "no
model" honesty) is tested where it lives; here the question is whether the
*route* is a correct, safe front door.

Every assertion runs against ``jarvis.api.app:app`` in-process through
``TestClient``. The model is a fake router (``app.state.selection_router``), so
no provider and no network are touched.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from tests.conftest import TEST_TOKEN

HEADERS = {"X-JARVIS-Token": TEST_TOKEN, "Host": "127.0.0.1"}

class _FakeRouter:
    """A ``ModelRouter``-shaped stub: records the call, returns a fixed answer."""

    def __init__(self, answer: str = "TRANSFORMED") -> None:
        self.answer = answer
        self.calls: List[Dict[str, Any]] = []

    async def complete(self, system: str, user: str, *, task_type: str,
                       timeout: float) -> str:
        self.calls.append({"system": system, "user": user,
                           "task_type": task_type, "timeout": timeout})
        return self.answer

@pytest.fixture()
def client():
    from jarvis.api.app import app

    return TestClient(app, base_url="http://127.0.0.1")

def _post(client, payload: Dict[str, Any]):
    return client.post("/context/transform", json=payload, headers=HEADERS)

def test_valid_request_returns_transformed_result(client):
    """A valid {text, action} is transformed by the injected router."""
    from jarvis.api.app import app

    fake = _FakeRouter(answer="a short summary")
    app.state.selection_router = fake
    try:
        resp = _post(client, {"text": "The cat sat on the mat.", "action": "summarize"})
    finally:
        del app.state.selection_router

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["action"] == "summarize"
    assert body["output"] == "a short summary"
    # The text was treated as data: it reached the model inside the fence, and
    # the route did not invent a different selection.
    assert len(fake.calls) == 1
    assert "The cat sat on the mat." in fake.calls[0]["user"]
    assert fake.calls[0]["task_type"] == "conversation"

def test_unknown_action_is_refused_without_calling_the_model(client):
    """An action outside the allowlist is 4xx and never reaches the router."""
    from jarvis.api.app import app

    fake = _FakeRouter()
    app.state.selection_router = fake
    try:
        resp = _post(client, {"text": "anything", "action": "delete-everything"})
    finally:
        del app.state.selection_router

    assert 400 <= resp.status_code < 500, resp.text
    assert resp.status_code == 422
    # The refusal happens before the model call -- no provider is touched.
    assert fake.calls == []

def test_oversized_text_is_refused(client):
    """A selection over the cap is rejected, not silently truncated."""
    from jarvis.api.app import app
    from jarvis.context.selected import MAX_SELECTION_CHARS

    fake = _FakeRouter()
    app.state.selection_router = fake
    try:
        resp = _post(client, {"text": "x" * (MAX_SELECTION_CHARS + 1), "action": "explain"})
    finally:
        del app.state.selection_router

    assert 400 <= resp.status_code < 500, resp.text
    assert resp.status_code == 413
    # Rejected before it was sent anywhere: the model was never called.
    assert fake.calls == []

def test_text_exactly_at_the_cap_is_accepted(client):
    """The boundary at the cap is an accept, proving the route, not the module,
    enforces the limit (the module would have truncated and accepted instead)."""
    from jarvis.api.app import app
    from jarvis.context.selected import MAX_SELECTION_CHARS

    fake = _FakeRouter(answer="ok")
    app.state.selection_router = fake
    try:
        resp = _post(client, {"text": "y" * MAX_SELECTION_CHARS, "action": "explain"})
    finally:
        del app.state.selection_router

    assert resp.status_code == 200, resp.text
    assert len(fake.calls) == 1
    assert resp.json().get("truncated") is False

def test_non_string_text_is_refused(client):
    """A body whose ``text`` is not a string is a caller error, not text."""
    resp = _post(client, {"text": 12345, "action": "explain"})
    assert resp.status_code == 422, resp.text

def test_empty_selection_is_refused(client):
    """Nothing selected -> nothing to transform, refused honestly."""
    from jarvis.api.app import app

    fake = _FakeRouter()
    app.state.selection_router = fake
    try:
        resp = _post(client, {"text": "   ", "action": "summarize"})
    finally:
        del app.state.selection_router

    assert resp.status_code == 422, resp.text
    assert fake.calls == []

def test_endpoint_does_not_touch_the_clipboard(client, monkeypatch):
    """The route never reads the clipboard: no pbpaste, no clipboard module.

    The selection is supplied in the body. If any clipboard accessor were
    reached, this test would fail on the monkeypatched bomb.
    """
    from jarvis.api.app import app

    def _bomb(*_a, **_k):
        raise AssertionError("the transform route must not read the clipboard")

    # Both the documented clipboard tool and the subprocess fallback are armed.
    try:
        import jarvis.tools.clipboard as clip
        monkeypatch.setattr(clip, "read_clipboard", _bomb, raising=False)
        monkeypatch.setattr(clip, "read", _bomb, raising=False)
    except Exception:
        pass
    import subprocess
    monkeypatch.setattr(subprocess, "run", _bomb)
    monkeypatch.setattr(subprocess, "check_output", _bomb)

    fake = _FakeRouter(answer="explained")
    app.state.selection_router = fake
    try:
        resp = _post(client, {"text": "hello", "action": "explain"})
    finally:
        del app.state.selection_router

    assert resp.status_code == 200, resp.text
    assert resp.json()["output"] == "explained"

def test_route_requires_the_api_token(client):
    """The endpoint is authenticated: no token -> refused, model untouched."""
    from jarvis.api.app import app

    fake = _FakeRouter()
    app.state.selection_router = fake
    try:
        resp = client.post("/context/transform",
                           json={"text": "hi", "action": "explain"},
                           headers={"Host": "127.0.0.1"})
    finally:
        del app.state.selection_router

    assert resp.status_code in (401, 403), resp.text
    assert fake.calls == []
