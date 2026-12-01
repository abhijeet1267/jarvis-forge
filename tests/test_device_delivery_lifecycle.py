"""The Mac-to-phone delivery lifecycle, end to end against real objects.

What is being pinned is the contract the Android screen depends on, and the
places it would otherwise lie:

* **queued -> delivered -> acknowledged** are three facts, and each transition
  only means what its name says. Collecting proves the bytes arrived; acking
  proves a person was shown it.
* **A second collect must not re-deliver.** Collect returns only undelivered
  items, which is exactly why the phone has to merge rather than replace what
  it shows -- an item delivered earlier disappears from the response while the
  backend still counts it as `delivered_unacknowledged`.
* **The channel's own counts agree with the rows**, so a screen that renders
  them cannot contradict `/companion/collect`'s `status`.
* **A device never sees another device's queue**, at the outbox, the backend
  route, or the gateway.
* **A session that may not act cannot drain a queue** -- refused at the
  gateway, before anything is forwarded to the backend.

Everything runs through the real route handlers: the actual gateway app, the
actual backend app served by uvicorn on loopback, and the real outbox. The only
stand-in is TLS -- the gateway is served over plain HTTP here, because a
certificate handshake is not what these tests are about. Nothing touches
``~/.jarvis-forge``: each test re-points the process-wide database and device
registry at a fresh temp profile, and the old singletons are restored after.
"""

from __future__ import annotations

import importlib
import socket
import threading
import time
from typing import Any, Dict, Optional, Tuple

import httpx
import pytest

from tests.conftest import TEST_TOKEN

#: Extra path component inside pytest's tmp_path, so an assertion can say the
#: test database lives in a scratch directory rather than a real profile.
SCRATCH = "vantage-test-delivery"


def _module(name: str):
    return importlib.import_module(name)


# ---------------------------------------------------------------------------
# Isolation: a fresh temp profile (database + device registry) per test
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def isolated_profile(tmp_path):
    """Point the process-wide database and registry at a fresh temp profile.

    ``tests/conftest.py`` pins one temp home for the whole session; this
    re-points the two singletons that hold a sqlite file at a per-test
    directory, so every test starts from an empty queue and an empty registry
    and cannot see another test's rows. The previous singletons are restored
    afterwards. Nothing here can reach the developer's real profile: the new
    home is under pytest's tmp_path, and the assertion below refuses any path
    that is not.
    """
    database = _module("jarvis.db.database")
    registry_mod = _module("jarvis.registry.devices")
    gateway = _module("jarvis.companion.gateway")
    outbox_mod = _module("jarvis.companion.outbox")
    api_app = _module("jarvis.api.app")

    home = tmp_path / SCRATCH
    home.mkdir()
    assert "vantage-test" in str(home), "refusing to run against a real profile"

    old = {
        "db": database._DB,
        "registry": registry_mod._registry,
        "outbox": outbox_mod._outbox,
        "sessions": dict(gateway._sessions),
        "codes": dict(gateway._pairing_codes),
        "home": api_app.get_settings().home,
        # The backend's `get_core()` singleton builds and caches its own device
        # registry. Left in place it would point at the previous test's
        # database, so a later test's phone would look unregistered even though
        # its row exists in the new one.
        "core": api_app._core,
    }
    database._DB = None
    registry_mod._registry = None
    outbox_mod._outbox = None
    gateway._sessions.clear()
    gateway._pairing_codes.clear()
    api_app.get_settings().home = home
    api_app._core = None
    try:
        yield home
    finally:
        api_app.get_settings().home = old["home"]
        api_app._core = old["core"]
        database._DB = old["db"]
        registry_mod._registry = old["registry"]
        outbox_mod._outbox = old["outbox"]
        gateway._sessions.clear()
        gateway._sessions.update(old["sessions"])
        gateway._pairing_codes.clear()
        gateway._pairing_codes.update(old["codes"])


