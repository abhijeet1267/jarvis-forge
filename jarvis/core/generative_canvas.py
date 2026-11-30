"""Generative canvas (v28): a validated document format for generated interfaces.

JARVIS can compose an interactive screen -- inputs, tables, charts, a small
calculator -- without emitting HTML, JavaScript or any other executable payload.
A canvas document is plain JSON: a list of typed nodes, each with an ``id`` and
a ``props`` object. :func:`validate_doc` is the gate. It returns *every* problem
it finds (unknown types, unknown props, duplicate ids, wrong-typed values,
unsafe expressions) instead of raising on the first, so a model can be told
exactly what to fix.

:func:`to_view` turns a valid document into a renderer-agnostic tree with
defaults and layout hints resolved. That tree is the contract the native app
can draw later; nothing in this module draws anything.

Calculator expressions are the one place where text is *interpreted*, so the
interpreter is deliberately tiny: an ``ast`` allowlist of arithmetic on numeric
literals and named inputs. Calls, attributes, subscripts, comprehensions and
names beginning with ``_`` are rejected before evaluation, and nothing is ever
passed to ``eval``. A canvas that evaluated arbitrary Python would be a
remote-code-execution bug shipped inside a generated artifact.
"""

from __future__ import annotations

import ast
import math
import re
from typing import Any, Dict, List, Mapping, Optional, Set, Union

SCHEMA = "vantage.canvas/1"
VIEW_SCHEMA = "vantage.canvas.view/1"
DOC_VERSION = 1

Number = Union[int, float]

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

#: Generous enough for real formulas, small enough that parsing stays cheap.
_MAX_EXPRESSION_LENGTH = 500
_MAX_EXPRESSION_NODES = 100
_MAX_ABS_EXPONENT = 64
_MAX_INT_BITS = 1024

#: Every node type the format understands. Anything else is a validation error.
NODE_TYPES = (
    "text",
    "heading",
    "table",
    "chart",
    "input_number",
    "input_text",
    "slider",
    "button",
    "select",
    "calculator",
    "container",
)

#: Prop specs, by node type. ``kind`` decides how a value is checked; a
#: ``default`` is filled in by :func:`to_view` so renderers never guess.
#: Every type also accepts the common prop ``span`` (see ``_SPAN_SPEC``).
NODE_SPECS: Dict[str, Dict[str, Dict[str, Any]]] = {
    "text": {
        "value": {"kind": "string", "required": True, "non_empty": True},
        "tone": {"kind": "enum", "values": ("plain", "muted", "accent"), "default": "plain"},
    },
    "heading": {
        "value": {"kind": "string", "required": True, "non_empty": True},
        "level": {"kind": "int", "min": 1, "max": 3, "default": 1},
    },
    "table": {
        "columns": {"kind": "string_list", "required": True, "min_len": 1},
        "rows": {"kind": "rows", "required": True},
        "caption": {"kind": "string"},
    },
    "chart": {
        "kind": {"kind": "enum", "values": ("bar", "line", "pie"), "required": True},
        "data": {"kind": "chart_data", "required": True},
        "title": {"kind": "string"},
    },
    "input_number": {
        "label": {"kind": "string", "required": True, "non_empty": True},
        "value": {"kind": "number"},
        "min": {"kind": "number"},
        "max": {"kind": "number"},
        "step": {"kind": "number", "min_exclusive": 0},
    },
    "input_text": {
        "label": {"kind": "string", "required": True, "non_empty": True},
        "value": {"kind": "string"},
        "placeholder": {"kind": "string"},
    },
    "slider": {
        "label": {"kind": "string", "required": True, "non_empty": True},
        "min": {"kind": "number", "default": 0},
        "max": {"kind": "number", "default": 100},
        "step": {"kind": "number", "min_exclusive": 0, "default": 1},
        "value": {"kind": "number"},
    },
    "button": {
        "label": {"kind": "string", "required": True, "non_empty": True},
        "action": {"kind": "string", "required": True, "non_empty": True},
        "style": {"kind": "enum", "values": ("primary", "secondary"), "default": "primary"},
    },
    "select": {
        "label": {"kind": "string", "required": True, "non_empty": True},
        "options": {"kind": "string_list", "required": True, "min_len": 1},
        "value": {"kind": "string"},
    },
    "calculator": {
        "label": {"kind": "string"},
        "expression": {"kind": "expression", "required": True},
    },
    "container": {
        "layout": {"kind": "enum", "values": ("vertical", "horizontal", "grid"), "default": "vertical"},
        "columns": {"kind": "int", "min": 1, "max": 6, "default": 2},
        "title": {"kind": "string"},
        "children": {"kind": "nodes", "required": True},
    },
}

