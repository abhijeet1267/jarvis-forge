"""Deterministic statistics over user-supplied tabular data (v37).

Inputs are lists of mappings in the shape ``[{"col": value, ...}, ...]`` -- the
form a spreadsheet export, a JSON API, or :func:`jarvis.data.load_workbook`
produce. Operations are pure computation with no model and no randomness, so
running the same function over the same rows always yields the same result.

Statistics use the standard library's :mod:`statistics`. Edge cases are
reported honestly: a column with no numeric values raises ``ValueError`` rather
than returning a fabricated mean, and a sample standard deviation needs at
least two points (with one point it is reported as ``0.0`` and the caller can
tell from ``count`` that it is not a distribution).
"""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Union

Row = Mapping[str, Any]


def _as_rows(rows: Sequence[Row]) -> List[Dict[str, Any]]:
    if rows is None:
        raise ValueError("rows is required")
    out = [dict(row) for row in rows]
    if not out:
        raise ValueError("no rows to analyse")
    return out


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _numeric_values(rows: Sequence[Row], column: str) -> List[float]:
    """The finite numeric values in ``column``, in row order.

    Missing (``None``/blank) cells are skipped; a non-numeric present value is
    skipped too, but if that leaves nothing numeric the caller gets a clear
    error instead of a number computed from an empty set.
    """
    values: List[float] = []
    for row in rows:
        value = row.get(column)
        if value is None or value == "":
            continue
        if _is_number(value):
            values.append(float(value))
    return values


def load_workbook_rows(path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Read the first worksheet of an ``.xlsx`` into row dicts (header row 1).

    This is the bridge from a spreadsheet to these operations: the returned
    list can be passed straight to :func:`describe` and friends.
    """
    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        iterator = ws.iter_rows(values_only=True)
        try:
            header = next(iterator)
        except StopIteration:
            return []
        columns = [str(h) if h is not None else f"col{i}" for i, h in enumerate(header)]
        rows: List[Dict[str, Any]] = []
        for values in iterator:
            if all(v is None for v in values):
                continue
            rows.append({columns[i]: (values[i] if i < len(values) else None) for i in range(len(columns))})
        return rows
    finally:
        wb.close()


def describe(rows: Sequence[Row], column: str) -> Dict[str, Any]:
    """Count / mean / median / min / max / stdev of a numeric column.

    Missing cells are ignored for the statistics but counted separately so the
    caller can see how many observations underlie the result. Raises
    ``ValueError`` if the column has no numeric values at all.
    """
    if not column:
        raise ValueError("describe needs a column name")
    data = _as_rows(rows)
    if column not in data[0]:
        raise ValueError(f"column {column!r} is not present in the rows")

    values = _numeric_values(data, column)
    if not values:
        raise ValueError(
            f"column {column!r} has no numeric values; describe only computes over numbers"
        )

    # statistics.stdev needs >= 2 points; a single observation has no spread.
    stdev = statistics.stdev(values) if len(values) >= 2 else 0.0
    return {
        "column": column,
        "count": len(values),
        "missing": len(data) - len(values),
        "mean": statistics.mean(values),
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
        "stdev": stdev,
    }


def detect_duplicates(rows: Sequence[Row], keys: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """Return the rows that repeat an earlier row (optionally on ``keys`` only).

    Duplicates are identified by the full row dict (insertion order preserved)
    or by the tuple of values in ``keys``. The result lists each repeated row
    once per occurrence, with its 0-based index, so a caller can repair them.
    """
    data = _as_rows(rows)
    seen: Dict[Any, int] = {}
    duplicates: List[Dict[str, Any]] = []
    for index, row in enumerate(data):
        if keys is None:
            fingerprint = tuple(sorted(row.items(), key=lambda kv: kv[0]))
        else:
            missing = [k for k in keys if k not in row]
            if missing:
                raise ValueError(f"duplicate key column(s) not present: {missing}")
            fingerprint = tuple(row.get(k) for k in keys)
        if fingerprint in seen:
            duplicates.append({"index": index, "first_index": seen[fingerprint], "row": row})
        else:
            seen[fingerprint] = index
    return duplicates


def missing_values(rows: Sequence[Row]) -> Dict[str, int]:
    """Count blank cells per column across all rows.

    ``None`` and the empty string count as missing; ``0`` and ``False`` do not
    (they are values, not absences). Columns that appear in any row are
    reported, with every row that omits the key counted as missing for it.
    """
    data = _as_rows(rows)
    columns: List[str] = []
    seen: set = set()
    for row in data:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)

    counts: Dict[str, int] = {}
    for column in columns:
        counts[column] = sum(
            1 for row in data if row.get(column) is None or row.get(column) == ""
        )
    return counts


def group_sum(rows: Sequence[Row], group_col: str, value_col: str) -> Dict[Any, float]:
    """Sum ``value_col`` within each distinct ``group_col`` value.

    Groups keep first-seen order. Non-numeric values in ``value_col`` are
    skipped; a group whose values are all non-numeric sums to ``0.0`` (an
    honest empty aggregate, not a guess). Raises ``ValueError`` if either
    column is absent from the rows.
    """
    data = _as_rows(rows)
    if group_col not in data[0]:
        raise ValueError(f"group column {group_col!r} is not present in the rows")
    if value_col not in data[0]:
        raise ValueError(f"value column {value_col!r} is not present in the rows")

    totals: Dict[Any, float] = {}
    for row in data:
        key = row.get(group_col)
        value = row.get(value_col)
        if key not in totals:
            totals[key] = 0.0
        if _is_number(value):
            totals[key] += float(value)
    return totals
