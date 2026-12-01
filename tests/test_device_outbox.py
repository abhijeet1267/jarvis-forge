"""The Mac-to-phone channel: three states, and no way to read someone else's.

The phone already holds a session and polls, so this is an outbox it drains, not
a push service. What these tests pin is the part that would be easy to get
wrong and hard to notice: `accepted`, `delivered` and `acknowledged` are
separate facts, and a device must not be able to drain another device's queue.
"""

from __future__ import annotations

import importlib

import pytest

outbox_mod = importlib.import_module("jarvis.companion.outbox")

@pytest.fixture()
def box():
    """A real outbox on the test database.

    The queue is persisted rather than in-process because the Mac enqueues in
    the backend process and the phone collects in the gateway process, so an
    in-memory dict would answer "nothing queued" to a phone that was sent
    something -- which is exactly what happened before this was a table.
    """
    from jarvis.db.database import get_db

    db = get_db()
    db.execute("DELETE FROM device_messages")
    # Messages carry a foreign key to devices, so a queue for a device that is
    # not registered is refused rather than silently created. The tests need the
    # devices they name.
    for dev in ("phone_a", "phone_b"):
        db.execute(
            "INSERT OR REPLACE INTO devices"
            " (device_id, type, owner, platform, trust_level, capabilities,"
            "  online, metadata)" 
            " VALUES (?, 'android', 'user', 'android', 'medium', '[]', 1, '{}')",
            (dev,))
    return outbox_mod.DeviceOutbox(db)

class TestTheThreeStatesAreDistinct:
    def test_enqueueing_says_only_that_it_was_accepted(self, box):
        item = box.enqueue("phone_a", "note", "hello")
        assert item.delivered_at is None, "nothing has reached the device yet"
        assert item.acknowledged_at is None
        assert box.status("phone_a")["queued"] == 1

    def test_collecting_marks_delivered_but_not_acknowledged(self, box):
        box.enqueue("phone_a", "note", "hello")
        items = box.collect("phone_a")
        assert len(items) == 1
        assert items[0].delivered_at is not None
        assert items[0].acknowledged_at is None, (
            "having the bytes is not having shown them")
        status = box.status("phone_a")
        assert status["queued"] == 0
        assert status["delivered_unacknowledged"] == 1
        assert status["acknowledged"] == 0

    def test_acknowledging_is_the_only_thing_that_means_seen(self, box):
        item = box.enqueue("phone_a", "notification", "done")
        box.collect("phone_a")
        acked = box.acknowledge("phone_a", item.message_id)
        assert acked is not None and acked.acknowledged_at is not None
        assert box.status("phone_a")["acknowledged"] == 1

    def test_a_second_collect_does_not_re_deliver(self, box):
        box.enqueue("phone_a", "note", "once")
        assert len(box.collect("phone_a")) == 1
        assert box.collect("phone_a") == [], "a delivered item is not delivered again"

    def test_acknowledging_without_showing_stays_unacknowledged(self, box):
        item = box.enqueue("phone_a", "note", "x")
        box.collect("phone_a")
        box.acknowledge("phone_a", item.message_id, shown=False)
        assert box.status("phone_a")["acknowledged"] == 0

class TestDeviceIsolation:
    def test_one_device_cannot_collect_anothers_queue(self, box):
        box.enqueue("phone_a", "note", "for a only")
        assert box.collect("phone_b") == []
        assert len(box.collect("phone_a")) == 1

    def test_one_device_cannot_acknowledge_anothers_message(self, box):
        item = box.enqueue("phone_a", "note", "for a only")
        assert box.acknowledge("phone_b", item.message_id) is None

class TestBoundedQueue:
    def test_the_queue_is_bounded_and_the_drop_is_counted(self, box, monkeypatch):
        monkeypatch.setattr(outbox_mod, "MAX_QUEUE_PER_DEVICE", 3)
        for i in range(5):
            box.enqueue("phone_a", "note", f"m{i}")
        status = box.status("phone_a")
        assert status["queued"] == 3, "the queue must not grow without bound"
        assert status["dropped"] == 2, "a silent drop would look like nothing was lost"
        # Oldest first, so the newest survive.
        bodies = [m.body for m in box.collect("phone_a")]
        assert bodies == ["m2", "m3", "m4"]

class TestWhatTheDeviceReported:
    def test_an_unreported_battery_is_absent_not_zero(self, box):
        assert box.status("phone_a")["device_report"] == {}

    def test_a_reported_battery_is_passed_through_verbatim(self, box):
        box.collect("phone_a", report={"battery": 0.42, "charging": True})
        report = box.status("phone_a")["device_report"]
        assert report["battery"] == 0.42
        assert report["charging"] is True
        # Passed through verbatim: the backend does not invent fields.

    def test_a_flat_battery_is_distinguishable_from_never_reported(self, box):
        box.collect("phone_a", report={"battery": 0.0})
        assert box.status("phone_a")["device_report"]["battery"] == 0.0

class TestKinds:
    def test_an_unknown_kind_is_refused(self, box):
        with pytest.raises(ValueError):
            box.enqueue("phone_a", "shell", "rm -rf /")