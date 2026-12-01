"""Tests for the generative canvas document format.

The contract under test:

* :func:`jarvis.core.generative_canvas.validate_doc` returns every problem with
  a document -- unknown types, unknown props, duplicate ids, wrong-typed values
  -- rather than raising on the first.
* :func:`jarvis.core.generative_canvas.to_view` resolves a valid document into
  a renderer-agnostic tree a native app can draw.
* :func:`jarvis.core.generative_canvas.run_calculator` evaluates a small
  arithmetic expression over named inputs, with real numbers.
* The expression evaluator refuses calls, imports and attribute access. A
  generated artifact that could evaluate arbitrary Python would be an RCE.
"""

from __future__ import annotations

import json

import pytest

from jarvis.core.generative_canvas import (
    CanvasError,
    collect_inputs,
    evaluate_expression,
    run_calculator,
    to_view,
    validate_doc,
    validate_expression,
)

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------
def good_doc() -> dict:
    """A document touching every interesting node type."""
    return {
        "version": 1,
        "title": "Trip budget",
        "nodes": [
            {"id": "intro", "type": "heading", "props": {"value": "Trip budget", "level": 1}},
            {"id": "note", "type": "text", "props": {"value": "Adjust the values below."}},
            {
                "id": "days",
                "type": "slider",
                "props": {"label": "Days", "min": 1, "max": 30, "step": 1, "value": 5},
            },
            {
                "id": "per_day",
                "type": "input_number",
                "props": {"label": "Cost per day", "value": 120},
            },
            {
                "id": "currency",
                "type": "select",
                "props": {"label": "Currency", "options": ["EUR", "USD"], "value": "EUR"},
            },
            {"id": "name", "type": "input_text", "props": {"label": "Who", "placeholder": "Name"}},
            {
                "id": "breakdown",
                "type": "table",
                "props": {
                    "columns": ["Item", "Cost"],
                    "rows": [["Hotel", "600"], ["Food", "300"]],
                },
            },
            {
                "id": "spend",
                "type": "chart",
                "props": {
                    "kind": "bar",
                    "title": "Spending",
                    "data": [{"label": "Hotel", "value": 600}, {"label": "Food", "value": 300}],
                },
            },
            {
                "id": "total",
                "type": "calculator",
                "props": {"label": "Total", "expression": "days * per_day"},
            },
            {"id": "go", "type": "button", "props": {"label": "Book", "action": "book_trip"}},
            {
                "id": "panel",
                "type": "container",
                "props": {
                    "layout": "grid",
                    "columns": 2,
                    "title": "Details",
                    "children": [
                        {"id": "inner_text", "type": "text", "props": {"value": "Nested"}},
                    ],
                },
            },
        ],
    }


# ---------------------------------------------------------------------------
# Validation: accepted document
# ---------------------------------------------------------------------------
def test_valid_document_has_no_problems():
    assert validate_doc(good_doc()) == []


def test_validate_doc_reports_problems_as_a_list_not_an_exception():
    problems = validate_doc(
        {
            "version": 1,
            "nodes": [
                {"id": "a", "type": "iframe", "props": {}},
                {"id": "a", "type": "text", "props": {"value": "hi", "bogus": 1}},
                {"id": "c", "type": "slider", "props": {"label": "x", "min": "0"}},
            ],
        }
    )
    # Every problem is collected, rather than the first one aborting the walk.
    assert isinstance(problems, list)
    assert len(problems) >= 4


def test_validate_doc_handles_non_document_input():
    assert validate_doc("not a document")
    assert validate_doc(None)
    assert validate_doc({"version": 1, "nodes": "nope"})


# ---------------------------------------------------------------------------
# Validation: rejected documents (specific messages)
# ---------------------------------------------------------------------------
def test_rejects_unknown_node_type():
    doc = {"version": 1, "nodes": [{"id": "a", "type": "iframe", "props": {"src": "x"}}]}
    problems = validate_doc(doc)
    assert any("unknown node type 'iframe'" in p for p in problems), problems


def test_rejects_unknown_prop():
    doc = {"version": 1, "nodes": [{"id": "a", "type": "text", "props": {"value": "x", "onclick": "alert(1)"}}]}
    problems = validate_doc(doc)
    assert any("unknown prop 'onclick' for type 'text'" in p for p in problems), problems


def test_rejects_duplicate_ids():
    doc = {
        "version": 1,
        "nodes": [
            {"id": "same", "type": "text", "props": {"value": "one"}},
            {"id": "same", "type": "text", "props": {"value": "two"}},
        ],
    }
    problems = validate_doc(doc)
    assert any("duplicate node id 'same'" in p for p in problems), problems


