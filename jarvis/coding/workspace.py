"""Controlled workspaces (v1.1).

The plan says the Coding Agent works *inside controlled project workspaces*, and
separately that it must never modify protected paths or delete the repository.
Both come down to one primitive: a boundary that every path is checked against
before anything reads or writes.

:class:`Workspace` is that boundary. It refuses:

* any path that escapes the root (``..`` traversal, symlinks pointing outside)
* any protected path (via the single source of truth in ``security.paths``)
* writes outside the root, always

Everything else in the coding package goes through :meth:`Workspace.contain`, so
there is no code path that touches a file outside the workspace.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from ..core.models import new_id
from ..logging_setup import get_logger
from ..security.paths import protection_reason, resolve_path

log = get_logger("coding.workspace")

#: Directories never descended into when walking a workspace.
SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", "dist", "build", ".idea", ".vscode", "site-packages",
}

#: Extensions treated as source, with the language they imply.
SOURCE_EXTENSIONS = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".rb": "ruby",
    ".sh": "shell",
    ".md": "markdown",
    ".toml": "toml",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
}

#: Filename patterns that indicate tests.
TEST_PATTERNS = ("test_", "_test.", "tests/", "/tests", ".test.", "spec_", "_spec.")


@dataclass
class Workspace:
    """A directory the Coding Agent is allowed to work in."""

    workspace_id: str
    root: Path
    name: str = ""
    created_at: str = ""

    @property
    def display(self) -> str:
        return self.name or self.root.name or str(self.root)

    # -- boundary ------------------------------------------------------------
    def contain(self, value: str) -> Optional[Path]:
        """Resolve a path and require it to sit inside the workspace.

        Returns ``None`` when the path escapes, is protected, or cannot be
        resolved. Callers must treat ``None`` as a refusal, not fall back.
        """
        if not value:
            return None

        # A relative path is relative to the workspace, not the process cwd --
        # otherwise "pkg/core.py" would resolve somewhere unrelated.
        candidate_path = Path(str(value).strip())
        if not candidate_path.is_absolute():
            candidate_path = self.root / candidate_path

        resolved = resolve_path(str(candidate_path))
        if not resolved:
            return None

        candidate = Path(resolved).resolve()

        # The root itself is allowed; anything else must be strictly inside.
        root = self.root.resolve()
        if candidate != root and root not in candidate.parents:
            log.info(
                "path outside workspace refused",
                extra_fields={"workspace": self.display, "path": str(value)},
            )
            return None

        reason = protection_reason(str(candidate))
        if reason:
            log.info("protected path refused", extra_fields={"path": str(candidate)})
            return None

        return candidate

    def relative(self, path: Path) -> str:
        """A display path relative to the root, when possible."""
        try:
            return str(path.relative_to(self.root.resolve()))
        except ValueError:
            return str(path)


def _canonical_key(root: Path) -> str:
    """A stable identity for a workspace directory across re-opens and restarts.

    Two opens of the same folder (different ``workspace_id``) must collapse to
    one persisted entry. ``resolve()`` folds symlinks and ``casefold`` folds the
    case-insensitive macOS filesystem, so ``/Foo`` and ``/foo`` are one project.
    """
    try:
        return str(root.resolve()).casefold()
    except OSError:
        return str(root).casefold()


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _db():
    """The profile database, imported lazily so opening a workspace does not
    force a DB connection (and so tests that never touch persistence stay cheap).
    """
    from ..db.database import get_db

    return get_db()


def _save(workspace: "Workspace") -> None:
    """Persist (or update) one workspace row. Best-effort: a persistence failure
    must not stop the workspace from being usable in this process."""
    try:
        _db().execute(
            """INSERT INTO saved_workspaces
                   (workspace_id, root, name, canonical_key, available, last_opened, created_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(canonical_key) DO UPDATE SET
                   workspace_id = excluded.workspace_id,
                   root = excluded.root,
                   name = excluded.name,
                   available = 1,
                   last_opened = excluded.last_opened""",
            (workspace.workspace_id, str(workspace.root), workspace.name,
             _canonical_key(workspace.root), 1, _now_iso(),
             workspace.created_at or _now_iso()),
        )
    except Exception as exc:  # never let persistence break opening a project
        log.warning("workspace save failed", extra_fields={"error": str(exc)})


def _delete(workspace_id: str) -> None:
    try:
        _db().execute("DELETE FROM saved_workspaces WHERE workspace_id = ?", (str(workspace_id),))
    except Exception as exc:
        log.warning("workspace delete failed", extra_fields={"error": str(exc)})


def _load_saved() -> List["Workspace"]:
    """Rebuild the registry from persistence at startup.

    A directory that no longer exists is KEPT and marked unavailable rather than
    silently dropped or recreated -- losing the user's project reference is the
    bug this closes, and inventing the folder would be worse. ``available`` is
    refreshed on every load so a folder that came back becomes usable again.
    """
    try:
        rows = _db().query("SELECT * FROM saved_workspaces ORDER BY last_opened DESC")
    except Exception as exc:
        log.warning("workspace load failed", extra_fields={"error": str(exc)})
        return []

    restored: List["Workspace"] = []
    for row in rows:
        root = Path(row["root"])
        available = root.is_dir()
        if not available:
            try:
                _db().execute(
                    "UPDATE saved_workspaces SET available = 0 WHERE workspace_id = ?",
                    (row["workspace_id"],))
            except Exception:
                pass
        restored.append(
            Workspace(
                workspace_id=row["workspace_id"],
                root=root,
                name=row["name"] or root.name,
                created_at=row["created_at"] or "",
            )
        )
    return restored


class WorkspaceRegistry:
    """The workspaces JARVIS currently has open.

    Backed by the profile database: opening saves a row, closing removes it, and
    a new process restores the previous list on construction. The in-memory dict
    stays the source of truth for this process; persistence is a mirror so a
    restart does not lose the user's projects.
    """

    def __init__(self, load: bool = True) -> None:
        self._workspaces: Dict[str, Workspace] = {}
        if load:
            for ws in _load_saved():
                self._workspaces[ws.workspace_id] = ws

    def open(self, path: str, name: str = "") -> Optional[Workspace]:
        """Open a workspace, or None if the path is not usable."""
        resolved = resolve_path(str(path or "").strip())
        if not resolved:
            return None

        root = Path(resolved).resolve()
        if not root.is_dir():
            return None

        reason = protection_reason(str(root))
        if reason:
            return None

        # Re-opening the same folder returns the existing workspace rather than
        # minting a second id for the same directory (one project, one entry).
        key = _canonical_key(root)
        for existing in self._workspaces.values():
            if _canonical_key(existing.root) == key:
                if name:
                    existing.name = name
                _save(existing)
                return existing

        workspace = Workspace(
            workspace_id=new_id("WS"),
            root=root,
            name=name or root.name,
            created_at=_now_iso(),
        )
        self._workspaces[workspace.workspace_id] = workspace
        _save(workspace)
        log.info("workspace opened", extra_fields={"id": workspace.workspace_id, "root": str(root)})
        return workspace

    def get(self, workspace_id: str) -> Optional[Workspace]:
        return self._workspaces.get(workspace_id)

    def all(self) -> List[Workspace]:
        return list(self._workspaces.values())

    def close(self, workspace_id: str) -> bool:
        existed = self._workspaces.pop(workspace_id, None) is not None
        if existed:
            _delete(workspace_id)
        return existed

    def resolve(self, ref: str) -> Optional[Workspace]:
        """Find a workspace by id or by name."""
        workspace = self.get(ref)
        if workspace is not None:
            return workspace
        needle = (ref or "").strip().lower()
        for candidate in self._workspaces.values():
            if candidate.display.lower() == needle:
                return candidate
        return None


_registry: Optional[WorkspaceRegistry] = None


def get_workspace_registry() -> WorkspaceRegistry:
    """The process-wide workspace registry.

    A shared instance, so a workspace opened in one tool is visible to the rest.
    """
    global _registry
    if _registry is None:
        _registry = WorkspaceRegistry()
    return _registry


def is_source_file(path: Path) -> bool:
    return path.suffix.lower() in SOURCE_EXTENSIONS


def language_of(path: Path) -> str:
    return SOURCE_EXTENSIONS.get(path.suffix.lower(), "unknown")


def looks_like_test(path: Path) -> bool:
    text = str(path).lower()
    return any(pattern in text for pattern in TEST_PATTERNS)


def walk_source(root: Path, limit: int = 2000) -> List[Path]:
    """Collect source files under a root, skipping noise directories."""
    found: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for filename in filenames:
            path = Path(dirpath) / filename
            if is_source_file(path):
                found.append(path)
                if len(found) >= limit:
                    return found
    return found
