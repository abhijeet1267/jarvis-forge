"""Independent Mission Verifier Agent (Stage 4 — JARVIS Autonomous Missions).

Audits a mission *after* execution without trusting any step's self-reported
success message. Checks:
  1. Step ledger integrity (failed, timed-out, refused, or stranded pending steps).
  2. Acceptance condition verdicts and evidence citations.
  3. Optional git worktree cleanliness against the mission's declared scope.

Produces a structured, read-only ``VerifierReport`` that separates "all steps
ran" from "independently verified".
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .missions import ConditionStatus, Mission, MissionState


@dataclass
class VerifierReport:
    """Structured outcome of an independent post-execution mission audit."""

    mission_id: str
    mission_state: str
    passed: bool
    verdict: str  # "verified" | "partial" | "failed" | "unknown"
    checked_steps: int = 0
    done_steps: List[str] = field(default_factory=list)
    failed_steps: List[str] = field(default_factory=list)
    pending_steps: List[str] = field(default_factory=list)
    skipped_steps: List[str] = field(default_factory=list)
    verified_conditions: List[str] = field(default_factory=list)
    unverified_conditions: List[str] = field(default_factory=list)
    evidence_ids: List[str] = field(default_factory=list)
    repo_dirty_files: List[str] = field(default_factory=list)
    anomalies: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "mission_state": self.mission_state,
            "passed": self.passed,
            "verdict": self.verdict,
            "checked_steps": self.checked_steps,
            "done_steps": list(self.done_steps),
            "failed_steps": list(self.failed_steps),
            "pending_steps": list(self.pending_steps),
            "skipped_steps": list(self.skipped_steps),
            "verified_conditions": list(self.verified_conditions),
            "unverified_conditions": list(self.unverified_conditions),
            "evidence_ids": list(self.evidence_ids),
            "repo_dirty_files": list(self.repo_dirty_files),
            "anomalies": list(self.anomalies),
        }


def _default_probe_git_status(repo_path: str) -> List[str]:
    if not repo_path or not os.path.isdir(repo_path):
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", repo_path, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return []
        files: List[str] = []
        for line in (proc.stdout or "").splitlines():
            if len(line) >= 4:
                files.append(line[3:].strip())
        return files
    except (OSError, subprocess.SubprocessError):
        return []


class MissionVerifierAgent:
    """Independent post-execution auditor for autonomous multi-agent missions."""

    def __init__(
        self,
        *,
        probe_git_status: Optional[Callable[[str], List[str]]] = None,
    ) -> None:
        self._probe_git_status = probe_git_status or _default_probe_git_status

    def audit(
        self,
        mission: Mission,
        *,
        repo_path: str = "",
        require_evidence: bool = False,
    ) -> VerifierReport:
        """Audit one mission's steps, conditions, evidence, and optional git tree."""
        done: List[str] = []
        failed: List[str] = []
        pending: List[str] = []
        skipped: List[str] = []
        anomalies: List[str] = []

        for step in mission.steps:
            status = str(getattr(step, "status", "") or "")
            detail = str(getattr(step, "detail", "") or "")
            if status == "done":
                done.append(step.step_id)
            elif status == "failed":
                failed.append(step.step_id)
                anomalies.append(f"step {step.step_id} failed: {detail[:140]}")
            elif status == "skipped":
                skipped.append(step.step_id)
            else:
                pending.append(step.step_id)
                if mission.is_terminal:
                    anomalies.append(
                        f"step {step.step_id} is still {status or 'pending'} on terminal mission"
                    )

        verified_conds: List[str] = []
        unverified_conds: List[str] = []
        evidence_ids: List[str] = []

        if not mission.conditions:
            anomalies.append("mission has no acceptance conditions to verify")

        for cond in mission.conditions:
            c_status = str(getattr(cond, "status", "") or "")
            c_ev = list(getattr(cond, "evidence", None) or [])
            for ev in c_ev:
                if ev and ev not in evidence_ids:
                    evidence_ids.append(ev)

            if c_status == ConditionStatus.VERIFIED.value:
                if require_evidence and not c_ev:
                    unverified_conds.append(cond.condition_id)
                    anomalies.append(
                        f"condition {cond.condition_id} marked verified without cited evidence"
                    )
                else:
                    verified_conds.append(cond.condition_id)
            else:
                unverified_conds.append(cond.condition_id)
                if c_status == ConditionStatus.FAILED.value:
                    anomalies.append(
                        f"condition {cond.condition_id} failed verification: {cond.observation[:140]}"
                    )

        dirty_files: List[str] = []
        if repo_path:
            dirty_files = list(self._probe_git_status(repo_path) or [])
            if dirty_files:
                anomalies.append(
                    f"repository {repo_path} has {len(dirty_files)} uncommitted change(s)"
                )

        # Compute independent verdict (strictly never optimistic).
        if failed or any(
            str(getattr(c, "status", "")) == ConditionStatus.FAILED.value
            for c in mission.conditions
        ):
            verdict = "failed"
        elif (
            mission.conditions
            and not unverified_conds
            and not pending
            and not dirty_files
            and MissionState(mission.state) is MissionState.COMPLETED
        ):
            verdict = "verified"
        elif verified_conds:
            verdict = "partial"
        else:
            verdict = "unknown"

        passed = verdict == "verified" and not anomalies

        return VerifierReport(
            mission_id=mission.mission_id,
            mission_state=str(mission.state),
            passed=passed,
            verdict=verdict,
            checked_steps=len(mission.steps),
            done_steps=done,
            failed_steps=failed,
            pending_steps=pending,
            skipped_steps=skipped,
            verified_conditions=verified_conds,
            unverified_conditions=unverified_conds,
            evidence_ids=evidence_ids,
            repo_dirty_files=dirty_files,
            anomalies=anomalies,
        )
