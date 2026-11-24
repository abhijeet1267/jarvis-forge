"""Server-owned coding proposals: the only thing Apply will trust.

A digest computed by the client is not authorisation. Measured on V28.5: a client
posted its own `old`/`new`, computed the matching digest itself, and the patch was
written -- HTTP 200, file changed. The digest proved the client could do
arithmetic, nothing else. Nothing in that flow knew whether a person had seen the
change.

So the patch lives here instead. `propose` writes the content the server produced,
under an id only the server issues; `approve` records a decision against that id;
`apply` reads the stored content back and never accepts a patch from the wire. A
caller who could not have made the proposal cannot apply it, because there is no
row to apply.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ..db.database import get_db
from ..logging_setup import get_logger

log = get_logger("coding.proposals")

#: How long an unreviewed proposal stays applicable. Long enough for a person to
#: read a diff, short enough that a forgotten review does not linger.
DEFAULT_TTL_MINUTES = 60

CREATED = "awaiting_review"
APPROVED = "approved"
REJECTED = "rejected"
EXPIRED = "expired"
APPLIED = "applied"
INVALIDATED = "invalidated"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.isoformat()


def _new_proposal_id() -> str:
    """An id a caller cannot guess, because guessing one is the attack.

    A predictable counter would let a caller apply somebody else's reviewed
    proposal by incrementing a number. 128 bits of randomness makes that a search
    of the whole space.
    """
    return "PROP-" + secrets.token_hex(16)


def content_digest(workspace_id: str, target_path: str, old: str, new: str) -> str:
    """The server's own digest over canonical proposal content.

    Kept as a function so `propose` and `apply` compute it the same way, and so a
    reviewer can be shown the value that will be compared. It is recorded for
    audit and for binding an approval to exactly one change -- it is *not* treated
    as proof that a review happened. The row is that proof.
    """
    h = hashlib.sha256()
    for part in (workspace_id, target_path, old, new):
        data = str(part).encode("utf-8")
        h.update(str(len(data)).encode("ascii") + b":" + data)
    return "sha256:" + h.hexdigest()


def source_hash(text: str) -> str:
    """The hash of a file's content at proposal time."""
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Proposal:
    proposal_id: str
    workspace_id: str
    target_path: str
    old_text: str
    new_text: str
    diff_text: str
    proposal_digest: str
    expected_source_hash: str
    requester: str
    session_id: str
    #: The authenticated identity the backend verified when the proposal was
    #: raised -- `auth_scope`, derived from the credential, never from a body
    #: field. This is what the self-approval rule compares; `requester` cannot
    #: be used because the caller supplies it, so two caller-supplied strings
    #: would agree whenever the same caller sent both.
    requester_scope: str
    #: Which surface raised it (`phone`, `dashboard`, ...), recorded from the
    #: authenticated session so the self-approval rule can ask "was this raised
    #: on a handset" without re-deriving it from a token that is gone by then.
    requester_surface: str
    status: str
    created_at: str
    expires_at: str
    decision: str
    decided_at: str
    decided_by: str
    approved_digest: str
    applied_at: str
    result_hash: str
    backup_path: str
    note: str

    def public(self) -> Dict[str, Any]:
        """What a client may see. The patch is included: it is the thing reviewed."""
        return {
            "proposal_id": self.proposal_id,
            "workspace_id": self.workspace_id,
            "path": self.target_path,
            "old": self.old_text,
            "new": self.new_text,
            "diff": self.diff_text,
            "proposal_digest": self.proposal_digest,
            "expected_source_hash": self.expected_source_hash,
            "status": self.status,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "decision": self.decision,
            "decided_at": self.decided_at,
            "applied_at": self.applied_at,
            "result_hash": self.result_hash,
            "backup": self.backup_path,
            "note": self.note,
        }


def _column(row: Any, name: str, default: Any = "") -> Any:
    """One column from a row, or `default` when the row predates it.

    `sqlite3.Row` raises on a missing key rather than returning None, and a
    proposal written before a column existed must still load -- a migration
    that only affects new rows cannot be allowed to break reading old ones.
    """
    try:
        value = row[name]
    except (IndexError, KeyError):
        return default
    return default if value is None else value

