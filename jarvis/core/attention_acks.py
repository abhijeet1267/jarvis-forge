"""Acknowledgements for attention items: "I have seen this", recorded once.

``GET /attention`` recomputes its list from live state on every request, which
is what makes it honest and what leaves one gap: a failure that happened long
ago -- a scheduled run that could not find a binary, a job that ended before a
fix landed -- keeps asking for a person forever, because the item has no
identity of its own to remember.

The fix must not be to edit or delete the source rows. A failed job's record is
audit evidence; muting it by rewriting history would make the screen calmer and
the record false. So this module keeps a *separate* small document: an ack key
(``"{kind}:{ref}"``) mapped to when a person acknowledged it and an optional
short note. The attention list still shows the item and the source row is
untouched; the item is only flagged as acknowledged so the person -- and any
client -- can tell a fresh problem from one already seen.

Deliberate limits:

* **Only the key, timestamp and note are stored.** Not the failure text, not
  the job's goal, nothing that would turn a mute switch into a second, less
  governed copy of the audit log.
* **The note is capped** at 200 characters, so a client cannot use this file as
  free storage.
* **A corrupt file reads as empty**, with a warning. Losing "already seen"
  flags is recoverable (the items reappear, which is the safe direction);
  refusing every request because a small JSON file is damaged is not. The
  warning names the path without quoting its contents.
* **Writes are temp-file plus ``os.replace``**, like ``goalguard`` and
  ``journal``: a crash mid-write leaves the previous complete file rather than
  a truncated one.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from ..logging_setup import get_logger

log = get_logger("core.attention_acks")

#: The file this store lives in, under ``JARVIS_HOME``.
ACKS_FILENAME = "attention_acks.json"

#: Bound on the user's optional note, enforced on every write.
MAX_NOTE = 200

#: Bound on the key, matching the route's validation.
MAX_KEY = 256

#: ``"{kind}:{ref}"`` -- a lowercase kind, one colon, a non-empty ref. Matched
#: against the whole string so a newline cannot ride along.
_KEY_RE = re.compile(r"^[a-z_]+:.+$")

#: One lock for every instance in the process: the routes construct a store per
#: request, and two of them must not lose each other's read-modify-write. The
#: backend is the single writer, so cross-process writers are not guarded.
_LOCK = threading.RLock()


def _default_path() -> Path:
    """``<JARVIS_HOME>/attention_acks.json``, resolved on every construction.

    Read through :func:`jarvis.config.data_home` rather than a cached
    ``Settings`` so a test that points ``JARVIS_HOME`` at a scratch directory
    gets this file in the scratch directory.
    """
    from ..config import data_home

    return data_home() / ACKS_FILENAME


def is_valid_ack_key(key: Any) -> bool:
    """Whether ``key`` is an acceptable ack key: ``{kind}:{ref}``, <= 256 chars."""
    return (isinstance(key, str) and 0 < len(key) <= MAX_KEY
            and _KEY_RE.match(key) is not None)


class AttentionAcks:
    """The acknowledgements document: read, ack, unack, all atomically."""

    def __init__(self, path: Optional[Path | str] = None) -> None:
        self.path = Path(path).expanduser() if path is not None else _default_path()

    # -- persistence --------------------------------------------------------

    def _read(self) -> Dict[str, Dict[str, str]]:
        """Every recorded acknowledgement; missing or corrupt reads as empty."""
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning(
                "attention acknowledgements unreadable; treating as empty",
                extra_fields={"path": str(self.path), "error": str(exc)[:200]})
            return {}
        if not isinstance(raw, dict):
            log.warning(
                "attention acknowledgements are not a JSON object; treating as empty",
                extra_fields={"path": str(self.path)})
            return {}
        cleaned: Dict[str, Dict[str, str]] = {}
        for key, entry in raw.items():
            if not isinstance(entry, dict):
                continue
            cleaned[str(key)] = {
                "at": str(entry.get("at") or ""),
                "note": str(entry.get("note") or "")[:MAX_NOTE],
            }
        return cleaned

    def _write(self, data: Dict[str, Dict[str, str]]) -> None:
        """Write the whole document atomically, mode 0600, like sibling stores."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".attention-acks-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    # -- the small API ------------------------------------------------------

    def entries(self) -> Dict[str, Dict[str, str]]:
        """A copy of every acknowledgement, keyed by ack key."""
        with _LOCK:
            return self._read()

    def is_acknowledged(self, key: str) -> bool:
        with _LOCK:
            return str(key) in self._read()

    def ack(self, key: str, note: str = "") -> str:
        """Record one acknowledgement and return its ISO-8601 timestamp.

        Idempotent: acknowledging an already-acknowledged key is not an error.
        The original ``at`` is kept (the first time a person saw it is the
        useful fact); a non-empty ``note`` replaces an earlier one, so a
        person who adds a reason later does not have to unack first.
        """
        key = str(key)
        note = str(note or "")[:MAX_NOTE]
        with _LOCK:
            data = self._read()
            existing = data.get(key)
            if existing is None:
                at = datetime.now(timezone.utc).isoformat()
                data[key] = {"at": at, "note": note}
            else:
                at = existing["at"] or datetime.now(timezone.utc).isoformat()
                if note:
                    existing["note"] = note
                existing["at"] = at
                data[key] = existing
            self._write(data)
            return at

    def unack(self, key: str) -> bool:
        """Remove one acknowledgement; ``True`` when one was actually removed."""
        key = str(key)
        with _LOCK:
            data = self._read()
            removed = data.pop(key, None) is not None
            if removed:
                self._write(data)
            return removed
