"""Data Studio routes: upload a table, analyse it, export a workbook.

The data-studio *pipeline* already existed -- :mod:`jarvis.data.importers` reads
CSV/XLSX into typed cells, :mod:`jarvis.data.analysis` computes deterministic
statistics, and :mod:`jarvis.design.sheets` writes a real ``.xlsx`` -- but it had
**no HTTP surface at all**, so the native app could not reach any of it. This
router is the door, matching the sibling routers (``generative_routes.py``,
``mac_routes.py``): translate HTTP into a call on the real implementation and
translate the answer back. The policy stays in ``jarvis/data``/``jarvis/design``
where it is tested without the wire.

Rules this file keeps:

* **An uploaded file is written only under the profile's own directory**
  (``<home>/data-studio/uploads``), with a generated name -- never the client's
  filename, which could carry ``../`` or an absolute path. The original name is
  kept as data for display only.
* **A dataset id names a table this process loaded.** The registry is bounded
  and in-memory, like the project-brain registry: re-importing is cheap and the
  answer is identical, so an old id that has been evicted is reported as gone
  rather than silently re-read from disk.
* **Exports go through the design asset store**, so an exported workbook is a
  real file with a recorded row, and the same store's history route
  (``GET /design/assets?kind=spreadsheet``) is what the screen lists. Nothing
  here invents a second artifact store.
* **Every route is protected.** The auth dependency is passed in rather than
  imported: ``app.py`` imports this module, so importing back would be a cycle.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile

#: How many loaded datasets one process keeps before the oldest is dropped.
#: A dataset holds its parsed rows in memory, so the bound keeps a long-lived
#: backend from growing without limit. Re-importing is cheap.
MAX_DATASETS = 16

#: The largest upload accepted. A data file is read into memory to type its
#: cells; this is the same bounded-read rule the attachment route uses.
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

#: How many rows the preview returns. The full table stays in the registry;
#: the preview is what a screen can draw, not a truncation of the data.
PREVIEW_ROWS = 50


class _DatasetRegistry:
    """Loaded tables keyed by the id the caller was given.

    Module-level rather than per-app so a dataset survives between two HTTP
    calls (import, then analyse). The lock is what makes concurrent requests
    safe: two imports at once would otherwise race on the dict.
    """

    def __init__(self, capacity: int = MAX_DATASETS) -> None:
        self._lock = threading.Lock()
        self._datasets: "Dict[str, Dict[str, Any]]" = {}
        self._capacity = max(1, capacity)

    def put(self, dataset_id: str, dataset: Dict[str, Any]) -> None:
        with self._lock:
            self._datasets[dataset_id] = dataset
            while len(self._datasets) > self._capacity:
                self._datasets.pop(next(iter(self._datasets)))

    def get(self, dataset_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._datasets.get(dataset_id)

    def all(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._datasets.values())


#: The process-wide registry of loaded datasets.
_DATASETS = _DatasetRegistry()


def _cell_type(value: Any) -> str:
    """The JSON-level type of one typed cell, in the importer's vocabulary.

    ``bool`` is checked before ``int`` because it is a subclass, and it stays
    its own kind here for the same reason the analysis module excludes it from
    measurements.
    """
    if value is None or value == "":
        return "blank"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    return "str"


def _family(kind: str) -> str:
    """The coarse kind a cell belongs to: int and float are both numbers."""
    return "number" if kind in ("int", "float") else kind


def _columns(headers: List[str], rows: List[List[Any]]) -> List[Dict[str, Any]]:
    """Per-column typing and fill counts, computed from the typed rows.

    ``dominant`` is the most common non-blank *family* (``int`` and ``float``
    both count as ``number``, so a whole-number cell in a float column is not
    misfiled). ``invalid`` counts cells present but outside that family -- the
    honest definition of "a value that does not fit its column": a word in a
    numeric column is invalid, a number in a text column is the minority that
    makes the column mixed. Ties resolve to the family seen first, so the
    result is deterministic.
    """
    out: List[Dict[str, Any]] = []
    for index, header in enumerate(headers):
        counts: Dict[str, int] = {}
        order: List[str] = []
        for row in rows:
            kind = _cell_type(row[index] if index < len(row) else None)
            counts[kind] = counts.get(kind, 0) + 1
            if kind not in order:
                order.append(kind)
        families: Dict[str, int] = {}
        family_order: List[str] = []
        for kind in order:
            family = _family(kind)
            if kind == "blank":
                continue
            families[family] = families.get(family, 0) + counts[kind]
            if family not in family_order:
                family_order.append(family)
        if families:
            dominant = max(family_order,
                           key=lambda f: (families[f], -family_order.index(f)))
        else:
            dominant = "blank"
        invalid = sum(n for kind, n in counts.items()
                      if kind != "blank" and _family(kind) != dominant)
        out.append({
            "name": header,
            "dominant": dominant,
            "missing": counts.get("blank", 0),
            "kinds": counts,
            "invalid": invalid,
        })
    return out


def _diagnostics(headers: List[str], rows: List[List[Any]]) -> Dict[str, Any]:
    """Missing / duplicate / invalid counts for a freshly imported table.

    Missing and invalid come from :func:`_columns`; duplicates come from
    :func:`jarvis.data.analysis.detect_duplicates` over the full row set --
    never a preview window, so the count is about the table, not the page.
    Only the first few duplicate indices are carried: the count is the claim,
    the indices are where to look.
    """
    from ..data.analysis import detect_duplicates
    from ..data.importers import to_row_dicts

    columns = _columns(headers, rows)
    duplicates = detect_duplicates(to_row_dicts(headers, rows))
    return {
        "missing": {c["name"]: c["missing"] for c in columns if c["missing"]},
        "invalid": {c["name"]: c["invalid"] for c in columns if c["invalid"]},
        "duplicate_count": len(duplicates),
        "duplicates": [
            {"index": d["index"], "first_index": d["first_index"]}
            for d in duplicates[:20]
        ],
    }


def _dataset_summary(dataset: Dict[str, Any]) -> Dict[str, Any]:
    """The JSON shape a screen reads for one loaded dataset (no full rows)."""
    rows = dataset["rows"]
    headers = dataset["headers"]
    preview = [
        [row[i] if i < len(row) else None for i in range(len(headers))]
        for row in rows[:PREVIEW_ROWS]
    ]
    return {
        "dataset_id": dataset["dataset_id"],
        "name": dataset["name"],
        "format": dataset["format"],
        "headers": headers,
        "row_count": len(rows),
        "preview_rows": len(preview),
        "preview": preview,
        "columns": _columns(headers, rows),
        "diagnostics": dataset.get("diagnostics") or {},
        "sheets": dataset.get("sheets") or [],
        "selected_sheet": dataset.get("selected_sheet") or "",
    }


def _coerce_filter_value(raw: Any) -> str:
    return "" if raw is None else str(raw)


def _numeric_sum(rows: List[Dict[str, Any]], column: str) -> float:
    """The sum of the numeric values in ``column``.

    Mirrors :func:`jarvis.data.analysis.describe`'s notion of a numeric cell
    (``bool`` excluded, blanks and text skipped). ``describe`` reports count and
    mean but not a sum, and ``mean * count`` is not the same number as the
    direct sum once floats are involved, so it is computed here rather than
    inferred from the other statistics.
    """
    total = 0.0
    for row in rows:
        value = row.get(column)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        total += float(value)
    return total


def build_router(require_auth) -> APIRouter:
    """The data-studio router, with the app's own auth attached to every route."""
    router = APIRouter(prefix="/data-studio", tags=["data-studio"],
                       dependencies=[Depends(require_auth)])

    @router.post("/import")
    async def import_dataset(
        file: UploadFile = File(...),
        sheet: str = Form(""),
    ) -> Dict[str, Any]:
        """Read an uploaded CSV/XLSX into typed rows and describe its shape.

        The bytes are written under the profile's own upload directory with a
        generated name; the client's filename is display data, never a path.
        A file this build cannot read is a ``400`` with the importer's own
        message -- there is no fallback that fabricates rows.
        """
        from ..config import get_settings
        from ..core.models import new_id
        from ..data.importers import DataImportError, load_csv, load_xlsx

        original = Path(file.filename or "upload").name
        extension = Path(original).suffix.lower()
        if extension not in (".csv", ".xlsx"):
            raise HTTPException(
                status_code=400,
                detail=f"{original!r} is not a .csv or .xlsx file",
            )

        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail=f"{original!r} is empty")
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=400,
                detail=(f"{original!r} is larger than "
                        f"{MAX_UPLOAD_BYTES // (1024 * 1024)} MB"),
            )

        upload_dir = get_settings().home / "data-studio" / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        target = upload_dir / f"{new_id('DS')}{extension}"
        target.write_bytes(content)

        try:
            if extension == ".xlsx":
                table = load_xlsx(target, sheet=sheet or None)
            else:
                table = load_csv(target)
        except DataImportError as exc:
            # A refused file is the caller's problem, not a server fault.
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        dataset_id = new_id("DS")
        dataset = {
            "dataset_id": dataset_id,
            "name": original,
            "format": extension.lstrip("."),
            "headers": table.get("headers") or [],
            "rows": table.get("rows") or [],
            "sheets": table.get("sheets") or [],
            "selected_sheet": sheet or "",
            "path": str(target),
            "diagnostics": _diagnostics(table.get("headers") or [],
                                        table.get("rows") or []),
        }
        _DATASETS.put(dataset_id, dataset)

        summary = _dataset_summary(dataset)
        summary["upload_path"] = str(target)
        return summary

    @router.get("/datasets")
    async def list_datasets() -> Dict[str, Any]:
        """Every dataset this process still holds, newest last."""
        return {"datasets": [_dataset_summary(d) for d in _DATASETS.all()]}

    @router.get("/datasets/{dataset_id}")
    async def dataset_detail(dataset_id: str) -> Dict[str, Any]:
        dataset = _DATASETS.get(dataset_id)
        if dataset is None:
            raise HTTPException(status_code=404, detail=f"no dataset {dataset_id!r}")
        return _dataset_summary(dataset)

    @router.post("/analyze")
    async def analyze(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Run the deterministic statistics over one column of a dataset.

        The arithmetic stays in :mod:`jarvis.data.analysis`. ``group_by`` adds
        per-group totals from :func:`group_sum`; ``filter`` (an exact
        string-equality match on one column) selects rows first, and the row
        counts before/after are reported so a filtered answer cannot be read as
        the whole table's.
        """
        from ..data.analysis import describe, group_sum
        from ..data.importers import to_row_dicts

        dataset_id = str(body.get("dataset_id") or "").strip()
        column = str(body.get("column") or "").strip()
        group_by = str(body.get("group_by") or "").strip()

        dataset = _DATASETS.get(dataset_id)
        if dataset is None:
            raise HTTPException(status_code=404, detail=f"no dataset {dataset_id!r}")
        if not column:
            raise HTTPException(status_code=422, detail="'column' is required")

        rows = to_row_dicts(dataset["headers"], dataset["rows"])
        total_rows = len(rows)

        filter_spec = body.get("filter")
        filtered = total_rows
        if filter_spec is not None:
            if not isinstance(filter_spec, dict):
                raise HTTPException(status_code=422, detail="'filter' must be an object")
            filter_column = str(filter_spec.get("column") or "").strip()
            if not filter_column:
                raise HTTPException(status_code=422,
                                    detail="'filter.column' is required")
            wanted = _coerce_filter_value(filter_spec.get("equals"))
            rows = [row for row in rows
                    if _coerce_filter_value(row.get(filter_column)) == wanted]
            filtered = len(rows)
            if not rows:
                raise HTTPException(
                    status_code=422,
                    detail=(f"filter matched no rows: {filter_column} == {wanted!r} "
                            f"of {total_rows}"),
                )

        try:
            stats = describe(rows, column)
        except ValueError as exc:
            # A column with no numbers is a refusal, not a fabricated zero.
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        stats["sum"] = _numeric_sum(rows, column)

        result: Dict[str, Any] = {
            "dataset_id": dataset_id,
            "column": column,
            "rows_total": total_rows,
            "rows_used": filtered,
            "stats": stats,
            "groups": [],
            "group_column": "",
        }
        if group_by:
            try:
                totals = group_sum(rows, group_by, column)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            result["group_column"] = group_by
            result["groups"] = [
                {"group": key, "total": value} for key, value in totals.items()
            ]
        return result

    @router.post("/export")
    async def export_workbook(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """Write the dataset (and any computed result) as a real ``.xlsx``.

        The workbook is written through :class:`DesignAssetStore.save_bytes`, so
        it is atomically published and recorded in the same artifact history the
        Artifacts screen reads. ``title`` names it; there is no default file
        path, because the store owns where artifacts live.
        """
        from ..design.assets import DesignAssetStore, safe_filename
        from ..design.sheets import write_spreadsheet

        dataset_id = str(body.get("dataset_id") or "").strip()
        title = str(body.get("title") or "").strip()
        if not dataset_id:
            raise HTTPException(status_code=422, detail="'dataset_id' is required")
        if not title:
            raise HTTPException(status_code=422, detail="'title' is required")

        dataset = _DATASETS.get(dataset_id)
        if dataset is None:
            raise HTTPException(status_code=404, detail=f"no dataset {dataset_id!r}")
        headers = dataset["headers"]
        if not headers:
            raise HTTPException(status_code=422,
                                detail="the dataset has no header row to export")

        # An optional summary of the last computed analysis travels with the
        # export when the caller supplies one, so the workbook carries the
        # numbers the screen showed rather than a second, unshown computation.
        stats = body.get("stats")
        stat_rows: List[List[Any]] = []
        if isinstance(stats, dict) and stats:
            for key in ("column", "count", "missing", "sum", "mean", "median",
                        "min", "max", "stdev"):
                if key in stats:
                    stat_rows.append([key, stats[key]])

        store = DesignAssetStore()
        chart = body.get("chart")
        sheet_spec: Dict[str, Any] = {
            "name": "Data",
            "headers": headers,
            "rows": dataset["rows"],
            "summary": True,
        }
        if isinstance(chart, dict) and chart.get("kind") in ("bar", "line"):
            # The writer only supports bar/line; a scatter request is refused
            # here with a reason instead of silently writing a bar chart.
            sheet_spec["chart"] = {
                "kind": chart["kind"],
                "title": str(chart.get("title") or title),
                "category_col": int(chart.get("category_col", 0)),
                "value_cols": [int(c) for c in (chart.get("value_cols") or [])],
            }
        elif isinstance(chart, dict) and chart.get("kind"):
            raise HTTPException(
                status_code=422,
                detail=(f"chart kind {chart.get('kind')!r} cannot be written into "
                        "an .xlsx by this writer (bar and line only)"),
            )

        def _write(tmp: Path) -> None:
            sheets = [sheet_spec]
            if stat_rows:
                # A second sheet keeps the computed numbers beside the raw data
                # without mutating the imported rows.
                sheets.append({"name": "Analysis", "headers": ["metric", "value"],
                               "rows": stat_rows})
            write_spreadsheet(title, sheets, path=tmp)

        def _validate(tmp: Path) -> None:
            # Prove the bytes are a real workbook before they are published.
            import openpyxl

            wb = openpyxl.load_workbook(tmp)
            wb.close()

        try:
            asset = store.save_bytes(
                title, "spreadsheet", _write, format="xlsx", extension="xlsx",
                validate=_validate,
                summary=(f"Data Studio export: {len(dataset['rows'])} row(s), "
                         f"{len(headers)} column(s)"),
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"could not write the workbook: {exc}") from exc

        return {
            "ok": True,
            "asset": asset.as_dict(),
            "path": str(store.directory / asset.filename),
        }

    return router