_SPAN_SPEC: Dict[str, Any] = {"kind": "int", "min": 1, "max": 12, "default": 12}

#: Concrete AST classes an expression may contain. Operators are checked
#: separately so a new Python operator cannot be smuggled in by the base class.
_ALLOWED_AST = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Pow,
    ast.Mod,
    ast.UAdd,
    ast.USub,
)


class CanvasError(ValueError):
    """A canvas document is invalid or an expression was refused.

    Raised by :func:`to_view`, :func:`run_calculator` and
    :func:`evaluate_expression`; :func:`validate_doc` returns problems instead.
    """


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
def validate_doc(doc: Any) -> List[str]:
    """Return every problem with ``doc``; an empty list means it is valid.

    Never raises for malformed input: a document that is not a dict, a node
    that is a string, or a prop of the wrong type all become problems.
    """
    problems: List[str] = []
    if not isinstance(doc, dict):
        return [f"document: expected an object, got {_type_name(doc)}"]
    for key in doc:
        if key not in ("version", "title", "nodes"):
            problems.append(f"document: unknown key '{key}' (allowed: version, title, nodes)")
    if "version" not in doc:
        problems.append("document.version: required")
    elif isinstance(doc["version"], bool) or not isinstance(doc["version"], int):
        problems.append(f"document.version: expected integer, got {_type_name(doc['version'])}")
    elif doc["version"] != DOC_VERSION:
        problems.append(f"document.version: expected {DOC_VERSION}, got {doc['version']}")
    if "title" in doc and not isinstance(doc["title"], str):
        problems.append(f"document.title: expected string, got {_type_name(doc['title'])}")

    nodes = doc.get("nodes")
    if "nodes" not in doc:
        problems.append("document.nodes: required")
    elif not isinstance(nodes, list):
        problems.append(f"document.nodes: expected a list, got {_type_name(nodes)}")
    elif not nodes:
        problems.append("document.nodes: must contain at least one node")
    else:
        ids: Set[str] = set()
        for index, node in enumerate(nodes):
            _validate_node(node, f"nodes[{index}]", ids, problems)
    return problems


def _validate_node(node: Any, path: str, ids: Set[str], problems: List[str]) -> None:
    if not isinstance(node, dict):
        problems.append(f"{path}: expected an object for a node, got {_type_name(node)}")
        return
    for key in node:
        if key not in ("id", "type", "props"):
            problems.append(f"{path}: unknown key '{key}' (allowed: id, type, props)")

    node_id = node.get("id")
    if "id" not in node:
        problems.append(f"{path}: missing required key 'id'")
    elif not isinstance(node_id, str) or not _ID_RE.match(node_id):
        problems.append(f"{path}.id: expected a string matching [A-Za-z0-9_-]{{1,64}}")
    elif node_id in ids:
        problems.append(f"{path}: duplicate node id '{node_id}'")
    else:
        ids.add(node_id)

    node_type = node.get("type")
    if "type" not in node:
        problems.append(f"{path}: missing required key 'type'")
        return
    if not isinstance(node_type, str):
        problems.append(f"{path}.type: expected string, got {_type_name(node_type)}")
        return
    if node_type not in NODE_SPECS:
        allowed = ", ".join(NODE_TYPES)
        problems.append(f"{path}: unknown node type '{node_type}' (allowed: {allowed})")
        return

    if "props" not in node:
        problems.append(f"{path}: missing required key 'props'")
        return
    props = node["props"]
    if not isinstance(props, dict):
        problems.append(f"{path}.props: expected an object, got {_type_name(props)}")
        return

    spec = NODE_SPECS[node_type]
    allowed_props = set(spec) | {"span"}
    for key in props:
        if key not in allowed_props:
            problems.append(f"{path}.props: unknown prop '{key}' for type '{node_type}'")

    for key, prop_spec in spec.items():
        if key not in props:
            if prop_spec.get("required"):
                problems.append(f"{path}.props: missing required prop '{key}' for type '{node_type}'")
            continue
        _validate_value(problems, f"{path}.props.{key}", props[key], prop_spec)
    if "span" in props:
        _validate_value(problems, f"{path}.props.span", props["span"], _SPAN_SPEC)

    _check_semantics(problems, path, node_type, props)

    if node_type == "container":
        children = props.get("children")
        if isinstance(children, list):
            for index, child in enumerate(children):
                _validate_node(child, f"{path}.props.children[{index}]", ids, problems)


