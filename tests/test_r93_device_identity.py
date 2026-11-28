"""R9.3: device identity and request origin come from the credential, not the request.

Measured 2026-11-28, before this fix: a caller holding only the master token
POSTed ``/command`` with ``X-Vantage-Device-Id: victim-phone`` and the backend
attributed the work to that device. Two separate holes produced that:

* The device header was trusted because it arrived. A loopback proxy credential
  is not evidence about which device sent something.
* ``_request_surface`` read ``request.source``, which is a body field. A
  companion could send ``"source": "native"`` and be treated as a laptop
  request, which is what the confirmation-origin and self-approval rules compare
  on.

The fix binds both to the authenticated credential:

* Only a ``session:`` scoped caller can assert a device id, and only the one the
  gateway signed for that session.
* The request's surface is taken from ``request.state.auth_surface``, which
  ``require_auth`` sets from the credential.

These tests are the permanent form of the reproduction. They assert the negative
cases directly, because "the exploit did not happen to run" is not evidence.
"""

from __future__ import annotations

import hashlib
import importlib

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH_HEADERS


def _api():
    return importlib.import_module("jarvis.api.app")


@pytest.fixture()
def client():
    with TestClient(_api().app, base_url="http://127.0.0.1:8765",
                    headers=AUTH_HEADERS) as test_client:
        yield test_client


class _Req:
    """The slice of a Request the identity helper reads."""

    def __init__(self, scope: str, headers: dict, surface: str = ""):
        self.state = type("S", (), {"auth_scope": scope, "auth_surface": surface})()
        self.headers = headers
        self.cookies = {}
        self.client = type("C", (), {"host": "127.0.0.1"})()
        self.url = type("U", (), {"path": "/command"})()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:32]


def _signed(token: str, device_id: str) -> dict:
    from jarvis.companion.gateway import sign_device_assertion

    return {
        "X-Vantage-Device-Id": device_id,
        "X-Vantage-Device-Assertion": sign_device_assertion(_digest(token), device_id),
    }


# -- the identity helper ------------------------------------------------------

def test_a_master_token_caller_cannot_assert_a_device():
    """The original exploit. The local operator is not a device, and 'the
    operator asked on behalf of phone X' is the claim that must be proven."""
    api = _api()
    req = _Req("master:deadbeef", _signed("CMP-x", "victim-phone"), "master")
    assert api._validated_device_id(req) == ""


def test_an_unauthenticated_caller_cannot_assert_a_device():
    api = _api()
    req = _Req("", {"X-Vantage-Device-Id": "victim-phone",
                    "X-Vantage-Device-Assertion": "0" * 64})
    assert api._validated_device_id(req) == ""


def test_a_session_with_a_valid_assertion_is_accepted():
    api = _api()
    token = "CMP-session-abc"
    req = _Req("session:" + _digest(token), _signed(token, "phone-A"), "phone")
    assert api._validated_device_id(req) == "phone-A"


def test_one_companion_cannot_assert_anothers_identity():
    """phone-A's signature does not authenticate a claim to be phone-B."""
    api = _api()
    token = "CMP-session-abc"
    signed = _signed(token, "phone-A")
    forged = {"X-Vantage-Device-Id": "phone-B",
              "X-Vantage-Device-Assertion": signed["X-Vantage-Device-Assertion"]}
    assert api._validated_device_id(_Req("session:" + _digest(token), forged, "phone")) == ""


def test_a_device_header_without_any_assertion_is_discarded():
    """The old contract, kept as an explicit negative: an unsigned header proves
    nothing even from a session-scoped caller."""
    api = _api()
    req = _Req("session:" + _digest("CMP-x"),
               {"X-Vantage-Device-Id": "victim-phone"}, "phone")
    assert api._validated_device_id(req) == ""


def test_a_session_cannot_assert_a_device_under_another_digest():
    """The assertion is bound to the session digest as well as the device, so a
    signature minted for one session does not authorise a different one."""
    api = _api()
    signed = _signed("CMP-session-abc", "phone-A")
    other_session = "session:" + _digest("CMP-session-different")
    assert api._validated_device_id(_Req(other_session, signed, "phone")) == ""


# -- origin / surface ---------------------------------------------------------

def test_a_phone_session_cannot_call_itself_native():
    """`_request_surface` must reflect the credential. A phone that writes
    "source": "native" in its body must still be a phone, or the self-approval
    guard and the confirmation origin stop meaning anything."""
    api = _api()
    assert api._surface_as_source("phone") == "mobile"
    assert api._surface_as_source("native") == "native"
    # An unrecognised surface is passed through, so it can claim neither origin.
    assert api._surface_as_source("mystery") == "mystery"


def test_the_command_route_overrides_a_claimed_source(client):
    """End to end: a master-token caller that claims "mobile" is still recorded
    with the operator's own surface, because the credential decides.

    Judged on *this* command's row, found by the device id it names. The suite
    shares one database, and scanning a window of recent rows would let another
    test's phone-attributed row (R9.7 writes some) be mistaken for this one.
    """
    r = client.post("/command",
                    json={"text": "what time is it", "source": "mobile",
                          "device_id": "laptop_r93_claimed_source"})
    assert r.status_code == 200, r.text
    rows = [row for row in client.get("/audit?limit=200").json()
            if "laptop_r93_claimed_source" in str(row.get("detail") or "")]
    assert rows, "the command produced no audit row to judge"
    # The audit row is recorded under the authenticated surface, never the
    # claimed one. A master-token request must not appear as a phone request.
    detail = rows[0].get("detail") or {}
    assert detail.get("surface") != "mobile", (
        f"a master-token request was recorded as having come from a phone: {detail}")


# -- the assertion primitives -------------------------------------------------

def test_assertion_round_trip_and_rejections():
    from jarvis.companion.gateway import sign_device_assertion, verify_device_assertion

    good = sign_device_assertion("digest-a", "phone-A")
    assert verify_device_assertion("digest-a", "phone-A", good)
    assert not verify_device_assertion("digest-a", "phone-B", good)
    assert not verify_device_assertion("digest-b", "phone-A", good)
    assert not verify_device_assertion("digest-a", "phone-A", "")
    assert not verify_device_assertion("", "phone-A", good)
    assert not verify_device_assertion("digest-a", "", good)
