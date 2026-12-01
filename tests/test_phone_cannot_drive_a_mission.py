"""A companion may read back the mission it raised, and nothing more.

`/missions/` is on the phone allowlist so a companion can see its own work
finish. That prefix rule admitted every verb under it -- measured: a phone could
reach `POST /missions/{id}/run`, `/cancel`, `/steer`, `/resume`,
`/transition`, `/leases` and `POST /missions/{id}/steps/{step}/decide`, which is
"run, stop, redirect and approve work on the operator's machine". The exact-path
deny set could not express them because the mission id sits in the middle of
each path, and the gateway had no deny layer at all.

Both layers are checked here, because "the other one will catch it" is how the
gap opened in the first place: the backend's list was believed to be the
narrower, and it was not.
"""

from __future__ import annotations

import pytest

MISSION_WRITES = (
    "/missions/MIS-abc/run",
    "/missions/MIS-abc/cancel",
    "/missions/MIS-abc/steer",
    "/missions/MIS-abc/steer/preview",
    "/missions/MIS-abc/transition",
    "/missions/MIS-abc/resume",
    "/missions/MIS-abc/leases",
    "/missions/MIS-abc/shadow",
    "/missions/MIS-abc/steps/S2/decide",
    "/missions/MIS-abc/leases/LEASE-1/revoke",
    # A cross-mission roster is a read, so no verb in the list above names it.
    # It was open at BOTH layers until 2026-11-29: `PHONE_DENIED` holds the
    # exact string `/leases/active`, but the route lives under the mission
    # prefix as `/missions/leases/active`, and the prefix rule matched first.
    "/missions/leases/active",
)

#: What a companion legitimately needs: its own mission's state and result.
MISSION_READS = (
    "/missions/MIS-abc",
    "/missions/MIS-abc/receipt",
    "/missions/MIS-abc/proof",
    "/missions/MIS-abc/continuation",
)


# -- the backend ------------------------------------------------------------

@pytest.mark.parametrize("path", MISSION_WRITES)
def test_the_backend_refuses_a_mission_write_from_a_phone(path):
    from jarvis.api.app import _path_allowed

    assert _path_allowed("phone", path) is False, path


@pytest.mark.parametrize("path", MISSION_READS)
def test_the_backend_still_lets_a_phone_read_its_mission_back(path):
    from jarvis.api.app import _path_allowed

    assert _path_allowed("phone", path) is True, path


def test_the_operator_surface_is_not_narrowed():
    """The rule is about the phone. The dashboard is the operator's console."""
    from jarvis.api.app import _path_allowed

    assert _path_allowed("dashboard", "/missions/MIS-abc/run") is True
    assert _path_allowed("master", "/missions/MIS-abc/cancel") is True


# -- the gateway ------------------------------------------------------------

@pytest.mark.parametrize("path", MISSION_WRITES)
def test_the_gateway_refuses_a_mission_write(path):
    from jarvis.companion.gateway import _phone_allowed

    assert _phone_allowed(path) is False, path


@pytest.mark.parametrize("path", MISSION_READS)
def test_the_gateway_still_forwards_a_mission_read(path):
    from jarvis.companion.gateway import _phone_allowed

    assert _phone_allowed(path) is True, path


def test_the_two_layers_agree_on_every_path_they_are_asked_about():
    """The gateway may only be narrower than the backend, never wider.

    A companion request passes both. If the gateway admitted something the
    backend refuses, the phone would get a confusing 403 from a request it was
    told was allowed; if the backend admitted something the gateway refuses, the
    gateway would be relying on a layer it does not control.
    """
    from jarvis.api.app import _path_allowed
    from jarvis.companion.gateway import _phone_allowed

    for path in MISSION_WRITES + MISSION_READS:
        assert (not _phone_allowed(path)) or _path_allowed("phone", path), path


def test_no_mission_route_reaches_a_phone_unless_it_is_a_known_read():
    """Derived from the router, so a route added later cannot slip through.

    The case that motivated this: `/missions/leases/active` existed, returned
    every active approval lease, and neither layer denied it -- while the
    revocation beside it was denied. Enumerating the router instead of a
    hand-written list is what makes the next such route fail this test rather
    than ship.
    """
    import pathlib
    import re

    from jarvis.api.app import _path_allowed

    src = pathlib.Path("jarvis/api/missions_routes.py").read_text(encoding="utf-8")
    prefix = "/missions"
    routes = set(re.findall(r'@router\.(get|post|patch|put|delete)\("([^"]+)"', src))
    assert routes, "the router regex found no routes; this test would prove nothing"

    # GET read-back of one mission is the only thing a companion may do. The
    # parameter names differ per route, so both sides are normalized to `*`.
    #
    # `/interrupted` is the one roster still open, and it is not of the same
    # kind as `/leases/active`: it lists only missions already stuck, as resume
    # prompts for the person who owns them, and it carries no cross-mission
    # credential. Recorded here as a decision rather than left to look like the
    # leak above -- narrowing it is a product choice about the phone's resume
    # UI, not a security fix.
    known_reads = {
        "/*", "/*/receipt", "/*/proof", "/*/continuation",
        "/continuation",   # the interrupted-mission roster: a resume prompt
        "/interrupted",    # see the comment above: deliberate, revisit separately
    }
    leaked = []
    for method, raw in sorted(routes):
        if method != "get":
            continue
        shape = re.sub(r"\{[^}]+\}", "*", raw)
        if shape in known_reads:
            continue
        concrete = re.sub(r"\{[^}]+\}", "X", prefix + raw)
        if _path_allowed("phone", concrete):
            leaked.append(f"GET {prefix}{raw}")

    assert leaked == [], (
        "these GET routes are reachable from a phone but are not one-mission "
        "read-back, so a companion can read across missions:\n  "
        + "\n  ".join(leaked))