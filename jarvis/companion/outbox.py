"""Messages from the Mac to a paired phone, and what the phone reports back.

The Android companion already holds a session and polls, so this is an outbox it
drains, not a push service. No new transport: the phone's existing HTTPS session
carries it.

**Persisted, not in-memory.** The Mac enqueues through the backend process and
the phone collects through the gateway process, and those are two separate
interpreters -- measured 2026-11-29: a queued message returned `accepted` and the
phone's collect answered `200` with nothing in it, because each process had its
own dict. The rows live in the same SQLite file the device registry uses, so both
sides see one queue.

Three states stay separate on purpose, because collapsing them is the dishonesty
this codebase keeps having to correct:

* **accepted**  -- queued. Nothing has reached the device.
* **delivered** -- the device collected it. It has the bytes; it may not have
  shown them.
* **acknowledged** -- the device said it displayed it. Only this means a person
  had an opportunity to see it.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..core.models import new_secret_id

#: A phone that stops collecting must not accumulate an unbounded queue: the
#: outbox is a convenience, not a log. Beyond this the oldest are dropped and
#: the drop is reported rather than hidden.
MAX_QUEUE_PER_DEVICE = 50

@dataclass
class DeviceMessage:
    message_id: str
    device_id: str
    kind: str                 # "note" | "notification" | "mission_result"
    body: str
    created_at: float
    delivered_at: Optional[float] = None
    acknowledged_at: Optional[float] = None
    receipt: Dict[str, Any] = field(default_factory=dict)

    def as_payload(self) -> Dict[str, Any]:
        return {
            "message_id": self.message_id,
            "kind": self.kind,
            "body": self.body,
            "created_at": self.created_at,
            # A device collecting for the first time needs to know these to
            # render an honest state.
            "delivered": self.delivered_at is not None,
            "acknowledged": self.acknowledged_at is not None,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {**self.as_payload(), "device_id": self.device_id,
                "delivered_at": self.delivered_at,
                "acknowledged_at": self.acknowledged_at,
                "receipt": self.receipt}

class DeviceOutbox:
    """Per-device queue of Mac-to-phone messages, backed by the shared database."""

    def __init__(self, db: Any = None) -> None:
        self._db = db

    @property
    def db(self) -> Any:
        if self._db is None:
            from ..db.database import get_db
            self._db = get_db()
        return self._db

    # -- rows ---------------------------------------------------------------
    @staticmethod
    def _row_to_message(row: Any) -> DeviceMessage:
        receipt = {}
        try:
            receipt = json.loads(row["receipt"] or "{}")
        except (ValueError, TypeError):
            receipt = {}
        return DeviceMessage(
            message_id=row["message_id"], device_id=row["device_id"],
            kind=row["kind"], body=row["body"], created_at=row["created_at"],
            delivered_at=row["delivered_at"], acknowledged_at=row["acknowledged_at"],
            receipt=receipt,
        )

    def _rows(self, device_id: str) -> List[Any]:
        return list(self.db.query(
            "SELECT * FROM device_messages WHERE device_id = ? ORDER BY created_at",
            (device_id,)))

    # -- writes -------------------------------------------------------------
    def enqueue(self, device_id: str, kind: str, body: str) -> DeviceMessage:
        """Queue one message for a device. Returns what was queued."""
        if kind not in ("note", "notification", "mission_result"):
            raise ValueError(f"unsupported device message kind: {kind!r}")
        digest = hashlib.sha256(f"{device_id}\x00{kind}\x00{body}".encode()).hexdigest()
        now = time.time()
        message_id = new_secret_id("DMSG")
        self.db.execute(
            "INSERT INTO device_messages"
            " (message_id, device_id, kind, body, body_sha256, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (message_id, device_id, kind, body, digest, now))

        # Bound the queue oldest-first, and let the count be derived from what
        # is gone rather than stored: a stored counter drifts if a row is
        # deleted any other way.
        rows = self._rows(device_id)
        excess = len(rows) - MAX_QUEUE_PER_DEVICE
        if excess > 0:
            for row in rows[:excess]:
                self.db.execute("DELETE FROM device_messages WHERE message_id = ?",
                                (row["message_id"],))
            # Counted, not silent: a queue that quietly discards messages looks
            # exactly like a queue that delivered them.
            self.db.execute(
                "INSERT INTO device_reports (device_id, report, updated_at)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(device_id) DO UPDATE SET updated_at = excluded.updated_at",
                (device_id, "{}", now))
            self._add_dropped(device_id, excess)
        return DeviceMessage(message_id, device_id, kind, body, now)

    def collect(self, device_id: str, limit: int = 20,
                report: Optional[Dict[str, Any]] = None) -> List[DeviceMessage]:
        """Hand the device its undelivered items and record that it took them.

        Collecting proves the bytes arrived, not that anything was shown, so
        this sets `delivered_at` only.
        """
        if report:
            self.note_report(device_id, report)
        now = time.time()
        fresh = [r for r in self._rows(device_id) if r["delivered_at"] is None]
        fresh = fresh[:limit]
        for row in fresh:
            self.db.execute(
                "UPDATE device_messages SET delivered_at = ?, receipt = ?"
                " WHERE message_id = ?",
                (now, json.dumps(report or {}), row["message_id"]))
        return [self._row_to_message({**dict(r), "delivered_at": now,
                                      "receipt": json.dumps(report or {})})
                for r in fresh]

    def acknowledge(self, device_id: str, message_id: str,
                    shown: bool = True) -> Optional[DeviceMessage]:
        """The device says it displayed an item. Only this means it was seen."""
        for row in self._rows(device_id):
            if row["message_id"] == message_id:
                if shown:
                    self.db.execute(
                        "UPDATE device_messages SET acknowledged_at = ?"
                        " WHERE message_id = ?", (time.time(), message_id))
                    row = dict(row)
                    row["acknowledged_at"] = time.time()
                return self._row_to_message(row)
        return None

    def status(self, device_id: str) -> Dict[str, Any]:
        """What this device's channel looks like, without inventing anything."""
        rows = self._rows(device_id)
        # The device's own report is kept per device, not derived from the
        # message rows: a device that reports its battery while its queue is
        # empty has still reported, and deriving the report from messages made
        # that read as "never reported".
        try:
            stored = json.loads(self._report_for(device_id) or "{}")
        except (ValueError, TypeError):
            stored = {}
        return {
            "queued": sum(1 for r in rows if r["delivered_at"] is None),
            "delivered_unacknowledged": sum(
                1 for r in rows
                if r["delivered_at"] is not None and r["acknowledged_at"] is None),
            "acknowledged": sum(1 for r in rows if r["acknowledged_at"] is not None),
            "dropped": self._dropped_for(device_id),
            # Passed through exactly as reported: an absent key means the device
            # has not said, which is not a zero reading.
            "device_report": stored,
        }

    def _add_dropped(self, device_id: str, count: int) -> None:
        row = list(self.db.query(
            "SELECT dropped FROM device_drops WHERE device_id = ?", (device_id,)))
        current = row[0]["dropped"] if row else 0
        self.db.execute(
            "INSERT INTO device_drops (device_id, dropped) VALUES (?, ?)"
            " ON CONFLICT(device_id) DO UPDATE SET dropped = excluded.dropped",
            (device_id, current + count))

    def _dropped_for(self, device_id: str) -> int:
        row = list(self.db.query(
            "SELECT dropped FROM device_drops WHERE device_id = ?", (device_id,)))
        return row[0]["dropped"] if row else 0

    def _report_for(self, device_id: str) -> str:
        rows = list(self.db.query(
            "SELECT report FROM device_reports WHERE device_id = ?", (device_id,)))
        return rows[0]["report"] if rows else "{}"

    def note_report(self, device_id: str, report: Dict[str, Any]) -> None:
        """Store what the device said about itself, independently of its queue."""
        if not report:
            return
        self.db.execute(
            "INSERT INTO device_reports (device_id, report, updated_at)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT(device_id) DO UPDATE SET report = excluded.report,"
            " updated_at = excluded.updated_at",
            (device_id, json.dumps(report), time.time()))

_outbox: Optional[DeviceOutbox] = None

def get_device_outbox() -> DeviceOutbox:
    global _outbox
    if _outbox is None:
        _outbox = DeviceOutbox()
    return _outbox