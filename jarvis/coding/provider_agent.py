"""Provider-backed code fixes (v2.81).

``jarvis/tools/coding_agent.py`` drives a ``claude`` CLI that is not installed on
this machine, and its failure to say so is correct. This module is the *second*
way to get a fix proposed: instead of a local agent binary it asks whichever model
provider the settings already name (``gateway.providers.select_provider``), turns
the model's answer into a structured change, and hands that change to the same
``coding.changes`` primitives the rest of the workspace uses.

The safety rules are the same ones ``coding.py`` states, enforced structurally:

* **the model proposes; a person applies.** :func:`propose_code_fix` returns a
  diff and writes nothing. Applying is a separate tool (:func:`apply_code_fix`),
  and it is confirmation-gated exactly as ``apply_code_change`` is, so the
  permission engine — not the model — is the door.
* **no shell execution and no writes outside the workspace.** There is no process
  spawn here and every path goes through :meth:`Workspace.contain` /
  ``changes.propose``, which refuse anything that escapes the root.
* **bounded context.** Files are truncated before they are put in the prompt, and
  the number of files is capped, so a large repository cannot turn one question
  into an unbounded (and unboundedly expensive) request.
* **an honest failure when there is no provider.** An unconfigured provider is a
  prerequisite that has not been met, said as such — never a fabricated change.

No part of this reads or logs the API key; the provider adapter redacts it from
its own errors, and nothing here prints ``provider.api_key``.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ..core.models import RiskLevel, ToolSpec
from ..logging_setup import get_logger
from .changes import ProposedChange, apply, propose
from .repo import describe
from .workspace import Workspace, walk_source
from ..tools.base import ToolContext, fail, ok

log = get_logger("coding.provider_agent")

PROPOSE_TOOL = "propose_code_fix"
APPLY_TOOL = "apply_code_fix"

#: A model that writes code can take a while. Bounded so a wedged vendor cannot
#: hold a request open indefinitely; the value matches the CLI path's generous
#: budget while staying well under an HTTP idle limit.
PROVIDER_TIMEOUT_S = 90.0

#: How much of one file may go into the prompt, and how many files in total.
#: These bound the request regardless of how large the workspace is.
MAX_FILE_CHARS = 12_000
MAX_CONTEXT_FILES = 8

#: Paths named in a goal, e.g. "fix tests/test_x.py". Kept deliberately loose;
#: every match is still validated by :meth:`Workspace.contain` before it is read.
_PATH_RE = re.compile(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+")

_SYSTEM_PROMPT = (
    "You are a precise code-fixing assistant. You are given a coding goal and the "
    "contents of the relevant files in a repository. Propose the smallest change "
    "that achieves the goal. Reply with ONE JSON object and nothing else, in exactly "
    "this shape:\n"
    '{"path": "<path relative to the repository root>", '
    '"old": "<exact text copied verbatim from the file, to be replaced>", '
    '"new": "<the replacement text>", '
    '"rationale": "<one or two sentences>"}\n'
    "Rules: `old` must appear character-for-character in the named file (copy it, do "
    "not paraphrase). `path` must be one of the files you were shown. Do not wrap the "
    "JSON in markdown. Do not propose changes to more than one file."
)


# ---------------------------------------------------------------------------
# Gathering bounded context
# ---------------------------------------------------------------------------
def _read_bounded(path, limit: int = MAX_FILE_CHARS) -> str:
    """Read at most ``limit`` characters; say so when the file was longer."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if len(text) > limit:
        return text[:limit] + f"\n# ...[truncated: file is {len(text)} chars]\n"
    return text


def _explicit_paths(goal: str, workspace: Workspace) -> List[str]:
    """Files the goal names by path, that actually exist inside the workspace."""
    seen: List[str] = []
    for match in _PATH_RE.findall(goal or ""):
        target = workspace.contain(match)
        if target is not None and target.is_file():
            relative = workspace.relative(target)
            if relative not in seen:
                seen.append(relative)
    return seen


