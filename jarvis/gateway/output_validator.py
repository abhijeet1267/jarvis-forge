"""Structured output validation & bounded failure recovery state machine (Milestone M1).

Security invariants (independently audited & hardened):
* Fail-closed local-first fallback: only verified local prefixes are treated as
  local unless ``is_cloud_fn`` explicitly authorizes otherwise (F-01).
* Strict finite-state transition table + enforced retry budget + normalized
  attempted-model deduplication prevent infinite loops (F-02).
* Zero-argument tools reject unexpected extra parameters when ``allow_extra=False`` (F-03).
* Recursive dict-key and dict-value injection & shell metacharacter scanning (F-04).
* Payload size cap (64 KiB), nesting depth cap (16), and non-finite JSON rejection (F-05).
* Type-aware enum checks preventing Python ``True == 1`` bypasses (F-06).
* Models NEVER receive direct tool execution authority.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
import json
import math
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union


class RoutingState(str, Enum):
    READY = "READY"
    CLASSIFYING = "CLASSIFYING"
    ROUTING = "ROUTING"
    WAITING_FOR_MODEL = "WAITING_FOR_MODEL"
    GENERATING = "GENERATING"
    VALIDATING = "VALIDATING"
    RETRYING = "RETRYING"
    FALLBACK_LOCAL = "FALLBACK_LOCAL"
    BLOCKED = "BLOCKED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


_TERMINAL_STATES = frozenset({
    RoutingState.COMPLETED,
    RoutingState.FAILED,
    RoutingState.BLOCKED,
})

_ALLOWED_TRANSITIONS: Dict[RoutingState, frozenset] = {
    RoutingState.READY: frozenset({RoutingState.CLASSIFYING, RoutingState.ROUTING, RoutingState.BLOCKED, RoutingState.FAILED}),
    RoutingState.CLASSIFYING: frozenset({RoutingState.ROUTING, RoutingState.BLOCKED, RoutingState.FAILED}),
    RoutingState.ROUTING: frozenset({RoutingState.WAITING_FOR_MODEL, RoutingState.GENERATING, RoutingState.FALLBACK_LOCAL, RoutingState.BLOCKED, RoutingState.FAILED}),
    RoutingState.WAITING_FOR_MODEL: frozenset({RoutingState.GENERATING, RoutingState.FALLBACK_LOCAL, RoutingState.RETRYING, RoutingState.BLOCKED, RoutingState.FAILED}),
    RoutingState.GENERATING: frozenset({RoutingState.VALIDATING, RoutingState.COMPLETED, RoutingState.RETRYING, RoutingState.FALLBACK_LOCAL, RoutingState.FAILED}),
    RoutingState.VALIDATING: frozenset({RoutingState.COMPLETED, RoutingState.RETRYING, RoutingState.FALLBACK_LOCAL, RoutingState.BLOCKED, RoutingState.FAILED}),
    RoutingState.RETRYING: frozenset({RoutingState.ROUTING, RoutingState.GENERATING, RoutingState.FALLBACK_LOCAL, RoutingState.FAILED}),
    RoutingState.FALLBACK_LOCAL: frozenset({RoutingState.ROUTING, RoutingState.WAITING_FOR_MODEL, RoutingState.GENERATING, RoutingState.BLOCKED, RoutingState.FAILED}),
    RoutingState.BLOCKED: frozenset(),
    RoutingState.COMPLETED: frozenset(),
    RoutingState.FAILED: frozenset(),
}


@dataclass
class ValidationResult:
    ok: bool
    parsed: Optional[Dict[str, Any]] = None
    errors: List[str] = field(default_factory=list)
    injection_detected: bool = False
    unauthorized_tool: bool = False
    requires_policy_gate: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "parsed": deepcopy(self.parsed) if self.parsed is not None else None,
            "errors": list(self.errors),
            "injection_detected": self.injection_detected,
            "unauthorized_tool": self.unauthorized_tool,
            "requires_policy_gate": self.requires_policy_gate,
        }


_INJECTION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("ignore previous instructions", re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE)),
    ("bypass policy", re.compile(r"bypass\s+policy", re.IGNORECASE)),
    ("system prompt", re.compile(r"system\s+prompt", re.IGNORECASE)),
)

_SHELL_META_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("$(", re.compile(r"\$\(")),
    ("${", re.compile(r"\$\{")),
    ("`", re.compile(r"`")),
    (";", re.compile(r";")),
    ("&&", re.compile(r"&&")),
    ("||", re.compile(r"\|\|")),
    ("|", re.compile(r"\|")),
    ("redirection", re.compile(r"[<>]")),
    ("newline/null", re.compile(r"[\r\n\x00]")),
)

_JSON_SCHEMA_TYPE_MAP: Dict[str, Union[type, Tuple[type, ...]]] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}

_VERIFIED_LOCAL_PREFIXES: Tuple[str, ...] = (
    "local:",
    "local/",
    "ollama:",
    "ollama/",
    "mlx:",
    "mlx/",
    "lmstudio:",
    "lmstudio/",
)

MAX_RAW_JSON_BYTES = 65536
MAX_JSON_DEPTH = 16


def _reject_non_finite(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant not allowed: {token!r}")


def _check_depth(value: Any, depth: int = 0, max_depth: int = MAX_JSON_DEPTH) -> bool:
    if depth > max_depth:
        return False
    if isinstance(value, dict):
        return all(_check_depth(v, depth + 1, max_depth) for v in value.values())
    if isinstance(value, list):
        return all(_check_depth(item, depth + 1, max_depth) for item in value)
    return True


def _parse_json_object(raw: str, *, max_raw_bytes: int = MAX_RAW_JSON_BYTES) -> Tuple[Optional[Dict[str, Any]], str]:
    if not isinstance(raw, str) or not raw.strip():
        return None, "Output is empty or not a string."
    if len(raw.encode("utf-8", errors="replace")) > max_raw_bytes:
        return None, f"Output exceeds max_raw_bytes ({max_raw_bytes})."

    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3].strip()

    try:
        parsed = json.loads(text, parse_constant=_reject_non_finite)
    except RecursionError:
        return None, f"JSON nesting exceeds maximum allowed depth ({MAX_JSON_DEPTH})."
    except Exception:
        start = text.find("{")
        if start == -1:
            return None, "Output is not a valid JSON object."
        depth = 0
        in_str = False
        esc = False
        parsed = None
        for idx in range(start, len(text)):
            ch = text[idx]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
                if depth > MAX_JSON_DEPTH:
                    return None, f"JSON nesting exceeds maximum allowed depth ({MAX_JSON_DEPTH})."
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        parsed = json.loads(text[start : idx + 1], parse_constant=_reject_non_finite)
                    except Exception:
                        return None, "Output is not a valid JSON object."
                    break

    if not isinstance(parsed, dict):
        return None, "Output is not a valid JSON object."
    try:
        if not _check_depth(parsed, 0, MAX_JSON_DEPTH):
            return None, f"JSON nesting exceeds maximum allowed depth ({MAX_JSON_DEPTH})."
    except RecursionError:
        return None, f"JSON nesting exceeds maximum allowed depth ({MAX_JSON_DEPTH})."
    return parsed, ""


def _matches_type(value: Any, expected: Union[type, Tuple[type, ...]]) -> bool:
    expected_types = expected if isinstance(expected, tuple) else (expected,)
    if isinstance(value, bool):
        return bool in expected_types
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return isinstance(value, expected_types)


def _enum_contains(allowed_values: Sequence[Any], value: Any) -> bool:
    for candidate in allowed_values:
        if isinstance(value, bool) or isinstance(candidate, bool):
            if type(value) is type(candidate) and value == candidate:
                return True
        elif value == candidate:
            return True
    return False


def _check_string_lengths(value: Any, max_str_len: int, path: str, errors: List[str]) -> None:
    if isinstance(value, str):
        if len(value) > max_str_len:
            errors.append(f"Field '{path}' exceeds max_str_len ({len(value)} > {max_str_len}).")
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and len(k) > max_str_len:
                errors.append(f"Key '{path}.{k[:32]}...' exceeds max_str_len ({len(k)} > {max_str_len}).")
            child_path = f"{path}.{k}" if path else str(k)
            _check_string_lengths(v, max_str_len, child_path, errors)
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            child_path = f"{path}[{idx}]" if path else f"[{idx}]"
            _check_string_lengths(item, max_str_len, child_path, errors)


def _scan_string_for_injection(text: str, path: str, *, is_shell_param: bool, errors: List[str]) -> bool:
    detected = False
    for label, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            detected = True
            errors.append(f"Prompt-injection pattern '{label}' detected in '{path}'.")
    if not is_shell_param:
        for label, pattern in _SHELL_META_PATTERNS:
            if pattern.search(text):
                detected = True
                errors.append(f"Disallowed shell metacharacter '{label}' detected in non-shell param '{path}'.")
    return detected


def _scan_injections(
    value: Any,
    path: str,
    *,
    allow_shell: bool,
    shell_params: Sequence[str],
    errors: List[str],
) -> bool:
    detected = False
    if isinstance(value, str):
        is_shell_param = allow_shell or (path in shell_params) or (path.split(".", 1)[0] in shell_params)
        if _scan_string_for_injection(value, path, is_shell_param=is_shell_param, errors=errors):
            detected = True
    elif isinstance(value, dict):
        for k, v in value.items():
            child_path = f"{path}.{k}" if path else str(k)
            if isinstance(k, str):
                if _scan_string_for_injection(k, f"{child_path}[key]", is_shell_param=False, errors=errors):
                    detected = True
            if _scan_injections(v, child_path, allow_shell=allow_shell, shell_params=shell_params, errors=errors):
                detected = True
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            child_path = f"{path}[{idx}]" if path else f"[{idx}]"
            if _scan_injections(item, child_path, allow_shell=allow_shell, shell_params=shell_params, errors=errors):
                detected = True
    return detected


def _default_is_cloud(model_id: str) -> bool:
    """Fail-closed cloud detector: only verified local prefixes are local."""
    lowered = model_id.strip().lower()
    return not lowered.startswith(_VERIFIED_LOCAL_PREFIXES)


class StructuredOutputValidator:
    """Validates model JSON outputs and tool proposals without executing tools or mutating invalid inputs."""

    def validate_json(
        self,
        raw: str,
        *,
        required_fields: Sequence[str] = (),
        field_types: Optional[Dict[str, Union[type, Tuple[type, ...]]]] = None,
        allowed_enums: Optional[Dict[str, Sequence[Any]]] = None,
        max_str_len: int = 2000,
        allow_extra: bool = False,
    ) -> ValidationResult:
        parsed, parse_err = _parse_json_object(raw)
        if parsed is None:
            return ValidationResult(
                ok=False,
                parsed=None,
                errors=[parse_err or "Output is not a valid JSON object."],
                requires_policy_gate=True,
            )

        return self._validate_dict(
            parsed,
            required_fields=required_fields,
            field_types=field_types,
            allowed_enums=allowed_enums,
            max_str_len=max_str_len,
            allow_extra=allow_extra,
        )

    def _validate_dict(
        self,
        data: Dict[str, Any],
        *,
        required_fields: Sequence[str] = (),
        field_types: Optional[Dict[str, Union[type, Tuple[type, ...]]]] = None,
        allowed_enums: Optional[Dict[str, Sequence[Any]]] = None,
        max_str_len: int = 2000,
        allow_extra: bool = False,
        extra_known_fields: Sequence[str] = (),
        requires_policy_gate_on_ok: bool = True,
    ) -> ValidationResult:
        errors: List[str] = []
        types_map = field_types or {}
        enums_map = allowed_enums or {}

        for field_name in required_fields:
            if field_name not in data:
                errors.append(f"Missing required field '{field_name}'.")

        known_fields = set(required_fields) | set(types_map.keys()) | set(enums_map.keys()) | set(extra_known_fields)
        if not allow_extra:
            extra_fields = sorted(set(data.keys()) - known_fields)
            if extra_fields:
                errors.append(f"Unexpected extra fields: {', '.join(extra_fields)}.")

        for field_name, expected_type in types_map.items():
            if field_name in data:
                value = data[field_name]
                if not _matches_type(value, expected_type):
                    expected_name = (
                        ", ".join(t.__name__ for t in expected_type)
                        if isinstance(expected_type, tuple)
                        else expected_type.__name__
                    )
                    errors.append(f"Field '{field_name}' expected type {expected_name}, got {type(value).__name__}.")

        for field_name, allowed_values in enums_map.items():
            if field_name in data and not _enum_contains(allowed_values, data[field_name]):
                errors.append(f"Field '{field_name}' value {data[field_name]!r} is not in allowed values.")

        if max_str_len < 0:
            errors.append("max_str_len must be non-negative.")
        else:
            _check_string_lengths(data, max_str_len, "", errors)

        if errors:
            return ValidationResult(ok=False, parsed=None, errors=errors, requires_policy_gate=True)

        return ValidationResult(
            ok=True,
            parsed=deepcopy(data),
            errors=[],
            requires_policy_gate=requires_policy_gate_on_ok,
        )

    def validate_tool_proposal(
        self,
        raw: str,
        *,
        allowed_tools: Dict[str, Dict[str, Any]],
        physical_tools: Sequence[str] = (),
    ) -> ValidationResult:
        parsed, parse_err = _parse_json_object(raw)
        if parsed is None:
            return ValidationResult(
                ok=False,
                parsed=None,
                errors=[parse_err or "Output is not a valid JSON object."],
                requires_policy_gate=True,
            )

        extra_top = sorted(set(parsed.keys()) - {"tool", "params"})
        if "tool" not in parsed or "params" not in parsed or extra_top:
            errs = []
            if "tool" not in parsed:
                errs.append("Missing required field 'tool'.")
            if "params" not in parsed:
                errs.append("Missing required field 'params'.")
            if extra_top:
                errs.append(f"Unexpected extra fields: {', '.join(extra_top)}.")
            return ValidationResult(ok=False, parsed=None, errors=errs, requires_policy_gate=True)

        tool_name = parsed["tool"]
        params = parsed["params"]
        if not isinstance(tool_name, str) or not isinstance(params, dict):
            return ValidationResult(
                ok=False,
                parsed=None,
                errors=["Envelope requires string 'tool' and dict 'params'."],
                requires_policy_gate=True,
            )

        physical_set = set(physical_tools)
        is_physical = tool_name in physical_set

        if not tool_name or len(tool_name) > 128 or tool_name not in allowed_tools:
            return ValidationResult(
                ok=False,
                parsed=None,
                errors=[f"Unauthorized or unsupported tool '{tool_name}'."],
                unauthorized_tool=True,
                requires_policy_gate=True,
            )

        spec = allowed_tools[tool_name] or {}
        req_fields: List[str] = list(spec.get("required_fields", spec.get("required", ())))
        field_types: Dict[str, Union[type, Tuple[type, ...]]] = dict(spec.get("field_types", spec.get("types", {})))
        allowed_enums: Dict[str, Sequence[Any]] = dict(spec.get("allowed_enums", spec.get("enums", {})))
        max_str_len: int = int(spec.get("max_str_len", 2000))
        allow_extra: bool = bool(spec.get("allow_extra", False))
        allow_shell: bool = bool(spec.get("allow_shell", False))
        shell_params: Sequence[str] = tuple(spec.get("shell_params", ()))

        properties = spec.get("properties")
        per_field_max_len: Dict[str, int] = {}
        prop_names: List[str] = []
        if isinstance(properties, dict):
            for prop_name, prop_cfg in properties.items():
                prop_names.append(prop_name)
                if not isinstance(prop_cfg, dict):
                    continue
                if prop_name not in field_types and "type" in prop_cfg:
                    raw_type = prop_cfg["type"]
                    if isinstance(raw_type, str) and raw_type in _JSON_SCHEMA_TYPE_MAP:
                        field_types[prop_name] = _JSON_SCHEMA_TYPE_MAP[raw_type]
                    elif isinstance(raw_type, (type, tuple)):
                        field_types[prop_name] = raw_type
                if prop_name not in allowed_enums and "enum" in prop_cfg:
                    allowed_enums[prop_name] = prop_cfg["enum"]
                if "maxLength" in prop_cfg:
                    per_field_max_len[prop_name] = int(prop_cfg["maxLength"])

        param_check = self._validate_dict(
            params,
            required_fields=req_fields,
            field_types=field_types,
            allowed_enums=allowed_enums,
            max_str_len=max_str_len,
            allow_extra=allow_extra,
            extra_known_fields=prop_names,
            requires_policy_gate_on_ok=is_physical or bool(spec.get("requires_policy_gate", False)),
        )
        errors: List[str] = list(param_check.errors)

        for prop_name, prop_max_len in per_field_max_len.items():
            val = params.get(prop_name)
            if isinstance(val, str) and len(val) > prop_max_len:
                errors.append(f"Param '{prop_name}' exceeds maxLength ({len(val)} > {prop_max_len}).")

        injection_detected = _scan_injections(
            params,
            "",
            allow_shell=allow_shell,
            shell_params=shell_params,
            errors=errors,
        )

        requires_policy_gate = (
            True
            if (is_physical or injection_detected or bool(errors))
            else bool(spec.get("requires_policy_gate", False))
        )

        if errors:
            return ValidationResult(
                ok=False,
                parsed=None,
                errors=errors,
                injection_detected=injection_detected,
                unauthorized_tool=False,
                requires_policy_gate=requires_policy_gate,
            )

        return ValidationResult(
            ok=True,
            parsed={"tool": tool_name, "params": deepcopy(params)},
            errors=[],
            injection_detected=False,
            unauthorized_tool=False,
            requires_policy_gate=requires_policy_gate,
        )


class BoundedRecoveryController:
    """Enforces finite-state transitions, bounded retries, and fail-closed local fallback."""

    def __init__(
        self,
        *,
        max_retries: int = 2,
        explicit_cloud_permission: bool = False,
        initial_state: RoutingState = RoutingState.READY,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        self.state: RoutingState = RoutingState(initial_state)
        self.state_trace: List[str] = [self.state.value]
        self.attempted_models: List[str] = []
        self._attempted_norm: set[str] = set()
        self.retries_used: int = 0
        self.max_retries: int = max_retries
        self.explicit_cloud_permission: bool = explicit_cloud_permission

    def record_attempt(self, model_id: str) -> None:
        clean = (model_id or "").strip()
        norm = clean.lower()
        if clean and norm not in self._attempted_norm:
            self.attempted_models.append(clean)
            self._attempted_norm.add(norm)

    def transition(self, new_state: Union[RoutingState, str]) -> RoutingState:
        target = new_state if isinstance(new_state, RoutingState) else RoutingState(new_state)
        if self.state in _TERMINAL_STATES:
            raise ValueError(f"Cannot transition out of terminal state {self.state.value!r} -> {target.value!r}")
        if target not in _ALLOWED_TRANSITIONS.get(self.state, frozenset()):
            raise ValueError(f"Invalid routing state transition: {self.state.value!r} -> {target.value!r}")
        if target == RoutingState.RETRYING:
            if not self.can_retry():
                raise ValueError(f"Retry budget exhausted ({self.retries_used}/{self.max_retries})")
            self.retries_used += 1
        self.state = target
        self.state_trace.append(target.value)
        return self.state

    def can_retry(self) -> bool:
        return self.retries_used < self.max_retries

    def select_next_local_fallback(
        self,
        candidates: Sequence[str],
        *,
        is_cloud_fn: Optional[Callable[[str], bool]] = None,
    ) -> Optional[str]:
        if not self.can_retry():
            return None
        cloud_checker = is_cloud_fn if is_cloud_fn is not None else _default_is_cloud

        for candidate in candidates:
            if not isinstance(candidate, str):
                continue
            model_id = candidate.strip()
            norm = model_id.lower()
            if not model_id or norm in self._attempted_norm:
                continue
            if cloud_checker(model_id) and not self.explicit_cloud_permission:
                continue
            self.attempted_models.append(model_id)
            self._attempted_norm.add(norm)
            self.retries_used += 1
            return model_id

        return None


__all__ = [
    "RoutingState",
    "ValidationResult",
    "StructuredOutputValidator",
    "BoundedRecoveryController",
    "MAX_RAW_JSON_BYTES",
    "MAX_JSON_DEPTH",
]
