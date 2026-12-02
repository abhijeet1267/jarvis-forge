"""`/brain/ask` is grounded: it answers from the index, cites real spans, and
reports whether those citations are still fresh.

The three research modules (brain_answer, brain_freshness, grounded) were real
but had no caller; `/brain/ask` returned raw chunks only. This pins the wiring
and, most importantly, the trap it must not fall into: a freshness snapshot
taken at ASK time would report a stale quote as fresh. The snapshot must be
taken when the index is built.
"""
from __future__ import annotations

import pathlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jarvis.api import generative_routes
from jarvis.api.app import require_auth
from tests.conftest import TEST_TOKEN

AUTH = {"X-JARVIS-Token": TEST_TOKEN}


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(generative_routes.build_router(require_auth))
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers.update(AUTH)
    generative_routes._BRAINS.clear()
    return c


def test_ask_returns_the_grounded_shape(tmp_path: pathlib.Path):
    f = tmp_path / "doc.md"
    f.write_text("# Payment\n\nThe retry budget is thirty seconds and the backoff doubles.\n")
    c = _client()
    idx = c.post("/brain/index", json={"paths": [str(f)]}).json()
    body = c.post("/brain/ask", json={"index_id": idx["index_id"],
                                      "question": "retry budget backoff"}).json()
    # Legacy fields preserved for the Swift decoder and old callers.
    assert "matched" in body and "answer_chunks" in body
    # The grounded shape is now present.
    assert body["mode"] in ("retrieval_only", "synthesis"), body
    assert isinstance(body["freshness"], dict)
    assert body["freshness"]["ok"] is True


def test_a_citation_is_fresh_until_the_indexed_file_changes(tmp_path: pathlib.Path):
    """The load-bearing trap: freshness must compare against INDEX time."""
    f = tmp_path / "spec.md"
    f.write_text("# Spec\n\nThe session token is rotated every hour by the gateway.\n")
    c = _client()
    idx = c.post("/brain/index", json={"paths": [str(f)]}).json()
    fresh = c.post("/brain/ask", json={"index_id": idx["index_id"],
                                       "question": "session token rotated gateway"}).json()
    assert fresh["freshness"]["ok"] is True

    # Now change the file under the same index. The index still quotes the old
    # bytes, so the citation is stale -- a snapshot taken at ask time would
    # wrongly say fresh.
    f.write_text("# Spec\n\nThe session token is now rotated every FIFTEEN minutes.\n")
    stale = c.post("/brain/ask", json={"index_id": idx["index_id"],
                                       "question": "session token rotated gateway"}).json()
    assert stale["freshness"]["ok"] is False, (
        "a stale quote was reported fresh; the snapshot was taken at ask time, not index time")


def test_no_model_means_retrieval_only_never_a_fabricated_answer(tmp_path: pathlib.Path):
    f = tmp_path / "n.md"
    f.write_text("# Note\n\nAlpha beta gamma described the quokka protocol.\n")
    c = _client()
    idx = c.post("/brain/index", json={"paths": [str(f)]}).json()
    body = c.post("/brain/ask", json={"index_id": idx["index_id"],
                                      "question": "quokka protocol alpha"}).json()
    # With no model configured the answer must be retrieval, not invention.
    assert body["mode"] in ("retrieval_only", "insufficient")
    if body["mode"] == "retrieval_only":
        assert body["text"], "a retrieval-only answer still carries the quoted evidence"


def test_an_unmatched_question_is_insufficient(tmp_path: pathlib.Path):
    f = tmp_path / "x.md"
    f.write_text("# One\n\nNothing about astronomy lives in this file.\n")
    c = _client()
    idx = c.post("/brain/index", json={"paths": [str(f)]}).json()
    body = c.post("/brain/ask", json={"index_id": idx["index_id"],
                                      "question": "zebra quokkafjord absentine"}).json()
    assert body["matched"] is False
    assert body["mode"] == "insufficient"
    assert body["text"] == ""