"""A phone that redeems a pairing code is a device the backend knows.

The companion app calls itself `phone_<uuid8>` — an id it generates the first
time it pairs, and keeps. That id travels in the `X-Vantage-Device-Id` header
on every request, and the backend now reads it (the gateway replaces the
session token with the master token, so the header is the only place the
backend can still learn which handset a request came from).

But the id named a device the registry had never heard of. Nothing ever
registered it:

* the gateway's redeem route took only the pairing code, so the phone's
  identity was established and then discarded;
* the app generated its id *after* the redeem, so there was nothing to send
  even if the route had asked;
* the app's other pairing path (`/devices/pair/request`) is a separate,
  user-approved flow that a phone does not go through at setup.

So a phone's id was real, stable, forwarded, and read — and referred to
nothing. The permission gate has nothing to aim at for a device it has never
heard of, and the audit chain could not name the handset.

**Redeeming the pairing code is where the phone's identity is established**, so
that is where the backend should learn it. The device is registered as online
(it has just proved it can reach the gateway over TLS) and as paired (a
redeemed pairing code is the owner's act of trusting it).

These tests pin the registration and the client's half of the chain.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# A gateway, on a free port, with a fake main backend behind it
# ---------------------------------------------------------------------------
@pytest.fixture()
def backend(monkeypatch):
    """The companion gateway, with a fake main backend behind it.

    The same shape as the gateway suite's fixture: a real gateway app, a fake
    backend that records what it receives, and a real device registry in the
    test's own JARVIS_HOME.
    """
    import http.server
    import json
    import threading
    from typing import Any, Dict, List

    from fastapi.testclient import TestClient

    from jarvis.companion.gateway import build_companion_app
    from jarvis.config import get_settings

    class Handler(http.server.BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            payload = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_DELETE = _handle  # noqa: E742

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    settings = get_settings().model_copy(update={"port": port})
    app = build_companion_app(settings)
    with TestClient(app) as client:
        yield client
    server.shutdown()
    thread.join(timeout=5)


# ---------------------------------------------------------------------------
# The gateway registers the phone
# ---------------------------------------------------------------------------
def test_redeeming_a_code_registers_the_device(backend, monkeypatch):
    """The phone is in the registry afterwards, and it is online."""
    from jarvis.registry.devices import get_device_registry

    client = backend
    registry = get_device_registry()
    device_id = "phone_testreg01"
    assert registry.get(device_id) is None, "the device must not exist beforehand"

    code = client.post("/companion/pairing-code").json()["code"]
    response = client.post(
        "/companion/pairing-redeem",
        json={"code": code, "device_id": device_id, "device_name": "Test Pixel"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["session_token"]

    device = registry.get(device_id)
    assert device is not None, "the phone was not registered by the redeem"
    assert device.online is True, (
        "a phone that has just proved it can reach the gateway is online")
    assert device.platform == "android"
    assert device.metadata.get("device_name") == "Test Pixel"


def test_a_redeem_without_a_device_id_still_works(backend):
    """The registration is additive; a client that names no device still pairs."""
    client = backend
    code = client.post("/companion/pairing-code").json()["code"]
    response = client.post("/companion/pairing-redeem", json={"code": code})
    assert response.status_code == 200, response.text
    assert response.json()["session_token"]


def test_the_gateway_asks_the_registry_for_the_device():
    """The registration goes through the registry, not a private table."""
    source = (REPO / "jarvis" / "companion" / "gateway.py").read_text(encoding="utf-8")
    assert "def _register_device" in source, (
        "the gateway has no device-registration step")
    assert "get_device_registry" in source, (
        "the registration does not go through the device registry")
    assert "registry.register(" in source, (
        "the registration does not register the device")


# ---------------------------------------------------------------------------
# The client names itself
# ---------------------------------------------------------------------------
def test_the_redeem_request_can_name_the_device():
    """The app can tell the backend which phone it is."""
    source = (REPO / "android" / "app" / "src" / "main" / "kotlin"
              / "com" / "vantage" / "companion" / "data" / "api"
              / "ApiModels.kt").read_text(encoding="utf-8")
    block = re.search(
        r"data class PairingRedeemRequest\((.*?)\n\)", source, re.S)
    assert block, "the redeem request is gone"
    body = block.group(1)
    assert "device_id" in body, "the redeem request cannot name the device"
    assert "device_name" in body, "the redeem request cannot name the device"


def test_the_client_sends_its_device_id_when_redeeming():
    source = (REPO / "android" / "app" / "src" / "main" / "kotlin"
              / "com" / "vantage" / "companion" / "data" / "api"
              / "VantageApiClient.kt").read_text(encoding="utf-8")
    redeem = re.search(
        r"suspend fun redeemPairingCode\(.*?\n    \}", source, re.S)
    assert redeem, "the redeem call is gone"
    body = redeem.group(0)
    assert "deviceId" in body, "the redeem call does not pass the device id"


def test_the_client_settles_its_identity_before_redeeming():
    """The id has to exist by the time the redeem happens.

    It used to be generated *after*, so there was nothing to send — the backend
    registered the phone and never learned its name.
    """
    source = (REPO / "android" / "app" / "src" / "main" / "kotlin"
              / "com" / "vantage" / "companion" / "ui" / "setup"
              / "SetupViewModel.kt").read_text(encoding="utf-8")
    generate_at = source.find('saveDeviceIdentity(deviceId, deviceName)')
    redeem_at = source.find("api.redeemPairingCode(")
    assert generate_at != -1, "the device identity is never settled"
    assert redeem_at != -1, "the redeem call is gone"
    assert generate_at < redeem_at, (
        "the device identity is settled AFTER the redeem, so the backend "
        "registers the phone without learning which phone it is"
    )


def test_the_device_id_is_a_stable_identity():
    """It is generated once and kept, not made per request.

    The id is what the audit chain names, so a per-request id would make every
    request look like a different handset.
    """
    source = (REPO / "android" / "app" / "src" / "main" / "kotlin"
              / "com" / "vantage" / "companion" / "ui" / "setup"
              / "SetupViewModel.kt").read_text(encoding="utf-8")
    # It is generated behind a "is it blank?" check, and stored.
    assert "if (store.deviceId.value.isBlank())" in source, (
        "the device id is not generated once -- it is regenerated")
    assert 'phone_${UUID.randomUUID().toString().take(8)}' in source, (
        "the device id is not the app's own stable id")


# ---------------------------------------------------------------------------
# The device list is read from the table, not from a startup snapshot
# ---------------------------------------------------------------------------
def test_devices_route_reloads_devices_written_by_another_process(monkeypatch):
    """A phone paired by the gateway must be current in the backend's list.

    The companion gateway runs in its own process and writes device rows
    straight to SQLite when a phone pairs. The backend's registry keeps an
    in-memory cache, and `/devices` used to serve that cache without ever
    re-reading -- so the Mac showed a phone as `online: true,
    auth_state: "unpaired"`, exactly the "shown as not connected although it
    is" state the Devices workspace must never present.

    The row is written *after* the app has started, through a separate
    registry instance with its own cache. Writing earlier would prove nothing:
    the core is built at first use and loads the table as it stands, so a
    row already there lands in the cache without any re-read.
    """
    from fastapi.testclient import TestClient

    from jarvis.api.app import app, get_core
    from jarvis.config import get_settings
    from jarvis.core.models import DeviceSpec
    from jarvis.registry.devices import DeviceRegistry

    # The app's lifespan starts the companion gateway, and the real one may be
    # running on 8766. Move it to a free port so this test cannot collide with
    # -- or disturb -- a live installation.
    monkeypatch.setattr(
        get_settings(), "companion_port", _free_port(), raising=False)

    with TestClient(app) as client:
        from tests.conftest import AUTH_HEADERS
        headers = {**AUTH_HEADERS, "Host": "127.0.0.1"}

        # The other process: a separate registry instance means a separate
        # cache, which is the whole point (a second get_device_registry()
        # would return the backend's own instance and prove nothing).
        other_process = DeviceRegistry()
        assert other_process is not get_core().devices, (
            "the stand-in shares the backend's registry, so its cache is the "
            "backend's cache and a re-read is not being tested")
        other_process.register(DeviceSpec(
            device_id="phone_xproc_test",
            type="android",
            platform="android",
            trust_level="medium",
            online=True,
            auth_state="paired",
        ))
        # It must not be in the backend's cache at this moment, or the route
        # would find it there and the test would pass without a re-read.
        assert "phone_xproc_test" not in get_core().devices._cache, (
            "the stand-in wrote into the backend's own cache; this would not "
            "prove the route re-read the table")

        rows = client.get("/devices", headers=headers).json()

    row = next((r for r in rows if r["device_id"] == "phone_xproc_test"), None)
    assert row is not None, (
        "a device written by the gateway's process is missing from /devices -- "
        "the route is serving a startup snapshot"
    )
    assert row["auth_state"] == "paired"
    assert row["online"] is True


# ---------------------------------------------------------------------------
# "Connected" is evidence, not a flag
# ---------------------------------------------------------------------------
def test_a_device_never_heard_from_is_not_connected():
    """`online: true` with no `last_seen` must not read as Connected.

    Measured 2026-11-27 in the live profile: every device row had
    `last_seen = NULL`, while phones that had paired showed `online = 1` --
    because the gateway sets `online` at redeem and never clears it. The Mac
    rendered that as "Connected", so it claimed a live session with a phone it
    had never heard from since pairing.

    `online` is the policy engine's eligibility flag and must stay as it is;
    the connection word has to come from evidence instead.
    """
    from jarvis.api.app import _connection_from_evidence

    assert _connection_from_evidence(None) == "unknown", (
        "a device with no recorded activity was reported as reachable")


def test_a_device_heard_from_just_now_is_connected():
    from datetime import datetime, timezone

    from jarvis.api.app import _connection_from_evidence

    assert _connection_from_evidence(datetime.now(timezone.utc)) == "connected"


def test_a_device_heard_from_long_ago_is_unreachable():
    """Age, not the flag, decides. A week-old `online: true` is not a session."""
    from datetime import datetime, timedelta, timezone

    from jarvis.api.app import DEVICE_CONNECTION_WINDOW, _connection_from_evidence

    stale = datetime.now(timezone.utc) - timedelta(
        seconds=DEVICE_CONNECTION_WINDOW + 60)
    assert _connection_from_evidence(stale) == "unreachable"


def test_the_devices_route_reports_connection_from_evidence(monkeypatch):
    """The route actually carries the derived state to the client.

    The three tests above would pass even if `/devices` never called the
    helper, so this one pins the wiring: a paired device with no activity is
    `connection: "unknown"`, and one seen a second ago is `"connected"`.
    """
    from datetime import datetime, timedelta, timezone

    from fastapi.testclient import TestClient

    from jarvis.api.app import app, get_core
    from jarvis.config import get_settings
    from jarvis.core.models import DeviceSpec
    from jarvis.registry.devices import DeviceRegistry

    monkeypatch.setattr(
        get_settings(), "companion_port", _free_port(), raising=False)

    with TestClient(app) as client:
        from tests.conftest import AUTH_HEADERS
        headers = {**AUTH_HEADERS, "Host": "127.0.0.1"}

        writer = DeviceRegistry()
        writer.register(DeviceSpec(
            device_id="phone_never_seen", type="android", platform="android",
            online=True, auth_state="paired",
        ))
        writer.register(DeviceSpec(
            device_id="phone_just_now", type="android", platform="android",
            online=True, auth_state="paired",
            last_seen=datetime.now(timezone.utc),
        ))
        writer.register(DeviceSpec(
            device_id="phone_revoked_one", type="android", platform="android",
            online=False, auth_state="revoked",
            last_seen=datetime.now(timezone.utc) - timedelta(days=7),
        ))
        assert "phone_never_seen" not in get_core().devices._cache

        rows = client.get("/devices", headers=headers).json()

    by_id = {r["device_id"]: r for r in rows}
    assert by_id["phone_never_seen"]["reachability"] == "unknown", (
        "a phone that has never been heard from was shown as connected")
    assert by_id["phone_never_seen"]["online"] is True, (
        "the eligibility flag the policy engine reads must not be rewritten "
        "to fix a presentation bug")
    assert by_id["phone_just_now"]["reachability"] == "connected"
    assert by_id["phone_revoked_one"]["reachability"] == "revoked", (
        "revocation is a trust fact and outranks any activity evidence")


def test_the_gateway_stamps_activity_on_authenticated_requests():
    """Real traffic is what makes `last_seen` mean anything.

    Nothing called `mark_seen` on inbound phone requests, so the evidence
    could never exist. The gateway is the one place that sees them.
    """
    source = (REPO / "jarvis" / "companion" / "gateway.py").read_text(
        encoding="utf-8")
    proxy = source[source.find("async def proxy("):]
    assert "_note_activity(" in proxy, (
        "the proxy never records that the device was heard from, so last_seen "
        "stays null and every device is unknown forever"
    )


def test_the_session_lookup_speaks_tls_and_verifies_the_gateway(monkeypatch):
    """It must ask over TLS, with verification on.

    The first version of this helper called `http://`, but the gateway is
    TLS-only. Every call raised, every device was reported `unknown`, and the
    card would have said "the gateway could not be asked" forever -- a silent
    degradation that no route test would catch, because "unknown" is also the
    honest answer when the gateway really is down.
    """
    from jarvis.api.app import _live_gateway_sessions
    from jarvis.config import get_settings

    seen = {}

    class Recorder:
        def __init__(self, *a, **kw):
            seen["verify"] = kw.get("verify")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, **kw):
            seen["url"] = url

            class R:
                status_code = 200

                @staticmethod
                def json():
                    return {"sessions": {"phone_tls": 120}}

            return R()

    import httpx
    monkeypatch.setattr(httpx, "Client", Recorder)
    monkeypatch.setattr(get_settings(), "companion_port", 8766, raising=False)

    sessions = _live_gateway_sessions()

    assert seen.get("url", "").startswith("https://"), (
        "the gateway is TLS-only; an http:// call always raises and every "
        "device silently reports 'unknown'")
    assert seen.get("verify") is not None, (
        "the TLS context was dropped, so the certificate was not checked")
    # A context that verifies: certificate verification is never relaxed here.
    assert seen["verify"].verify_mode.name == "CERT_REQUIRED"
    assert seen["verify"].check_hostname is True, (
        "hostname checking was disabled even though the certificate carries "
        "IP 127.0.0.1 as a subject alternative name")
    assert sessions == {"phone_tls": 120}


def _free_port() -> int:
    """An unused loopback port, so the app's lifespan never binds the real one."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------------