@pytest.fixture()
def outbox(isolated_profile):
    """The real outbox, bound to this test's fresh database."""
    return _module("jarvis.companion.outbox").DeviceOutbox()


def register_device(device_id: str) -> None:
    """Put a device in the registry, as a pairing would.

    The lifecycle tests do not need this -- redeeming a code *is* the pairing
    and registers the phone -- and pre-registering one would actually break
    them: `may_bind_device` reads an already-registered id as "this may be
    someone claiming a paired phone" and refuses entitlement. It is here for
    tests that need a device present without pairing it.
    """
    from jarvis.companion.gateway import _register_device

    _register_device(device_id, device_id, "10.0.0.1")


# ---------------------------------------------------------------------------
# A real backend on loopback, and a real gateway in front of it
# ---------------------------------------------------------------------------
def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _serve(app, port: int, lifespan: str = "on"):
    """Run an ASGI app under uvicorn in a daemon thread."""
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning",
        lifespan=lifespan,
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    return server, thread


def _wait_ready(url: str, server, thread) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if not thread.is_alive():
            pytest.fail(f"the server for {url} died during startup")
        try:
            if httpx.get(url, timeout=0.5).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.05)
    pytest.fail(f"the server at {url} did not become ready within 30s")


def _shutdown(server, thread) -> None:
    server.should_exit = True
    thread.join(timeout=15)


@pytest.fixture()
def backend(isolated_profile):
    """The actual API app, served by uvicorn on loopback.

    Its lifespan is suppressed. Starting it runs the scheduler and -- the part
    that matters here -- tries to launch the companion gateway child process on
    the real :8766. That is a live listener this test has no business opening,
    and leaving one behind would proxy to a dead backend. None of those
    background services are the delivery contract under test, so they are left
    down; the routes, the auth middleware and the device-identity check are
    all still the real ones.

    Serving for real rather than calling route functions keeps the middleware in
    the path, including the gateway-signed identity check `_validated_device_id`
    relies on through the proxy.
    """
    app = _module("jarvis.api.app").app
    port = _free_port()
    server, thread = _serve(app, port, lifespan="off")
    try:
        _wait_ready(f"http://127.0.0.1:{port}/health/identity", server, thread)
        yield f"http://127.0.0.1:{port}"
    finally:
        _shutdown(server, thread)


@pytest.fixture()
def gateway(backend):
    """The real companion gateway app, proxying to the real backend.

    The gateway is served over plain HTTP: its TLS listener and cert pinning
    are covered elsewhere, and a handshake would test httpx, not delivery.
    """
    from jarvis.companion.gateway import build_companion_app
    from jarvis.config import get_settings

    port = _free_port()
    settings = get_settings().model_copy(
        update={"port": int(backend.rsplit(":", 1)[1])})
    app = build_companion_app(settings)
    server, thread = _serve(app, port)
    try:
        base = f"http://127.0.0.1:{port}"
        _wait_ready(f"{base}/companion/health", server, thread)
        yield base
    finally:
        _shutdown(server, thread)


def _api(base_url: str, path: str,
         payload: Optional[Dict[str, Any]] = None) -> httpx.Response:
    """Call the real backend directly, as the Mac (master token) does."""
    return httpx.post(f"{base_url}{path}", json=payload or {},
                      headers={"X-JARVIS-Token": TEST_TOKEN}, timeout=15)


