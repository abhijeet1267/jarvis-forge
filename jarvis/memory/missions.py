"""What a finished mission established, remembered so later work can find it.

Missions recorded what happened in their own tables and left it there. Nothing
wrote the outcome anywhere a later request could reach, so "what did I do about
the billing export" had no answer beyond re-reading the mission list, and a
restart did not change that because there was nothing to lose.

Two rules keep this honest:

* Only the mission's own verified conditions are recorded as fact. A mission
  whose steps ran but whose conditions were never checked is remembered as
  unverified, in those words, and never as if it had been confirmed. Writing a
  confident summary of an unverified outcome is how memory becomes a source of
  invented truth.
* Recording is idempotent per mission. A mission settled, resumed and settled
  again must not accumulate a second memory saying the same thing, so the
  mission id is the memory's tag and existence is checked before writing.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..core.models import MemoryScope, MemoryType

#: Mission states that mean the work is over and worth remembering.
_RECORDABLE = ("completed", "failed", "partially_completed")

def memory_for_mission(mission) -> Optional[Dict[str, Any]]:
    """What a finished mission should be remembered as, or None if it is not done.

    Pure: it reads the mission and returns the text that would be stored. Kept
    separate from the write so the wording can be tested -- and corrected --
    without touching a database.
    """
    state = str(getattr(mission, "state", "") or "")
    if state not in _RECORDABLE:
        return None

    verified: List[str] = []
    failed: List[str] = []
    unchecked: List[str] = []
    for condition in getattr(mission, "conditions", []) or []:
        status = str(getattr(condition, "status", "") or "")
        statement = str(getattr(condition, "statement", "") or "").strip()
        observation = str(getattr(condition, "observation", "") or "").strip()
        if not statement:
            continue
        if status == "verified":
            verified.append(f"{statement}"
                            + (f" ({observation})" if observation else ""))
        elif status == "failed":
            failed.append(f"{statement}"
                          + (f" ({observation})" if observation else ""))
        else:
            unchecked.append(statement)

    if verified and not failed and not unchecked:
        verdict = "verified"
        summary = "Confirmed: " + "; ".join(verified)
    elif failed:
        verdict = "failed"
        summary = ("Attempted and NOT achieved: " + "; ".join(failed)
                   + ("; confirmed: " + "; ".join(verified) if verified else ""))
    elif verified:
        verdict = "partial"
        summary = ("Confirmed: " + "; ".join(verified)
                   + "; not checked: " + "; ".join(unchecked or ["the rest"]))
    else:
        # Steps ran, nothing was independently observed. This is the case that
        # must never be written as fact.
        verdict = "unverified"
        summary = ("Ran, but nothing was independently verified"
                   + (": " + "; ".join(unchecked) if unchecked else ""))

    request = str(getattr(mission, "request", "") or "").strip()
    scope = getattr(mission, "scope", {}) or {}
    project_id = str(scope.get("workspace_id") or "") or None
    project_name = str(scope.get("project") or "")

    prefix = f"[{project_name}] " if project_name else ""
    content = f"{prefix}{request or 'a mission'} -> {summary}"

    return {
        "mission_id": str(getattr(mission, "mission_id", "") or ""),
        "content": content,
        "verdict": verdict,
        # A verified mission is a fact; an unverified one is a record of what
        # was attempted, and its confidence says so rather than the text alone.
        "confidence": 1.0 if verdict == "verified" else 0.5,
        "project_id": project_id,
        "memory_type": MemoryType.PROJECT if project_id else MemoryType.GENERAL,
        "importance": 0.8 if verdict == "verified" else 0.4,
    }

def _find_by_tag(store, tag: str):
    """The memory carrying one exact tag, or None.

    Queried rather than scanned: scanning the newest N memories misses older
    ones once a profile has more than N, which would let the same mission be
    remembered again. The `LIKE` is anchored on the JSON-encoded tag so
    ``mission:MIS-1`` cannot match ``mission:MIS-10``.
    """
    rows = store.db.query(
        "SELECT * FROM memories WHERE tags LIKE ? ORDER BY created_at DESC LIMIT 1",
        (f'%"{tag}"%',))
    if not rows:
        return None
    item = store._row_to_item(rows[0])
    # The LIKE is a candidate filter; membership is decided on the parsed list so
    # a substring of a longer tag is never treated as a match.
    return item if tag in (getattr(item, "tags", None) or []) else None

def remember_mission(mission, store=None) -> Optional[str]:
    """Write a finished mission's outcome to memory. Returns the memory id.

    Idempotent per mission: a mission already remembered is not written twice.
    Returns None when the mission is not finished, or when it was already
    remembered.
    """
    from .store import MemoryStore

    memory = memory_for_mission(mission)
    if memory is None or not memory["mission_id"]:
        return None

    store = store or MemoryStore()
    tag = f"mission:{memory['mission_id']}"
    if _find_by_tag(store, tag) is not None:
        return None

    item = store.remember(
        memory["content"],
        scope=MemoryScope.PROJECT if memory["project_id"] else MemoryScope.SESSION,
        source="mission",
        project_id=memory["project_id"],
        confidence=memory["confidence"],
        tags=[tag, f"verdict:{memory['verdict']}"],
        memory_type=memory["memory_type"],
        importance=memory["importance"],
    )
    return getattr(item, "id", "") or None

def recall_mission_memory(mission_id: str, store=None) -> Optional[Any]:
    """The memory written for one mission, or None."""
    from .store import MemoryStore

    store = store or MemoryStore()
    return _find_by_tag(store, f"mission:{mission_id}")
