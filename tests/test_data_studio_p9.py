"""P9 tests: CSV/XLSX import, typed cells, and formula-injection guard (V37, Agent 14).

Everything runs offline against tmp_path files this module writes itself. The
embedded xlsx is produced by the project's own :func:`write_spreadsheet` and
reopened through openpyxl, so the round-trip is proven, not assumed. Statistics
are hand-computed so a wrong number fails instead of passing on an approximation.
"""

from __future__ import annotations

import openpyxl
import pytest

from jarvis.data.analysis import describe
from jarvis.data.importers import (
    DataImportError,
    check_formula_injection,
    coerce_cell,
    load_csv,
    load_xlsx,
    sanitize_cell,
    sanitize_rows,
    to_row_dicts,
)
from jarvis.design.sheets import write_spreadsheet


# ---------------------------------------------------------------------------
# CSV import
# ---------------------------------------------------------------------------


def test_load_csv_types_numbers_and_handles_quoted_comma(tmp_path):
    path = tmp_path / "sales.csv"
    # A quoted field holds a comma; otherwise the row would be mis-split.
    path.write_text(
        'region,units,revenue,note\n'
        'North,10,100.5,"north, cold"\n'
        'South,20,200,plain\n'
        'East,,300.25,\n',
        encoding="utf-8",
    )

    table = load_csv(path)
    assert table["headers"] == ["region", "units", "revenue", "note"]
    # Rows are aligned to the file; the quoted comma stays in one cell.
    assert table["rows"][0] == ["North", 10, 100.5, "north, cold"]
    assert table["rows"][1] == ["South", 20, 200, "plain"]
    assert table["rows"][2] == ["East", "", 300.25, ""]

    # Typed, not stringified: numbers are int/float, not str.
    assert isinstance(table["rows"][0][1], int) is True
    assert isinstance(table["rows"][0][2], float) is True
    assert isinstance(table["rows"][1][2], int) is True
    assert isinstance(table["rows"][2][2], float) is True


def test_load_csv_empty_file_yields_empty_rows(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("", encoding="utf-8")
    assert load_csv(path) == {"headers": [], "rows": []}


def test_load_csv_rejects_binary_xlsx_content_and_missing_file(tmp_path):
    # A real workbook has the ZIP magic; decoding it as CSV is a clear error.
    xlsx = tmp_path / "actually.xlsx"
    write_spreadsheet("t", [{"headers": ["a"], "rows": [[1]]}], xlsx)
    with pytest.raises(DataImportError, match="load_xlsx"):
        load_csv(xlsx)

    with pytest.raises(DataImportError, match="not found"):
        load_csv(tmp_path / "nope.csv")


# ---------------------------------------------------------------------------
# XLSX import (round-trip through the project's own writer)
# ---------------------------------------------------------------------------


def _write_sample_xlsx(tmp_path):
    path = tmp_path / "report.xlsx"
    result = write_spreadsheet(
        "Imported",
        [
            {
                "name": "Sales",
                "headers": ["Region", "Units", "Revenue"],
                "rows": [["North", 10, 100.5], ["South", 20, 200.0], ["East", 30, 300]],
            },
            {"name": "Ops", "headers": ["Task", "Hours"], "rows": [["A", 2], ["B", 4]]},
        ],
        path,
    )
    assert result["ok"] is True
    return path


def test_load_xlsx_roundtrips_typed_cells_and_discovers_sheets(tmp_path):
    path = _write_sample_xlsx(tmp_path)

    table = load_xlsx(path)  # first sheet by default
    assert table["sheets"] == ["Sales", "Ops"]
    assert table["headers"] == ["Region", "Units", "Revenue"]
    assert table["rows"][0] == ["North", 10, 100.5]
    assert isinstance(table["rows"][0][1], int) is True
    assert isinstance(table["rows"][0][2], float) is True
    assert isinstance(table["rows"][2][2], int) is True  # 300 stayed an int

    # Explicit sheet selection works and proves the second sheet too.
    ops = load_xlsx(path, sheet="Ops")
    assert ops["headers"] == ["Task", "Hours"]
    assert ops["rows"] == [["A", 2], ["B", 4]]

    with pytest.raises(DataImportError, match="not found"):
        load_xlsx(path, sheet="Missing")


def test_load_xlsx_rejects_non_workbook(tmp_path):
    bogus = tmp_path / "bogus.xlsx"
    bogus.write_text("this is not a zip archive", encoding="utf-8")
    with pytest.raises(DataImportError, match="not a readable"):
        load_xlsx(bogus)


def test_load_xlsx_missing_file(tmp_path):
    with pytest.raises(DataImportError, match="not found"):
        load_xlsx(tmp_path / "absent.xlsx")


# ---------------------------------------------------------------------------
# Cell typing edge cases (no silent coercion by permissive int()/float())
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected, kind",
    [
        ("42", 42, int),
        ("-7", -7, int),
        ("+3", 3, int),
        ("3.14", 3.14, float),
        ("2e3", 2000.0, float),
        (".5", 0.5, float),
        ("1_000", "1_000", str),  # int() would accept this; ours does not
        ("NaN", "NaN", str),       # float() would accept this; ours does not
        ("hello", "hello", str),
        ("", "", str),
    ],
)
def test_coerce_cell_is_strictly_anchored(raw, expected, kind):
    value = coerce_cell(raw)
    assert value == expected
    assert type(value) is kind