def _validate_value(problems: List[str], path: str, value: Any, spec: Dict[str, Any]) -> None:
    kind = spec["kind"]
    if kind == "string":
        if not isinstance(value, str):
            problems.append(f"{path}: expected string, got {_type_name(value)}")
        elif spec.get("non_empty") and not value.strip():
            problems.append(f"{path}: must not be empty")
    elif kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            problems.append(f"{path}: expected integer, got {_type_name(value)}")
        else:
            _check_bounds(problems, path, value, spec)
    elif kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            problems.append(f"{path}: expected number, got {_type_name(value)}")
        elif isinstance(value, float) and not math.isfinite(value):
            problems.append(f"{path}: expected a finite number")
        else:
            _check_bounds(problems, path, value, spec)
    elif kind == "enum":
        if value not in spec["values"]:
            allowed = ", ".join(f"'{v}'" for v in spec["values"])
            problems.append(f"{path}: expected one of {allowed}, got {value!r}")
    elif kind == "string_list":
        if not isinstance(value, list):
            problems.append(f"{path}: expected a list of strings, got {_type_name(value)}")
            return
        if len(value) < spec.get("min_len", 0):
            problems.append(f"{path}: must contain at least {spec['min_len']} item(s)")
        seen: Set[str] = set()
        for index, item in enumerate(value):
            if not isinstance(item, str):
                problems.append(f"{path}[{index}]: expected string, got {_type_name(item)}")
            elif item in seen:
                problems.append(f"{path}: duplicate entry '{item}'")
            else:
                seen.add(item)
    elif kind == "rows":
        if not isinstance(value, list):
            problems.append(f"{path}: expected a list of rows, got {_type_name(value)}")
            return
        for row_index, row in enumerate(value):
            if not isinstance(row, list):
                problems.append(f"{path}[{row_index}]: expected a list of cells, got {_type_name(row)}")
                continue
            for cell_index, cell in enumerate(row):
                if not isinstance(cell, str):
                    problems.append(
                        f"{path}[{row_index}][{cell_index}]: expected string, got {_type_name(cell)}"
                    )
    elif kind == "chart_data":
        if not isinstance(value, list):
            problems.append(f"{path}: expected a list of data points, got {_type_name(value)}")
            return
        if not value:
            problems.append(f"{path}: must contain at least one data point")
        for index, point in enumerate(value):
            point_path = f"{path}[{index}]"
            if not isinstance(point, dict):
                problems.append(f"{point_path}: expected an object with 'label' and 'value', got {_type_name(point)}")
                continue
            for key in point:
                if key not in ("label", "value"):
                    problems.append(f"{point_path}: unknown key '{key}' (allowed: label, value)")
            label = point.get("label")
            if "label" not in point:
                problems.append(f"{point_path}: missing required key 'label'")
            elif not isinstance(label, str) or not label.strip():
                problems.append(f"{point_path}.label: expected a non-empty string")
            data_value = point.get("value")
            if "value" not in point:
                problems.append(f"{point_path}: missing required key 'value'")
            elif isinstance(data_value, bool) or not isinstance(data_value, (int, float)):
                problems.append(f"{point_path}.value: expected number, got {_type_name(data_value)}")
            elif isinstance(data_value, float) and not math.isfinite(data_value):
                problems.append(f"{point_path}.value: expected a finite number")
    elif kind == "nodes":
        if not isinstance(value, list):
            problems.append(f"{path}: expected a list of nodes, got {_type_name(value)}")
    elif kind == "expression":
        if not isinstance(value, str):
            problems.append(f"{path}: expected string, got {_type_name(value)}")
            return
        for problem in _expression_problems(value):
            problems.append(f"{path}: {problem}")
    else:  # pragma: no cover - a spec bug, not user input
        problems.append(f"{path}: internal error: unknown prop kind '{kind}'")


