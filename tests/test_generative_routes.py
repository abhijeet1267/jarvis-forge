"""Tests for the generative routes: project brain, canvas, and artifacts.

These are fastapi ``TestClient`` tests against the real application, so the
auth dependency under test is the app's own ``require_auth`` -- not a stand-in.
The generation routes are exercised with a stubbed model router: the model call
is the one thing a test must not make, but everything around it -- the prompt,
the JSON it accepts, the ``write_document`` / ``write_presentation`` call and
the file it leaves on disk -- is the production path.

The auth test below is the one that matters most: these routes read local files
and write to disk, so a route reachable without a token would be the defect.
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# `require_auth` is the application's own dependency -- the same one every
# protected route in the real app is wired with. The router is mounted on a
# dedicated app rather than on the shared `app` so this test neither depends on
# the mount line the lead adds to app.py nor mutates the global route table (a
# second mount would break test_no_duplicate_routes). The auth under test is
# still the real one: `build_router(require_auth)` is exactly how app.py wires
# every sibling router.
from jarvis.api.app import require_auth
from jarvis.api import generative_routes


TEST_TOKEN = "test-token-do-not-use-in-production"
AUTH_HEADERS = {"X-JARVIS-Token": TEST_TOKEN}


def _build_app() -> FastAPI:
    test_app = FastAPI()
    test_app.include_router(generative_routes.build_router(require_auth))
    return test_app


@pytest.fixture()
def client() -> TestClient:
    """An authenticated client at a loopback base URL.

    ``base_url`` is loopback because the app refuses a non-loopback Host header
    (DNS-rebinding defence); the default ``testserver`` host is correctly
    rejected, so a test that used it would fail auth for the wrong reason.
    """
    client = TestClient(_build_app(), base_url="http://127.0.0.1:8765")
    client.headers.update(AUTH_HEADERS)
    return client


@pytest.fixture()
def anon_client() -> TestClient:
    return TestClient(_build_app(), base_url="http://127.0.0.1:8765")


def _marker_file(root: Path) -> Path:
    """A real file whose marker line a citation must point at."""
    path = root / "notes.md"
    # The marker sits on line 3. The question below is built from that one word
    # and a word unique to it, so the matching chunk provably covers line 3.
    path.write_text(
        "# Project notes\n"
        "\n"
        "The deployment uses MARKER_ALPHA_7431 for the queue name.\n"
        "\n"
        "Other unrelated content follows here.\n",
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# Project brain
# ---------------------------------------------------------------------------
def test_brain_index_then_ask_cites_the_real_lines(client: TestClient, tmp_path: Path) -> None:
    source = _marker_file(tmp_path)

    indexed = client.post("/brain/index", json={"paths": [str(source)]})
    assert indexed.status_code == 200, indexed.text
    body = indexed.json()
    assert body["index_id"]
    assert body["chunks"] >= 1
    assert [f["path"] for f in body["files"]] == [str(source)]

    asked = client.post(
        "/brain/ask",
        json={"index_id": body["index_id"], "question": "MARKER_ALPHA_7431 queue"},
    )
    assert asked.status_code == 200, asked.text
    answer = asked.json()
    assert answer["matched"] is True
    assert answer["citations"], "a matched answer must carry at least one citation"

    # The citation is ``path:start-end``. Re-open the file and prove the cited
    # lines actually contain the marker -- a citation you cannot re-open the
    # file and find is a bug, not a formatting detail.
    citation = answer["citations"][0]
    path_str, span = citation.rsplit(":", 1)
    start, end = (int(part) for part in span.split("-"))
    lines = Path(path_str).read_text(encoding="utf-8").splitlines()
    cited_text = "\n".join(lines[start - 1:end])
    assert "MARKER_ALPHA_7431" in cited_text
    # And the returned chunk text is the same span, verbatim.
    assert "MARKER_ALPHA_7431" in answer["answer_chunks"][0]


def test_brain_ask_unknown_index_is_404(client: TestClient) -> None:
    response = client.post("/brain/ask", json={"index_id": "brain-does-not-exist",
                                               "question": "anything"})
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Generative canvas
# ---------------------------------------------------------------------------
def test_canvas_validate_rejects_unknown_node_type(client: TestClient) -> None:
    document = {
        "version": 1,
        "title": "Bad",
        "nodes": [{"id": "n1", "type": "hologram", "props": {}}],
    }
    response = client.post("/canvas/validate", json={"document": document})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["valid"] is False
    assert any("unknown node type 'hologram'" in problem for problem in body["problems"])


def test_canvas_run_returns_correct_arithmetic(client: TestClient) -> None:
    # value = (price * quantity) - discount, against the *supplied* inputs.
    document = {
        "version": 1,
        "title": "Invoice",
        "nodes": [
            {"id": "price", "type": "input_number", "props": {"label": "Price", "value": 10}},
            {"id": "quantity", "type": "input_number", "props": {"label": "Qty", "value": 2}},
            {"id": "discount", "type": "input_number", "props": {"label": "Discount", "value": 5}},
            {"id": "total", "type": "calculator",
             "props": {"expression": "price * quantity - discount"}},
        ],
    }
    inputs = {"price": 10, "quantity": 7, "discount": 5}
    response = client.post("/canvas/run",
                           json={"document": document, "node_id": "total", "inputs": inputs})
    assert response.status_code == 200, response.text
    body = response.json()
    # 10 * 7 - 5 = 65. The route must return the computed value, not echo the
    # expression. 65 is wrong if any of the three inputs is dropped.
    assert body["value"] == 65
    assert body["inputs"] == inputs


def test_canvas_run_resolves_a_lone_calculator_without_a_node_id(client: TestClient) -> None:
    document = {
        "version": 1,
        "nodes": [
            {"id": "a", "type": "input_number", "props": {"label": "A", "value": 1}},
            {"id": "b", "type": "input_number", "props": {"label": "B", "value": 1}},
            {"id": "sum", "type": "calculator", "props": {"expression": "a + b"}},
        ],
    }
    response = client.post("/canvas/run",
                           json={"document": document, "inputs": {"a": 20, "b": 22}})
    assert response.status_code == 200, response.text
    assert response.json()["value"] == 42
    assert response.json()["node_id"] == "sum"


def test_canvas_run_rejects_a_well_formed_but_bad_expression(client: TestClient) -> None:
    document = {
        "version": 1,
        "nodes": [
            {"id": "x", "type": "input_number", "props": {"label": "X", "value": 1}},
            {"id": "calc", "type": "calculator", "props": {"expression": "__import__('os')"}},
        ],
    }
    response = client.post("/canvas/run",
                           json={"document": document, "node_id": "calc", "inputs": {}})
    # The expression is refused by the allowlist. It may be caught at
    # validation time (422 invalid_canvas) or at evaluation time (422
    # canvas_error); either way it must not execute and must not be 200.
    assert response.status_code == 422, response.text


# ---------------------------------------------------------------------------
# Generative artifacts (stubbed model)
# ---------------------------------------------------------------------------
class _StubRouter:
    """A model router that returns canned JSON and never reaches the network."""

    def __init__(self, payload):
        self._payload = payload
        self.calls = []

    def route(self, task_type, complexity="normal"):
        return types.SimpleNamespace(provider="stub", model="stub-model",
                                     reason="stub", role="general")

    async def complete_json(self, system, user, **kwargs):
        self.calls.append((system, user))
        return self._payload


@pytest.fixture()
def stub_core(monkeypatch):
    """Replace the app's core with one whose router is a stub.

    ``build_router`` resolves ``get_core`` lazily from the ``jarvis.api.app``
    *module*, so patching that module's symbol is what the already-included
    router sees. ``jarvis/api/__init__.py`` re-exports the FastAPI instance as
    ``app``, which shadows the submodule name on the package -- so the real
    module is fetched from ``sys.modules`` rather than via ``from jarvis.api
    import app``.
    """
    import sys

    app_module = sys.modules["jarvis.api.app"]

    def _install(payload):
        core = types.SimpleNamespace(router=_StubRouter(payload))
        monkeypatch.setattr(app_module, "get_core", lambda: core)
        return core

    return _install


def test_generative_document_writes_a_docx_with_the_stub_text(
        client: TestClient, stub_core, tmp_path: Path) -> None:
    payload = {"sections": {
        "Overview": ["STUB_BODY_ALPHA gives the summary the caller asked for."],
        "Usage": ["STUB_BODY_BETA explains how the tool is used in practice."],
    }}
    stub_core(payload)

    response = client.post("/generative/document", json={
        "title": "Route Test Doc",
        "prompt": "Explain the system.",
        "sections": [{"heading": "Overview"}, {"heading": "Usage"}],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True, body
    written = Path(body["path"])
    assert written.suffix == ".docx"
    assert written.is_file()

    # Re-open the real .docx and prove the stub's text is in it. A file that
    # exists but holds "to be written" would pass an existence check and fail
    # this one, which is the point.
    from docx import Document

    text = "\n".join(p.text for p in Document(str(written)).paragraphs)
    assert "STUB_BODY_ALPHA" in text
    assert "STUB_BODY_BETA" in text


def test_generative_presentation_writes_a_pptx_with_the_stub_text(
        client: TestClient, stub_core, tmp_path: Path) -> None:
    payload = {"slides": {
        "Context": ["STUB_BULLET_ALPHA frames the problem."],
        "Results": ["STUB_BULLET_BETA states the outcome."],
    }}
    stub_core(payload)

    response = client.post("/generative/presentation", json={
        "title": "Route Test Deck",
        "prompt": "Tell the story.",
        "slides": [{"title": "Context"}, {"title": "Results"}],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True, body
    written = Path(body["path"])
    assert written.suffix == ".pptx"
    assert written.is_file()

    from pptx import Presentation

    text_parts = []
    for slide in Presentation(str(written)).slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                text_parts.append(shape.text_frame.text)
    text = "\n".join(text_parts)
    assert "STUB_BULLET_ALPHA" in text
    assert "STUB_BULLET_BETA" in text


def test_generative_document_without_a_model_writes_nothing(
        client: TestClient, monkeypatch) -> None:
    """No model reachable -> ok:false, a reason, and no file on disk."""
    import sys

    app_module = sys.modules["jarvis.api.app"]

    class _NoModelRouter:
        def route(self, task_type, complexity="normal"):
            return types.SimpleNamespace(provider="local", model="deterministic-planner",
                                         reason="no model endpoint configured", role="rules")

    core = types.SimpleNamespace(router=_NoModelRouter())
    monkeypatch.setattr(app_module, "get_core", lambda: core)

    from jarvis.design.assets import DesignAssetStore

    design_dir = DesignAssetStore().directory
    before = {p.name for p in design_dir.glob("*")} if design_dir.is_dir() else set()

    response = client.post("/generative/document", json={
        "title": "Never Written",
        "sections": [{"heading": "Overview"}],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["reason"]
    assert body["path"] == ""

    # Nothing was written: a .docx of "to be written" under an ok:false answer
    # would be exactly the placeholder this route refuses to ship.
    after = {p.name for p in design_dir.glob("*")} if design_dir.is_dir() else set()
    assert after == before


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
def test_generative_routes_require_auth(anon_client: TestClient) -> None:
    """Without the token every route is refused, before it does any work."""
    probe = {"paths": ["/tmp/whatever"]}
    for method, path, payload in [
        ("post", "/brain/index", probe),
        ("post", "/brain/ask", {"index_id": "x", "question": "y"}),
        ("post", "/canvas/validate", {"document": {}}),
        ("post", "/canvas/run", {"document": {}, "node_id": "x"}),
        ("post", "/generative/document", {"title": "t", "sections": ["Overview"]}),
        ("post", "/generative/presentation", {"title": "t", "slides": ["Context"]}),
    ]:
        response = getattr(anon_client, method)(path, json=payload)
        assert response.status_code in (401, 403), (
            f"{path} answered {response.status_code} without a token")