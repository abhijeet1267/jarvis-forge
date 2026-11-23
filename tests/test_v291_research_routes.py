"""The three research operations that had a tool but no HTTP route.

``extract_paper_methods``, ``extract_paper_limitations`` and
``link_paper_to_project`` all existed as registered tools, so the planner could
reach them by natural language — but the native Research screen had no way to
call them, because there was no route behind them. These tests pin the route
contract the screen now uses:

* extraction reads the stored abstract and returns only sentences that contain
  the cue phrases. An empty abstract is reported as "no abstract stored", never
  presented as "this paper has no methods";
* linking persists ``project_id`` on the paper row and returns the updated row;
* an unknown paper id is a 404, not a silent success;
* linking to a project that does not exist is refused (400), because that would
  create a dangling reference in the graph;
* notes can be filtered by ``paper_id``, which the detail pane needs.
"""

from __future__ import annotations

import pytest

from jarvis.research.papers import PaperStore


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from jarvis.api.app import app

    return TestClient(app, base_url="http://127.0.0.1:8765")


def _headers() -> dict:
    return {
        "X-JARVIS-Token": "test-token-do-not-use-in-production",
        "Host": "127.0.0.1",
    }


def _paper_with_abstract() -> str:
    from jarvis.research.papers import PaperStore as Store

    paper = Store().add(
        title="Online Sketch-based Query Optimization",
        authors=["Izenov"],
        year=2021,
        abstract=(
            "We propose a new skimming method for query optimization. "
            "We evaluate on TPC-H and a synthetic workload. "
            "However, we assume single-node execution and cannot handle distributed plans."
        ),
        source_backend="arxiv",
    )
    return paper.paper_id


def _unlinked_paper(title: str) -> str:
    """A paper under a title unique to one test.

    ``PaperStore.add`` de-duplicates by title: reusing a fixed title across
    files hands back a row an earlier test already linked, so link-state
    assertions must start from a row nothing else can reach.
    """
    return PaperStore().add(
        title=title, abstract="We propose a method.", source_backend="arxiv"
    ).paper_id


def _paper_without_abstract() -> str:
    paper = PaperStore().add(title="Bare Reference With No Abstract", source_backend="user")
    return paper.paper_id


# ---------------------------------------------------------------------------
# extraction
# ---------------------------------------------------------------------------