def test_rejects_duplicate_ids_across_nesting():
    doc = {
        "version": 1,
        "nodes": [
            {"id": "x", "type": "text", "props": {"value": "outer"}},
            {
                "id": "box",
                "type": "container",
                "props": {"children": [{"id": "x", "type": "text", "props": {"value": "inner"}}]},
            },
        ],
    }
    problems = validate_doc(doc)
    assert any("duplicate node id 'x'" in p for p in problems), problems


def test_rejects_wrong_typed_prop():
    doc = {"version": 1, "nodes": [{"id": "a", "type": "slider", "props": {"label": "x", "min": "0"}}]}
    problems = validate_doc(doc)
    assert any("expected number, got string" in p for p in problems), problems


def test_rejects_boolean_where_number_expected():
    # bool is an int subclass in Python; the validator must not accept it.
    doc = {"version": 1, "nodes": [{"id": "a", "type": "slider", "props": {"label": "x", "value": True}}]}
    problems = validate_doc(doc)
    assert any("expected number, got boolean" in p for p in problems), problems


def test_rejects_missing_required_prop():
    doc = {"version": 1, "nodes": [{"id": "a", "type": "heading", "props": {"level": 2}}]}
    problems = validate_doc(doc)
    assert any("missing required prop 'value' for type 'heading'" in p for p in problems), problems


def test_rejects_table_row_width_mismatch():
    doc = {
        "version": 1,
        "nodes": [
            {
                "id": "t",
                "type": "table",
                "props": {"columns": ["A", "B"], "rows": [["only-one"]]},
            }
        ],
    }
    problems = validate_doc(doc)
    assert any("expected 2 cells to match columns, got 1" in p for p in problems), problems


# ---------------------------------------------------------------------------
# Renderer-agnostic view
# ---------------------------------------------------------------------------
def test_to_view_renders_a_valid_document():
    view = to_view(good_doc())
    assert view["schema"] == "vantage.canvas.view/1"
    assert view["title"] == "Trip budget"
    root = view["root"]
    assert root["type"] == "container"
    assert [child["id"] for child in root["children"]] == [
        "intro",
        "note",
        "days",
        "per_day",
        "currency",
        "name",
        "breakdown",
        "spend",
        "total",
        "go",
        "panel",
    ]


def test_to_view_resolves_layout_and_defaults():
    view = to_view(good_doc())
    by_id = {child["id"]: child for child in view["root"]["children"]}

    assert by_id["go"]["layout"]["flow"] == "inline"
    assert by_id["total"]["layout"]["flow"] == "block"
    assert by_id["total"]["layout"]["span"] == 12

    # A slider with no value starts at its minimum, always inside its range.
    assert by_id["days"]["props"]["value"] == 5
    # A select with no value starts at its first option.
    assert by_id["currency"]["props"]["value"] == "EUR"
    # A text node with no tone gets the documented default.
    assert by_id["note"]["props"]["tone"] == "plain"

    panel = by_id["panel"]
    assert panel["layout"]["direction"] == "grid"
    assert panel["layout"]["columns"] == 2
    assert panel["children"][0]["id"] == "inner_text"


def test_to_view_span_override_is_honoured():
    doc = {"version": 1, "nodes": [{"id": "half", "type": "text", "props": {"value": "x", "span": 6}}]}
    view = to_view(doc)
    assert view["root"]["children"][0]["layout"]["span"] == 6


def test_to_view_is_json_serializable():
    encoded = json.dumps(to_view(good_doc()))
    assert "vantage.canvas.view/1" in encoded


def test_to_view_refuses_invalid_documents():
    with pytest.raises(CanvasError) as excinfo:
        to_view({"version": 1, "nodes": [{"id": "a", "type": "iframe", "props": {}}]})
    assert "unknown node type 'iframe'" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Calculator: real arithmetic
# ---------------------------------------------------------------------------
def test_calculator_constant_arithmetic():
    # 2 + 3*4 == 14, and parentheses change precedence.
    assert evaluate_expression("2 + 3 * 4") == 14
    assert evaluate_expression("(2 + 3) * 4") == 20
    assert evaluate_expression("7 % 4") == 3
    assert evaluate_expression("2 ** 10") == 1024
    assert evaluate_expression("-5 + 2") == -3
    assert evaluate_expression("10 / 4") == 2.5


def test_calculator_uses_named_inputs():
    assert evaluate_expression("price * qty", {"price": 3, "qty": 5}) == 15


