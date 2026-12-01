"""P9 tests: real XLSX writer + deterministic data analysis (V37, Agent 14).

Everything here runs offline against tmp_path. The spreadsheet is reopened with
openpyxl and the analysis assertions use a small dataset whose statistics are
hand-computed, so a wrong number fails rather than passing on an approximation.
"""

from __future__ import annotations

import openpyxl
import pytest

from jarvis.data import (
    describe,
    detect_duplicates,
    group_sum,
    load_workbook_rows,
    missing_values,
)
from jarvis.design.sheets import write_spreadsheet


# ---------------------------------------------------------------------------
# Spreadsheet writer
# ---------------------------------------------------------------------------


def _sample_workbook(tmp_path):
    sheets = [
        {
            "name": "Sales",
            "headers": ["Region", "Units", "Revenue"],
            "rows": [
                ["North", 10, 100.5],
                ["South", 20, 200.0],
                ["East", 30, 300],
            ],
            "summary": True,
            "chart": {
                "kind": "bar",
                "title": "Revenue by region",
                "category_col": 0,
                "value_cols": [2],
            },
        },
        {
            "name": "Ops",
            "headers": ["Task", "Hours"],
            "rows": [
                {"Task": "A", "Hours": 2},
                {"Task": "B", "Hours": 4},
            ],
            "summary": {"columns": ["Hours"], "label": "Total hours"},
        },
    ]
    path = tmp_path / "quarter.xlsx"
    result = write_spreadsheet("Q4 Report", sheets, path)
    return path, result


def test_xlsx_reopens_with_sheet_names_values_and_chart(tmp_path):
    path, result = _sample_workbook(tmp_path)

    assert result["ok"] is True
    assert path.exists() and path.suffix == ".xlsx"
    assert result["sheets"] == ["Sales", "Ops"]
    assert result["charts"] == 1

    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ["Sales", "Ops"]

    sales = wb["Sales"]
    # Header row is bold.
    assert sales["A1"].font.bold is True
    # Typed cells: numbers stay numeric (not stringified), text stays text.
    assert sales["A2"].value == "North"
    assert sales["B2"].value == 10 and isinstance(sales["B2"].value, int)
    assert sales["C2"].value == 100.5 and isinstance(sales["C2"].value, float)
    assert sales["C4"].value == 300 and isinstance(sales["C4"].value, int)
    # Auto-summary row is present and correct: Units=60, Revenue=600.5.
    assert sales["A5"].value == "Total"
    assert sales["B5"].value == 60
    assert sales["C5"].value == pytest.approx(600.5)
    # A real chart object is embedded on the sheet.
    assert len(sales._charts) >= 1

    ops = wb["Ops"]
    # Mapping rows are aligned to headers, and the explicit summary sums Hours.
    assert ops["A2"].value == "A" and ops["B2"].value == 2
    assert ops["A4"].value == "Total hours"
    assert ops["B4"].value == 6


def test_xlsx_load_rows_bridge_roundtrip(tmp_path):
    path, _ = _sample_workbook(tmp_path)
    rows = load_workbook_rows(path)
    # The first worksheet's data rows come back as row dicts; the writer's
    # summary row is still in the sheet, so it is present as a data row too.
    assert rows[0]["Region"] == "North"
    assert rows[0]["Units"] == 10
    assert rows[0]["Revenue"] == 100.5


def test_write_spreadsheet_rejects_missing_inputs(tmp_path):
    with pytest.raises(ValueError):
        write_spreadsheet("", [], tmp_path / "x.xlsx")
    with pytest.raises(ValueError):
        write_spreadsheet("Title", [], tmp_path / "x.xlsx")
    with pytest.raises(ValueError):
        write_spreadsheet("Title", [{"rows": []}], tmp_path / "x.xlsx")


def test_invalid_chart_is_reported_not_fatal(tmp_path):
    path = tmp_path / "chart.xlsx"
    result = write_spreadsheet(
        "Chart",
        [
            {
                "name": "Data",
                "headers": ["Label", "Value"],
                "rows": [["a", 1], ["b", 2]],
                "chart": {"kind": "pie3d", "category_col": 0, "value_cols": [1]},
            }
        ],
        path,
    )
    assert result["ok"] is True
    assert any("not supported" in p for p in result["problems"])
    # The file is still written and openable without the chart.
    assert openpyxl.load_workbook(path).sheetnames == ["Data"]


# ---------------------------------------------------------------------------
# Deterministic data analysis
# ---------------------------------------------------------------------------

#: Hand-computed: numeric values 10, 12, 14 (one blank ignored).
#: count=3, missing=1, mean=12, median=12, min=10, max=14,
#: sample stdev = sqrt(((10-12)^2 + 0 + (14-12)^2)/2) = sqrt(8/2) = 2 exactly.
_DESCRIBE_ROWS = [
    {"team": "alpha", "score": 10},
    {"team": "alpha", "score": 12},
    {"team": "beta", "score": 14},
    {"team": "beta", "score": None},
]


def test_describe_returns_exact_statistics():
    stats = describe(_DESCRIBE_ROWS, "score")
    assert stats["count"] == 3
    assert stats["missing"] == 1
    assert stats["mean"] == pytest.approx(12.0)
    assert stats["median"] == pytest.approx(12.0)
    assert stats["min"] == pytest.approx(10.0)
    assert stats["max"] == pytest.approx(14.0)
    assert stats["stdev"] == pytest.approx(2.0)  # exact, not rounded


def test_describe_rejects_non_numeric_column():
    with pytest.raises(ValueError, match="no numeric values"):
        describe(_DESCRIBE_ROWS, "team")


def test_describe_rejects_empty_rows_and_missing_column():
    with pytest.raises(ValueError):
        describe([], "score")
    with pytest.raises(ValueError):
        describe(_DESCRIBE_ROWS, "nope")


def test_detect_duplicates_full_row_and_by_key():
    rows = [
        {"id": 1, "city": "Oslo"},
        {"id": 2, "city": "Rome"},
        {"id": 1, "city": "Oslo"},  # exact duplicate of row 0
        {"id": 2, "city": "Milan"},  # same id, different city
    ]
    exact = detect_duplicates(rows)
    assert [d["index"] for d in exact] == [2]
    assert exact[0]["first_index"] == 0

    by_id = detect_duplicates(rows, keys=["id"])
    assert [d["index"] for d in by_id] == [2, 3]

    with pytest.raises(ValueError):
        detect_duplicates(rows, keys=["missing"])


def test_missing_values_counts_blanks_not_zero():
    rows = [
        {"a": 1, "b": ""},
        {"a": None, "b": 0},
        {"a": 3},  # missing b key entirely
    ]
    counts = missing_values(rows)
    # a: row 1 (None) missing; b: row 0 ("") and row 2 (absent) -> 2.
    # If b=0 were counted as missing, b would be 3 instead of 2.
    assert counts["a"] == 1
    assert counts["b"] == 2


def test_group_sum_totals_per_group():
    rows = [
        {"team": "alpha", "points": 10},
        {"team": "alpha", "points": 5},
        {"team": "beta", "points": 7},
        {"team": "beta", "points": None},
    ]
    totals = group_sum(rows, "team", "points")
    assert totals == {"alpha": 15.0, "beta": 7.0}


def test_group_sum_rejects_absent_columns():
    with pytest.raises(ValueError):
        group_sum(_DESCRIBE_ROWS, "team", "nope")
    with pytest.raises(ValueError):
        group_sum(_DESCRIBE_ROWS, "nope", "score")
