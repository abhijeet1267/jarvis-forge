"""Import CSV / XLSX into typed rows, and guard the export against formula injection (v37).

This is the read side of the data-studio pipeline that pairs with
:mod:`jarvis.design.sheets` (the writer) and :mod:`jarvis.data.analysis` (the
statistics). It is deliberately small and deterministic: no model, no network,
no hidden state. Every loader either returns :data:`Table`-shaped data read from
the file, or raises :class:`DataImportError` with a clear message -- it never
fabricates rows for a file it could not understand.

Typing contract
---------------
A cell is typed, not stringified: text that is an integer literal becomes
``int``, text that is a float literal becomes ``float``, and anything else stays
a ``str``. ``int``/``float`` values are inferred with an anchored regex, so
``"1_000"`` and ``"NaN"`` stay strings instead of being silently coerced by
Python's permissive ``int()``/``float()``. Blank cells stay blank (``""`` from
CSV, ``None`` from XLSX), matching how :func:`jarvis.data.analysis.missing_values`
counts them.

Formula injection
-----------------
A spreadsheet formula injection ("CSV injection") is a user-supplied string such
as ``=HYPERLINK(...)`` or ``=cmd|'/C calc'!A0`` written into a cell and then
executed by the spreadsheet application. The write path
(:func:`jarvis.design.sheets.write_spreadsheet`) is the choke point: it now
routes every user-supplied string through :func:`sanitize_cell`, which prefixes
a leading formula trigger with a single quote so openpyxl stores a text cell,
never a ``data_type='f'`` formula. :func:`check_formula_injection` reports cells
that would need neutralizing (useful before an export), and :func:`sanitize_rows`
returns a neutralized copy. Enforcement is at the writer, so a caller that
forgets to sanitize is still protected; these helpers let callers report *why*.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Union

Row = Mapping[str, Any]

#: A table is ``{"headers": [str, ...], "rows": [[typed, ...], ...]}`` plus,
#: for :func:`load_xlsx`, a ``"sheets"`` list of every worksheet name seen.
Table = Dict[str, Any]

#: Leading characters a spreadsheet interprets as the start of a formula. A
#: user string beginning with one of these must never be written as-is.
#: Reference: OWASP "CSV Injection" ( = + - @ tab CR ).
DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

#: Anchored numeric patterns. Anchored so ``"1_000"``/``"NaN"``/``"inf"`` are
#: not accepted by Python's permissive ``int()``/``float()``.
_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")

#: ZIP archive magic -- what an ``.xlsx`` actually is. Used to explain a
#: mis-routed file instead of decoding the binary as text.
_ZIP_MAGIC = b"PK\x03\x04"


class DataImportError(ValueError):
    """Raised when a file cannot be read as the requested tabular format.

    Subclasses :class:`ValueError` so callers that already handle analysis
    errors (which also raise ``ValueError``) catch this uniformly, while the
    message stays specific about the file and the reason.
    """


# ---------------------------------------------------------------------------
# Cell typing
# ---------------------------------------------------------------------------


def coerce_cell(text: Any) -> Any:
    """Type one CSV field: integer/float literal -> number, otherwise text.

    ``None`` and the empty string are preserved as-is so blank cells remain
    distinguishable from the string ``"''"`` and match the analysis module's
    notion of "missing".
    """
    if text is None:
        return None
    if not isinstance(text, str):
        return text
    stripped = text.strip()
    if stripped == "":
        return ""
    if _INT_RE.match(stripped):
        return int(stripped)
    if _FLOAT_RE.match(stripped):
        return float(stripped)
    return text


def _coerce_xlsx_cell(value: Any) -> Any:
    """Normalise an openpyxl cell value to ``int``/``float``/``str``/``None``.

    openpyxl already types numeric cells; this keeps ``bool`` out of the number
    domain (matching :mod:`jarvis.data.analysis`, which does not treat ``bool``
    as a measurement) and renders dates/other objects as text rather than
    leaking a non-serialisable object into a row.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        return value
    return str(value)


# ---------------------------------------------------------------------------
# CSV import
# ---------------------------------------------------------------------------