# Session is a fourth question, not a synonym for paired or connected
# ---------------------------------------------------------------------------
def test_a_redeemed_session_is_bound_to_the_device(backend):
    """The session store has to remember which device the token belongs to.

    It stored `(expiry, surface, client)` only. A session and a device are
    different facts -- "paired but signed out" and "never paired" are not the
    same state -- so the Devices screen could not have told them apart no
    matter what it computed from `last_seen`.
    """
    from jarvis.companion.gateway import device_has_session

    client = backend
    code = client.post("/companion/pairing-code").json()["code"]
    response = client.post("/companion/pairing-redeem", json={
        "code": code, "device_id": "phone_sess01", "device_name": "Session Probe",
    })
    assert response.status_code == 200, response.text

    left = device_has_session("phone_sess01")
    assert left is not None, "the redeemed session was not bound to its device"
    assert 0 < left <= 8 * 60 * 60
    assert device_has_session("phone_other") is None, (
        "a device with no session must not read as having one")


def test_the_loopback_sessions_route_reports_ids_and_no_tokens(backend):
    """The backend may ask who is signed in -- and must never be handed a token."""
    client = backend
    code = client.post("/companion/pairing-code").json()["code"]
    client.post("/companion/pairing-redeem", json={
        "code": code, "device_id": "phone_sess02",
    })

    body = client.get("/companion/sessions").json()
    assert body["sessions"]["phone_sess02"] > 0
    # `counting` is every live session in this process, not just this test's:
    # the store is module-level, so the earlier tests' sessions are still open.
    # What must hold is that it agrees with the map it accompanies.
    assert body["counting"] == len(body["sessions"])
    # The response carries ids and second counts only. A token would let anyone
    # who can read this route act as the device.
    assert "phone_sess02" in body["sessions"]
    for value in body["sessions"].values():
        assert isinstance(value, int), "the route leaked something other than a count"
    assert "session_token" not in body