def _check_bounds(problems: List[str], path: str, value: Number, spec: Dict[str, Any]) -> None:
    low = spec.get("min")
    high = spec.get("max")
    if low is not None and high is not None:
        if value < low or value > high:
            problems.append(f"{path}: must be between {low} and {high}, got {value}")
    elif low is not None and value < low:
        problems.append(f"{path}: must be at least {low}, got {value}")
    elif high is not None and value > high:
        problems.append(f"{path}: must be at most {high}, got {value}")
    if "min_exclusive" in spec and value <= spec["min_exclusive"]:
        problems.append(f"{path}: must be greater than {spec['min_exclusive']}, got {value}")


def _check_semantics(problems: List[str], path: str, node_type: str, props: Dict[str, Any]) -> None:
    """Cross-field checks that no single prop can express on its own."""
    if node_type == "table":
        columns = props.get("columns")
        rows = props.get("rows")
        if isinstance(columns, list) and isinstance(rows, list):
            for index, row in enumerate(rows):
                if isinstance(row, list) and len(row) != len(columns):
                    problems.append(
                        f"{path}.props.rows[{index}]: expected {len(columns)} cells to match columns, "
                        f"got {len(row)}"
                    )
    elif node_type == "select":
        options = props.get("options")
        value = props.get("value")
        if isinstance(options, list) and isinstance(value, str) and value not in options:
            problems.append(f"{path}.props.value: {value!r} is not one of the options")
    elif node_type in ("slider", "input_number"):
        low = props.get("min")
        high = props.get("max")
        value = props.get("value")
        low_ok = _is_number(low)
        high_ok = _is_number(high)
        if low_ok and high_ok and low > high:  # type: ignore[operator]
            problems.append(f"{path}.props: min ({low}) must not exceed max ({high})")
        if _is_number(value):
            if low_ok and value < low:  # type: ignore[operator]
                problems.append(f"{path}.props.value: {value} is below the minimum {low}")
            if high_ok and value > high:  # type: ignore[operator]
                problems.append(f"{path}.props.value: {value} is above the maximum {high}")


# ---------------------------------------------------------------------------
# Renderer-agnostic view
# ---------------------------------------------------------------------------
def to_view(doc: Any) -> Dict[str, Any]:
    """Return a neutral tree for a renderer, or raise :class:`CanvasError`.

    Every node carries its type, id, props with defaults resolved, and a
    ``layout`` hint (``span`` 1-12, ``flow`` ``block``/``inline``, and for a
    container ``direction`` and -- when a grid -- ``columns``). Containers nest
    their children under ``children``. The result is JSON-serializable.
    """
    problems = validate_doc(doc)
    if problems:
        raise CanvasError("document is not a valid canvas:\n- " + "\n- ".join(problems))
    return {
        "schema": VIEW_SCHEMA,
        "title": doc.get("title", ""),
        "root": {
            "id": "__canvas__",
            "type": "container",
            "props": {"layout": "vertical", "columns": 1},
            "layout": {"span": 12, "flow": "block", "direction": "vertical"},
            "children": [_view_node(node) for node in doc["nodes"]],
        },
    }


def _view_node(node: Dict[str, Any]) -> Dict[str, Any]:
    node_type = node["type"]
    raw_props = node.get("props", {})
    props = _resolved_props(node_type, raw_props)
    layout: Dict[str, Any] = {
        "span": raw_props.get("span", _SPAN_SPEC["default"]),
        "flow": "inline" if node_type == "button" else "block",
    }
    view: Dict[str, Any] = {"id": node["id"], "type": node_type, "props": props, "layout": layout}
    if node_type == "container":
        layout["direction"] = props["layout"]
        if props["layout"] == "grid":
            layout["columns"] = props["columns"]
        view["children"] = [_view_node(child) for child in raw_props["children"]]
    return view


