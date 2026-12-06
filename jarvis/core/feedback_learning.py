"""Explicit user feedback learning store & preference exporter (Milestone M4).

Captures ONLY explicit user ratings and corrections (``positive``, ``negative``,
``correction``) — never covert or inferred telemetry — and computes bounded,
transparent routing adjustments and anonymized JSONL preference pairs for
prompt/schema tuning.

Safety invariants:
* Never modifies policy gates, confirmation requirements, or risk levels.
* Adjustments are strictly bounded to ``[-0.15, +0.08]`` and require a minimum
  sample size (default ``min_samples=3``) so a single noisy rating never thrashes
  model routing.
* Exports write mode ``0600`` files under the caller-specified path.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

VALID_RATINGS = frozenset({"positive", "negative", "correction"})
MIN_ADJUSTMENT = -0.15
MAX_ADJUSTMENT = 0.08


class ExplicitFeedbackStore:
    """SQLite-backed store for explicit user ratings and corrections."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        if db_path is None:
            from ..config import get_settings

            db_path = Path(get_settings().home) / "feedback_learning.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS explicit_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL NOT NULL,
                    rating TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL DEFAULT '',
                    intent TEXT NOT NULL DEFAULT '',
                    tool TEXT NOT NULL DEFAULT '',
                    prompt_summary TEXT NOT NULL DEFAULT '',
                    response_summary TEXT NOT NULL DEFAULT '',
                    correction_text TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_feedback_provider_model "
                "ON explicit_feedback(provider, model, role)"
            )
            conn.commit()
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def record(
        self,
        *,
        rating: str,
        provider: str = "",
        model: str = "",
        role: str = "",
        intent: str = "",
        tool: str = "",
        prompt_summary: str = "",
        response_summary: str = "",
        correction_text: str = "",
        session_id: str = "",
    ) -> Dict[str, Any]:
        norm_rating = str(rating or "").strip().lower()
        if norm_rating not in VALID_RATINGS:
            raise ValueError(
                f"Invalid rating {rating!r}; expected one of: {', '.join(sorted(VALID_RATINGS))}"
            )
        if norm_rating == "correction" and not str(correction_text or "").strip():
            raise ValueError("correction_text is required when rating='correction'.")

        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO explicit_feedback (
                    created_at, rating, provider, model, role, intent, tool,
                    prompt_summary, response_summary, correction_text, session_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    norm_rating,
                    str(provider or "").strip().lower(),
                    str(model or "").strip(),
                    str(role or "").strip().lower(),
                    str(intent or "").strip(),
                    str(tool or "").strip(),
                    str(prompt_summary or "").strip()[:400],
                    str(response_summary or "").strip()[:400],
                    str(correction_text or "").strip()[:800],
                    str(session_id or "").strip()[:120],
                ),
            )
            row_id = int(cur.lastrowid)
            conn.commit()
        return {
            "id": row_id,
            "created_at": now,
            "rating": norm_rating,
            "provider": str(provider or "").strip().lower(),
            "model": str(model or "").strip(),
            "role": str(role or "").strip().lower(),
            "tool": str(tool or "").strip(),
        }

    def summarize(self, *, provider: str = "") -> Dict[str, Any]:
        where = "WHERE provider = ?" if provider else ""
        params = (provider.strip().lower(),) if provider else ()
        with self._connect() as conn:
            totals = conn.execute(
                f"SELECT rating, COUNT(*) AS n FROM explicit_feedback {where} GROUP BY rating",
                params,
            ).fetchall()
            by_model_rows = conn.execute(
                f"""
                SELECT provider, model, role,
                       SUM(CASE WHEN rating = 'positive' THEN 1 ELSE 0 END) AS positive,
                       SUM(CASE WHEN rating = 'negative' THEN 1 ELSE 0 END) AS negative,
                       SUM(CASE WHEN rating = 'correction' THEN 1 ELSE 0 END) AS correction,
                       COUNT(*) AS total
                FROM explicit_feedback {where}
                GROUP BY provider, model, role
                ORDER BY total DESC
                """,
                params,
            ).fetchall()

        counts = {r["rating"]: int(r["n"]) for r in totals}
        models: List[Dict[str, Any]] = []
        for row in by_model_rows:
            total = int(row["total"])
            pos = int(row["positive"])
            neg = int(row["negative"])
            corr = int(row["correction"])
            approval_rate = round(pos / total, 4) if total else 0.0
            models.append(
                {
                    "provider": row["provider"],
                    "model": row["model"],
                    "role": row["role"],
                    "positive": pos,
                    "negative": neg,
                    "correction": corr,
                    "total": total,
                    "approval_rate": approval_rate,
                }
            )
        return {
            "total": sum(counts.values()),
            "by_rating": {
                "positive": counts.get("positive", 0),
                "negative": counts.get("negative", 0),
                "correction": counts.get("correction", 0),
            },
            "by_model": models,
        }

    def routing_adjustments(
        self,
        provider: str,
        *,
        min_samples: int = 3,
    ) -> Dict[str, float]:
        """Return bounded score deltas keyed by ``'role:model'`` for a provider."""
        summary = self.summarize(provider=provider)
        adjustments: Dict[str, float] = {}
        for row in summary["by_model"]:
            total = row["total"]
            if total < min_samples or not row["model"]:
                continue
            # Positive ratings lift slightly; negatives & corrections penalize.
            net = (row["positive"] - (row["negative"] + 1.25 * row["correction"])) / total
            delta = max(MIN_ADJUSTMENT, min(MAX_ADJUSTMENT, round(net * 0.12, 4)))
            key = f"{row['role']}:{row['model']}" if row["role"] else row["model"]
            adjustments[key] = delta
        return adjustments

    def export_preference_pairs(self, destination: Path) -> Dict[str, Any]:
        """Export explicit correction records as JSONL preference pairs."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT created_at, provider, model, role, intent, tool,
                       prompt_summary, response_summary, correction_text
                FROM explicit_feedback
                WHERE rating = 'correction' AND correction_text != ''
                ORDER BY id ASC
                """
            ).fetchall()

        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        lines: List[str] = []
        for r in rows:
            lines.append(
                json.dumps(
                    {
                        "created_at": r["created_at"],
                        "provider": r["provider"],
                        "model": r["model"],
                        "role": r["role"],
                        "intent": r["intent"],
                        "tool": r["tool"],
                        "prompt": r["prompt_summary"],
                        "rejected": r["response_summary"],
                        "chosen": r["correction_text"],
                    },
                    sort_keys=True,
                )
            )
        dest.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass
        return {"ok": True, "path": str(dest), "pairs_exported": len(lines)}


__all__ = [
    "VALID_RATINGS",
    "MIN_ADJUSTMENT",
    "MAX_ADJUSTMENT",
    "ExplicitFeedbackStore",
]
