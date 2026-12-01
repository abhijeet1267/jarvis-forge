"""A literal route must be registered before the parameterised one that shadows it.

`GET /missions/{mission_id}` captures any single path segment, including
`continuation`. When `/missions/continuation` was declared after it, the server
answered 404 for a route that existed -- the router matched `{mission_id}` first
and looked up a mission literally named "continuation".

Measured 2026-11-24 in the packaged backend: `/design/assets` served fine while
`/missions/continuation` returned 404, and the route table showed both routes
registered, in the wrong order. A unit test that only checked "the route exists"
would have passed.

This is a FastAPI/Starlette behaviour, not a bug in either route: order of
registration is order of matching.
"""

from __future__ import annotations

def _get_paths() -> list:
    from jarvis.api import missions_routes

    router = missions_routes.build_router(lambda: None)
    return [route.path for route in router.routes
            if "GET" in getattr(route, "methods", set())]

def test_the_continuation_report_is_not_shadowed_by_the_mission_lookup():
    paths = _get_paths()

    assert "/missions/continuation" in paths, "the continuation report is not registered"
    assert "/missions/{mission_id}" in paths

    literal = paths.index("/missions/continuation")
    parameterised = paths.index("/missions/{mission_id}")
    assert literal < parameterised, (
        "GET /missions/{mission_id} is registered before /missions/continuation, "
        "so it captures the literal path and the report answers 404")

def test_the_resume_route_is_a_post_and_cannot_be_shadowed():
    """POST /missions/{mission_id}/resume has a distinct shape; a guard, not a fix."""
    from jarvis.api import missions_routes

    router = missions_routes.build_router(lambda: None)
    resume = [r for r in router.routes
              if getattr(r, "path", "") == "/missions/{mission_id}/resume"]
    assert resume, "the resume route is missing"
    assert "POST" in getattr(resume[0], "methods", set())


# ---------------------------------------------------------------------------
# The same shadowing, in the memory routes
# ---------------------------------------------------------------------------

def _memory_get_paths() -> list:
    from jarvis.api.app import app

    return [route.path for route in app.routes
            if "GET" in getattr(route, "methods", set())
            and str(getattr(route, "path", "")).startswith("/memory")]

def test_the_memory_context_preview_is_not_shadowed_by_the_memory_lookup():
    """`GET /memory/{memory_id}` captures "context" the same way.

    Measured 2026-11-25 on a disposable backend: the endpoint was declared
    after the parameterised lookup and answered 404, so the "memory used"
    affordance had no backend to call. This is the third time this class of
    ordering error has appeared, so it is pinned rather than remembered.
    """
    paths = _memory_get_paths()

    assert "/memory/context" in paths, "the context preview is not registered"
    assert "/memory/{memory_id}" in paths

    literal = paths.index("/memory/context")
    parameterised = paths.index("/memory/{memory_id}")
    assert literal < parameterised, (
        "GET /memory/{memory_id} is registered before /memory/context, so it "
        "captures the literal path and the preview answers 404")
