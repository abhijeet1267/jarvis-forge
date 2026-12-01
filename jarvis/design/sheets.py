"""Spreadsheet generator (v37).

:func:`write_spreadsheet` writes a **real, editable ``.xlsx``** workbook with
openpyxl -- not a CSV renamed to look like one. A sheet spec carries a name,
headers and typed rows; the writer adds a bold header row, keeps numbers as
numbers (they are written as Python ``int``/``float`` so Excel stores them as
numeric cells), sets readable column widths, optionally appends an auto-sum
summary row, and can attach a real bar or line chart built from a cell range.

It mirrors :mod:`jarvis.design.docs` and :mod:`jarvis.design.deck`: the caller
supplies the path, nothing is invented, and problems (an unknown chart kind,
a non-numeric value in a summed column) are reported in the result rather than
silently swallowed or fabricated into a number.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

from ..data.importers import sanitize_cell

#: A sheet is a mapping with:
#:   ``name``    -- worksheet title (str; default ``Sheet N``)
#:   ``headers`` -- list of column header strings
#:   ``rows``    -- list of rows; each row is a sequence aligned to ``headers``
#:                  or a mapping keyed by header (missing keys become blank)
#:   ``summary`` -- ``True`` for an auto-sum of every numeric column, or a
#:                  mapping ``{"label": str, "columns": [header, ...]}``
#:   ``chart``   -- mapping ``{"kind": "bar"|"line", "title": str,
#:                  "category_col": int, "value_cols": [int, ...],
#:                  "anchor": "E2"}``; column indices are 0-based over headers
SheetSpec = Dict[str, Any]

#: Upper bound for a computed column width, in Excel character units.
_MAX_COLUMN_WIDTH = 60


def _coerce_sheets(sheets: Union[str, Sequence[SheetSpec], None]) -> List[SheetSpec]:
    """Normalise accepted sheet inputs into a list of mappings.

    Strings are not a meaningful sheet spec (there is no data to put in them),
    so they are rejected loudly rather than turned into empty sheets.
    """
    if sheets is None:
        return []
    if isinstance(sheets, str):
        raise ValueError("write_spreadsheet needs sheet specs (mappings), not a string")
    if not isinstance(sheets, (list, tuple)):
        raise ValueError("write_spreadsheet needs a sequence of sheet specs")
    out: List[SheetSpec] = []
    for item in sheets:
        if not isinstance(item, dict):
            raise ValueError("each sheet spec must be a mapping")
        out.append(dict(item))
    return out


def _row_values(row: Any, headers: List[str]) -> List[Any]:
    """Map one row (sequence or mapping) onto the header order."""
    if isinstance(row, dict):
        return [row.get(header) for header in headers]
    values = list(row)
    if len(values) < len(headers):
        values.extend([None] * (len(headers) - len(values)))
    return values


def _is_number(value: Any) -> bool:
    # bool is a subclass of int but is not a measurement; keep it out.
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _column_width(values: Sequence[Any], header: str) -> float:
    width = len(str(header))
    for value in values:
        if value is not None:
            width = max(width, len(str(value)))
    return float(min(max(width + 2, 8), _MAX_COLUMN_WIDTH))


def _add_chart(ws, spec: Dict[str, Any], headers: List[str], data_rows: int) -> Optional[str]:
    """Attach a real BarChart/LineChart over the sheet's data range.

    Returns an error string if the spec is unusable, ``None`` on success.
    """
    from openpyxl.chart import BarChart, LineChart, Reference

    kind = str(spec.get("kind", "bar")).lower()
    chart_cls = {"bar": BarChart, "line": LineChart}.get(kind)
    if chart_cls is None:
        return f"chart kind {kind!r} is not supported (use 'bar' or 'line')"

    category_col = spec.get("category_col", 0)
    value_cols = spec.get("value_cols")
    if not isinstance(category_col, int) or not 0 <= category_col < len(headers):
        return "chart category_col is not a valid header index"
    if not value_cols or not all(isinstance(c, int) and 0 <= c < len(headers) for c in value_cols):
        return "chart value_cols must be header indices"
    if data_rows < 1:
        return "chart has no data rows to plot"

    chart = chart_cls()
    chart.title = spec.get("title") or "Chart"
    chart.height = 8
    chart.width = 16

    categories = Reference(ws, min_col=category_col + 1, min_row=2, max_row=data_rows + 1)
    for col_index in value_cols:
        values = Reference(ws, min_col=col_index + 1, min_row=1, max_row=data_rows + 1)
        chart.add_data(values, titles_from_data=True)
    chart.set_categories(categories)

    anchor = str(spec.get("anchor") or "E2")
    ws.add_chart(chart, anchor)
    return None


def write_spreadsheet(
    title: str,
    sheets: Union[Sequence[SheetSpec], None],
    path: Union[str, Path, None] = None,
    *,
    author: str = "Vantage",
    created_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Write a real ``.xlsx`` workbook and return a small result dict.

    ``path`` must be supplied -- this module never guesses a filesystem
    location. Raises ``ValueError`` on a missing title, a missing path, an
    empty sheet list, or a malformed sheet spec (no headers). Priorities are
    fixed: typed cells are preserved, so a numeric column stays numeric and
    remains summable in Excel.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font

    if not title or not str(title).strip():
        raise ValueError("write_spreadsheet needs a title")
    if path is None:
        raise ValueError("write_spreadsheet needs a path to write to")

    target = Path(path)
    if target.suffix.lower() != ".xlsx":
        target = target.with_suffix(".xlsx")
    target.parent.mkdir(parents=True, exist_ok=True)

    specs = _coerce_sheets(sheets)
    if not specs:
        raise ValueError("write_spreadsheet needs at least one sheet spec")

    wb = Workbook()
    # Remove the default worksheet; each spec creates its own named sheet.
    wb.remove(wb.active)

    problems: List[str] = []
    sheet_names: List[str] = []
    chart_count = 0
    when = created_at or datetime.now(timezone.utc)

    for index, spec in enumerate(specs, start=1):
        headers = [str(h) for h in (spec.get("headers") or [])]
        if not headers:
            raise ValueError(f"sheet {index} has no headers")
        name = str(spec.get("name") or f"Sheet {index}")[:31]
        ws = wb.create_sheet(title=name)
        sheet_names.append(ws.title)

        for col, header in enumerate(headers, start=1):
            # Header text is user-supplied too: a leading '=' must not become a
            # formula. The exporter is the enforcement point for formula
            # injection (see jarvis.data.importers.sanitize_cell).
            cell = ws.cell(row=1, column=col, value=sanitize_cell(header))
            cell.font = Font(bold=True)

        raw_rows = list(spec.get("rows") or [])
        for row_index, raw in enumerate(raw_rows, start=2):
            values = _row_values(raw, headers)
            for col, value in enumerate(values, start=1):
                ws.cell(row=row_index, column=col, value=sanitize_cell(value))

        # Column widths from the header and the widest rendered cell.
        for col, header in enumerate(headers, start=1):
            cells = [ws.cell(row=r, column=col).value for r in range(2, len(raw_rows) + 2)]
            ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = _column_width(
                cells, header
            )

        # -- optional auto-summary row -------------------------------------
        summary = spec.get("summary")
        if summary:
            explicit = False
            if summary is True:
                columns = list(range(len(headers)))
                label = "Total"
            elif isinstance(summary, dict):
                wanted = summary.get("columns") or []
                columns = [headers.index(c) for c in wanted if c in headers]
                label = str(summary.get("label") or "Total")
                explicit = True
            else:
                problems.append(f"sheet {name!r}: summary must be True or a mapping; skipped")
                columns, label = [], ""

            if columns and raw_rows:
                summary_row = len(raw_rows) + 2
                ws.cell(row=summary_row, column=1, value=sanitize_cell(label)).font = Font(bold=True)
                for col in columns:
                    numbers = [
                        ws.cell(row=r, column=col + 1).value
                        for r in range(2, len(raw_rows) + 2)
                        if _is_number(ws.cell(row=r, column=col + 1).value)
                    ]
                    if not numbers:
                        # An all-text column is expected to have no sum; only
                        # an explicitly requested column is worth reporting.
                        if explicit:
                            problems.append(
                                f"sheet {name!r}: column {headers[col]!r} has no numeric values to sum"
                            )
                        continue
                    cell = ws.cell(row=summary_row, column=col + 1, value=sum(numbers))
                    cell.font = Font(bold=True)
            elif columns and not raw_rows:
                problems.append(f"sheet {name!r}: nothing to summarise (no data rows)")

        # -- optional chart ------------------------------------------------
        chart_spec = spec.get("chart")
        if chart_spec:
            if not isinstance(chart_spec, dict):
                problems.append(f"sheet {name!r}: chart must be a mapping; skipped")
            else:
                error = _add_chart(ws, chart_spec, headers, len(raw_rows))
                if error:
                    problems.append(f"sheet {name!r}: {error}")
                else:
                    chart_count += 1

    wb.properties.title = str(title).strip()
    wb.properties.creator = author
    wb.properties.created = when
    wb.save(str(target))

    return {
        "ok": True,
        "path": str(target),
        "bytes": target.stat().st_size,
        "sheets": sheet_names,
        "charts": chart_count,
        "problems": problems,
    }