def _keyword_paths(goal: str, workspace: Workspace, exclude: List[str]) -> List[str]:
    """Source files mentioning identifiers from the goal.

    A cheap relevance filter: split the goal into long-ish words, then prefer files
    whose contents contain the most of them. This is what lets a goal like "the add
    function returns the wrong value" pull in the module that defines ``add`` without
    a full-text index.
    """
    words = {w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", goal or "")}
    if not words:
        return []

    scored: List[Tuple[int, str]] = []
    for path in walk_source(workspace.root):
        relative = workspace.relative(path)
        if relative in exclude:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        hits = sum(1 for word in words if word in text)
        if hits:
            scored.append((hits, relative))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [relative for _, relative in scored]


def _gather_context(
    workspace: Workspace, goal: str, extra_paths: str = ""
) -> List[Tuple[str, str]]:
    """``[(relative_path, bounded_text), ...]`` for the prompt, capped and ordered.

    Explicitly named files come first (the goal said they matter), then files whose
    contents match the goal's identifiers, then — only if there is room and nothing
    more specific — the first few source files. Never more than
    ``MAX_CONTEXT_FILES`` and never a file outside the workspace.
    """
    chosen: List[str] = list(_explicit_paths(goal, workspace))

    for ref in re.split(r"[,\s]+", extra_paths or ""):
        ref = ref.strip()
        if not ref:
            continue
        target = workspace.contain(ref)
        if target is not None and target.is_file():
            relative = workspace.relative(target)
            if relative not in chosen:
                chosen.append(relative)

    if len(chosen) < MAX_CONTEXT_FILES:
        for relative in _keyword_paths(goal, workspace, chosen):
            if relative not in chosen:
                chosen.append(relative)
            if len(chosen) >= MAX_CONTEXT_FILES:
                break

    if not chosen:
        for path in walk_source(workspace.root, limit=MAX_CONTEXT_FILES):
            chosen.append(workspace.relative(path))

    context: List[Tuple[str, str]] = []
    for relative in chosen[:MAX_CONTEXT_FILES]:
        target = workspace.contain(relative)
        if target is None or not target.is_file():
            continue
        context.append((relative, _read_bounded(target)))
    return context


# ---------------------------------------------------------------------------
# The model answer → a ProposedChange
# ---------------------------------------------------------------------------
def _strip_fences(text: str) -> str:
    """Remove a ```json … ``` wrapper the model sometimes adds despite the rules."""
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def parse_model_change(raw_text: str) -> Optional[Dict[str, Any]]:
    """The model's JSON object, or ``None`` when the reply is not one.

    Returning ``None`` (never a guessed change) is what keeps a non-JSON answer from
    being applied as if it were a fix.
    """
    try:
        parsed = json.loads(_strip_fences(raw_text))
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    if not str(parsed.get("path") or "").strip():
        return None
    return parsed


def build_proposed_change(
    workspace: Workspace, parsed: Dict[str, Any]
) -> ProposedChange:
    """Turn a parsed model answer into a :class:`ProposedChange`, or a refusal.

    The path is validated by ``changes.propose`` (which routes it through
    :meth:`Workspace.contain`), so a ``../`` escape or an absolute path outside the
    root comes back with ``applies=False`` and a reason — nothing is written.

    Two shapes are accepted for the edit: an ``old``/``new`` snippet replacement
    (the shape asked for, and the one a bounded context can honour), or a
    ``new_content`` full-file rewrite for an existing file. A full-file rewrite is
    only honoured when the current file is small enough that the model saw all of
    it — otherwise it would silently drop the part that was truncated away.
    """
    relative = str(parsed.get("path") or "").strip()

    # Validate the boundary *before* touching disk, so a refusal is about the
    # escape rather than a downstream "not a file" noise.
    target = workspace.contain(relative)
    if target is None:
        return ProposedChange(
            path=workspace.root / relative if relative else workspace.root,
            relative=relative,
            old="", new="",
            applies=False,
            reason=(
                f"{relative!r} is outside the workspace or protected; I will not "
                "propose a change there."
            ),
        )

    old = parsed.get("old")
    new = parsed.get("new")
    if (old is None or new is None) and isinstance(parsed.get("new_content"), str):
        # Full-file rewrite: the "old" is whatever the file holds now. Only safe when
        # the file fits the context budget, so a truncated file is refused rather than
        # half-rewritten.
        try:
            current = target.read_text(encoding="utf-8")
        except OSError:
            current = ""
        if len(current) > MAX_FILE_CHARS:
            return ProposedChange(
                path=target, relative=relative, old="", new="",
                applies=False,
                reason=(
                    f"{relative} is larger than the context budget, so a full-file "
                    "rewrite could drop content the model never saw; refusing."
                ),
            )
        old, new = current, str(parsed["new_content"])

    if not isinstance(old, str) or not isinstance(new, str):
        return ProposedChange(
            path=target, relative=relative, old="", new="",
            applies=False,
            reason="The model did not return a usable old/new edit.",
        )

    return propose(workspace, relative, old, new)


def _workspace_for(ctx: ToolContext, ref: str) -> Optional[Workspace]:
    from .workspace import get_workspace_registry

    if not ref:
        return None
    return get_workspace_registry().resolve(ref)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
async def propose_code_fix(
    ctx: ToolContext,
    workspace_id: str = "",
    goal: str = "",
    paths: str = "",
) -> Any:
    """Ask the configured model provider for a code fix; return its diff. Writes nothing."""
    workspace = _workspace_for(ctx, workspace_id)
    if workspace is None:
        return fail(PROPOSE_TOOL, f"I have no open workspace {workspace_id!r}.", device=ctx.device_id)

    asked = str(goal or "").strip()
    if not asked:
        return fail(PROPOSE_TOOL, "What should the fix do? Describe the goal.", device=ctx.device_id)

    # -- the provider, and the honest failure when there is none ------------
    from ..gateway.providers import ProviderUnknown, select_provider

    try:
        provider = select_provider(ctx.settings)
    except ProviderUnknown as exc:
        return fail(PROPOSE_TOOL, str(exc), device=ctx.device_id)

    if not provider.configured():
        return fail(
            PROPOSE_TOOL,
            (
                "No model provider is configured, so I cannot ask one for a fix. Set a "
                "provider (and a key, unless it is a local gateway) in AI Settings, or "
                "export JARVIS_AI_PROVIDER / JARVIS_LLM_API_KEY, then try again. Nothing "
                "was changed."
            ),
            device=ctx.device_id,
            provider=provider.name,
        )

    model = str(getattr(ctx.settings, "llm_model", "") or "").strip()
    if not model:
        return fail(
            PROPOSE_TOOL,
            "The provider is configured but no model id is set, so there is nothing to ask.",
            device=ctx.device_id,
            provider=provider.name,
        )

    # -- bounded context, then one call -------------------------------------
    context = _gather_context(workspace, asked, extra_paths=paths)
    if not context:
        return fail(
            PROPOSE_TOOL,
            f"I found no source files to show the model in {workspace.display}.",
            device=ctx.device_id,
        )

    listing = "\n".join(f"### {rel}\n{text}" for rel, text in context)
    user = (
        f"Repository: {describe(workspace)}\n\n"
        f"Goal: {asked}\n\n"
        f"Files:\n{listing}\n\n"
        "Return the single JSON object described in the system message."
    )

    reply = await provider.chat(
        _SYSTEM_PROMPT, user, model=model, json_mode=True, timeout=PROVIDER_TIMEOUT_S
    )
    if not reply.ok:
        # The vendor's own words: a missing model, a timeout, an auth failure.
        return fail(
            PROPOSE_TOOL,
            f"The model provider did not return a proposal: {reply.error}",
            device=ctx.device_id,
            provider=reply.provider,
            model=reply.model,
        )

    parsed = parse_model_change(reply.text)
    if parsed is None:
        return fail(
            PROPOSE_TOOL,
            (
                "The model answered, but not with the JSON change I asked for, so I have "
                "no fix to show. Nothing was changed."
            ),
            device=ctx.device_id,
            provider=reply.provider,
            model=reply.model,
            raw_preview=reply.text[:300],
        )

    change = build_proposed_change(workspace, parsed)
    if not change.applies:
        return fail(
            PROPOSE_TOOL,
            change.reason,
            device=ctx.device_id,
            provider=reply.provider,
            model=reply.model,
            rationale=str(parsed.get("rationale") or ""),
        )

    return ok(
        PROPOSE_TOOL,
        (
            f"Proposed a change to {change.relative} ({change.occurrences} occurrence(s)) "
            "using " + f"{reply.provider}/{reply.model}. Nothing written yet."
        ),
        device=ctx.device_id,
        verified=True,
        provider=reply.provider,
        model=reply.model,
        rationale=str(parsed.get("rationale") or ""),
        diff=change.diff,
        change=change.as_dict(),
    )


async def apply_code_fix(
    ctx: ToolContext,
    workspace_id: str = "",
    path: str = "",
    old: str = "",
    new: str = "",
) -> Any:
    """Apply a proposed fix with a backup. Confirmed by the permission engine.

    This is the same propose→apply pair ``coding.py`` uses, so the backup path and
    the exact-match guard are identical; what differs is only that the change likely
    originated from :func:`propose_code_fix`.
    """
    workspace = _workspace_for(ctx, workspace_id)
    if workspace is None:
        return fail(APPLY_TOOL, f"I have no open workspace {workspace_id!r}.", device=ctx.device_id)
    if not path:
        return fail(APPLY_TOOL, "Which file should I change?", device=ctx.device_id)

    change = propose(workspace, path, old, new)
    if not change.applies:
        return fail(APPLY_TOOL, change.reason, device=ctx.device_id)

    outcome = apply(workspace, change)
    if not outcome.get("ok"):
        return fail(APPLY_TOOL, outcome.get("error", "could not apply"), device=ctx.device_id)

    return ok(
        APPLY_TOOL,
        f"Changed {change.relative}"
        + (f" (backup at {outcome['backup']})" if outcome.get("backup") else ""),
        device=ctx.device_id,
        verified=True,
        change=outcome,
    )


SPECS: List[Tuple[ToolSpec, Any]] = [
    (
        ToolSpec(
            name=PROPOSE_TOOL,
            description=(
                "Ask the configured model provider to propose a code fix inside a "
                "workspace, and return the diff. Writes nothing."
            ),
            agent="coding",
            risk=RiskLevel.LOW,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"workspace_id": "string", "goal": "string", "paths": "string"},
            required_parameters=["workspace_id", "goal"],
            tags=["coding", "provider", "read"],
        ),
        propose_code_fix,
    ),
    (
        ToolSpec(
            name=APPLY_TOOL,
            description=(
                "Apply a proposed code fix with a backup. Requires confirmation; the "
                "permission engine is the door."
            ),
            agent="coding",
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={
                "workspace_id": "string",
                "path": "string",
                "old": "string",
                "new": "string",
            },
            required_parameters=["workspace_id", "path", "old", "new"],
            tags=["coding", "provider", "write"],
        ),
        apply_code_fix,
    ),
]