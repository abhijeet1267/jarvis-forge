"""A digest the client computes proves arithmetic, not review.

V28.5 bound Apply to a SHA-256 of (target, old, new) and checked that the digest
matched the pair in the request. Measured: a client posted its own pair, computed
the matching digest itself, and the patch was written -- HTTP 200, file changed.
Every value in that check came from the caller, so it proved nothing about whether
a person had ever seen the change.

The authority has to be a row the *server* wrote. `jarvis/coding/proposals.py`
stores the patch under an id only the server issues, `decide` records the review
against that id, and apply reads the patch back out of the row. A caller cannot
supply a patch, cannot restate one, and cannot approve their own -- because there
is no row, so there is nothing to apply.

This file tests the store directly. The route-level equivalents live with the
route tests; the point here is that the authority model itself holds.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def store(tmp_path, monkeypatch):
    """A proposal store on a throwaway database."""
    from jarvis.db import database as db_module

    db = db_module.Database(tmp_path / "test.db")
    db.init_schema()
    monkeypatch.setattr(db_module, "_DB", db)
    monkeypatch.setattr(db_module, "get_db", lambda: db)
    import jarvis.coding.proposals as proposals

    monkeypatch.setattr(proposals, "get_db", lambda: db)
    return proposals


def test_a_proposal_id_is_not_guessable(store):
    """Guessing an id is the attack: it would let a caller spend another's review."""
    ids = {store.create(workspace_id="WS-1", target_path="a.py", old="x", new="y").proposal_id
           for _ in range(20)}
    assert len(ids) == 20
    for pid in ids:
        assert pid.startswith("PROP-")
        # 16 bytes of token_hex, not a counter.
        assert len(pid) == len("PROP-") + 32


def test_the_served_patch_is_the_stored_patch(store):
    """What the client is shown has to come back unchanged from the row."""
    made = store.create(workspace_id="WS-1", target_path="a.py",
                        old="value = 1\n", new="value = 2\n", diff="d")
    read_back = store.get(made.proposal_id)
    assert read_back.old_text == "value = 1\n"
    assert read_back.new_text == "value = 2\n"
    assert read_back.proposal_digest == made.proposal_digest


def test_a_new_proposal_is_not_approved(store):
    """Being able to name a proposal is not being able to apply it."""
    made = store.create(workspace_id="WS-1", target_path="a.py", old="x", new="y")
    assert made.status == store.CREATED
    assert made.decision == ""
    assert made.approved_digest == ""


def test_approval_names_the_digest_it_approved(store):
    made = store.create(workspace_id="WS-1", target_path="a.py", old="x", new="y")
    approved = store.decide(made.proposal_id, approve=True, decided_by="lead")
    assert approved.status == store.APPROVED
    assert approved.decision == "approved"
    assert approved.approved_digest == made.proposal_digest


def test_one_approval_cannot_be_reused_for_a_different_proposal(store):
    """Two proposals, one approval: the second is still unreviewed."""
    first = store.create(workspace_id="WS-1", target_path="a.py", old="x", new="y")
    store.decide(first.proposal_id, approve=True)
    second = store.create(workspace_id="WS-1", target_path="a.py", old="x", new="z")
    assert store.get(second.proposal_id).status == store.CREATED
    assert store.get(second.proposal_id).approved_digest == ""


def test_a_rejected_proposal_cannot_be_revived_by_approving_it(store):
    made = store.create(workspace_id="WS-1", target_path="a.py", old="x", new="y")
    store.decide(made.proposal_id, approve=False)
    assert store.get(made.proposal_id).status == store.REJECTED
    # Approving afterwards is a no-op: only `awaiting_review` can be decided.
    store.decide(made.proposal_id, approve=True)
    assert store.get(made.proposal_id).status == store.REJECTED