def calculator_doc() -> dict:
    return {
        "version": 1,
        "title": "Total",
        "nodes": [
            {"id": "qty", "type": "slider", "props": {"label": "Quantity", "min": 0, "max": 10, "value": 2}},
            {"id": "price", "type": "input_number", "props": {"label": "Unit price", "value": 3}},
            {"id": "total", "type": "calculator", "props": {"label": "Total", "expression": "price * qty"}},
        ],
    }


def test_calculator_document_runs_with_its_own_inputs():
    assert validate_doc(calculator_doc()) == []
    # qty defaults to 2, price to 3 -> 6, computed from the document itself.
    assert run_calculator(calculator_doc(), "total") == 6


def test_slider_value_feeds_the_calculation():
    doc = calculator_doc()
    # A live slider position overrides the document's stored value.
    assert run_calculator(doc, "total", values={"qty": 7}) == 21
    assert run_calculator(doc, "total", values={"qty": 0, "price": 9}) == 0


def test_calculator_collects_inputs_from_nested_nodes():
    doc = {
        "version": 1,
        "nodes": [
            {
                "id": "box",
                "type": "container",
                "props": {
                    "children": [
                        {"id": "a", "type": "input_number", "props": {"label": "A", "value": 4}},
                        {"id": "b", "type": "slider", "props": {"label": "B", "min": 1, "max": 9, "value": 6}},
                    ]
                },
            },
            {"id": "sum", "type": "calculator", "props": {"expression": "a + b"}},
        ],
    }
    assert collect_inputs(doc) == {"a": 4, "b": 6}
    assert run_calculator(doc, "sum") == 10


def test_calculator_unknown_input_is_a_clear_refusal():
    with pytest.raises(CanvasError) as excinfo:
        evaluate_expression("missing + 1", {})
    assert "unknown input 'missing'" in str(excinfo.value)


def test_calculator_division_by_zero_is_refused():
    with pytest.raises(CanvasError) as excinfo:
        evaluate_expression("1 / 0")
    assert "division by zero" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Calculator: safety. This is the load-bearing test.
# ---------------------------------------------------------------------------
DANGEROUS_EXPRESSIONS = [
    '__import__("os").system("echo pwned")',
    'open("/etc/passwd")',
    '__builtins__["eval"]("1+1")',
    "().__class__.__bases__[0].__subclasses__()",
    "x.__class__",
]


@pytest.mark.parametrize("expression", DANGEROUS_EXPRESSIONS)
def test_calculator_refuses_code_execution(expression):
    with pytest.raises(CanvasError) as excinfo:
        evaluate_expression(expression, {"x": 1})
    message = str(excinfo.value)
    assert "refusing calculator expression" in message


def test_import_and_system_call_is_not_executed(tmp_path):
    # If the evaluator ever ran the call, this file would exist. It must not.
    marker = tmp_path / "pwned"
    expression = f'__import__("pathlib").Path("{marker}").write_text("pwned")'
    with pytest.raises(CanvasError):
        evaluate_expression(expression, {})
    assert not marker.exists()


def test_validate_doc_flags_dangerous_expression_in_a_calculator():
    doc = {
        "version": 1,
        "nodes": [
            {
                "id": "calc",
                "type": "calculator",
                "props": {"expression": '__import__("os").system("echo pwned")'},
            }
        ],
    }
    problems = validate_doc(doc)
    assert any("calls are not allowed" in p for p in problems), problems


def test_validate_expression_accepts_arithmetic_and_rejects_calls():
    assert validate_expression("(a + b) * 2 ** 3 % 5 - 1") == []
    assert validate_expression('open("/etc/passwd")')
    assert validate_expression("__import__('os')")
    assert validate_expression("a.b")
    assert validate_expression("1 if 1 else 2")
    assert validate_expression("[1, 2]")
    assert validate_expression("lambda: 1")


def test_calculator_huge_exponent_is_refused():
    with pytest.raises(CanvasError) as excinfo:
        evaluate_expression("2 ** 100000")
    assert "exponent" in str(excinfo.value)


def test_calculator_deeply_nested_or_long_expressions_are_refused():
    # Each of these stays under the 500-character limit but would recurse deep
    # enough to matter, so the parser and the component cap must stop them.
    with pytest.raises(CanvasError):
        evaluate_expression("(" * 499 + "1" + ")" * 499)
    with pytest.raises(CanvasError) as excinfo:
        evaluate_expression("-" * 400 + "1")
    assert "more than 100 components" in str(excinfo.value)
    with pytest.raises(CanvasError) as excinfo:
        evaluate_expression("1" * 501)
    assert "longer than 500 characters" in str(excinfo.value)


def test_calculator_true_division_result_is_not_a_bool():
    # bools are refused as inputs and results; arithmetic on them is refused too.
    with pytest.raises(CanvasError):
        evaluate_expression("True + 1")