def _resolved_props(node_type: str, props: Mapping[str, Any]) -> Dict[str, Any]:
    resolved: Dict[str, Any] = {}
    for key, spec in NODE_SPECS[node_type].items():
        if key == "children":
            continue
        if key in props:
            resolved[key] = props[key]
        elif "default" in spec:
            resolved[key] = spec["default"]
    if node_type in ("input_number", "slider") and "value" not in resolved:
        # An unspecified input starts at its lower bound, so the starting state
        # is always inside the declared range.
        resolved["value"] = resolved.get("min", 0)
    if node_type == "select" and "value" not in resolved:
        resolved["value"] = resolved["options"][0]
    return resolved


# ---------------------------------------------------------------------------
# Calculator
# ---------------------------------------------------------------------------
def collect_inputs(doc: Any) -> Dict[str, Number]:
    """Map every input node's id to its resolved value.

    Calculator expressions refer to inputs by node id, so the id of an input
    used in an expression must be a valid Python identifier (``distance``, not
    ``distance-km``).
    """
    inputs: Dict[str, Number] = {}

    def walk(nodes: Any) -> None:
        if not isinstance(nodes, list):
            return
        for node in nodes:
            if not isinstance(node, dict):
                continue
            node_id = node.get("id")
            node_type = node.get("type")
            props = node.get("props")
            if isinstance(node_id, str) and node_type in ("input_number", "slider") and isinstance(props, dict):
                inputs[node_id] = _resolved_props(node_type, props)["value"]
            elif node_type == "container" and isinstance(props, dict):
                walk(props.get("children"))

    walk(doc.get("nodes") if isinstance(doc, dict) else None)
    return inputs


def run_calculator(doc: Any, node_id: str, values: Optional[Mapping[str, Number]] = None) -> Number:
    """Evaluate the calculator node ``node_id`` against its document's inputs.

    ``values`` overrides the resolved input values, which is how a UI passes
    live slider positions without mutating the document.
    """
    problems = validate_doc(doc)
    if problems:
        raise CanvasError("document is not a valid canvas:\n- " + "\n- ".join(problems))
    node = _find_node(doc["nodes"], node_id)
    if node is None:
        raise CanvasError(f"unknown node id '{node_id}'")
    if node.get("type") != "calculator":
        raise CanvasError(f"node '{node_id}' is not a calculator (type '{node.get('type')}')")
    context = collect_inputs(doc)
    if values:
        for name, value in values.items():
            if not isinstance(name, str):
                raise CanvasError(f"input names must be strings, got {_type_name(name)}")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise CanvasError(f"input '{name}' must be a number, got {_type_name(value)}")
            if isinstance(value, float) and not math.isfinite(value):
                raise CanvasError(f"input '{name}' must be finite")
            context[name] = value
    return evaluate_expression(node["props"]["expression"], context)


def _find_node(nodes: List[Any], node_id: str) -> Optional[Dict[str, Any]]:
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("id") == node_id:
            return node
        if node.get("type") == "container":
            props = node.get("props")
            children = props.get("children") if isinstance(props, dict) else None
            found = _find_node(children, node_id) if isinstance(children, list) else None
            if found is not None:
                return found
    return None


def validate_expression(expression: Any) -> List[str]:
    """Return every problem with a calculator expression; empty means safe."""
    return list(_expression_problems(expression))


def _expression_problems(expression: Any) -> List[str]:
    if not isinstance(expression, str):
        return [f"expected string, got {_type_name(expression)}"]
    if not expression.strip():
        return ["must not be empty"]
    if len(expression) > _MAX_EXPRESSION_LENGTH:
        return [f"is longer than {_MAX_EXPRESSION_LENGTH} characters"]
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, ValueError) as exc:
        detail = getattr(exc, "msg", None) or str(exc)
        if detail == "invalid syntax":
            return ["invalid syntax"]
        return [f"invalid syntax: {detail}"]
    except RecursionError:
        return ["is nested too deeply"]

    problems: List[str] = []
    seen: Set[str] = set()

    def report(message: str) -> None:
        if message not in seen:
            seen.add(message)
            problems.append(message)

    nodes = list(ast.walk(tree))
    if len(nodes) > _MAX_EXPRESSION_NODES:
        return [f"uses more than {_MAX_EXPRESSION_NODES} components"]
    for node in nodes:
        if isinstance(node, ast.Call):
            report("calls are not allowed (found 'Call')")
        elif isinstance(node, ast.Attribute):
            report("attribute access is not allowed (found 'Attribute')")
        elif isinstance(node, ast.Name):
            if node.id.startswith("_"):
                report(f"names beginning with '_' are not allowed ('{node.id}')")
        elif isinstance(node, ast.Constant):
            value = node.value
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                report(f"only number literals are allowed, got {_type_name(value)}")
            elif isinstance(value, int) and value.bit_length() > _MAX_INT_BITS:
                report(f"integer literal is larger than {_MAX_INT_BITS} bits")
        elif not isinstance(node, _ALLOWED_AST):
            report(f"'{type(node).__name__}' is not allowed")
    return problems


