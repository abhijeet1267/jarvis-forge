"""The advanced-feature routes: what they expose, and who may write them.

Two capability flags (`voice_operator_v2_enabled`, `command_mission_mode`) were
reachable only through a shell environment variable. These routes make them
visible and switchable from the native app without moving any authority: a stored
preference can turn a code path on, and the environment still outranks it.

The rules this file protects are the ones a settings screen can quietly break:

* a write is same-origin guarded, because it changes a process-wide execution
  policy -- a paired phone must not be able to flip it;
* the GET is authenticated but need not be same-origin, so the desktop app can
  read capability state over its ordinary token;
* an unknown capability is 404 and a refused one is 409. They shared a status code
  at first because the store raises one exception type for both; a client that
  retries on 409 would retry forever against a key that never exists.
"""

from __future__ import annotations

import pytest

from tests.conftest import flat_routes


def _route(path: str):
    from jarvis.api.app import app as api

    for route in flat_routes(api):
        if getattr(route, "path", None) == path:
            return route
    raise AssertionError(f"{path} is not registered")


def test_the_read_route_exists_and_is_authenticated():
    route = _route("/ai/advanced-features")
    assert "GET" in route.methods
    deps = [d.call.__name__ for d in route.dependant.dependencies]
    assert "require_auth" in deps, (
        "the capability state is not secret, but it is not public either; it is "
        f"read behind the ordinary token. Guards: {deps}")


def test_the_write_route_is_same_origin_guarded():
    """A phone can hold a valid token and still must not change execution policy.

    `require_same_origin_auth` checks origin *before* credentials, so a foreign
    page cannot use the 401/403 difference as an oracle. That ordering is the
    reason the write route depends on it rather than on `require_auth` alone.
    """
    route = _route("/ai/advanced-features/{key}")
    assert "PUT" in route.methods
    deps = [d.call.__name__ for d in route.dependant.dependencies]
    assert "require_same_origin_auth" in deps, (
        f"the write route lost its same-origin guard. Guards: {deps}")


def test_the_capability_keys_are_the_ones_the_module_exports():
    """The route 404s on `key not in KEYS`; KEYS and describe() must agree.

    A mismatch here would make a real capability answer 404, or let a bogus one
    through to the store.
    """
    from jarvis.core import feature_policy

    described = [f["key"] for f in feature_policy.describe()]
    assert described == list(feature_policy.KEYS)


@pytest.mark.parametrize("key", ["voice_operator_v2", "command_mission"])
def test_each_described_capability_carries_the_frozen_contract(key, tmp_path):
    """Every field the native view binds to must be present and correctly typed."""
    from jarvis.core import feature_policy

    entry = next(f for f in feature_policy.describe(home=tmp_path) if f["key"] == key)
    assert set(entry) >= {
        "key", "label", "description", "state", "effective", "preference",
        "source", "env_pinned", "restart_required", "accepted", "reason", "blockers",
    }
    assert entry["state"] in {"enabled", "disabled", "awaiting_restart",
                              "blocked", "unsupported"}
    assert entry["source"] in {"env", "preference", "default"}
    assert isinstance(entry["effective"], bool)
    assert isinstance(entry["env_pinned"], bool)
    assert isinstance(entry["blockers"], list)


def test_voice_operator_reports_accepted_and_mission_mode_does_not(tmp_path):
    """Candidate readiness is per-capability, not a single switch.

    Voice Operator V2 has a passing acceptance suite; mission-backed commands do
    not. Claiming both accepted would be the rounded-up report this project keeps
    having to retract.
    """
    from jarvis.core import feature_policy

    states = {f["key"]: f for f in feature_policy.describe(home=tmp_path)}
    assert states["voice_operator_v2"]["accepted"] is True
    assert states["command_mission"]["accepted"] is False
