"""The patch that was reviewed must be the patch that is written.

The apply route originally took `old`/`new` straight from the request body, so the
patch written was whatever the caller happened to send. Measured: a pair nobody had
reviewed was applied with HTTP 200 and the file changed. That is the gap between "a
person approved a diff" and "a diff was written" -- exactly the kind of distance this
project keeps finding between what a screen says and what the backend does.

The fix binds the change to a digest of (target, old, new). The proposer returns it,
the client sends it back with the apply request, and the backend recomputes it from
the pair it is about to write. A mismatch is a different change, and a different
change needs its own review.

There is no proposal database: the digest is a pure function of the three fields
that define the change, so there is nothing to keep in sync or expire.
"""

from __future__ import annotations

import pytest


def _digest(relative, old, new):
    from jarvis.coding.changes import proposal_digest

    return proposal_digest(relative, old, new)


def test_the_digest_is_stable_and_content_addressed():
    a = _digest("a.py", "x = 1\n", "x = 2\n")
    assert a == _digest("a.py", "x = 1\n", "x = 2\n")
    assert a.startswith("sha256:")
    # Every field participates.
    assert a != _digest("b.py", "x = 1\n", "x = 2\n")
    assert a != _digest("a.py", "x = 9\n", "x = 2\n")
    assert a != _digest("a.py", "x = 1\n", "x = 9\n")


def test_the_digest_cannot_be_fooled_by_splitting_text_differently():
    """("ab","c") and ("a","bc") are different changes and must not collide."""
    assert _digest("p", "ab", "c") != _digest("p", "a", "bc")


def test_a_proposal_exposes_its_digest_for_the_client_to_send_back():
    """A client cannot send back a digest it was never given."""
    from jarvis.coding.changes import ProposedChange

    from pathlib import Path

    change = ProposedChange(path=Path("/tmp/x"), relative="x.py", old="a\n", new="b\n")
    assert change.digest == _digest("x.py", "a\n", "b\n")
    assert change.as_dict()["proposal_digest"] == change.digest


def test_the_apply_route_no_longer_trusts_a_client_digest():
    """Superseded by V28.6, and the reason is worth keeping.

    This file originally asserted that the apply route checked a client-supplied
    digest. That check was real but insufficient: the client supplied the pair AND
    the digest, so it proved the client could do arithmetic, not that anyone had
    reviewed the change. Measured on that build: a forged pair applied with HTTP
    200. V28.6 replaced the digest with server-owned proposal state, so the route
    now takes a proposal id and reads the patch from its own row.

    The digest helpers below still exist and are still used to *bind an approval to
    content*; what changed is that the authority is the row, not the hash.
    """
    import importlib
    import inspect

    api = importlib.import_module("jarvis.api.app")
    src = inspect.getsource(api.workspaces_apply_fix)
    assert "proposal_id" in src
    assert 'body.get("proposal_digest")' not in src, (
        "the route trusts a client-computed digest again")


def test_changing_the_patch_changes_the_digest_it_would_need():
    """The specific substitution: same review, different replacement."""
    reviewed = _digest("config.py", "safe = 1\n", "safe = 2\n")
    substituted = _digest("config.py", "safe = 1\n", "safe = 999\n")
    assert reviewed != substituted, (
        "an unreviewed replacement hashes to the reviewed digest; the binding is broken")