def evaluate_expression(expression: str, values: Optional[Mapping[str, Number]] = None) -> Number:
    """Evaluate a calculator expression against named numeric inputs.

    Supports ``+ - * / ** %`` and parentheses over number literals and the
    names in ``values``. Anything else -- calls, attributes, imports -- is
    refused with :class:`CanvasError` before any arithmetic runs. The expression
    is interpreted from its AST; it is never passed to ``eval``.
    """
    context: Dict[str, Number] = {} if values is None else dict(values)
    problems = _expression_problems(expression)
    if problems:
        raise CanvasError("refusing calculator expression: " + "; ".join(problems))
    for name, value in context.items():
        if not isinstance(name, str):
            raise CanvasError(f"input names must be strings, got {_type_name(name)}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise CanvasError(f"input '{name}' must be a number, got {_type_name(value)}")
        if isinstance(value, float) and not math.isfinite(value):
            raise CanvasError(f"input '{name}' must be finite")
    return _evaluate(ast.parse(expression, mode="eval").body, context)


def _evaluate(node: ast.AST, values: Mapping[str, Number]) -> Number:
    if isinstance(node, ast.Constant):
        return _check_number(node.value)
    if isinstance(node, ast.Name):
        if node.id not in values:
            available = ", ".join(sorted(values)) or "none"
            raise CanvasError(f"unknown input '{node.id}' (available: {available})")
        return _check_number(values[node.id])
    if isinstance(node, ast.UnaryOp):
        operand = _evaluate(node.operand, values)
        if isinstance(node.op, ast.USub):
            return _check_number(-operand)
        return _check_number(+operand)
    if isinstance(node, ast.BinOp):
        left = _evaluate(node.left, values)
        right = _evaluate(node.right, values)
        return _apply(node.op, left, right)
    # Unreachable after _expression_problems, kept as an explicit refusal.
    raise CanvasError(f"'{type(node).__name__}' is not allowed")


def _apply(op: ast.operator, left: Number, right: Number) -> Number:
    if isinstance(op, ast.Add):
        return _check_number(left + right)
    if isinstance(op, ast.Sub):
        return _check_number(left - right)
    if isinstance(op, ast.Mult):
        return _check_number(left * right)
    if isinstance(op, ast.Div):
        if right == 0:
            raise CanvasError("division by zero")
        return _check_number(left / right)
    if isinstance(op, ast.Mod):
        if right == 0:
            raise CanvasError("modulo by zero")
        return _check_number(left % right)
    if isinstance(op, ast.Pow):
        if abs(right) > _MAX_ABS_EXPONENT:
            raise CanvasError(f"exponent {right} exceeds the limit of {_MAX_ABS_EXPONENT}")
        try:
            return _check_number(left**right)
        except (OverflowError, ZeroDivisionError) as exc:
            raise CanvasError(f"power failed: {exc}") from None
    # Unreachable: _expression_problems only admits the operators above.
    raise CanvasError(f"operator '{type(op).__name__}' is not allowed")


def _check_number(value: Any) -> Number:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CanvasError(f"result is not a number ({_type_name(value)})")
    if isinstance(value, float) and not math.isfinite(value):
        raise CanvasError("result is not finite")
    if isinstance(value, int) and value.bit_length() > _MAX_INT_BITS:
        raise CanvasError(f"result is larger than {_MAX_INT_BITS} bits")
    return value


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _is_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__