def load_csv(path: Union[str, Path]) -> Table:
    """Read a CSV file into ``{"headers", "rows"}`` with typed cells.

    The first row is the header row; every following row is a list aligned to
    it as the file wrote it (ragged rows are preserved, not padded or truncated
    here -- use :func:`to_row_dicts` to align against headers). Quoted commas
    are handled by :mod:`csv`. An empty file yields ``{"headers": [],
    "rows": []}``.

    Raises :class:`DataImportError` if the path is missing, is not UTF-8 text,
    or is actually a ZIP/``.xlsx`` (routing it to :func:`load_xlsx` instead of
    decoding binary as CSV).
    """
    target = Path(path)
    if not target.exists():
        raise DataImportError(f"CSV file not found: {target}")
    if not target.is_file():
        raise DataImportError(f"not a file: {target}")

    raw = target.read_bytes()
    if raw[:4] == _ZIP_MAGIC:
        raise DataImportError(
            f"{target} looks like a ZIP/.xlsx workbook, not CSV; use load_xlsx()"
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DataImportError(f"{target} is not valid UTF-8 CSV text: {exc}") from exc

    reader = csv.reader(io.StringIO(text))
    record = list(reader)
    if not record:
        return {"headers": [], "rows": []}

    headers = [cell for cell in record[0]]
    rows: List[List[Any]] = []
    for row in record[1:]:
        # A genuinely blank line comes back as [] and is skipped; a row of
        # empty fields is real data (kept so column alignment is preserved).
        if not row:
            continue
        rows.append([coerce_cell(cell) for cell in row])
    return {"headers": headers, "rows": rows}


# ---------------------------------------------------------------------------
# XLSX import
# ---------------------------------------------------------------------------


def load_xlsx(path: Union[str, Path], sheet: Optional[str] = None) -> Table:
    """Read an ``.xlsx`` worksheet into ``{"headers", "rows", "sheets"}``.

    ``sheet`` selects a worksheet by name; when omitted the first worksheet is
    used and ``sheets`` lists every worksheet name so the caller can discover
    the rest. Cells are typed by openpyxl and normalised by
    :func:`_coerce_xlsx_cell`; fully-blank rows are skipped. Formulas are read
    through their cached values (``data_only=True``) and are never executed.

    Raises :class:`DataImportError` if the path is missing, is not a readable
    workbook, or names a worksheet that does not exist.
    """
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    target = Path(path)
    if not target.exists():
        raise DataImportError(f"XLSX file not found: {target}")
    if not target.is_file():
        raise DataImportError(f"not a file: {target}")

    try:
        wb = load_workbook(filename=str(target), read_only=True, data_only=True)
    except (InvalidFileException, OSError, KeyError) as exc:
        raise DataImportError(f"{target} is not a readable .xlsx workbook: {exc}") from exc
    except Exception as exc:  # zipfile.BadZipFile and friends
        raise DataImportError(f"{target} is not a readable .xlsx workbook: {exc}") from exc

    try:
        sheet_names = list(wb.sheetnames)
        if not sheet_names:
            return {"headers": [], "rows": [], "sheets": []}
        if sheet is None:
            ws = wb.worksheets[0]
        else:
            if sheet not in wb.sheetnames:
                raise DataImportError(
                    f"worksheet {sheet!r} not found; available: {sheet_names}"
                )
            ws = wb[sheet]

        iterator = ws.iter_rows(values_only=True)
        try:
            header_row = next(iterator)
        except StopIteration:
            return {"headers": [], "rows": [], "sheets": sheet_names}

        headers = [
            (str(h) if h is not None else f"col{i}")
            for i, h in enumerate(header_row)
        ]
        rows: List[List[Any]] = []
        for values in iterator:
            if all(v is None for v in values):
                continue
            rows.append([_coerce_xlsx_cell(v) for v in values])
        return {"headers": headers, "rows": rows, "sheets": sheet_names}
    finally:
        wb.close()


# ---------------------------------------------------------------------------
# Bridge to the analysis module
# ---------------------------------------------------------------------------


def to_row_dicts(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> List[Dict[str, Any]]:
    """Zip ``headers`` and positional ``rows`` into mappings for analysis.

    The result has the ``[{"col": value, ...}, ...]`` shape that
    :mod:`jarvis.data.analysis` (`describe`, `group_sum`, ...) consumes. Cells
    past the header count are dropped; missing trailing cells map to ``None``.
    If two headers share a name, the later column wins (a mapping cannot hold
    both) -- callers needing both must rename before import.
    """
    width = len(headers)
    out: List[Dict[str, Any]] = []
    for row in rows:
        values = list(row)
        if len(values) < width:
            values.extend([None] * (width - len(values)))
        out.append({headers[i]: values[i] for i in range(width)})
    return out


# ---------------------------------------------------------------------------
# Formula-injection guard
# ---------------------------------------------------------------------------


def _starts_with_formula_trigger(value: Any) -> bool:
    return isinstance(value, str) and value[:1] in DANGEROUS_PREFIXES


def sanitize_cell(value: Any) -> Any:
    """Return ``value`` safe to write into a spreadsheet cell.

    Strings beginning with a formula trigger (``=``, ``+``, ``-``, ``@``, tab,
    CR) are neutralized by prefixing a single quote, so spreadsheet software
    treats the cell as text; openpyxl then stores ``data_type='s'`` rather than
    a live formula. Non-string values (numbers, ``None``) and already-safe
    strings are returned unchanged. The function is idempotent: a value that
    already begins with ``'`` is not prefixed again.
    """
    if not isinstance(value, str):
        return value
    if value[:1] in DANGEROUS_PREFIXES:
        return "'" + value
    return value


def check_formula_injection(rows: Iterable[Row]) -> List[Dict[str, Any]]:
    """Report cells whose string value would be a formula when exported.

    ``rows`` is a sequence of mappings (the analysis shape). Returns one entry
    per offending cell: ``{"row": <0-based index>, "column": <key>,
    "value": <original string>}``. An empty list means the table is clean.
    Nothing is mutated here; use :func:`sanitize_rows` to neutralise.
    """
    offenders: List[Dict[str, Any]] = []
    for index, row in enumerate(rows):
        for column, value in row.items():
            if _starts_with_formula_trigger(value):
                offenders.append({"row": index, "column": column, "value": value})
    return offenders


def sanitize_rows(rows: Iterable[Row]) -> List[Dict[str, Any]]:
    """Return a copy of ``rows`` with every string cell neutralised.

    The input is not mutated. The result passes :func:`check_formula_injection`
    with no offenders and is safe to hand to
    :func:`jarvis.design.sheets.write_spreadsheet`.
    """
    return [{col: sanitize_cell(value) for col, value in row.items()} for row in rows]