def pair_phone(gateway_url: str, device_id: str, client_ip: str = "") -> str:
    """Redeem a pairing code through the gateway, the way the phone does.

    ``device_bound`` in the reply is ``bool(device_id) and may_act`` -- i.e.
    whether this pairing may act as the claimed device, which is the
    entitlement ``pair_phone`` asserts. A brand-new (unregistered) id binds with
    entitlement; an id that is already paired does not, unless the owner
    re-trusted the next pairing, which is covered by
    ``test_companion_gateway``.

    ``client_ip`` is a header override for the peer address. It is used only by
    the revoked-device test, which needs a session claimed from another client
    so that it can revoke the phone without the gateway ending the session
    first (see that test's docstring).
    """
    code = httpx.post(f"{gateway_url}/companion/pairing-code",
                      timeout=10).json()["code"]
    headers = {"X-Forwarded-For": client_ip} if client_ip else {}
    redeemed = httpx.post(
        f"{gateway_url}/companion/pairing-redeem",
        headers=headers,
        json={"code": code, "device_id": device_id, "device_name": device_id},
        timeout=10,
    )
    assert redeemed.status_code == 200, redeemed.text
    assert redeemed.json().get("device_bound") is True, (
        f"a fresh pairing of {device_id!r} was not entitled to act as it: "
        f"{redeemed.text}")
    return redeemed.json()["session_token"]


def phone_collect(gateway_url: str, token: str, limit: int = 20
                  ) -> Tuple[int, Dict[str, Any]]:
    resp = httpx.post(
        f"{gateway_url}/companion/collect",
        headers={"X-JARVIS-Token": token},
        json={"limit": limit, "report": {"battery": "0.8", "charging": "false"}},
        timeout=15,
    )
    return resp.status_code, (resp.json() if resp.content else {})


def phone_ack(gateway_url: str, token: str, message_id: str,
              shown: bool = True) -> Tuple[int, Dict[str, Any]]:
    resp = httpx.post(
        f"{gateway_url}/companion/acknowledge",
        headers={"X-JARVIS-Token": token},
        json={"message_id": message_id, "shown": shown},
        timeout=15,
    )
    return resp.status_code, (resp.json() if resp.content else {})


def enqueue_message(backend_url: str, device_id: str, body: str,
                    kind: str = "note") -> Dict[str, Any]:
    """The Mac sends one message, through the real backend route.

    The phone is paired through the gateway, whose own process wrote the
    device row; this test's backend process keeps a cached registry that has
    not seen it. In production the route refreshes that cache before checking
    addressability, so the same refresh is done here -- through the registry,
    the way the route does it -- rather than weakening the route's check.
    """
    _module("jarvis.registry.devices").get_device_registry().refresh()
    resp = _api(backend_url, "/devices/message",
                {"device_id": device_id, "kind": kind, "body": body})
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "accepted", (
        "queueing must not claim the message reached the device")
    return resp.json()["message"]


