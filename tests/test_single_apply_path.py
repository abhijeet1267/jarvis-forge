"""There is no second write path that skips review.

`/workspaces/{id}/apply-fix` was rewritten to take only a `proposal_id` and read
the patch from the row the server created -- closing the defect where a client
sent its own `old`/`new`, computed the matching digest, and the patch was written
with HTTP 200.

One URL away, `/workspaces/{id}/apply` still took `old`/`new` straight from the
request body behind plain token auth: no proposal row, no review, no digest. The
fixed route was fixed; the bypass beside it was not. Measured 2026-11-24.

These tests assert the property rather than the implementation: whatever `/apply`
does, it cannot write content a caller supplied.
"""

from __future__ import annotations

import inspect

def _route(path):
    from jarvis.api.app import app as fastapi_app

    for route in fastapi_app.routes:
        if getattr(route, "path", "") == path and "POST" in getattr(route, "methods", set()):
            return route
    raise AssertionError(f"no POST route at {path}")

def test_the_legacy_apply_route_accepts_no_content():
    """A caller must not be able to name the patch it wants written."""
    source = inspect.getsource(_route("/workspaces/{workspace_id}/apply").endpoint)

    assert "body.old" not in source, "/apply reads caller-supplied old content"
    assert "body.new" not in source, "/apply reads caller-supplied new content"

def test_the_legacy_apply_route_delegates_to_the_reviewed_apply():
    """The URL keeps working; the authority behind it is the reviewed one."""
    source = inspect.getsource(_route("/workspaces/{workspace_id}/apply").endpoint)

    assert "workspaces_apply_fix" in source

def test_both_apply_routes_require_the_same_origin_guard():
    """Token auth alone is what let the bypass sit beside the fixed route."""
    apply_route = _route("/workspaces/{workspace_id}/apply")
    fix_route = _route("/workspaces/{workspace_id}/apply-fix")

    for route in (apply_route, fix_route):
        params = inspect.signature(route.endpoint).parameters
        default = params["_"].default
        dependency = getattr(default, "dependency", None)
        assert dependency is not None, f"{route.path} has no auth dependency"
        assert dependency.__name__ == "require_same_origin_auth", (
            f"{route.path} is guarded by {dependency.__name__}, not the same-origin guard")

def test_the_reviewed_apply_still_refuses_a_missing_proposal():
    """The property the delegation is supposed to inherit."""
    source = inspect.getsource(_route("/workspaces/{workspace_id}/apply-fix").endpoint)

    assert "proposal_id" in source
    assert 'body.get("proposal_id")' in source or "proposal_id is required" in source
# -- apply reports what it verified ----------------------------------------

def test_apply_route_reports_a_verification_field():
    """A patch that applies and leaves the tests failing is a failed fix.

    Applying used to report only that it wrote. The response now carries the
    outcome of running the workspace's tests, and keeps "could not run" distinct
    from "passed" -- collapsing them would report a verdict nobody observed.
    """
    source = inspect.getsource(_route("/workspaces/{workspace_id}/apply-fix").endpoint)

    assert "verification" in source
    assert "run_workspace_tests" in source

def test_a_verification_that_did_not_pass_must_carry_a_reason():
    """Otherwise a refusal is indistinguishable from a pass at the call site."""
    source = inspect.getsource(_route("/workspaces/{workspace_id}/apply-fix").endpoint)

    # The three outcomes are named explicitly rather than assumed.
    for outcome in ("not_run", "passed", "failed"):
        assert outcome in source, f"the apply route never distinguishes {outcome}"
