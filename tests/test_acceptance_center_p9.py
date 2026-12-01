"""Owner Acceptance Center (``GET /acceptance/center``) -- deterministic tests.

The route's whole value is that each row reflects a REAL observation rather than
an assumption. These tests inject a fake probe object so they are offline and
deterministic, and then pin the three properties that must never regress:

* the endpoint is authenticated (401 without a token);
* every row carries the required shape and a valid status;
* a permission detector that has NOT granted access never surfaces as ``ok`` --
  a ``not_determined`` microphone is ``action_required`` or ``unknown``;
* an unreachable AI Studio is reported honestly (never "ok");
* the probes never read a credential and never send one.

The real probes are ``DefaultProbes``; a test that exercises them runs against
whatever the machine actually reports, which is out of scope here (and would be
machine-dependent). We test the *rules* that shape observations into rows.
"""
from __future__ import annotations

import pytest


REQUIRED_FIELDS = {"id", "label", "status", "detail", "owner_action"}
VALID_STATUSES = {"ok", "action_required", "blocked_external", "unknown"}
EXPECTED_IDS = {
    "native_backend",
    "microphone",
    "speech_recognition",
    "accessibility",
    "screen_recording",
    "ai_studio",
    "actionmesh",
    "candidate",
    "migration_copy",
}


class FakeProbes:
    """A deterministic probe object; every field is supplied by the test."""

    def __init__(self, **overrides):
        self._identity = {
            "instance_id": "BKT-test",
            "revision": "bdc14f8abc12",
            "runtime_mode": "development",
            "profile": "~/tmp/test",
            "app_version": "0.2.0",
        }
        self._microphone = {
            "state": "granted", "permission": "authorized", "granted": True,
            "known": True, "detail": "", "host": "Vantage.app", "devices": [],
        }
        self._speech = {"available": True, "note": ""}
        self._desktop = {
            "status": "ok",
            "result": {"accessibility": True, "screen_capture": True,
                       "post_events": True},
        }
        self._services = [{"port": 17801, "alive": True, "kind": "ai_studio",
                           "evidence": "GET / -> 200 [Server: StudioAPI/1]"}]
        self._actionmesh = {"observed": True, "state": "rejected",
                            "detail": "HTTP 401"}
        self._migration = {"runtime_mode": "development",
                           "home": "~/tmp/test",
                           "production_home": "~/.jarvis-forge"}
        self._manifest = {
            "schema": "vantage-release-manifest/1",
            "source_revision": "3fbc12a",
            "artifact": {"path": "dist/Vantage.dmg",
                         "sha256": "abc123def456", "bytes": 1},
        }
        for key, value in overrides.items():
            setattr(self, f"_{key}", value)

    def identity(self):
        return self._identity

    def microphone(self):
        return self._microphone

    def speech(self):
        return self._speech

    def desktop_permissions(self):
        return self._desktop

    def local_services(self):
        return self._services

    def actionmesh(self):
        return self._actionmesh

    def migration(self):
        return self._migration

    def release_manifest(self):
        return self._manifest


