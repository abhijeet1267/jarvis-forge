"""Design asset store (v1.2).

Generated artifacts live in JARVIS's own design directory — never an arbitrary
path. That keeps the Design Agent from becoming a route to writing files
anywhere: assets are addressed by id, and delete can only remove something this
store created.

Every asset records how it was made, so a diagram is never presented as if it
came from an external tool when it was generated locally.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.models import new_id, utcnow
from ..db.database import get_db
from ..logging_setup import get_logger

log = get_logger("design.assets")


@dataclass
class DesignAsset:
    """One generated artifact."""

    asset_id: str
    title: str
    kind: str                 # diagram | ui_concept | documentation | presentation
    format: str               # svg | html | markdown
    filename: str
    created_by: str = "local"  # local | <integration name>
    project_id: Optional[str] = None
    #: The mission that produced this artifact, when one did. Empty means the
    #: artifact was made outside a mission, which is a normal state -- not every
    #: piece of work is a mission.
    mission_id: str = ""
    summary: str = ""
    added_at: Optional[datetime] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "title": self.title,
            "kind": self.kind,
            "format": self.format,
            "filename": self.filename,
            "created_by": self.created_by,
            "project_id": self.project_id,
            "mission_id": self.mission_id,
            "summary": self.summary,
            "added_at": self.added_at.isoformat() if self.added_at else None,
        }


def safe_filename(stem: str, extension: str) -> str:
    """A filesystem-safe name derived from a title."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", (stem or "").strip().lower()).strip("-")
    cleaned = cleaned[:48] or "asset"
    suffix = extension.lstrip(".")
    return f"{cleaned}-{new_id('').split('-')[-1][:8]}.{suffix}"


#: The name shape ``save_bytes`` gives its in-progress temp file:
#: ``.{final_filename}.tmp-{id}.{ext}``. ``reconcile`` uses the same pattern to
#: identify temp files unambiguously, so the two cannot drift apart. Anything
#: that does not match is treated as a possible user file and never removed.
_TEMP_NAME_RE = re.compile(r"^\..+\.tmp-[^.]+(\.[^.]+)?$")


