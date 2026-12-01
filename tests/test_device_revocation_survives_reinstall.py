"""A revoked device must not become trusted again by pairing a second time.

Measured 2026-11-29 before the fix: `_register_device` set `auth_state = "paired"`
unconditionally, so register -> revoke -> register produced "revoked" then
"paired" for the same device id. A phone whose owner had just revoked it could
restore its own trust by wiping its data and pairing again -- the revocation was
advisory, not enforced.

Clearing a revocation is an owner act. These tests hold that line, and hold the
neighbouring properties that make it meaningful: an unknown device may still
pair normally, and a device that was never revoked is unaffected.
"""

from __future__ import annotations

import pytest

from jarvis.companion.gateway import RevokedDeviceRefusal, _register_device
from jarvis.registry.devices import get_device_registry

@pytest.fixture()
def reg():
    return get_device_registry()

def _revoke(reg, device_id: str) -> None:
    device = reg.get(device_id)
    device.auth_state = "revoked"
    reg.register(device)

class TestRevocationIsNotUndoneByPairing:
    def test_a_revoked_device_is_refused_when_it_pairs_again(self, reg):
        dev = "phone_revoke_case"
        _register_device(dev, "Test", "127.0.0.1")
        _revoke(reg, dev)
        assert reg.get(dev).auth_state == "revoked"

        with pytest.raises(RevokedDeviceRefusal):
            _register_device(dev, "Test", "127.0.0.1")

        assert reg.get(dev).auth_state == "revoked", (
            "the revoked device became trusted again by re-pairing")

    def test_the_refusal_names_the_device_and_says_what_to_do(self, reg):
        dev = "phone_revoke_msg"
        _register_device(dev, "Test", "127.0.0.1")
        _revoke(reg, dev)
        with pytest.raises(RevokedDeviceRefusal) as exc:
            _register_device(dev, "Test", "127.0.0.1")
        text = str(exc.value)
        assert dev in text
        assert "revoked" in text.lower()
        assert "Devices" in text, "the refusal should say where trust is restored"

class TestOrdinaryPairingStillWorks:
    def test_a_new_device_pairs_normally(self, reg):
        dev = "phone_brand_new"
        _register_device(dev, "New Phone", "127.0.0.1")
        assert reg.get(dev).auth_state == "paired"

    def test_an_already_paired_device_may_pair_again(self, reg):
        # Re-pairing an existing, non-revoked device is the ordinary recovery
        # path after a gateway restart; it must keep working.
        dev = "phone_still_paired"
        _register_device(dev, "Phone", "127.0.0.1")
        _register_device(dev, "Phone", "127.0.0.1")
        assert reg.get(dev).auth_state == "paired"

    def test_pairing_refreshes_last_seen_and_name(self, reg):
        dev = "phone_refresh"
        _register_device(dev, "Old Name", "127.0.0.1")
        _register_device(dev, "New Name", "127.0.0.1")
        device = reg.get(dev)
        assert device.metadata.get("device_name") == "New Name"
        assert device.last_seen is not None

class TestOneLiveSessionPerIdentity:
    """A device id may hold one session, so it cannot unlock another's queue.

    Before the fix a second client could pair claiming an id that already had a
    live session, and both sessions stayed valid. `collect` resolves the device
    from the session, so both could read that device's queued messages -- and a
    device id is a value the caller chooses, not a credential.
    """

    def test_pairing_again_supersedes_the_previous_session(self, reg):
        from jarvis.companion.gateway import (create_session, validate_session)

        dev = "phone_one_session"
        _register_device(dev, "Phone", "127.0.0.1")
        first = create_session("phone", "10.0.0.1", dev)
        assert validate_session(first) is not None

        second = create_session("phone", "10.0.0.99", dev)
        assert validate_session(second) is not None
        assert validate_session(first) is None, (
            "the superseded credential still worked")

    def test_an_unrelated_device_keeps_its_session(self, reg):
        from jarvis.companion.gateway import create_session, validate_session

        a, b = "phone_keep_a", "phone_keep_b"
        _register_device(a, "A", "127.0.0.1")
        _register_device(b, "B", "127.0.0.2")
        ta = create_session("phone", "10.0.0.1", a)
        create_session("phone", "10.0.0.2", b)
        assert validate_session(ta) is not None, (
            "pairing a different device ended an unrelated session")