def _client_with(probes):
    """A TestClient whose app has the acceptance router bound to *probes*."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from jarvis.api.acceptance_routes import build_router

    async def _allow() -> None:  # the auth dependency, stubbed for shape tests
        return None

    app = FastAPI()
    app.include_router(build_router(_allow, probes=probes))
    return TestClient(app, base_url="http://127.0.0.1")


def _headers():
    from tests.conftest import TEST_TOKEN

    return {"X-JARVIS-Token": TEST_TOKEN, "Host": "127.0.0.1"}


# -- auth ---------------------------------------------------------------------

def test_the_real_endpoint_requires_a_token():
    """Mounted on the real app, no token is a 401."""
    from fastapi.testclient import TestClient

    from jarvis.api.app import app

    client = TestClient(app, base_url="http://127.0.0.1")
    response = client.get("/acceptance/center", headers={"Host": "127.0.0.1"})
    assert response.status_code == 401, response.text


def test_the_real_endpoint_is_reachable_with_a_token():
    """With the master token the route answers and is well-formed."""
    from fastapi.testclient import TestClient

    from jarvis.api.app import app

    client = TestClient(app, base_url="http://127.0.0.1")
    response = client.get("/acceptance/center", headers=_headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schema"] == "vantage-acceptance-center/1"
    assert isinstance(body["items"], list)


# -- shape --------------------------------------------------------------------

def test_every_item_has_the_required_shape_and_a_valid_status():
    client = _client_with(FakeProbes())
    body = client.get("/acceptance/center").json()

    assert set(body) >= {"schema", "items", "counts", "owner_summary"}
    assert len(body["items"]) == len(EXPECTED_IDS)
    assert {item["id"] for item in body["items"]} == EXPECTED_IDS
    for item in body["items"]:
        assert REQUIRED_FIELDS <= set(item), item
        assert item["status"] in VALID_STATUSES, item
        assert isinstance(item["label"], str) and item["label"]


def test_counts_match_the_items():
    body = _client_with(FakeProbes()).get("/acceptance/center").json()
    counted = {}
    for item in body["items"]:
        counted[item["status"]] = counted.get(item["status"], 0) + 1
    for status, number in body["counts"].items():
        assert number == counted.get(status, 0), (status, number, counted)


# -- the honest-status rules --------------------------------------------------

def test_a_not_determined_microphone_is_never_ok():
    """The core rule: an un-granted detector is action_required/unknown, not ok."""
    probes = FakeProbes(microphone={
        "state": "blocked", "permission": "not_determined", "granted": False,
        "known": True, "detail": "microphone permission is not_determined",
        "host": "bare", "devices": [],
    })
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "microphone")
    assert item["status"] != "ok"
    assert item["status"] in {"action_required", "unknown", "blocked_external"}
    assert "not_determined" in item["detail"]


def test_a_still_measuring_microphone_is_unknown_not_ok():
    probes = FakeProbes(microphone={
        "state": "measuring", "permission": "unknown", "granted": False,
        "known": False, "detail": "measuring microphone consent", "devices": [],
    })
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "microphone")
    assert item["status"] == "unknown"
    assert item["status"] != "ok"


def test_a_denied_microphone_is_action_required():
    probes = FakeProbes(microphone={
        "state": "blocked", "permission": "denied", "granted": False,
        "known": True, "detail": "microphone permission is denied", "devices": [],
    })
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "microphone")
    assert item["status"] == "action_required"
    assert item["owner_action"], "an owner grant must name what to do"


def test_an_unavailable_speech_backend_is_not_ok():
    probes = FakeProbes(speech={"available": False, "note": "blocked by TCC"})
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "speech_recognition")
    assert item["status"] != "ok"


# -- AI Studio (loopback discovery) ------------------------------------------

def test_ai_studio_unreachable_is_not_ok():
    """No StudioAPI fingerprint anywhere -> blocked_external, never ok."""
    probes = FakeProbes(services=[
        {"port": 17801, "alive": False, "kind": "unknown", "evidence": "dead"},
        {"port": 1234, "alive": True, "kind": "lm_studio", "evidence": "LM Studio"},
    ])
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "ai_studio")
    assert item["status"] == "blocked_external"
    assert "AI Studio" in item["detail"]


def test_a_discovery_failure_is_unknown_not_ok():
    probes = FakeProbes(services=None)
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "ai_studio")
    assert item["status"] == "unknown"


def test_a_working_ai_studio_is_ok():
    item = next(i for i in _client_with(FakeProbes()).get("/acceptance/center").json()["items"]
               if i["id"] == "ai_studio")
    assert item["status"] == "ok"


# -- desktop grants -----------------------------------------------------------

def test_a_missing_executor_reports_blocked_external_not_ok():
    probes = FakeProbes(desktop={
        "status": "permission_required",
        "reason": "the native desktop executor is not built.",
    })
    items = {i["id"]: i for i in
             _client_with(probes).get("/acceptance/center").json()["items"]}
    assert items["accessibility"]["status"] == "blocked_external"
    assert items["screen_recording"]["status"] == "blocked_external"
    assert items["accessibility"]["owner_action"]


# -- ActionMesh ---------------------------------------------------------------

def test_actionmesh_auth_required_is_action_not_ok():
    item = next(i for i in _client_with(FakeProbes()).get("/acceptance/center").json()["items"]
               if i["id"] == "actionmesh")
    assert item["status"] == "action_required"
    assert "credential" in item["detail"].lower()


def test_actionmesh_absent_is_blocked_external():
    probes = FakeProbes(actionmesh={"observed": False, "state": "unreachable",
                                    "detail": ""})
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "actionmesh")
    assert item["status"] == "blocked_external"


# -- candidate digest / migration --------------------------------------------

def test_candidate_names_the_digest_for_approval():
    item = next(i for i in _client_with(FakeProbes()).get("/acceptance/center").json()["items"]
               if i["id"] == "candidate")
    assert item["status"] == "action_required"
    assert "abc123def456" in item["owner_action"]


def test_no_manifest_is_unknown_not_ok():
    probes = FakeProbes(manifest=None)
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "candidate")
    assert item["status"] == "unknown"


def test_a_migration_process_requires_explicit_authorization():
    probes = FakeProbes(migration={"runtime_mode": "migration",
                                   "home": "/tmp/migrate",
                                   "production_home": "~/.jarvis-forge"})
    item = next(i for i in _client_with(probes).get("/acceptance/center").json()["items"]
               if i["id"] == "migration_copy")
    assert item["status"] == "action_required"


# -- no credential access -----------------------------------------------------

def test_the_probes_never_touch_a_credential(monkeypatch):
    """Importing and running the route module reads no token/secret.

    The real probes call ``ActionMeshClient(base_url=..., budget=...)`` with no
    credential; ``ServiceClient`` defaults ``credential`` to ``""`` and only adds
    an Authorization header when one is set. Assert that default is empty and
    that none of the process's auth modules is asked for a token while building
    a report from a fake set of probes.
    """
    from jarvis.interop._base import ServiceClient
    from jarvis.api import acceptance_routes as mod

    # A fresh client with no credential configured sends no Authorization header.
    client = ServiceClient(base_url="http://127.0.0.1:1")
    assert "Authorization" not in client._headers()

    # Guard the obvious leaks: any read of a token store while building the
    # report would be a bug. The builder only reads the injected probes.
    def _boom(*_a, **_k):
        raise AssertionError("acceptance center read a credential")

    monkeypatch.setattr("jarvis.security.auth.get_token_store", _boom)
    report = mod.build_report(FakeProbes())
    assert report["items"], "the report was empty"
