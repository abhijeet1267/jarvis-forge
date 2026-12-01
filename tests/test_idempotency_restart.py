"""The idempotency record must survive a real process restart.

The campaign asks for a restart test and the existing suite re-opens the store
in one process, which does not prove the record is on disk. This runs the claim
in two separate interpreter processes against the same database file: the first
must report ``new`` and the second ``existing``. A file-backed store that lost
its rows on close would report ``new`` twice, which is exactly the double
execution the store exists to prevent.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_CODE = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {root!r})
    from jarvis.db.database import Database
    from jarvis.core.idempotency import IdempotencyStore

    store = IdempotencyStore(Database({db!r}))
    print(store.claim("scope-A", "K1", "fp-1").status)
    """
)


def _claim_in_a_fresh_process(db_path: str) -> str:
    code = _CODE.format(root=str(REPO_ROOT), db=db_path)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, cwd=str(REPO_ROOT), timeout=120)
    assert out.returncode == 0, f"the claim process failed: {out.stderr[:400]}"
    return out.stdout.strip()


def test_a_key_claimed_before_a_restart_is_existing_after_it(tmp_path):
    db = str(tmp_path / "restart.db")
    assert _claim_in_a_fresh_process(db) == "new", (
        "the first claim in a fresh database was not new")
    assert _claim_in_a_fresh_process(db) == "existing", (
        "the record did not survive the process restart -- a second process "
        "would execute the same command again")


def test_a_different_scope_after_a_restart_is_still_new(tmp_path):
    """Scope isolation must also survive: a restart must not merge scopes."""
    db = str(tmp_path / "scopes.db")
    assert _claim_in_a_fresh_process(db) == "new"

    code = textwrap.dedent(
        f"""
        import sys
        sys.path.insert(0, {str(REPO_ROOT)!r})
        from jarvis.db.database import Database
        from jarvis.core.idempotency import IdempotencyStore

        store = IdempotencyStore(Database({db!r}))
        print(store.claim("scope-B", "K1", "fp-1").status)
        """
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, cwd=str(REPO_ROOT), timeout=120)
    assert out.returncode == 0, out.stderr[:400]
    assert out.stdout.strip() == "new", (
        "another scope's key was suppressed after a restart")
