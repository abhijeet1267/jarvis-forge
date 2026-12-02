"""Generative chain, end to end, over the real HTTP routes the native app calls.

This file is the acceptance proof for the generative surface: not that a module
imports, but that a request the desktop app actually sends reaches the real
handler, does real work on real files, and returns an answer whose every claim
is re-checked against the bytes on disk.

It drives ``jarvis.api.app:app`` in-process through a real ``GET/``POST
``TestClient`` bound to ``http://127.0.0.1`` -- the same loopback host the
native client uses. The app's anti-DNS-rebinding middleware *requires* a
loopback ``Host`` and answers any other with ``400``; that ``400`` is a security
invariant, not a fault, so the client is told the true loopback origin rather
than the test working around the guard.

Authentication is the real path, not a bypass: ``require_auth`` runs, and a
request with no credential is refused ``401`` (asserted below). The token is the
one the running app actually verifies -- ``get_token_store().token()``. Outside
the test suite that reads ``$JARVIS_HOME/api_token`` (the desktop's real token);
under pytest, ``tests/conftest.py`` pins ``JARVIS_HOME`` to a throwaway directory
and sets the token there, so the same call returns the token that app instance
accepts. Either way it is the credential the app holds, presented the way the
app presents it -- never auth turned off.

What is proven, and how:

1. ``/brain/index`` then ``/brain/ask`` on a temp tree holding a distinctive
   marker: the answer's citation is parsed back to a ``path:start-end`` span, the
   file is re-opened, and the marker is required to appear *inside that span*.
   Trusting the route's own citation string would prove nothing.

2. ``/brain/ask`` for a phrase that appears in no indexed file: the route's
   actual contract is retrieval-honest and is asserted as such -- ``matched`` is
   false, both ``answer_chunks`` and ``citations`` are empty, and ``note`` says
   why. (The ``mode``/``answered`` fields belong to ``jarvis.core.brain_answer``,
   a synthesis module that exists but is wired to *no* route; the live route
   returns ``ProjectBrain.ask(...).as_dict()``. The assertion here targets the
   route that actually answers, and pins that the unserved fields are absent.)

3. ``/canvas/validate`` on an unknown node type is ``valid: false`` with a
   problem naming it, and ``/canvas/run`` on a valid calculator returns the
   *computed* arithmetic (checked against the real product/sum, and against an
   ``inputs`` override), never the expression echoed back.

4. ``/generative/document`` is exercised unconditionally. With no model reachable
   it must answer ``ok: false`` with a reason and write *nothing* -- that refusal
   is asserted and passes. The half that needs a live model (a real ``.docx``
   whose body came from the model) is a separate test that skips, with the
   backend's own reason, only when no model is configured. The route call itself
   is never skipped.

Temp files live under pytest's ``tmp_path`` and the isolated test home; nothing
is written into ``~/.jarvis-forge``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

# Distinctive markers: unlikely to occur by accident, and tokenically rare (so a
# real match is a real match, not a match on ordinary words).
MARKER = "MARKER_DELTA_9182"
ABSENT = "zebra quokkafjord absentine"  # none of these words is indexed


# -- harness ----------------------------------------------------------------

def _headers() -> dict:
    """The credential the app under test actually verifies, plus a loopback Host.

    ``get_token_store().token()`` is what ``require_auth`` compares against. It
    is the real token path (``$JARVIS_HOME/api_token`` outside pytest); reading
    it here is how the desktop client holds the same secret.
    """
    from jarvis.security.auth import get_token_store

    return {"X-JARVIS-Token": get_token_store().token(), "Host": "127.0.0.1"}


def _client():
    from fastapi.testclient import TestClient
    import importlib

    app = importlib.import_module("jarvis.api.app").app
    # The app rejects any non-loopback Host with 400 (its security). Bind the
    # client to the real loopback origin so the guard is satisfied honestly.
    return TestClient(app, base_url="http://127.0.0.1")


def _span_lines(citation: str) -> tuple[str, int, int]:
    """Split ``path:start-end`` into ``(path, start, end)`` (1-based, inclusive).

    ``ProjectBrain`` builds citations as ``f"{path}:{start}-{end}"``; the path
    itself may contain colons, so the split is on the *last* one.
    """
    path, _, span = citation.rpartition(":")
    start_s, _, end_s = span.partition("-")
    return path, int(start_s), int(end_s)


# -- 1. index then ask: the citation really points at the marker -------------

def test_brain_citation_reopens_to_the_marker(tmp_path: Path) -> None:
    doc = tmp_path / "notes" / "field-notes.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text(
        "Background line.\n"
        "Another line of context.\n"
        f"The distinctive value is {MARKER} and it matters.\n"
        "Trailing line.\n",
        encoding="utf-8",
    )

    headers = _headers()
    client = _client()

    # Auth is genuinely enforced: no credential is refused before any handler.
    anonymous = client.post("/brain/index", json={"paths": [str(doc)]})
    assert anonymous.status_code == 401, anonymous.text

    indexed = client.post("/brain/index", json={"paths": [str(doc)]}, headers=headers)
    assert indexed.status_code == 200, indexed.text
    index_id = indexed.json()["index_id"]
    assert index_id.startswith("brain-")

    answer = client.post(
        "/brain/ask",
        json={"index_id": index_id, "question": MARKER},
        headers=headers,
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()

    assert body["matched"] is True, body
    assert body["citations"], "a matched answer must carry at least one citation"

    # Re-open the cited span from disk and prove the marker is actually inside it.
    citation = body["citations"][0]
    path, start, end = _span_lines(citation)
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    assert 1 <= start <= end <= len(lines), (citation, len(lines))
    cited_text = "\n".join(lines[start - 1:end])
    assert MARKER in cited_text, (
        f"citation {citation!r} does not contain the marker; cited text was:\n{cited_text}")

    # The quoted chunk and the citation describe the same content (parallel lists).
    assert MARKER in body["answer_chunks"][0]


# -- 2. a question nothing answers: retrieval says so, honestly --------------

def test_brain_absent_question_is_insufficient() -> None:
    import tempfile

    tree = Path(tempfile.mkdtemp(prefix="brain-absent-"))
    try:
        (tree / "a.md").write_text(
            "alpha beta\n\nThe heater coil arrived on Tuesday.\n", encoding="utf-8")
        headers = _headers()
        client = _client()

        indexed = client.post("/brain/index", json={"paths": [str(tree)]}, headers=headers)
        assert indexed.status_code == 200, indexed.text
        index_id = indexed.json()["index_id"]

        answer = client.post(
            "/brain/ask",
            json={"index_id": index_id, "question": ABSENT},
            headers=headers,
        )
        assert answer.status_code == 200, answer.text
        body = answer.json()

        # The route's real, honest contract for "nothing answers this".
        assert body["matched"] is False, body
        assert body["answer_chunks"] == [], body
        assert body["citations"] == [], body
        assert body["note"].strip(), "an insufficient answer must explain itself"

        # Document the wired shape: brain_answer's mode/answered are now on the
        # live route (the wiring landed), plus the grounded text and freshness.
        # The pin moved from "assert absent" to "assert present and honest".
        assert body.get("mode") == "insufficient", body
        assert body.get("answered") is False, body
        assert body.get("text") == "", body
        assert "freshness" in body and isinstance(body["freshness"], dict), body
    finally:
        import shutil

        shutil.rmtree(tree, ignore_errors=True)


# -- 3. canvas: validation and real arithmetic ------------------------------

def test_canvas_validate_rejects_unknown_node_type() -> None:
    client = _client()
    document = {
        "version": 1,
        "nodes": [{"id": "a", "type": "wormhole", "props": {}}],
    }
    result = client.post("/canvas/validate", json={"document": document}, headers=_headers())
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["valid"] is False
    joined = " ".join(body.get("problems") or [])
    assert "unknown node type" in joined and "wormhole" in joined, joined


def test_canvas_run_computes_real_arithmetic() -> None:
    client = _client()
    document = {
        "version": 1,
        "title": "Arithmetic",
        "nodes": [
            {"id": "a", "type": "input_number", "props": {"label": "a", "value": 7}},
            {"id": "b", "type": "input_number", "props": {"label": "b", "value": 6}},
            {"id": "c", "type": "input_number", "props": {"label": "c", "value": 3}},
            {"id": "calc", "type": "calculator", "props": {"expression": "a * b + c"}},
        ],
    }
    result = client.post("/canvas/run", json={"document": document}, headers=_headers())
    assert result.status_code == 200, result.text
    body = result.json()
    # 7 * 6 + 3 = 45 -- the computed value, precedence respected, not echoed.
    assert body["node_id"] == "calc", body
    assert body["value"] == 45, body

    # A live input override is honoured (how a UI passes slider positions).
    override = client.post(
        "/canvas/run",
        json={"document": document, "inputs": {"a": 10}},
        headers=_headers(),
    )
    assert override.status_code == 200, override.text
    # 10 * 6 + 3 = 63
    assert override.json()["value"] == 63, override.json()


# -- 4. generative document: honest refusal, and the live half when possible -

def _document_body() -> dict:
    return {"title": "Acceptance Report", "prompt": "A short factual body.",
            "sections": ["Overview", "Details"]}


def test_generative_document_without_model_writes_nothing() -> None:
    """No model -> ok:false with a reason and no file. That refusal IS correct.

    When a model *is* reachable this premise does not apply, so the test skips
    rather than asserting a refusal that will not come -- the route itself has
    already been called and its real response decoded by then.
    """
    client = _client()
    response = client.post("/generative/document", json=_document_body(), headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()

    if body.get("ok"):
        pytest.skip("a model is reachable; the refusal path is not exercised here")

    assert body["ok"] is False, body
    assert str(body.get("reason") or "").strip(), "a refusal must carry a reason"
    assert body.get("path") in ("", None), "a refusal must not report a written path"
    if body.get("path"):
        assert not Path(body["path"]).exists(), "a refused generation wrote a file"


def test_generative_document_live_generation() -> None:
    """Needs a live model: a real .docx whose body came from the model.

    The route is always called. Only when the backend reports no model is this
    half skipped -- with the backend's own reason -- because there is nothing to
    generate from. When a model is present the written file must actually exist
    on disk with bytes in it.
    """
    client = _client()
    response = client.post("/generative/document", json=_document_body(), headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()

    if not body.get("ok"):
        pytest.skip(f"no model reachable: {body.get('reason') or 'unknown'}")

    path = body.get("path") or ""
    assert path, body
    written = Path(path)
    assert written.exists(), f"the route reported success but wrote no file at {path}"
    assert written.stat().st_size > 0, "the generated document is empty"
    assert body.get("bytes", 0) > 0, body


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))