def test_session_state_is_separate_from_trust_and_reachability():
    """The three words come from three different sources, and never converge.

    A revoked device has no session regardless of what the gateway says; a
    device the gateway was never asked about is *unknown*, not expired -- the
    difference between "signed out" and "we did not look" is the whole point.
    """
    from jarvis.api.app import _session_state
    from jarvis.core.models import DeviceSpec

    paired = DeviceSpec(device_id="d1", type="android", auth_state="paired")
    revoked = DeviceSpec(device_id="d2", type="android", auth_state="revoked")

    assert _session_state(paired, {"d1": 60}) == "valid"
    assert _session_state(paired, {}) == "expired"
    assert _session_state(paired, None) == "unknown", (
        "an unanswered question was reported as a sign-out")
    assert _session_state(revoked, {"d2": 60}) == "revoked", (
        "revocation outranks a session the gateway still holds")


def test_the_devices_route_carries_the_session_state(monkeypatch):
    """The route must send it to the client, or the card has nothing to show.

    The lookup is replaced with a known answer, because the real one now
    reaches the gateway over TLS and this test is about the route's wiring, not
    about the gateway -- `test_the_session_lookup_speaks_tls_and_verifies_the_gateway`
    covers the transport.
    """
    import sys

    from fastapi.testclient import TestClient

    from jarvis.api.app import app as fastapi_app
    from jarvis.core.models import DeviceSpec
    from jarvis.registry.devices import DeviceRegistry

    # `jarvis.api.app` is both the module and the FastAPI object it defines, and
    # the package exports the *object*, so `import jarvis.api.app as m` hands
    # back the object. The module is only reachable through sys.modules, and it
    # is the module the route closure resolves the helper in.
    appmod = sys.modules["jarvis.api.app"]
    monkeypatch.setattr(appmod, "_live_gateway_sessions",
                        lambda *a, **kw: {"phone_session_row": 4242})

    with TestClient(fastapi_app) as client:
        from tests.conftest import AUTH_HEADERS
        headers = {**AUTH_HEADERS, "Host": "127.0.0.1"}
        writer = DeviceRegistry()
        writer.register(DeviceSpec(
            device_id="phone_session_row", type="android", platform="android",
            online=True, auth_state="paired",
        ))
        rows = client.get("/devices", headers=headers).json()

    row = next(r for r in rows if r["device_id"] == "phone_session_row")
    assert row["session_state"] == "valid"
    assert row["session_seconds_left"] == 4242


def test_an_unreachable_gateway_reads_unknown_not_expired(monkeypatch):
    """A device with no live session is not the same as a gateway we could not ask.

    The distinction is the point of the card: "signed out" is a fact about the
    device, "unknown" is a fact about this Mac's ability to check. Conflating
    them would tell the owner a phone had signed out when the gateway was
    simply not running.
    """
    from jarvis.api.app import _session_state
    from jarvis.core.models import DeviceSpec

    device = DeviceSpec(device_id="d1", type="android", auth_state="paired")

    assert _session_state(device, {"d1": 60}) == "valid"
    assert _session_state(device, {}) == "expired"
    assert _session_state(device, None) == "unknown"
