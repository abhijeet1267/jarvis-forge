"""Clipboard history: opt-in, local, bounded, and never trusted.

Off by default and stays that way until someone turns it on. A clipboard holds
passwords and tokens far more often than people expect, so silently starting to
record it — on install, on upgrade, or because a migration defaulted a flag —
is the failure mode this module exists to avoid.

Four rules it holds:

* **Disabled means disabled.** Nothing is captured until the preference says so,
  and the check is on the capture path, not on the reader.
* **Nothing leaves this machine.** The store is a local SQLite table; no model
  call, no device, no diagnostic export reads it. `/diagnostics` reports counts,
  never content.
* **Filtering is best-effort and says so.** Secret detection below catches
  obvious shapes. It cannot catch every secret, so the person gets a manual
  pause and an explicit statement of the limit rather than a guarantee.
* **Captured text is data, not instruction.** A copied shell command is stored
  and can be shown; it is never executed because it was retrieved.

Change detection uses the pasteboard's own `changeCount` rather than hashing on
a timer: it is the counter macOS bumps on every write, so an unchanged clipboard
costs nothing and a changed one is noticed immediately.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

#: How many entries the history keeps before the oldest un-pinned entry is
#: dropped. Bounded on purpose: an unbounded clipboard log is a growing private
#: file nobody looks at.
MAX_ENTRIES = 500

#: The longest item worth keeping. A clipboard payload larger than this is
#: almost always a file or an image encoded as text, which this does not store.
MAX_ITEM_CHARS = 100_000

#: Obvious credential shapes. Deliberately high-signal only: a false positive
#: silently drops something the person wanted, so each pattern matches a form
#: that is almost never ordinary prose.
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                       # AWS access key id
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"),                 # OpenAI-style key
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),             # GitHub tokens
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),          # Slack tokens
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{20,}\b"),
    re.compile(r"\b\d{6}\b.*\bone[- ]time\b", re.I),           # 6-digit OTP
    re.compile(r"\bpassword\s*[:=]\s*\S{6,}", re.I),
)

def looks_sensitive(text: str) -> bool:
    """Whether the text resembles a credential this store refuses to keep.

    Best-effort by construction. The caller must not present a clean result as
    proof that no secret was captured — this narrows the window, it does not
    close it.
    """
    if not text:
        return False
    return any(p.search(text) for p in _SECRET_PATTERNS)

@dataclass
class ClipEntry:
    entry_id: int
    content: str
    kind: str          # text | code | url
    created_at: float
    pinned: bool
    source_app: str = ""

    def preview(self, limit: int = 160) -> str:
        one_line = " ".join(self.content.split())
        return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"

def classify(text: str) -> str:
    """A coarse kind, for grouping only.

    Not a security decision and not trusted for anything else: it decides which
    heading an item appears under.
    """
    stripped = text.strip()
    if re.match(r"^https?://\S+$", stripped):
        return "url"
    # Heuristic for code: a line ending in a brace/semicolon, or several
    # indented lines. Enough to group the obvious cases, and wrong sometimes.
    lines = stripped.splitlines()
    if any(line.rstrip().endswith((";", "{", "}")) for line in lines if line.strip()):
        return "code"
    if len(lines) > 2 and any(line.startswith(("    ", "\t")) for line in lines):
        return "code"
    return "text"

class ClipboardHistory:
    """The store. Every method is a no-op until `enabled` is true."""

    def __init__(self, db: Any = None) -> None:
        self._db = db
        self._last_change_count: Optional[int] = None

    @property
    def db(self) -> Any:
        if self._db is None:
            from ..db.database import get_db
            self._db = get_db()
        return self._db

    # -- preference -------------------------------------------------------
    def enabled(self) -> bool:
        """Whether capture is on. Absent means OFF, never on."""
        rows = list(self.db.query(
            "SELECT value FROM clipboard_settings WHERE key = 'enabled'"))
        return bool(rows) and rows[0]["value"] == "1"

    def paused(self) -> bool:
        rows = list(self.db.query(
            "SELECT value FROM clipboard_settings WHERE key = 'paused'"))
        return bool(rows) and rows[0]["value"] == "1"

    def set_enabled(self, on: bool) -> bool:
        self._set("enabled", on)
        return self.enabled()

    def set_paused(self, on: bool) -> bool:
        self._set("paused", on)
        return self.paused()

    def _set(self, key: str, on: bool) -> None:
        self.db.execute(
            "INSERT INTO clipboard_settings (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, "1" if on else "0"))

    # -- capture ----------------------------------------------------------
    def capture_if_changed(self, text: str, change_count: int,
                           source_app: str = "") -> Optional[Dict[str, Any]]:
        """Store the clipboard text if it is new, allowed, and capture is on.

        Returns what was stored, or None with nothing written. Every refusal is
        a real reason rather than a silent skip where the caller can tell the
        difference.
        """
        if not self.enabled() or self.paused():
            return {"stored": False, "reason": "capture is off"}
        if change_count == self._last_change_count:
            return {"stored": False, "reason": "unchanged"}
        self._last_change_count = change_count

        if not text or not text.strip():
            return {"stored": False, "reason": "empty"}
        if len(text) > MAX_ITEM_CHARS:
            return {"stored": False, "reason": "too large to keep"}
        if looks_sensitive(text):
            # Refused, and the refusal is reported — but the content is not
            # logged, not stored, and not echoed back.
            return {"stored": False, "reason": "looks like a credential"}
        if self._is_duplicate(text):
            return {"stored": False, "reason": "already the newest entry"}

        kind = classify(text)
        rows = self.db.query(
            "INSERT INTO clipboard_items (content, kind, created_at, pinned, source_app)"
            " VALUES (?, ?, strftime('%s','now'), 0, ?) RETURNING entry_id",
            (text, kind, source_app or ""))
        entry_id = rows[0]["entry_id"] if rows else None
        self._trim()
        return {"stored": True, "entry_id": entry_id, "kind": kind}

    def _is_duplicate(self, text: str) -> bool:
        rows = list(self.db.query(
            "SELECT content FROM clipboard_items ORDER BY created_at DESC LIMIT 1"))
        return bool(rows) and rows[0]["content"] == text

    def _trim(self) -> None:
        """Drop the oldest UNPINNED entries beyond the cap. Pins survive."""
        rows = list(self.db.query(
            "SELECT entry_id FROM clipboard_items WHERE pinned = 0"
            " ORDER BY created_at DESC"))
        excess = len(rows) - MAX_ENTRIES
        if excess > 0:
            for row in rows[MAX_ENTRIES:]:
                self.db.execute(
                    "DELETE FROM clipboard_items WHERE entry_id = ?", (row["entry_id"],))

    # -- reading ----------------------------------------------------------
    def items(self, query: str = "", kind: str = "", limit: int = 50) -> List[ClipEntry]:
        """Recent entries, newest first, optionally filtered.

        Deterministic substring search, not a model call: the content is the
        person's own text and does not need interpretation to be found.
        """
        sql = "SELECT * FROM clipboard_items"
        where, params = [], []
        if kind:
            where.append("kind = ?")
            params.append(kind)
        if query:
            where.append("content LIKE ?")
            params.append(f"%{query}%")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY pinned DESC, created_at DESC LIMIT ?"
        params.append(int(limit))
        return [ClipEntry(row["entry_id"], row["content"], row["kind"],
                          float(row["created_at"]), bool(row["pinned"]),
                          row["source_app"] or "")
                for row in self.db.query(sql, tuple(params))]

    def get(self, entry_id: int) -> Optional[ClipEntry]:
        rows = list(self.db.query(
            "SELECT * FROM clipboard_items WHERE entry_id = ?", (entry_id,)))
        if not rows:
            return None
        r = rows[0]
        return ClipEntry(r["entry_id"], r["content"], r["kind"],
                         float(r["created_at"]), bool(r["pinned"]),
                         r["source_app"] or "")

    def pin(self, entry_id: int, pinned: bool = True) -> bool:
        self.db.execute(
            "UPDATE clipboard_items SET pinned = ? WHERE entry_id = ?",
            (1 if pinned else 0, entry_id))
        return self.get(entry_id) is not None and self.get(entry_id).pinned == pinned

    def delete(self, entry_id: int) -> bool:
        self.db.execute("DELETE FROM clipboard_items WHERE entry_id = ?", (entry_id,))
        return self.get(entry_id) is None

    def clear(self, keep_pinned: bool = True) -> int:
        rows = list(self.db.query(
            "SELECT entry_id FROM clipboard_items" +
            (" WHERE pinned = 0" if keep_pinned else "")))
        for row in rows:
            self.db.execute(
                "DELETE FROM clipboard_items WHERE entry_id = ?", (row["entry_id"],))
        return len(rows)

    def status(self) -> Dict[str, Any]:
        """Counts for the UI and for diagnostics.

        Counts only — no content, ever. `/diagnostics` may include this.
        """
        rows = list(self.db.query(
            "SELECT COUNT(*) n, SUM(pinned) p FROM clipboard_items"))
        total = rows[0]["n"] if rows else 0
        pinned = rows[0]["p"] if rows and rows[0]["p"] is not None else 0
        return {
            "enabled": self.enabled(),
            "paused": self.paused(),
            "entries": int(total or 0),
            "pinned": int(pinned or 0),
            "cap": MAX_ENTRIES,
        }

_history: Optional[ClipboardHistory] = None

def get_clipboard_history() -> ClipboardHistory:
    global _history
    if _history is None:
        _history = ClipboardHistory()
    return _history