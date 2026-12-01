"""Every route the macOS client calls must be served by the backend.

A screen that renders a polished empty state over a 404 fails in the same shape
the theme picker did: it looks finished and does nothing. This compares the
client's literal paths against the backend's real route table, so a missing
endpoint is caught by reading code instead of by clicking through every screen.

Getting this check *right* needed three corrections, each of which had made an
earlier version report false results:

1. `jarvis.api.app` must be imported by name. `import jarvis.api.app` binds the
   package's `app` attribute — the FastAPI instance — not the module.
2. Included routers appear on `app.routes` as `_IncludedRouter` wrappers, not as
   flat `APIRoute`s. Skipping them reported 48 routes missing that are served.
3. A client path is compared by *path*: a query string is not part of the route,
   and Swift's `\\(x)` interpolation and FastAPI's `{x}` are the same slot.

A path built from a variable (`/devices/pair/\\(id)/\\(action)`) cannot be
resolved statically. Those are listed explicitly below with the values the
variable is allowed to take, so the check covers them instead of skipping them.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Set

from fastapi.routing import APIRoute

app_module = importlib.import_module("jarvis.api.app")

ROOT = Path(__file__).resolve().parent.parent
VIEWS = ROOT / "macos" / "Vantage" / "Sources"

CALL = re.compile(r'api\.(?:get|post|delete|put|patch)\(\s*"(/[^"]*)"')
INTERP = re.compile(r"\\?\([^)]*\)")
BRACE = re.compile(r"\{[^}]*\}")

#: Paths whose interpolated segment is chosen from a fixed set in the client.
#: Recorded here with the expansion that must be served, because a static scan
#: cannot see through a variable and silently skipping it would hide a real 404.
#:
#: ``DevicesView.decide`` builds ``/devices/pair/\(id)/\(approved ? "approve" :
#: "deny")``. The generic ``\( ... )`` matcher stops at the first ``)`` inside the
#: ternary, so the scan yields the fragment ``.../\(approved ? `` rather than a
#: usable path. :func:`client_paths` folds that fragment back to the key below so
#: the dynamic registry matches what the client actually calls.
_DECIDE = "/devices/pair/\\(id)/\\(approved ? \"approve\" : \"deny\")"

DYNAMIC_PATHS = {
    _DECIDE: [
        "/devices/pair/{pairing_id}/approve",
        "/devices/pair/{pairing_id}/deny",
    ],
}


def normalise(path: str) -> str:
    path = path.split("?", 1)[0]
    path = INTERP.sub("{}", path)
    path = BRACE.sub("{}", path)
    return path.rstrip("/") or "/"


def collect_served(routes) -> Set[str]:
    """Every path the app can dispatch, descending into included routers."""
    served: Set[str] = set()
    for route in routes:
        if isinstance(route, APIRoute):
            served.add(route.path)
            continue
        original = getattr(route, "original_router", None)
        if original is not None:
            served |= collect_served(original.routes)
            continue
        path = getattr(route, "path", None)
        if isinstance(path, str) and path.startswith("/"):
            served.add(path)
    return served


def client_paths() -> Set[str]:
    """Every literal path the macOS client requests."""
    found: Set[str] = set()
    # The ternary in ``DevicesView.decide`` contains a ``)`` that the generic
    # matcher stops at, leaving a fragment. Fold the fragment back to the exact
    # call so the dynamic registry key matches what the caller writes.
    decide_fragment = _DECIDE.split(')/\\(')[0]  # "/devices/pair/\(id"
    for source in VIEWS.rglob("*.swift"):
        text = source.read_text(encoding="utf-8")
        if _DECIDE in text:
            found.add(_DECIDE)
            text = text.replace(_DECIDE, '"__decide__"')
        for found_path in CALL.findall(text):
            if found_path.startswith(decide_fragment):
                continue  # the folded decide call, already recorded verbatim
            found.add(found_path)
    return found


def test_normalisation_treats_interpolations_as_one_slot() -> None:
    assert normalise("/missions/\\(id)/run") == "/missions/{}/run"
    assert normalise("/missions/{mission_id}/run") == "/missions/{}/run"
    assert normalise("/memory?limit=20") == "/memory"
    assert normalise("/undo/\\(entry.entry_id)") == "/undo/{}"


def test_every_client_call_has_a_served_route() -> None:
    served = {normalise(p) for p in collect_served(app_module.app.routes)}
    paths = client_paths()
    assert paths, "no client paths were found — the extraction pattern is stale"

    missing = []
    for path in sorted(paths):
        if path in DYNAMIC_PATHS:
            missing.extend(
                expansion for expansion in DYNAMIC_PATHS[path]
                if normalise(expansion) not in served)
            continue
        if normalise(path) not in served:
            missing.append(path)

    assert not missing, (
        "the macOS client calls paths the backend does not serve, so those "
        f"screens would show an error instead of data: {sorted(set(missing))}")


def test_dynamic_path_registry_is_not_stale() -> None:
    """A recorded dynamic path must still be called by the client.

    Otherwise the registry outlives the code and quietly stops protecting
    anything — the exact rot this file exists to prevent elsewhere.
    """
    stale = sorted(set(DYNAMIC_PATHS) - client_paths())
    assert not stale, f"DYNAMIC_PATHS lists paths the client no longer calls: {stale}"