def test_an_expired_proposal_is_detectable(store):
    made = store.create(workspace_id="WS-1", target_path="a.py", old="x", new="y",
                        ttl_minutes=1)
    from datetime import datetime, timedelta, timezone

    assert not store.is_expired(made)
    later = datetime.now(timezone.utc) + timedelta(minutes=5)
    assert store.is_expired(made, now=later)


def test_proposals_are_scoped_to_their_workspace(store):
    store.create(workspace_id="WS-A", target_path="a.py", old="x", new="y")
    store.create(workspace_id="WS-B", target_path="a.py", old="x", new="y")
    assert len(store.list_for_workspace("WS-A")) == 1
    assert len(store.list_for_workspace("WS-B")) == 1


def test_applying_settles_the_proposal_and_records_the_result(store):
    made = store.create(workspace_id="WS-1", target_path="a.py", old="x", new="y")
    store.decide(made.proposal_id, approve=True)
    settled = store.mark_applied(made.proposal_id, result_hash="sha256:abc", backup="/b")
    assert settled.status == store.APPLIED
    assert settled.result_hash == "sha256:abc"
    assert settled.backup_path == "/b"


def test_the_store_does_not_hash_the_fragment_as_the_file(store):
    """`expected_source_hash` is the whole file's hash, and only the caller has it.

    A default of `source_hash(old)` hashed the *fragment being replaced*, which
    never matches the file and refused every legitimate apply. An unset value stays
    empty so the route skips the check rather than comparing against nonsense.
    """
    made = store.create(workspace_id="WS-1", target_path="a.py",
                        old="    return a - b\n", new="    return a + b\n")
    assert made.expected_source_hash == ""
    with_hash = store.create(workspace_id="WS-1", target_path="b.py", old="x", new="y",
                             expected_source_hash="sha256:real")
    assert with_hash.expected_source_hash == "sha256:real"

# ---------------------------------------------------------------------------
# The route-level attack: the exact exploit V28.5 was vulnerable to
# ---------------------------------------------------------------------------

def test_apply_refuses_a_client_supplied_patch_even_with_a_valid_digest():
    """The V28.5 exploit, as a permanent regression.

    The old route accepted target/old/new/digest from the body and checked only
    that the digest matched the pair. Measured then: HTTP 200 and the file
    changed. The route must now refuse because there is no proposal row -- the
    request supplies a patch, and a patch from the wire is not a proposal.
    """
    import importlib
    import inspect

    api = importlib.import_module("jarvis.api.app")
    src = inspect.getsource(api.workspaces_apply_fix)

    # It must take an id, and must not read patch content from the body.
    assert "proposal_id" in src
    assert 'body.get("old")' not in src, (
        "the apply route reads `old` from the request again; a client can then "
        "supply its own patch")
    assert 'body.get("new")' not in src, (
        "the apply route reads `new` from the request again")
    # The patch must come from the stored row.
    assert "proposal.old_text" in src and "proposal.new_text" in src, (
        "the applied patch no longer comes from the stored proposal")


def test_apply_requires_a_proposal_id_before_anything_else():
    """No id means nothing to apply -- refused before any file work."""
    import importlib
    import inspect

    api = importlib.import_module("jarvis.api.app")
    src = inspect.getsource(api.workspaces_apply_fix)
    assert src.index('if not proposal_id') < src.index("get_workspace_registry().resolve("), (
        "a missing proposal id must be refused before the workspace is resolved")


def test_decision_route_exists_and_is_same_origin_guarded():
    """An approval is a server-recorded decision, not a client claim."""
    from tests.conftest import flat_routes
    import importlib

    api = importlib.import_module("jarvis.api.app")
    paths = {r.path for r in flat_routes(api.app)}
    assert "/workspaces/{workspace_id}/proposals/{proposal_id}/decision" in paths
    dev = next(r for r in flat_routes(api.app)
               if r.path == "/workspaces/{workspace_id}/proposals/{proposal_id}/decision")
    deps = [d.call.__name__ for d in dev.dependant.dependencies]
    assert "require_same_origin_auth" in deps, (
        f"recording an approval must be same-origin guarded; guards: {deps}")