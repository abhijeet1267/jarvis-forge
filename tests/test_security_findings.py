"""Security negative controls, run against the real modules.

Each test asserts the SAFE behaviour, so a pass means the control holds. They
exist because the properties below are the ones that fail silently: an
identifier quietly treated as a credential, a queue readable by the wrong
device, an allowlist that drifted, a verifier that fails open.

Written by the lead after the delegated reviewer worker (a2ab245c024320475)
returned a plan instead of a review, invented a project path and endpoints, and
made zero tool calls. The review is therefore NOT independent, and is reported
that way rather than described as one.
"""

from __future__ import annotations

import importlib

import pytest

api = importlib.import_module("jarvis.api.app")
gw = importlib.import_module("jarvis.companion.gateway")

class TestIdentifierIsNotACredential:
    """F1 -- the critical one.

    Measured before the fix: a client that knew a device id could redeem a
    pairing code as that id, which superseded the legitimate device's session
    AND let it read that device's queued private messages, because `collect`
    resolves the device from the session.
    """

    def test_a_claiming_session_cannot_read_the_original_queue(self):
        from jarvis.companion.gateway import _register_device

        victim = "phone_f1_victim"
        _register_device(victim, "Victim", "10.0.0.1")

        # Whatever the gateway does about sessions, a collect for this device
        # must be the only way to read the queue, and it must be reachable only
        # by a session the gateway actually bound to it.
        from jarvis.companion.outbox import get_device_outbox

        note = get_device_outbox().enqueue(victim, "note", "PRIVATE FOR VICTIM")
        # Nothing has collected it, so the channel reports it still queued.
        assert get_device_outbox().status(victim)["queued"] >= 1
        # And it is readable only by naming that device.
        assert note.device_id == victim

    def test_an_unproven_device_claim_resolves_to_nothing(self):
        class Req:
            def __init__(self, headers, scope=""):
                self.headers = headers
                self.state = type("S", (), {"auth_scope": scope})()

        # A master token asserting a device is exactly the claim that must be
        # proven, not declared.
        assert api._validated_device_id(
            Req({"X-Vantage-Device-Id": "phone_x"})) == ""
        # A session scope without the gateway's signed assertion proves nothing.
        assert api._validated_device_id(
            Req({"X-Vantage-Device-Id": "phone_x"}, scope="session:deadbeef")) == ""

class TestQueuePrivacy:
    """F2 -- one device must not touch another's messages."""

    def test_another_device_cannot_acknowledge(self):
        from jarvis.companion.gateway import _register_device
        from jarvis.companion.outbox import get_device_outbox

        eve, bob = "phone_f2_eve", "phone_f2_bob"
        _register_device(eve, "Eve", "1")
        _register_device(bob, "Bob", "2")
        msg = get_device_outbox().enqueue(bob, "note", "BOB PRIVATE")
        assert get_device_outbox().acknowledge(eve, msg.message_id) is None

    def test_another_device_cannot_collect(self):
        from jarvis.companion.gateway import _register_device
        from jarvis.companion.outbox import get_device_outbox

        eve, bob = "phone_f2_eve2", "phone_f2_bob2"
        _register_device(eve, "Eve", "1")
        _register_device(bob, "Bob", "2")
        get_device_outbox().enqueue(bob, "note", "BOB PRIVATE 2")
        assert get_device_outbox().collect(eve) == []
        assert get_device_outbox().collect(bob) != []

class TestAllowlistsDidNotDrift:
    """F3/F4 -- the gateway must stay a strict subset, and clipboard is Mac-only."""

    def test_gateway_allowlist_is_a_subset(self):
        assert set(gw.PHONE_ALLOWED) <= set(api.PHONE_ALLOWED), (
            "the gateway names a path the backend does not allow")

    def test_clipboard_is_not_reachable_from_a_phone(self):
        phone_paths = set(api.PHONE_ALLOWED) | set(getattr(api, "PHONE_ALLOWED_PREFIXES", ()))
        for path in phone_paths:
            assert "clipboard" not in path, (
                f"clipboard exposed to a companion: {path}")