class DesignAssetStore:
    """Persist generated artifacts."""

    def __init__(self, settings=None) -> None:
        from ..config import get_settings

        self.settings = settings or get_settings()
        self.db = get_db()

    @property
    def directory(self) -> Path:
        path = self.settings.home / "design"
        path.mkdir(parents=True, exist_ok=True)
        return path

    # -- write ---------------------------------------------------------------
    def save(
        self,
        title: str,
        kind: str,
        content: str,
        *,
        format: str = "svg",
        extension: Optional[str] = None,
        created_by: str = "local",
        project_id: Optional[str] = None,
        mission_id: str = "",
        summary: str = "",
    ) -> DesignAsset:
        """Write an artifact to the design directory and record it."""
        ext = (extension or format or "txt").lstrip(".")
        filename = safe_filename(title, ext)
        path = self.directory / filename

        path.write_text(content, encoding="utf-8")
        return self._record(title, kind, format, filename, created_by=created_by,
                            project_id=project_id, mission_id=mission_id, summary=summary)

    def save_bytes(
        self,
        title: str,
        kind: str,
        writer,
        *,
        format: str,
        extension: Optional[str] = None,
        validate=None,
        created_by: str = "local",
        project_id: Optional[str] = None,
        mission_id: str = "",
        summary: str = "",
    ) -> DesignAsset:
        """Atomically persist a BINARY artifact via ``writer(tmp_path)``.

        The prior spreadsheet path wrote a TEXT placeholder with ``save()`` and
        then overwrote it with binary xlsx — so a crash in between left a text
        file presented as a valid spreadsheet. This writes to a temp file in the
        design dir, runs ``writer(temp)``, optionally ``validate(temp)`` (must
        raise on bad output), then ``os.replace`` (atomic on the same filesystem)
        onto the final name before recording the row. A failure removes the temp
        file and records nothing, so no placeholder is ever presented as real.
        """
        ext = (extension or format or "bin").lstrip(".")
        filename = safe_filename(title, ext)
        final = self.directory / filename
        # A unique temp beside the final file (same filesystem → atomic replace).
        # Keep the real extension: writers/validators key off it (openpyxl refuses
        # a .tmp name), and os.replace only cares that it is the same directory.
        # The leading dot + `.tmp-` marker is what ``reconcile`` recognises as
        # ours; keep this shape in step with ``_TEMP_NAME_RE``.
        tmp = self.directory / f".{filename}.tmp-{new_id('TMP')}.{ext}"
        try:
            writer(tmp)
            if validate is not None:
                validate(tmp)
            if not tmp.is_file() or tmp.stat().st_size == 0:
                raise RuntimeError("writer produced no bytes")
            os.replace(tmp, final)
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            finally:
                raise
        return self._record(title, kind, format, filename, created_by=created_by,
                            project_id=project_id, mission_id=mission_id, summary=summary)

    def _record(self, title: str, kind: str, format: str, filename: str, *,
                created_by: str = "local", project_id: Optional[str] = None,
                mission_id: str = "", summary: str = "") -> DesignAsset:
        """Insert the design_assets row for an already-written file."""
        asset = DesignAsset(
            asset_id=new_id("ASSET"),
            title=title.strip() or "Untitled",
            kind=kind,
            format=format,
            filename=filename,
            created_by=created_by,
            project_id=project_id,
            mission_id=str(mission_id or ""),
            summary=summary,
            added_at=utcnow(),
        )

        self.db.execute(
            """
            INSERT INTO design_assets
                (asset_id, title, kind, format, filename, created_by, project_id,
                 mission_id, summary, added_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                asset.asset_id,
                asset.title,
                asset.kind,
                asset.format,
                asset.filename,
                asset.created_by,
                asset.project_id,
                asset.mission_id,
                asset.summary,
                asset.added_at.isoformat() if asset.added_at else None,
            ),
        )
        log.info("design asset saved", extra_fields={"id": asset.asset_id, "kind": kind})
        return asset

    # -- read ----------------------------------------------------------------
    @staticmethod
    def _row_to_asset(row: Any) -> DesignAsset:
        added = row["added_at"]
        return DesignAsset(
            asset_id=row["asset_id"],
            title=row["title"],
            kind=row["kind"],
            format=row["format"],
            filename=row["filename"],
            created_by=row["created_by"] or "local",
            project_id=row["project_id"],
            mission_id=(row["mission_id"] or ""),
            summary=row["summary"] or "",
            added_at=datetime.fromisoformat(added) if added else None,
        )

    def get(self, asset_id: str) -> Optional[DesignAsset]:
        rows = self.db.query("SELECT * FROM design_assets WHERE asset_id = ?", (asset_id,))
        return self._row_to_asset(rows[0]) if rows else None

    def all(self, project_id: Optional[str] = None, kind: Optional[str] = None, limit: int = 100) -> List[DesignAsset]:
        clauses, params = [], []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self.db.query(
            f"SELECT * FROM design_assets{where} ORDER BY added_at DESC LIMIT ?",
            tuple(params),
        )
        return [self._row_to_asset(r) for r in rows]

    def for_mission(self, mission_id: str, limit: int = 100) -> List[DesignAsset]:
        """Every artifact one mission produced, newest first.

        The question this answers -- "what did that work actually produce" -- is
        not the same as "what is in this project": a project accumulates
        artifacts from many missions, and a mission's outputs are the evidence
        its own receipt should be able to name.
        """
        if not str(mission_id or "").strip():
            return []
        rows = self.db.query(
            "SELECT * FROM design_assets WHERE mission_id = ? "
            "ORDER BY added_at DESC LIMIT ?", (str(mission_id), limit))
        return [self._row_to_asset(r) for r in rows]

    def path_of(self, asset: DesignAsset) -> Optional[Path]:
        """The file for an asset, only if it is actually inside the design dir.

        Guards against a recorded filename that has been tampered with to point
        somewhere else.
        """
        candidate = (self.directory / asset.filename).resolve()
        if self.directory.resolve() not in candidate.parents:
            return None
        return candidate if candidate.is_file() else None

    def read(self, asset_id: str) -> Optional[str]:
        asset = self.get(asset_id)
        if asset is None:
            return None
        path = self.path_of(asset)
        return path.read_text(encoding="utf-8") if path else None

    def read_bytes(self, asset_id: str) -> Optional[bytes]:
        """The asset's raw bytes.

        ``read`` decodes UTF-8, which raises on a real .docx/.pptx/.xlsx -- those
        are ZIP containers. A detail view that only needs to confirm the file is
        present must not 500 because the content is binary, so this is the
        accessor for "give me the file", and ``read`` stays for text sources
        (analysis, review) that genuinely want a decoded string.
        """
        asset = self.get(asset_id)
        if asset is None:
            return None
        path = self.path_of(asset)
        return path.read_bytes() if path else None

    # -- maintenance ---------------------------------------------------------
    def link_project(self, asset_id: str, project_id: str) -> bool:
        asset = self.get(asset_id)
        if asset is None:
            return False
        self.db.execute(
            "UPDATE design_assets SET project_id = ? WHERE asset_id = ?", (project_id, asset_id)
        )
        return True

    def forget(self, asset_id: str) -> bool:
        """Delete an asset. Only removes files this store wrote."""
        asset = self.get(asset_id)
        if asset is None:
            return False

        path = self.path_of(asset)
        if path is not None:
            try:
                path.unlink()
            except OSError:
                pass

        self.db.execute("DELETE FROM design_assets WHERE asset_id = ?", (asset_id,))
        return True

    def stats(self) -> Dict[str, Any]:
        rows = self.db.query("SELECT kind, COUNT(*) AS n FROM design_assets GROUP BY kind")
        by_kind = {r["kind"]: r["n"] for r in rows}
        return {"assets": sum(by_kind.values()), "by_kind": by_kind, "directory": str(self.directory)}

    def reconcile(self) -> Dict[str, Any]:
        """Sweep crash residue without ever destroying a possible user file.

        A crash can leave three kinds of residue around ``save_bytes``:

        * an **orphaned temp** — a ``.{name}.tmp-{id}.{ext}`` file left because
          the process died before ``os.replace`` or the cleanup ``unlink``. The
          name is unambiguously this store's own, so it is safe to remove.
        * a **published file with no row** — the file reached its final name but
          the process died before ``_record`` inserted the DB row. This *could*
          be a file the user placed here by hand, so it is reported, never
          deleted.
        * a **row with a missing file** — the row was recorded but the file is
          gone (or moved). Reported, never fabricated.

        Safe to run repeatedly: a second pass finds no temps to remove (the
        unrecorded files and missing rows persist until fixed), so it is
        idempotent in the sense that it never makes a further change. Scans only
        the design directory and never deletes a non-temp file.
        """
        directory = self.directory

        # Every regular file directly in the design dir (non-recursive; assets
        # are flat and we must not wander into subdirectories the user owns).
        present = {p.name: p for p in directory.iterdir() if p.is_file()}

        # 1. Orphaned temps: name matches our pattern → remove. Anything else,
        #    dotfile or not, is left untouched.
        removed_temps: List[str] = []
        for name, path in list(present.items()):
            if _TEMP_NAME_RE.match(name):
                try:
                    path.unlink()
                except OSError:
                    log.warning("reconcile could not remove temp",
                                extra_fields={"name": name})
                    continue
                removed_temps.append(name)
                del present[name]

        # 2. Rows and the files they claim.
        rows = self.db.query("SELECT asset_id, filename FROM design_assets")
        recorded = {r["filename"] for r in rows}

        missing_files: List[Dict[str, str]] = [
            {"asset_id": r["asset_id"], "filename": r["filename"]}
            for r in rows if r["filename"] not in present
        ]

        # 3. Files with no row. Exclude anything matching the temp pattern — an
        #    in-flight write that appeared between listing and recording is not
        #    an unrecorded published file. Reported, never removed.
        unrecorded_files = sorted(
            name for name in present
            if name not in recorded and not _TEMP_NAME_RE.match(name)
        )

        log.info(
            "design reconcile",
            extra_fields={
                "removed_temps": len(removed_temps),
                "unrecorded": len(unrecorded_files),
                "missing": len(missing_files),
            },
        )
        return {
            "removed_temps": removed_temps,
            "unrecorded_files": unrecorded_files,
            "missing_files": missing_files,
            "removed_temp_count": len(removed_temps),
            "unrecorded_count": len(unrecorded_files),
            "missing_count": len(missing_files),
            "directory": str(directory),
        }
