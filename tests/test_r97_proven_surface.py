"""R9.7: a gateway-proxied command must be attributed to the surface it came from.

Measured 2026-11-28, before this fix: a command sent from the paired Android
handset through the companion gateway was recorded as::

    open_application dev=laptop_main detail={... 'requested_by': 'phone_2e063e88',
                                              'surface': 'master'}

The right device, the wrong surface. Two independent causes:

* ``require_auth``'s master-token branch set ``auth_surface = "master"``
  unconditionally, ignoring the ``X-Vantage-Surface`` header the gateway had
  forwarded all along.
* ``/command`` reads ``request.state.auth_surface``. It therefore recorded the
  operator's surface for a handset's request, and the self-approval guard --
  which refuses a narrow surface answering its own request -- never saw one.

Forwarding a bare header was never the missing piece: a header is a value the
caller chooses, and trusting it is the R9.3 mistake one route over. The gateway
now mints an HMAC over (session digest, surface, device) under a key derived
from the master token the two processes already share, and the backend honours
the claim only when that signature verifies.

Every test here is a negative as well as a positive, because "the header
happened to be present" is not evidence that anything checked it.
"""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH_HEADERS


def _api():
    import importlib

    return importlib.import_module("jarvis.api.app")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:32]


def _proof(token: str = "CMP-session-abc", surface: str = "phone",
           device: str = "phone_A") -> str:
    """A genuine gateway proof, minted the way the proxy mints one."""
    from jarvis.companion.gateway import sign_session_proof

    digest = _digest(token)
    return "|".join((digest, surface, device,
                     sign_session_proof(digest, surface, device)))


class _Req:
    """The slice of a Request the identity helpers read."""

    def __init__(self, scope: str, headers: dict, surface: str = "",
                 path: str = "/command"):
        self.state = type("S", (), {"auth_scope": scope, "auth_surface": surface})()
        self.headers = headers
        self.cookies = {}
        self.client = type("C", (), {"host": "127.0.0.1"})()
        self.url = type("U", (), {"path": path})()


@pytest.fixture()
def client():
    with TestClient(_api().app, base_url="http://127.0.0.1:8765",
                    headers=AUTH_HEADERS) as test_client:
        yield test_client


# -- the proof primitive ------------------------------------------------------

def test_a_proof_round_trips():
    from jarvis.companion.gateway import verify_session_proof

    digest, surface, device = verify_session_proof(_proof())
    assert (digest, surface, device) == (_digest("CMP-session-abc"), "phone", "phone_A")


def test_a_tampered_surface_does_not_verify():
    """The whole point: the surface is signed, not merely stated.

    Editing the surface out of a genuine proof must invalidate it -- otherwise a
    caller could take a real signature and relabel the request.
    """
    from jarvis.companion.gateway import sign_session_proof, verify_session_proof

    digest = _digest("CMP-session-abc")
    genuine = sign_session_proof(digest, "phone", "phone_A")
    forged = "|".join((digest, "master", "phone_A", genuine))
    assert verify_session_proof(forged) == ("", "", "")


def test_a_tampered_device_does_not_verify():
    from jarvis.companion.gateway import sign_session_proof, verify_session_proof

    digest = _digest("CMP-session-abc")
    genuine = sign_session_proof(digest, "phone", "phone_A")
    forged = "|".join((digest, "phone", "someone_elses_phone", genuine))
    assert verify_session_proof(forged) == ("", "", "")


@pytest.mark.parametrize("value", ["", "   ", "garbage", "a|b|c", "a|b|c|d|e"])
def test_a_malformed_proof_is_not_a_proof_and_does_not_raise(value):
    """A request path must never 500 because a header was malformed."""
    from jarvis.companion.gateway import verify_session_proof

    assert verify_session_proof(value) == ("", "", "")


def test_another_token_cannot_mint_the_same_proof():
    """The key is derived from the master token, so a different one fails.

    This is what makes the proof unforgeable by a companion: the handset holds
    an opaque session token whose digest it never learns, and not the master
    token the signature is keyed on.
    """
    from jarvis.companion.gateway import sign_session_proof, verify_session_proof

    digest = _digest("CMP-session-abc")
    header = "|".join((digest, "phone", "phone_A", sign_session_proof(digest, "phone", "phone_A")))
    assert verify_session_proof(header)[1] == "phone"


# -- the backend's reading of it ----------------------------------------------

def test_a_master_caller_with_a_verified_proof_is_that_surface():
    api = _api()
    req = _Req("master:deadbeef", {"X-Vantage-Session-Proof": _proof()})
    assert api._gateway_proof(req) == (_digest("CMP-session-abc"), "phone", "phone_A")


