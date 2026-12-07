"""Deterministic task classifier for Vantage M1 adaptive 6-role routing.

Classifies incoming requests into one of the six canonical M1 roles:
    fast, reasoning, coding, tool, vision, deep

Designed to be fast, zero-dependency, interpretable, and safe:
- No LLM calls or network I/O.
- Vision modality is never silently dropped when images are attached.
- Greetings stay fast even in high-context sessions (F-08).
- Short or ambiguous requests never auto-select the ``deep`` role (F-08).
- Legacy ``ModelRouter`` role names are supported bidirectionally.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any, Optional

M1_ROLES: tuple[str, ...] = (
    "fast",
    "reasoning",
    "coding",
    "tool",
    "vision",
    "deep",
)

LEGACY_TO_M1_ROLE: dict[str, str] = {
    "simple_command": "fast",
    "memory": "fast",
    "conversation": "fast",
    "general": "fast",
    "planning": "reasoning",
    "complex_planning": "deep",
    "coding": "coding",
    "tool": "tool",
    "vision": "vision",
    "research": "deep",
    "deep": "deep",
}

M1_TO_LEGACY_ROLE: dict[str, str] = {
    "fast": "general",
    "reasoning": "planning",
    "coding": "coding",
    "tool": "tool",
    "vision": "vision",
    "deep": "complex_planning",
}

_VALID_COMPLEXITIES = frozenset({"low", "normal", "high"})
_VALID_LATENCY_PRIORITIES = frozenset({"high", "normal", "low"})

_HIGH_CONTEXT_TOKEN_THRESHOLD = 6000
_SHORT_QUERY_MAX_WORDS = 12
_DEEP_TEXT_MIN_WORDS = 13
_CHARS_PER_TOKEN = 4

_CODE_FENCE_RE = re.compile(r"```")
_STACK_TRACE_RE = re.compile(
    r"(?:Traceback \(most recent call last\):|"
    r'File "[^"]+", line \d+|'
    r"\b(?:SyntaxError|TypeError|ValueError|AttributeError|KeyError|IndexError|"
    r"ImportError|RuntimeError|NameError|ZeroDivisionError|AssertionError|"
    r"NullPointerException|Segmentation fault|EXC_BAD_ACCESS)\b)",
    re.IGNORECASE,
)
_CODING_SYMBOL_RE = re.compile(
    r"(?:^|\s)(?:def\s+[A-Za-z_]\w*\s*\(|class\s+[A-Za-z_]\w*[\s:(]|"
    r"import\s+[A-Za-z_]\w*|from\s+[A-Za-z_][\w.]*\s+import\s+)",
    re.MULTILINE,
)
_CODING_KEYWORD_RE = re.compile(
    r"\b(?:refactor|refactoring|debug|debugging|pytest|unittest|swiftui|"
    r"stack\s*trace|traceback|compile|compiler|linter|regex|typescript|"
    r"javascript|xcode|git\s+diff|pull\s+request|code\s+review|"
    r"unit\s+test|segfault|dockerfile|makefile|sql\s+query)\b",
    re.IGNORECASE,
)
_CODE_FILE_EXT_RE = re.compile(
    r"(?:^|[\s`'\"(/])[\w./-]*\.(?:py|swift|ts|tsx|js|jsx|rs|go|java|kt|cpp|cc|c|h|hpp|rb|sh|sql)\b",
    re.IGNORECASE,
)

_STRUCTURED_TOOL_CUE_RE = re.compile(
    r"\b(?:json\s+schema|return\s+(?:valid\s+)?json|output\s+(?:only\s+)?(?:valid\s+)?json|"
    r"structured\s+json|strict\s+json|tool\s+call|function\s+call)\b",
    re.IGNORECASE,
)

_DEEP_CUE_RE = re.compile(
    r"\b(?:multi[\s-]document|cross[\s-]document|across\s+(?:all|multiple|these)\s+documents|"
    r"architecture\s+(?:evaluation|review|audit|comparison|assessment)|"
    r"architectural\s+(?:evaluation|review|audit|comparison|assessment)|"
    r"system\s+architecture\s+(?:evaluation|review|design|audit)|"
    r"comprehensive\s+(?:audit|evaluation|analysis|review|synthesis)|"
    r"full\s+codebase\s+(?:review|audit|analysis)|"
    r"deep\s+(?:research|dive|synthesis)|literature\s+review|"
    r"synthesize\s+(?:all|multiple|these)\s+(?:documents|sources|reports|papers)|"
    r"rfc\s+(?:evaluation|review)|design\s+doc\s+review)\b",
    re.IGNORECASE,
)

_REASONING_CUE_RE = re.compile(
    r"\b(?:trade[\s-]?offs?|pros\s+and\s+cons|step[\s-]by[\s-]step|"
    r"multi[\s-]step|roadmap|migration\s+plan|plan\s+(?:out|for|the|a|how)|"
    r"planning|strategy|strategic|analyze|analyse|analysis|compare|comparison|"
    r"evaluate|evaluation|root\s+cause|explain\s+why|why\s+does|why\s+do|why\s+is|"
    r"prioritize|prioritise|decision\s+matrix|break\s+down|derive|prove|proof|"
    r"optimize|optimise|benchmark|weigh\s+the\s+options|recommend\s+between)\b",
    re.IGNORECASE,
)

_GREETING_RE = re.compile(
    r"^(?:hi|hello|hey|yo|sup|howdy|greetings|good\s+(?:morning|afternoon|evening|night)|"
    r"thanks|thank\s+you|thx|ok|okay|got\s+it|sounds\s+good|bye|goodbye|see\s+you)"
    r"(?:[\s,!?.]+(?:jarvis|vantage|there|bot|assistant))?[\s!?.]*$",
    re.IGNORECASE,
)

_DEFINITIONAL_RE = re.compile(r"^(?:what|who|define)\s+(?:is|are)\b", re.IGNORECASE)
_WORD_RE = re.compile(r"\b\w+(?:['’-]\w+)*\b")


def normalize_role(role: Optional[str]) -> Optional[str]:
    """Resolve an M1 or legacy role string into a canonical M1 role, or None."""
    if not isinstance(role, str):
        return None
    cleaned = role.strip().lower()
    if not cleaned:
        return None
    if cleaned in M1_ROLES:
        return cleaned
    return LEGACY_TO_M1_ROLE.get(cleaned)


def estimate_context_tokens(text: str, context_chars: int = 0) -> int:
    """Estimate total prompt + context token count using a 4-chars/token heuristic."""
    total_chars = max(0, int(context_chars)) + len(text)
    if total_chars <= 0:
        return 0
    return max(1, (total_chars + _CHARS_PER_TOKEN - 1) // _CHARS_PER_TOKEN)


@dataclass(frozen=True)
class TaskClassification:
    """Structured routing decision produced by :func:`classify_task`."""

    role: str
    complexity: str
    requires_tools: bool
    requires_structured_output: bool
    requires_vision: bool
    context_tokens_estimate: Optional[int]
    latency_priority: str
    confidence: float
    explanation: str
    unsupported_modality: str = ""
    user_override_applied: bool = False

    def __post_init__(self) -> None:
        if self.role not in M1_ROLES:
            raise ValueError(f"Invalid M1 role {self.role!r}; expected one of {M1_ROLES}")
        if self.complexity not in _VALID_COMPLEXITIES:
            raise ValueError(
                f"Invalid complexity {self.complexity!r}; expected one of {sorted(_VALID_COMPLEXITIES)}"
            )
        if self.latency_priority not in _VALID_LATENCY_PRIORITIES:
            raise ValueError(
                f"Invalid latency_priority {self.latency_priority!r}; "
                f"expected one of {sorted(_VALID_LATENCY_PRIORITIES)}"
            )
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be between 0.0 and 1.0, got {self.confidence!r}")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_latency_priority(latency_priority: str) -> str:
    cleaned = (latency_priority or "normal").strip().lower()
    return cleaned if cleaned in _VALID_LATENCY_PRIORITIES else "normal"


def _detect_coding_signals(text: str) -> list[str]:
    signals: list[str] = []
    if _CODE_FENCE_RE.search(text):
        signals.append("code_fence")
    if _STACK_TRACE_RE.search(text):
        signals.append("stack_trace")
    if _CODING_SYMBOL_RE.search(text):
        signals.append("code_syntax")
    if _CODE_FILE_EXT_RE.search(text):
        signals.append("code_file_extension")
    keyword_match = _CODING_KEYWORD_RE.search(text)
    if keyword_match:
        signals.append(f"keyword:{keyword_match.group(0).lower()}")
    return signals


def classify_task(
    text: str,
    *,
    has_images: bool = False,
    requires_tools: bool = False,
    requires_structured_output: bool = False,
    context_chars: int = 0,
    latency_priority: str = "normal",
    user_role_override: str = "",
    available_vision: bool = True,
) -> TaskClassification:
    """Classify a task into one of the 6 canonical Vantage M1 roles."""
    prompt = (text or "").strip()
    norm_latency = _normalize_latency_priority(latency_priority)
    tokens_est = estimate_context_tokens(prompt, context_chars=context_chars)
    words = _WORD_RE.findall(prompt)
    word_count = len(words)

    # 1. Vision safeguard: images are NEVER silently dropped.
    if has_images:
        unsupported = "" if available_vision else "vision"
        override_note = ""
        if user_role_override and normalize_role(user_role_override) not in (None, "vision"):
            override_note = (
                f" Ignored user_role_override={user_role_override!r} to preserve vision modality."
            )
        if available_vision:
            explanation = (
                "Image input detected; routed to 'vision' so visual content is not dropped."
                + override_note
            )
            confidence = 0.99
        else:
            explanation = (
                "Image input detected and requires 'vision' modality, but no vision-capable "
                "model is available (unsupported_modality='vision')."
                + override_note
            )
            confidence = 0.95

        return TaskClassification(
            role="vision",
            complexity="high" if tokens_est >= _HIGH_CONTEXT_TOKEN_THRESHOLD else "normal",
            requires_tools=requires_tools,
            requires_structured_output=requires_structured_output,
            requires_vision=True,
            context_tokens_estimate=tokens_est,
            latency_priority=norm_latency,
            confidence=confidence,
            explanation=explanation,
            unsupported_modality=unsupported,
            user_override_applied=False,
        )

    # 2. Explicit user role override (M1 or legacy role name).
    invalid_override_note = ""
    if user_role_override:
        resolved_override = normalize_role(user_role_override)
        if resolved_override is not None:
            override_requires_vision = resolved_override == "vision"
            unsupported = "vision" if (override_requires_vision and not available_vision) else ""
            complexity = (
                "low"
                if resolved_override == "fast"
                else "high"
                if resolved_override == "deep"
                else "normal"
            )
            mapping_note = (
                f" (mapped from legacy role {user_role_override.strip()!r})"
                if user_role_override.strip().lower() != resolved_override
                else ""
            )
            availability_note = (
                " Note: vision model is currently unavailable."
                if unsupported == "vision"
                else ""
            )
            return TaskClassification(
                role=resolved_override,
                complexity=complexity,
                requires_tools=requires_tools or (resolved_override == "tool"),
                requires_structured_output=requires_structured_output,
                requires_vision=override_requires_vision,
                context_tokens_estimate=tokens_est,
                latency_priority="high" if resolved_override == "fast" else norm_latency,
                confidence=1.0,
                explanation=f"Honored explicit user_role_override -> '{resolved_override}'{mapping_note}.{availability_note}",
                unsupported_modality=unsupported,
                user_override_applied=True,
            )
        invalid_override_note = f" Ignored unrecognized user_role_override={user_role_override!r}."

    # 3. Explicit tool or structured-output requirements.
    if requires_tools or requires_structured_output:
        reasons = []
        if requires_tools:
            reasons.append("requires_tools=True")
        if requires_structured_output:
            reasons.append("requires_structured_output=True")
        return TaskClassification(
            role="tool",
            complexity="normal",
            requires_tools=requires_tools,
            requires_structured_output=requires_structured_output,
            requires_vision=False,
            context_tokens_estimate=tokens_est,
            latency_priority=norm_latency,
            confidence=0.95,
            explanation=f"Routed to 'tool' because {' and '.join(reasons)}." + invalid_override_note,
        )

    # 4. Greeting safeguard BEFORE high-context deep routing (F-08).
    if not prompt or _GREETING_RE.match(prompt):
        return TaskClassification(
            role="fast",
            complexity="low",
            requires_tools=False,
            requires_structured_output=False,
            requires_vision=False,
            context_tokens_estimate=tokens_est,
            latency_priority="high",
            confidence=0.96,
            explanation="Greeting or empty utterance; routed to 'fast' with high latency priority." + invalid_override_note,
        )

    # 5. Coding indicators.
    coding_signals = _detect_coding_signals(prompt)
    if coding_signals:
        complexity = (
            "high"
            if (tokens_est >= _HIGH_CONTEXT_TOKEN_THRESHOLD or len(coding_signals) >= 3)
            else "normal"
        )
        confidence = min(0.97, 0.84 + 0.04 * len(coding_signals))
        return TaskClassification(
            role="coding",
            complexity=complexity,
            requires_tools=False,
            requires_structured_output=False,
            requires_vision=False,
            context_tokens_estimate=tokens_est,
            latency_priority=norm_latency,
            confidence=confidence,
            explanation=f"Detected coding indicators ({', '.join(coding_signals)}); routed to 'coding'." + invalid_override_note,
        )

    # 6. Deep role: high context OR unambiguous multi-document / architecture-evaluation cues.
    if tokens_est >= _HIGH_CONTEXT_TOKEN_THRESHOLD:
        return TaskClassification(
            role="deep",
            complexity="high",
            requires_tools=False,
            requires_structured_output=False,
            requires_vision=False,
            context_tokens_estimate=tokens_est,
            latency_priority="low" if norm_latency == "normal" else norm_latency,
            confidence=0.92,
            explanation=(
                f"Estimated context ({tokens_est} tokens) meets high-context threshold "
                f"(>= {_HIGH_CONTEXT_TOKEN_THRESHOLD}); routed to 'deep'."
                + invalid_override_note
            ),
        )

    deep_match = _DEEP_CUE_RE.search(prompt)
    if deep_match and word_count >= _DEEP_TEXT_MIN_WORDS and not _DEFINITIONAL_RE.match(prompt):
        return TaskClassification(
            role="deep",
            complexity="high",
            requires_tools=False,
            requires_structured_output=False,
            requires_vision=False,
            context_tokens_estimate=tokens_est,
            latency_priority="low" if norm_latency == "normal" else norm_latency,
            confidence=0.88,
            explanation=(
                f"Detected unambiguous deep-analysis cue ({deep_match.group(0)!r}) "
                f"in a {word_count}-word request; routed to 'deep'."
                + invalid_override_note
            ),
        )

    # 7. Reasoning: multi-step analysis, trade-off, or planning cues.
    reasoning_matches = _REASONING_CUE_RE.findall(prompt)
    if reasoning_matches:
        unique_cues = list(dict.fromkeys(m.lower() for m in reasoning_matches))
        complexity = "high" if (len(unique_cues) >= 3 or word_count >= 60) else "normal"
        confidence = min(0.92, 0.78 + 0.04 * len(unique_cues))
        return TaskClassification(
            role="reasoning",
            complexity=complexity,
            requires_tools=False,
            requires_structured_output=False,
            requires_vision=False,
            context_tokens_estimate=tokens_est,
            latency_priority=norm_latency,
            confidence=confidence,
            explanation=(
                f"Detected reasoning/planning cues ({', '.join(unique_cues[:4])}); "
                "routed to 'reasoning'."
                + invalid_override_note
            ),
        )

    # 8. Text-inferred structured JSON/tool requests.
    structured_match = _STRUCTURED_TOOL_CUE_RE.search(prompt)
    if structured_match:
        return TaskClassification(
            role="tool",
            complexity="normal",
            requires_tools=False,
            requires_structured_output=True,
            requires_vision=False,
            context_tokens_estimate=tokens_est,
            latency_priority=norm_latency,
            confidence=0.86,
            explanation=(
                f"Detected structured-output/tool cue ({structured_match.group(0)!r}); "
                "routed to 'tool'."
                + invalid_override_note
            ),
        )

    # 9. Short questions (<= 12 words) -> fast with high latency priority.
    if word_count <= _SHORT_QUERY_MAX_WORDS:
        return TaskClassification(
            role="fast",
            complexity="low",
            requires_tools=False,
            requires_structured_output=False,
            requires_vision=False,
            context_tokens_estimate=tokens_est,
            latency_priority="high",
            confidence=0.88,
            explanation=(
                f"Short request ({word_count} words <= {_SHORT_QUERY_MAX_WORDS}) without "
                "specialized cues; routed to 'fast' with high latency priority."
                + invalid_override_note
            ),
        )

    # 10. General fallback -> fast.
    return TaskClassification(
        role="fast",
        complexity="low" if word_count <= 40 else "normal",
        requires_tools=False,
        requires_structured_output=False,
        requires_vision=False,
        context_tokens_estimate=tokens_est,
        latency_priority=norm_latency,
        confidence=0.75,
        explanation="General request without specialized modality, coding, tool, or deep cues; routed to 'fast'." + invalid_override_note,
    )


__all__ = [
    "M1_ROLES",
    "LEGACY_TO_M1_ROLE",
    "M1_TO_LEGACY_ROLE",
    "TaskClassification",
    "classify_task",
    "estimate_context_tokens",
    "normalize_role",
]