def test_extract_methods_returns_the_sentences_naming_the_approach(client):
    paper_id = _paper_with_abstract()
    response = client.post(f"/papers/{paper_id}/extract-methods", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["paper_id"] == paper_id
    assert body["methods"], "the abstract says 'we propose', so a method sentence exists"
    assert any("skimming" in sentence.lower() for sentence in body["methods"])
    # Extraction returns source sentences, not a paraphrase invented by a model.
    assert all(isinstance(sentence, str) for sentence in body["methods"])


def test_extract_methods_on_a_paper_with_no_abstract_says_so(client):
    paper_id = _paper_without_abstract()
    response = client.post(f"/papers/{paper_id}/extract-methods", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["methods"] == []
    # The distinction that matters: no stored abstract is not "no methods".
    assert body.get("abstract_stored") is False
    assert "abstract" in body["message"].lower()


def test_extract_methods_unknown_paper_is_404(client):
    response = client.post("/papers/PAPER_does_not_exist/extract-methods", headers=_headers())
    assert response.status_code == 404
    assert "PAPER_does_not_exist" in response.json()["detail"]


def test_extract_limitations_returns_the_caveat_sentence(client):
    paper_id = _paper_with_abstract()
    response = client.post(f"/papers/{paper_id}/extract-limitations", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["limitations"], "the abstract says 'however, we assume'"
    assert any("single-node" in sentence.lower() for sentence in body["limitations"])


def test_extract_limitations_on_a_paper_with_no_abstract_says_so(client):
    paper_id = _paper_without_abstract()
    response = client.post(f"/papers/{paper_id}/extract-limitations", headers=_headers())
    assert response.status_code == 200
    body = response.json()
    assert body["limitations"] == []
    assert body.get("abstract_stored") is False


def test_extraction_does_not_invent_when_nothing_matches(client):
    """A real abstract with no method cue yields an empty list, not filler."""
    paper = PaperStore().add(
        title="A Survey",
        abstract="This is a short note about a database conference in 1998 and its attendees.",
        source_backend="arxiv",
    )
    response = client.post(
        f"/papers/{paper.paper_id}/extract-methods", headers=_headers()
    )
    assert response.status_code == 200
    body = response.json()
    assert body["methods"] == []
    # An abstract IS stored here; the extraction simply found nothing.
    assert body.get("abstract_stored") is True


# ---------------------------------------------------------------------------
# linking
# ---------------------------------------------------------------------------


def _create_project(name: str) -> str:
    from jarvis.api.app import get_core

    return get_core().graph.create_project(name=name)


def test_link_paper_to_project_persists_the_project_id(client):
    paper_id = _unlinked_paper("Link-persists paper")
    project_id = _create_project("research-route-link")
    response = client.post(
        f"/papers/{paper_id}/project",
        json={"project_id": project_id},
        headers=_headers(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project_id"] == project_id
    assert body["paper_id"] == paper_id
    # Persisted, not merely echoed: a fresh read shows the link.
    assert PaperStore().get(paper_id).project_id == project_id


def test_linking_a_paper_to_an_unknown_project_is_refused(client):
    # The id is unique per test: PaperStore.add de-duplicates by title and would
    # otherwise hand back the row an earlier test already linked.
    paper_id = _unlinked_paper("Unknown-project link target")
    response = client.post(
        f"/papers/{paper_id}/project",
        json={"project_id": "proj_does_not_exist"},
        headers=_headers(),
    )
    assert response.status_code == 400
    assert "does_not_exist" in response.json()["detail"]
    # The refusal must not have half-written the link.
    assert PaperStore().get(paper_id).project_id is None


def test_linking_an_unknown_paper_is_404(client):
    project_id = _create_project("research-route-link-missing-paper")
    response = client.post(
        "/papers/PAPER_nope/project",
        json={"project_id": project_id},
        headers=_headers(),
    )
    assert response.status_code == 404


def test_linking_without_a_project_id_is_rejected(client):
    paper_id = _paper_with_abstract()
    response = client.post(
        f"/papers/{paper_id}/project", json={"project_id": ""}, headers=_headers()
    )
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# notes filtered by paper
# ---------------------------------------------------------------------------


def test_notes_can_be_filtered_by_paper_id(client):
    # Distinct titles: PaperStore de-duplicates by title, and test_research.py
    # stores a paper under the shared title, so reusing it would collect that
    # file's notes under this one.
    first = PaperStore().add(
        title="Note-filter subject", abstract="We propose a method.",
        source_backend="arxiv",
    ).paper_id
    second = PaperStore().add(
        title="Note-filter other subject", abstract="We propose another method.",
        source_backend="arxiv",
    ).paper_id

    client.post(
        "/research/notes",
        json={"claim": "The skimming method targets TPC-H.", "claim_type": "source_fact",
              "paper_id": first},
        headers=_headers(),
    )
    client.post(
        "/research/notes",
        json={"claim": "Unrelated.", "claim_type": "interpretation", "paper_id": second},
        headers=_headers(),
    )

    response = client.get(f"/research/notes?paper_id={first}", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["notes"]) == 1
    assert body["notes"][0]["paper_id"] == first


def test_note_add_still_works_through_the_existing_route(client):
    """Guard against the filter change breaking the add path."""
    paper_id = _paper_with_abstract()
    response = client.post(
        "/research/notes",
        json={"claim": "Source claim.", "claim_type": "source_fact", "paper_id": paper_id},
        headers=_headers(),
    )
    assert response.status_code == 200, response.text
    assert response.json()["paper_id"] == paper_id


def test_a_source_fact_note_without_a_paper_is_downgraded_not_stored_as_a_fact(client):
    """The store's invariant survives the HTTP layer: a fact needs a source.

    ``ResearchNoteStore.add`` deliberately downgrades an unlinked ``source_fact``
    to ``interpretation`` rather than dropping the note, so the HTTP route must
    return that downgraded type — never a note that still claims to be sourced.
    """
    response = client.post(
        "/research/notes",
        json={"claim": "Unsourced fact.", "claim_type": "source_fact"},
        headers=_headers(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["claim_type"] == "interpretation"
    assert body["paper_id"] in (None, "")
    assert body["evidence"], "the downgrade must say why it is not a fact"


# ---------------------------------------------------------------------------
# auth
# ---------------------------------------------------------------------------


def test_extraction_requires_the_token(client):
    paper_id = _paper_with_abstract()
    response = client.post(f"/papers/{paper_id}/extract-methods")  # no header
    assert response.status_code in (401, 403)
    # And it must not have leaked the extraction in the body.
    assert "methods" not in response.text