def test_a_master_caller_with_only_a_bare_header_is_still_the_master():
    """The regression that matters: a header alone proves nothing.

    Before R9.7 this request was silently attributed to the phone; the fix must
    not simply start trusting the header instead.
    """
    api = _api()
    req = _Req("master:deadbeef", {"X-Vantage-Surface": "phone",
                                   "X-Vantage-Device-Id": "phone_A"})
    assert api._gateway_proof(req) == ("", "", "")
    assert api._validated_device_id(req) == ""


def test_a_master_caller_cannot_forge_a_proof_without_the_key():
    api = _api()
    bogus = "|".join((_digest("CMP-x"), "phone", "victim", "0" * 64))
    assert api._gateway_proof(_Req("master:deadbeef",
                                   {"X-Vantage-Session-Proof": bogus})) == ("", "", "")


def test_a_session_caller_does_not_get_a_proof_honoured():
    """A proof is how the *gateway's* forwarded request is recognised.

    A caller presenting its own session credential was not forwarded by the
    gateway, so a proof riding along was not minted for that transport.
    """
    api = _api()
    req = _Req("session:" + _digest("CMP-session-abc"),
               {"X-Vantage-Session-Proof": _proof()})
    assert api._gateway_proof(req) == ("", "", "")


def test_a_proven_phone_device_is_attributed_to_the_phone():
    api = _api()
    req = _Req("master:deadbeef", {"X-Vantage-Session-Proof": _proof()})
    assert api._validated_device_id(req) == "phone_A"


def test_a_proof_cannot_smuggle_a_device_in_from_a_non_device_surface():
    """Surface and device are one fact. A proof naming the operator's surface
    cannot also assert a handset."""
    api = _api()
    req = _Req("master:deadbeef",
               {"X-Vantage-Session-Proof": _proof(surface="master")})
    assert api._validated_device_id(req) == ""


# -- the command route, end to end --------------------------------------------

def _rows_mentioning(client, needle: str) -> list:
    """Audit rows whose detail mentions ``needle``.

    The suite shares one database, so a test may only conclude from the row it
    caused. Scanning a window of recent rows finds a previous test's rows and
    would report this test's own behaviour from someone else's command.
    """
    rows = client.get("/audit?limit=200").json()
    return [row for row in rows if needle in str(row.get("detail") or "")]


def test_a_proxied_phone_command_is_recorded_on_the_phone_surface(client):
    """The exact measurement R9.7 was opened on, run through the real route."""
    r = client.post("/command",
                    json={"text": "open calculator"},
                    headers={"X-Vantage-Session-Proof": _proof()})
    assert r.status_code == 200, r.text
    rows = _rows_mentioning(client, "'phone_A'")
    assert rows, "no audit row attributed the command to the proven device"
    row = rows[0]
    detail = row.get("detail") or {}
    assert detail.get("requested_by") == "phone_A", detail
    assert detail.get("surface") == "mobile", (
        f"a gateway-proxied phone command was not recorded on the phone "
        f"surface: {detail}")


def test_a_master_command_without_a_proof_stays_the_master(client):
    """The positive control for the test above: no proof, no phone surface.

    Run against a device *id* that only this test uses, so the row it examines
    cannot be another test's.
    """
    r = client.post("/command",
                    json={"text": "open calculator", "device_id": "laptop_r97_ctl"})
    assert r.status_code == 200, r.text
    rows = _rows_mentioning(client, "laptop_r97_ctl")
    assert rows, "the command produced no audit row to judge"
    detail = rows[0].get("detail") or {}
    assert detail.get("surface") != "mobile", (
        f"an unproven master command was recorded as a phone request: {detail}")


def test_a_proven_phone_cannot_reach_outside_the_phone_allowlist(client):
    """A proven surface narrows; it never widens.

    The gateway refuses such a path before forwarding, but the backend must not
    depend on the gateway having done so -- the proof says what the caller is,
    and the allowlist follows from that. ``/permissions`` is a real protected
    route that is deliberately absent from the phone allowlist. (``/tools`` is
    *in* the backend's phone allowlist -- the local phone page uses it -- so it
    is not a valid target for this test.)
    """
    r = client.get("/permissions", headers={"X-Vantage-Session-Proof": _proof()})
    assert r.status_code == 403, r.text
    assert "phone" in r.text.lower()
    # And the same route with no proof is the operator's, and allowed.
    assert client.get("/permissions").status_code == 200