# ---------------------------------------------------------------------------
# The lifecycle the phone renders
# ---------------------------------------------------------------------------
class TestTheDeliveryLifecycle:
    def test_enqueue_collect_acknowledge_and_never_re_deliver(
            self, backend, gateway):
        phone = "phone_life_a"
        token = pair_phone(gateway, phone)

        # Nothing has been sent: the channel is empty, not unknown.
        status, body = phone_collect(gateway, token)
        assert status == 200, body
        assert body["items"] == []
        assert body["status"]["queued"] == 0

        queued = enqueue_message(backend, phone, "the kettle is on")

        # -- collect: delivered, not seen ---------------------------------
        status, body = phone_collect(gateway, token)
        assert status == 200, body
        assert [i["message_id"] for i in body["items"]] == [queued["message_id"]]
        assert body["items"][0]["delivered"] is True
        assert body["items"][0]["acknowledged"] is False, (
            "having the bytes was reported as having been seen")
        assert body["status"]["queued"] == 0
        assert body["status"]["delivered_unacknowledged"] == 1
        assert body["status"]["acknowledged"] == 0

        # -- acknowledge: seen --------------------------------------------
        status, body = phone_ack(gateway, token, queued["message_id"])
        assert status == 200, body
        assert body["status"]["delivered_unacknowledged"] == 0
        assert body["status"]["acknowledged"] == 1

        # -- a second collect does not re-deliver -------------------------
        status, body = phone_collect(gateway, token)
        assert status == 200, body
        assert body["items"] == [], "an acknowledged item was delivered again"
        assert body["status"]["queued"] == 0
        assert body["status"]["delivered_unacknowledged"] == 0
        assert body["status"]["acknowledged"] == 1, (
            "the acknowledged count was lost on a later collect")

    def test_the_second_devices_queue_is_untouched_throughout(
            self, backend, gateway):
        phone, bystander = "phone_iso_a", "phone_iso_b"
        phone_token = pair_phone(gateway, phone)
        bystander_token = pair_phone(gateway, bystander)
        mine = enqueue_message(backend, phone, "for a only")
        enqueue_message(backend, bystander, "for b only")

        status, body = phone_collect(gateway, phone_token)
        assert status == 200, body
        assert [i["message_id"] for i in body["items"]] == [mine["message_id"]]
        status, body = phone_ack(gateway, phone_token, mine["message_id"])
        assert status == 200, body
        status, body = phone_collect(gateway, phone_token)
        assert status == 200, body

        status, body = phone_collect(gateway, bystander_token)
        assert status == 200, body
        assert [i["body"] for i in body["items"]] == ["for b only"], (
            "the second device saw another device's queue")
        assert body["status"]["delivered_unacknowledged"] == 1
        assert body["status"]["acknowledged"] == 0, (
            "acknowledging one device's message moved another device's counts")

    def test_an_item_delivered_but_not_acked_disappears_from_collect_while_the_count_stays(
            self, backend, gateway):
        """The exact reason the phone merges instead of replacing.

        This is defect (a): the screen used to render the collect response as
        its whole list, so an item delivered and not yet acked vanished on the
        next poll while the backend still counted it as
        `delivered_unacknowledged` -- fewer messages on screen than the channel
        said existed. The server's `status` is what the screen now reconciles
        against, so pin that it keeps counting the item.
        """
        phone = "phone_gap"
        token = pair_phone(gateway, phone)
        enqueue_message(backend, phone, "delivered but unread")

        status, first = phone_collect(gateway, token)
        assert status == 200, first
        assert len(first["items"]) == 1

        status, second = phone_collect(gateway, token)
        assert status == 200, second
        assert second["items"] == [], (
            "collect re-delivered an already-delivered item")
        assert second["status"]["delivered_unacknowledged"] == 1, (
            "the backend stopped counting an item it still holds as unacknowledged")
        assert second["status"]["queued"] == 0

    def test_repeated_ack_of_the_same_id_is_idempotent(self, backend, gateway):
        """A repeat ack is not a visible failure and does not un-see the item.

        The phone treats a 404 from a repeat ack as "already gone", not an
        error; whichever answer the backend gives, the item must stay counted
        as seen and must not reappear in a later collect.
        """
        phone = "phone_ack_twice"
        token = pair_phone(gateway, phone)
        item = enqueue_message(backend, phone, "say it twice")
        status, body = phone_collect(gateway, token)
        assert status == 200, body

        status, first = phone_ack(gateway, token, item["message_id"])
        assert status == 200, first
        assert first["status"]["acknowledged"] == 1
        # A repeat ack is either accepted again (idempotent) or answered with
        # "no such message for this device"; anything else is a real failure.
        second_status, second = phone_ack(gateway, token, item["message_id"])
        assert second_status in (200, 404), second
        if second_status == 200:
            assert second["status"]["acknowledged"] == 1

        status, later = phone_collect(gateway, token)
        assert status == 200, later
        assert later["items"] == []
        assert later["status"]["acknowledged"] == 1, (
            "a repeat ack un-acknowledged the item")