def _row_to_proposal(row: Any) -> Proposal:
    return Proposal(
        proposal_id=row["proposal_id"],
        workspace_id=row["workspace_id"],
        target_path=row["target_path"],
        old_text=row["old_text"],
        new_text=row["new_text"],
        diff_text=row["diff_text"],
        proposal_digest=row["proposal_digest"],
        expected_source_hash=row["expected_source_hash"],
        requester=row["requester"],
        session_id=row["session_id"],
        requester_scope=_column(row, "requester_scope"),
        requester_surface=_column(row, "requester_surface"),
        status=row["status"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        decision=row["decision"],
        decided_at=row["decided_at"],
        decided_by=row["decided_by"],
        approved_digest=row["approved_digest"],
        applied_at=row["applied_at"],
        result_hash=row["result_hash"],
        backup_path=row["backup_path"],
        note=row["note"],
    )


def create(*, workspace_id: str, target_path: str, old: str, new: str, diff: str = "",
           requester: str = "", session_id: str = "", requester_scope: str = "",
           requester_surface: str = "",
           expected_source_hash: str = "",
           ttl_minutes: int = DEFAULT_TTL_MINUTES) -> Proposal:
    """Record a proposal the server just produced. The patch is fixed here."""
    now = _now()
    proposal = Proposal(
        proposal_id=_new_proposal_id(),
        workspace_id=str(workspace_id),
        target_path=str(target_path),
        old_text=old,
        new_text=new,
        diff_text=diff,
        proposal_digest=content_digest(workspace_id, target_path, old, new),
        # `expected_source_hash` is the hash of the WHOLE target file at proposal
        # time, and only the caller knows it -- it has the workspace open. Hashing
        # `old` here would hash the fragment being replaced, which never matches the
        # file and would refuse every legitimate apply. When the caller supplies
        # nothing, the field stays empty and the apply route skips the staleness
        # check rather than silently comparing against the wrong thing.
        expected_source_hash=expected_source_hash,
        requester=requester,
        session_id=session_id,
        requester_scope=str(requester_scope or ""),
        requester_surface=str(requester_surface or ""),
        status=CREATED,
        created_at=_iso(now),
        expires_at=_iso(now + timedelta(minutes=max(1, int(ttl_minutes)))),
        decision="", decided_at="", decided_by="", approved_digest="",
        applied_at="", result_hash="", backup_path="", note="",
    )
    get_db().execute(
        """INSERT INTO coding_proposals (
               proposal_id, workspace_id, target_path, old_text, new_text, diff_text,
               proposal_digest, expected_source_hash, requester, session_id,
               requester_scope, requester_surface, status, created_at, expires_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (proposal.proposal_id, proposal.workspace_id, proposal.target_path,
         proposal.old_text, proposal.new_text, proposal.diff_text,
         proposal.proposal_digest, proposal.expected_source_hash, proposal.requester,
         proposal.session_id, proposal.requester_scope, proposal.requester_surface,
         proposal.status, proposal.created_at, proposal.expires_at),
    )
    return proposal


def get(proposal_id: str) -> Optional[Proposal]:
    rows = get_db().query(
        "SELECT * FROM coding_proposals WHERE proposal_id = ?", (str(proposal_id),))
    return _row_to_proposal(rows[0]) if rows else None


def list_for_workspace(workspace_id: str, limit: int = 50) -> List[Proposal]:
    rows = get_db().query(
        """SELECT * FROM coding_proposals WHERE workspace_id = ?
           ORDER BY created_at DESC LIMIT ?""",
        (str(workspace_id), max(1, min(500, int(limit)))),
    )
    return [_row_to_proposal(r) for r in rows]


def is_expired(proposal: Proposal, now: Optional[datetime] = None) -> bool:
    if not proposal.expires_at:
        return False
    try:
        expires = datetime.fromisoformat(proposal.expires_at)
    except ValueError:
        return False
    return (now or _now()) > expires


def decide(proposal_id: str, *, approve: bool, decided_by: str = "") -> Optional[Proposal]:
    """Record a reviewer's decision against this exact proposal.

    The approved digest is copied from the row, so an approval names the content
    it approved. Only an `awaiting_review` proposal can be decided: a rejected or
    expired one cannot be quietly revived by approving it later.
    """
    proposal = get(proposal_id)
    if proposal is None:
        return None
    if proposal.status != CREATED:
        return proposal
    now = _now()
    status = APPROVED if approve else REJECTED
    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            """UPDATE coding_proposals
                  SET status = ?, decision = ?, decided_at = ?, decided_by = ?,
                      approved_digest = ?
                WHERE proposal_id = ? AND status = ?""",
            (status, "approved" if approve else "rejected", _iso(now), decided_by,
             proposal.proposal_digest if approve else "", str(proposal_id), CREATED),
        )
        db._conn.commit()
    return get(proposal_id)


def mark_applied(proposal_id: str, *, result_hash: str, backup: str = "") -> Optional[Proposal]:
    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            """UPDATE coding_proposals
                  SET status = ?, applied_at = ?, result_hash = ?, backup_path = ?
                WHERE proposal_id = ?""",
            (APPLIED, _iso(_now()), result_hash, backup, str(proposal_id)),
        )
        db._conn.commit()
    return get(proposal_id)


def mark_failed(proposal_id: str, note: str) -> Optional[Proposal]:
    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            "UPDATE coding_proposals SET status = ?, note = ? WHERE proposal_id = ?",
            (INVALIDATED, str(note)[:400], str(proposal_id)),
        )
        db._conn.commit()
    return get(proposal_id)