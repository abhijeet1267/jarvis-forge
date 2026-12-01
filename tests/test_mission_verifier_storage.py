"""A condition's verifier spec must survive the round trip through storage.

`_verifier_from_spec` reads a condition's verifier back with `json.loads`. A
condition created from a declarative dict is what the orchestrator produces for
every planned mission, so if `MissionService.create` flattened that dict with
`str()` it would store a Python repr -- not JSON -- and every such condition
would sit at UNKNOWN forever while the stored spec *looked* populated.

Measured 2026-11-24: a mission written through the orchestrator parked on
approval, ran, and reported `partially_completed` with `C1 unknown` even though
the file had genuinely been written with the expected content. The stored spec
was `'"{\'kind\': \'file_contains\', ...}"'` -- double-encoded.
"""

from __future__ import annotations

import json

import pytest

@pytest.fixture()
def service():
    from jarvis.core.missions import MissionService
    from jarvis.db.database import get_db

    return MissionService(get_db())

def _roundtrip(service, verifier):
    mission = service.create(
        request="write the note",
        conditions=[{"condition_id": "C1", "statement": "the note exists",
                     "verifier": verifier}],
        steps=[{"step_id": "S1", "title": "write", "tool": "write_file",
                "satisfies": "C1"}],
    )
    return service.get(mission.mission_id).conditions[0].verifier

def test_a_dict_verifier_is_stored_as_json(service):
    spec = {"kind": "file_contains", "path": "/tmp/x.txt", "needle": "hi"}
    stored = _roundtrip(service, spec)

    assert json.loads(stored) == spec

def test_a_dict_verifier_resolves_to_a_real_verifier(service):
    from jarvis.core.mission_runner import _verifier_from_spec

    spec = {"kind": "file_contains", "path": "/tmp/x.txt", "needle": "hi"}
    stored = _roundtrip(service, spec)

    assert _verifier_from_spec(stored, "C1") is not None

def test_a_json_string_verifier_passes_through_unchanged(service):
    spec = {"kind": "file_absent", "path": "/tmp/gone.txt"}
    stored = _roundtrip(service, json.dumps(spec, sort_keys=True))

    assert json.loads(stored) == spec

def test_an_empty_verifier_stays_empty(service):
    assert _roundtrip(service, "") == ""

def test_an_unparseable_verifier_is_never_silently_a_pass(service):
    """A spec nobody can parse leaves the condition UNKNOWN, not verified."""
    from jarvis.core.mission_runner import _verifier_from_spec

    stored = _roundtrip(service, "file content")

    assert _verifier_from_spec(stored, "C1") is None