# ---------------------------------------------------------------------------
# Sessions that may not act
# ---------------------------------------------------------------------------
class TestASessionThatMayNotActCannotDrainAQueue:
    def test_a_revoked_device_session_cannot_collect(self, gateway):
        """After revocation the live session dies before the outbox is read.

        The session is claimed from another client address on purpose. A
        session minted from loopback *after* the device is registered binds
        when it is the only live session, and the gateway ends any session
        whose device is no longer trusted on its next request -- so revoking
        the phone would end a real phone's session through the entitlement
        check rather than through the revocation being enforced here. Claiming
        from elsewhere yields a session that still lives when the phone is
        revoked, which is the state this test is about.
        """
        phone = "phone_revoked_mid"
        token = pair_phone(gateway, phone, client_ip="10.0.0.77")
        enqueue_message_from_outbox(phone, "private after revocation")

        _module("jarvis.registry.devices").get_device_registry().set_auth_state(
            phone, "revoked", key_ref="")

        status, body = phone_collect(gateway, token)
        assert status == 401, (
            f"a revoked device's session still collected its queue: {status} {body}")

    def test_a_session_that_cannot_act_is_refused_at_the_gateway(self, gateway):
        """``create_session(..., can_act=False)`` may not touch the outbox.

        This is the re-pair-claiming-an-existing-id case in its purest form:
        the session is valid, but it is not the phone. The refusal must come
        from the gateway, so the private rows are never read.
        """
        phone = "phone_cannot_act_id"
        register_device(phone)
        from jarvis.companion.gateway import create_session, session_may_collect

        token = create_session("phone", "10.0.0.99", phone, can_act=False)
        assert session_may_collect(token) is False
        enqueue_message_from_outbox(phone, "private, not for the claimant")

        status, body = phone_collect(gateway, token)
        assert status == 403, (
            f"an unentitled session reached the outbox: {status} {body}")
        assert "re-trust" in body.get("detail", "").lower()

        # The rows are still queued; the refusal read nothing.
        outbox_rows = _module("jarvis.companion.outbox").get_device_outbox()._rows(phone)
        assert outbox_rows and outbox_rows[0]["delivered_at"] is None, (
            "a refused collect consumed the queue")

        status, body = phone_ack(gateway, token, "DMSG_whatever")
        assert status == 403, "an unentitled session reached the ack route"

    def test_a_session_without_a_device_binding_cannot_collect(self, gateway):
        """A redeem that named no device has no queue to drain, and says so."""
        code = httpx.post(f"{gateway}/companion/pairing-code",
                          timeout=10).json()["code"]
        redeemed = httpx.post(f"{gateway}/companion/pairing-redeem",
                              json={"code": code}, timeout=10).json()
        status, body = phone_collect(gateway, redeemed["session_token"])
        assert status == 400, (status, body)
        assert "device-scoped session" in body.get("detail", "")


def enqueue_message_from_outbox(device_id: str, body: str) -> None:
    """Queue a message directly, for the cases where the Mac side is not the
    subject under test."""
    _module("jarvis.companion.outbox").get_device_outbox().enqueue(
        device_id, "note", body)


# ---------------------------------------------------------------------------
# The outbox itself, without a server in the way
# ---------------------------------------------------------------------------
class TestTheCountsAgreeWithTheRows:
    def test_status_counts_match_the_transitions(self, outbox):
        item = outbox.enqueue("phone_life_a", "note", "one")
        outbox.enqueue("phone_life_a", "notification", "two")
        assert outbox.status("phone_life_a")["queued"] == 2

        assert len(outbox.collect("phone_life_a")) == 2
        status = outbox.status("phone_life_a")
        assert (status["queued"], status["delivered_unacknowledged"],
                status["acknowledged"]) == (0, 2, 0)

        outbox.acknowledge("phone_life_a", item.message_id)
        status = outbox.status("phone_life_a")
        assert (status["queued"], status["delivered_unacknowledged"],
                status["acknowledged"]) == (0, 1, 1)

    def test_a_second_device_is_untouched(self, outbox):
        outbox.enqueue("phone_iso_a", "note", "for a")
        outbox.enqueue("phone_iso_b", "note", "for b")
        outbox.collect("phone_iso_a")
        status = outbox.status("phone_iso_b")
        assert (status["queued"], status["delivered_unacknowledged"]) == (1, 0), (
            "collecting one device's queue changed another's counts")