# ---------------------------------------------------------------------------
# Formula injection guard
# ---------------------------------------------------------------------------


def test_check_formula_injection_flags_offending_cells():
    rows = [
        {"name": "ok", "amount": 5},
        {"name": "=cmd|'/C calc'!A0", "amount": 10},
        {"name": "@SUM(A1)", "amount": 1},
    ]
    offenders = check_formula_injection(rows)
    # Only the two formula-shaped strings are flagged, with their position.
    assert len(offenders) == 2
    flagged = {(o["row"], o["column"], o["value"]) for o in offenders}
    assert (1, "name", "=cmd|'/C calc'!A0") in flagged
    assert (2, "name", "@SUM(A1)") in flagged
    # A clean table reports nothing.
    assert check_formula_injection([{"x": "safe", "y": 1}]) == []


def test_sanitize_cell_neutralizes_leading_triggers_and_is_idempotent():
    for payload in ["=cmd|'/C calc'!A0", "+1+1", "-2+3", "@SUM(A1)", "\ttab", "\rcr"]:
        neutral = sanitize_cell(payload)
        assert neutral == "'" + payload
        # Already-sanitized values are not prefixed again.
        assert sanitize_cell(neutral) == neutral
    # Numbers and None pass through untouched.
    assert sanitize_cell(5) == 5
    assert sanitize_cell(None) is None
    assert sanitize_cell("plain") == "plain"


def test_sanitize_rows_copies_without_mutating_and_clears_offenders():
    rows = [{"name": "=HYPERLINK('http://x','x')", "n": 3}]
    cleaned = sanitize_rows(rows)
    # Input untouched, output clean.
    assert rows[0]["name"].startswith("=")
    assert cleaned[0]["name"] == "'=HYPERLINK('http://x','x')"
    assert check_formula_injection(cleaned) == []


def test_export_path_stores_formula_as_text_not_live_formula(tmp_path):
    """The real hole: write_spreadsheet must not emit a data_type='f' cell.

    A user string like '=cmd|...' survives as *text* after the export, so
    spreadsheet software renders it rather than executing it.
    """
    path = tmp_path / "guarded.xlsx"
    payload = "=cmd|'/C calc'!A0"
    result = write_spreadsheet(
        "Guard",
        [{"headers": ["col"], "rows": [[payload], ["=HYPERLINK('http://x')"]]}],
        path,
    )
    assert result["ok"] is True

    wb = openpyxl.load_workbook(path)  # default: formulas visible if any
    ws = wb.active
    cell = ws.cell(row=2, column=1)
    # Not a formula: it is a string cell that retains the leading quote.
    assert cell.data_type == "s"
    assert cell.value == "'" + payload
    assert ws.cell(row=3, column=1).data_type == "s"
    wb.close()


# ---------------------------------------------------------------------------
# Imported CSV -> describe() matches hand-computed statistics
# ---------------------------------------------------------------------------


def test_describe_over_imported_csv_matches_hand_computed_stats(tmp_path):
    # Numeric values 10, 12, 14 with one blank -> count 3, mean 12,
    # median 12, min 10, max 14, sample stdev 2 (exact).
    path = tmp_path / "stats.csv"
    path.write_text(
        "team,score\n"
        "alpha,10\n"
        "alpha,12\n"
        "beta,14\n"
        "beta,\n",
        encoding="utf-8",
    )

    table = load_csv(path)
    rows = to_row_dicts(table["headers"], table["rows"])

    stats = describe(rows, "score")
    assert stats["count"] == 3
    assert stats["missing"] == 1
    assert stats["mean"] == pytest.approx(12.0)
    assert stats["median"] == pytest.approx(12.0)
    assert stats["min"] == pytest.approx(10.0)
    assert stats["max"] == pytest.approx(14.0)
    assert stats["stdev"] == pytest.approx(2.0)  # exact