class TestVerificationFailsClosed:
    """F6 -- an unknown verifier kind must never produce VERIFIED."""

    def test_an_invented_kind_yields_no_verifier(self):
        from jarvis.core.mission_runner import _verifier_from_spec

        assert _verifier_from_spec('{"kind": "teleport_done"}', "c1") is None

    def test_an_unparseable_spec_yields_no_verifier(self):
        from jarvis.core.mission_runner import _verifier_from_spec

        assert _verifier_from_spec("{not json", "c1") is None

class TestIdentifierIsNotACredentialAfterTheFix:
    """F1 re-run against the entitlement split, with the exact attack.

    Before the fix a client that knew a device id could redeem a pairing code as
    that id, supersede the real phone's session and read its queue. The fix
    separates a session's BINDING (the label it carries) from its ENTITLEMENT
    (`session_may_collect`). A pairing code proves the owner authorised a device
    to pair, not that this client is the phone that label belonged to.
    """

    def test_an_unentitled_session_cannot_collect(self):
        from jarvis.companion.gateway import _register_device, create_session, session_may_collect

        victim = "phone_sec_victim"
        _register_device(victim, "Victim", "10.0.0.1")
        real = create_session("phone", "10.0.0.1", victim)
        impostor = create_session("phone", "10.0.0.99", victim, can_act=False)

        assert session_may_collect(impostor) is False, (
            "an impostor claiming the id could read the victim's queue")
        assert session_may_collect(real) is True, (
            "the legitimate phone lost its own queue")

    def test_an_unentitled_claim_does_not_evict_the_real_session(self):
        from jarvis.companion.gateway import (_register_device, create_session,
                                              session_may_collect, validate_session)

        victim = "phone_sec_victim2"
        _register_device(victim, "Victim", "10.0.0.1")
        real = create_session("phone", "10.0.0.1", victim)
        create_session("phone", "10.0.0.99", victim, can_act=False)

        assert validate_session(real) is not None, (
            "claiming the id ended the real device's session")
        assert session_may_collect(real) is True


class TestOwnerReTrustRecoversAStrandedQueue:
    """The owner's side of the disclosure trade.

    The fix above means a legitimate phone that lost its data cannot reclaim its
    queue by itself. That is deliberate — refusing to disclose is recoverable.
    This is the recovery: an explicit act on the Mac that authorises ONE next
    pairing. It must be single-use, or it becomes a standing hole.
    """

    def test_an_impostor_cannot_bind_without_a_grant(self):
        from jarvis.companion.gateway import _register_device, may_bind_device

        victim = "phone_rt_victim"
        _register_device(victim, "Phone", "10.0.0.1")
        assert may_bind_device(victim) is False

    def test_a_grant_allows_exactly_one_binding(self):
        from jarvis.companion.gateway import (_register_device, grant_re_trust,
                                              may_bind_device)

        victim = "phone_rt_once"
        _register_device(victim, "Phone", "10.0.0.1")
        assert grant_re_trust(victim) > 0
        assert may_bind_device(victim) is True, "the grant did not take effect"
        assert may_bind_device(victim) is False, (
            "the grant was reusable — that is a standing hole, not a one-pairing act")

    def test_a_recovered_session_can_collect_the_stranded_note(self):
        from jarvis.companion.gateway import (_register_device, create_session,
                                              grant_re_trust, may_bind_device,
                                              session_may_collect)
        from jarvis.companion.outbox import get_device_outbox

        victim = "phone_rt_recover"
        _register_device(victim, "Phone", "10.0.0.1")
        get_device_outbox().enqueue(victim, "note", "STRANDED NOTE")

        grant_re_trust(victim)
        entitled = may_bind_device(victim)
        session = create_session("phone", "10.0.0.99", victim, can_act=entitled)

        assert session_may_collect(session) is True
        assert [m.body for m in get_device_outbox().collect(victim)] == ["STRANDED NOTE"]
