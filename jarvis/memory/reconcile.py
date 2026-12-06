"""OS-Telemetry Mission Memory Reconciliation (Stage 5 — IB 3.0 Wedge #2).

Stored memories (especially mission outcomes, project notes, and workspace
facts) go stale when the real machine changes outside Vantage — a file is
deleted or moved, or a git repository switches branches. Rather than letting
live recall serve outdated beliefs as truth, this reconciler compares active
memories against live OS telemetry and supersedes contradicted rows with a
verified ``SOURCE_OBSERVED_TOOL_RESULT`` record.

History is never overwritten in place: ``MemoryStore.supersede()`` keeps the
original row with ``status='superseded'`` so ``transparency()`` can always
answer "what did Vantage believe before, and what live check replaced it?".
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from ..core.models import MemoryScope, MemoryType, utcnow
from .store import (
    MemoryRecord,
    MemoryStore,
    SOURCE_OBSERVED_TOOL_RESULT,
)

# Match absolute POSIX paths (e.g. /Users/..., /tmp/..., /var/...) that look
# like concrete local files rather than URLs.
_ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9:/])(/(?:Users|tmp|var|private|opt|Applications|Volumes)/[^\s\"'`,;)\]}]+)"
)

# Verbs/nouns indicating the memory claims the file exists or was created.
_EXISTENCE_CLAIM_RE = re.compile(
    r"\b(created|wrote|written|saved|exists|present|generated|exported|output|stored|located|file)\b",
    re.IGNORECASE,
)

# Words indicating the memory already knows the file is gone (not a contradiction).
_ABSENCE_CLAIM_RE = re.compile(
    r"\b(deleted|removed|missing|absent|does not exist|no longer exists|cleaned up)\b",
    re.IGNORECASE,
)

# Git branch claims such as "on branch feature/foo" or "branch: main".
_GIT_BRANCH_RE = re.compile(
    r"\b(?:on\s+branch|branch\s*[:=])\s*[`'\"]?([A-Za-z0-9._/-]{1,80})[`'\"]?",
    re.IGNORECASE,
)


@dataclass
class ContradictionFinding:
    """One detected mismatch between a stored memory and live OS telemetry."""

    memory_id: str
    claim_kind: str  # "file_exists" | "git_branch"
    target: str
    expected: str
    observed: str
    detail: str
    superseded_by: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "claim_kind": self.claim_kind,
            "target": self.target,
            "expected": self.expected,
            "observed": self.observed,
            "detail": self.detail,
            "superseded_by": self.superseded_by,
        }


@dataclass
class ReconciliationReport:
    """Summary of one OS-telemetry reconciliation pass."""

    checked: int = 0
    contradictions: List[ContradictionFinding] = field(default_factory=list)
    superseded_count: int = 0
    expired_pruned: int = 0
    applied: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "checked": self.checked,
            "contradiction_count": len(self.contradictions),
            "superseded_count": self.superseded_count,
            "expired_pruned": self.expired_pruned,
            "applied": self.applied,
            "contradictions": [c.as_dict() for c in self.contradictions],
        }


def _default_probe_file(path: str) -> bool:
    try:
        return Path(path).exists()
    except OSError:
        return False


def _default_probe_git_branch(repo_path: str) -> Optional[str]:
    if not repo_path or not os.path.isdir(repo_path):
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", repo_path, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return None
        branch = (proc.stdout or "").strip()
        return branch or None
    except (OSError, subprocess.SubprocessError):
        return None


class MemoryReconciler:
    """Reconcile active memories against live OS filesystem & git telemetry."""

    def __init__(
        self,
        store: Optional[MemoryStore] = None,
        *,
        probe_file: Optional[Callable[[str], bool]] = None,
        probe_git_branch: Optional[Callable[[str], Optional[str]]] = None,
    ) -> None:
        self.store = store or MemoryStore()
        self._probe_file = probe_file or _default_probe_file
        self._probe_git_branch = probe_git_branch or _default_probe_git_branch

    def _inspect_record(
        self,
        record: MemoryRecord,
        *,
        repo_path: str = "",
        file_cache: Optional[Dict[str, bool]] = None,
        get_live_branch: Optional[Callable[[], Optional[str]]] = None,
    ) -> Optional[ContradictionFinding]:
        text = record.content or ""
        if not text:
            return None
        # Never recursively reconcile a reconciliation record.
        if "os_telemetry" in (record.tags or []) and "reconciled" in (record.tags or []):
            return None

        # 1. Local file-existence claims
        if _EXISTENCE_CLAIM_RE.search(text) and not _ABSENCE_CLAIM_RE.search(text):
            for match in _ABS_PATH_RE.finditer(text):
                raw_path = match.group(1).rstrip(".,;:")
                if not raw_path:
                    continue
                if file_cache is not None and raw_path in file_cache:
                    exists = file_cache[raw_path]
                else:
                    exists = bool(self._probe_file(raw_path))
                    if file_cache is not None:
                        file_cache[raw_path] = exists
                if not exists:
                    return ContradictionFinding(
                        memory_id=record.id,
                        claim_kind="file_exists",
                        target=raw_path,
                        expected="exists",
                        observed="missing",
                        detail=(
                            f"OS telemetry observed {raw_path} is no longer present "
                            f"(contradicts memory {record.id})."
                        ),
                    )

        # 2. Git branch claims (when a repo_path is supplied)
        if repo_path:
            branch_match = _GIT_BRANCH_RE.search(text)
            if branch_match:
                claimed_branch = branch_match.group(1).strip().rstrip(".,;:")
                live_branch = (
                    get_live_branch()
                    if get_live_branch is not None
                    else self._probe_git_branch(repo_path)
                )
                if live_branch and claimed_branch and live_branch != claimed_branch:
                    return ContradictionFinding(
                        memory_id=record.id,
                        claim_kind="git_branch",
                        target=repo_path,
                        expected=claimed_branch,
                        observed=live_branch,
                        detail=(
                            f"OS telemetry observed git branch {live_branch!r} in {repo_path} "
                            f"(memory {record.id} claimed {claimed_branch!r})."
                        ),
                    )

        return None

    def reconcile(
        self,
        *,
        limit: int = 200,
        repo_path: str = "",
        apply: bool = True,
        prune_expired: bool = True,
        scopes: Optional[Sequence[MemoryScope]] = None,
    ) -> ReconciliationReport:
        """Scan active memories, detect OS-telemetry contradictions, and supersede stale rows."""
        report = ReconciliationReport(applied=apply)
        if apply and prune_expired:
            report.expired_pruned = self.store.prune_expired()

        records = self.store.all(limit=max(1, min(int(limit), 1000)))
        allowed_scopes = set(scopes) if scopes else None

        # Memoize OS probes within a single pass so repeated paths or branch
        # claims do not spawn redundant git subprocesses or duplicate stat calls.
        file_cache: Dict[str, bool] = {}
        branch_probed = False
        cached_branch: Optional[str] = None

        def _get_live_branch() -> Optional[str]:
            nonlocal branch_probed, cached_branch
            if not branch_probed:
                cached_branch = self._probe_git_branch(repo_path)
                branch_probed = True
            return cached_branch

        for record in records:
            if allowed_scopes is not None and record.scope not in allowed_scopes:
                continue
            report.checked += 1
            finding = self._inspect_record(
                record,
                repo_path=repo_path,
                file_cache=file_cache,
                get_live_branch=_get_live_branch,
            )
            if finding is None:
                continue
            if apply:
                new_tags = list(dict.fromkeys([*(record.tags or []), "reconciled", "os_telemetry"]))
                replacement = self.store.remember(
                    finding.detail,
                    scope=MemoryScope.TELEMETRY,
                    source="os_telemetry",
                    project_id=record.project_id,
                    privacy=record.privacy_level,
                    confidence=1.0,
                    tags=new_tags,
                    memory_type=MemoryType.FACT,
                    importance=record.importance,
                    category=record.category or "episodic",
                    source_type=SOURCE_OBSERVED_TOOL_RESULT,
                    supersedes_id=record.id,
                    last_verified_at=utcnow(),
                    apply_default_ttl=True,
                )
                if self.store.supersede(record.id, replacement.id):
                    finding.superseded_by = replacement.id
                    report.superseded_count += 1
            report.contradictions.append(finding)

        return report


def reconcile_memories(
    *,
    store: Optional[MemoryStore] = None,
    limit: int = 200,
    repo_path: str = "",
    apply: bool = True,
    prune_expired: bool = True,
) -> Dict[str, Any]:
    """Convenience entry point returning a JSON-serializable reconciliation report."""
    return MemoryReconciler(store=store).reconcile(
        limit=limit,
        repo_path=repo_path,
        apply=apply,
        prune_expired=prune_expired,
    ).as_dict()
