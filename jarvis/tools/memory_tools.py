"""Memory tools (sections 4.10, 5, 30).

Exposes the flat memory store and the project-state graph as callable tools so
the orchestrator can persist and recall facts through the same permissioned
path as everything else.
"""

from __future__ import annotations

import re
from typing import Any

from ..core.models import MemoryScope, PrivacyLevel, RiskLevel, ToolSpec
from ..logging_setup import get_logger
from .base import ToolContext, fail, ok

log = get_logger("tools.memory")


async def remember_fact(
    ctx: ToolContext,
    content: str = "",
    scope: str = "long_term",
    project: str = "",
    privacy: str = "internal",
) -> Any:
    """Store a durable fact about the user or their projects."""
    if not content:
        return fail("remember_fact", "There is nothing to remember.", device=ctx.device_id)

    project_id = None
    if project:
        project_id = ctx.graph.get_or_create_project(project)

    try:
        scope_enum = MemoryScope(scope)
    except ValueError:
        scope_enum = MemoryScope.LONG_TERM
    try:
        privacy_enum = PrivacyLevel(privacy)
    except ValueError:
        privacy_enum = PrivacyLevel.INTERNAL

    # Categorised the same way an automatically extracted memory is, so the
    # Memory Centre's tabs see explicit and implicit memories alike. Without
    # this, "remember this framework" landed uncategorised and the Procedures
    # tab -- which filters on category -- could never show it.
    from ..memory.extract import classify

    candidate = classify(content)
    item = ctx.memory.remember(
        content,
        scope=scope_enum,
        source="user",
        project_id=project_id,
        privacy=privacy_enum,
        category=candidate.category if candidate else "",
        summary=candidate.reason if candidate else "",
    )
    return ok(
        "remember_fact",
        f"Got it. I will remember: {content}",
        device=ctx.device_id,
        # The write is to the local store and is confirmed by the returned row
        # with a real id -- a self-verifying write, so the effect is verified,
        # not "sent somewhere we cannot see".
        verified=True,
        memory_id=item.id,
        scope=scope_enum.value,
        project_id=project_id,
    )


#: An activity echo is JARVIS writing down what it just did. It is retrievable on
#: purpose -- but it is not something the user said, and presenting it as a
#: remembered fact was how "what did I work on yesterday" came back with a
#: same-session log line (Phase 15 finding 15-E).
ECHO_SOURCE = "orchestrator"
ECHO_PREFIX = "User asked:"

_STOPWORDS = {
    "what", "did", "i", "do", "you", "remember", "work", "worked", "on", "the",
    "a", "an", "my", "recent", "recently", "have", "was", "is", "about", "tell",
    "me", "of", "and", "to", "in", "that", "this",
}


def _is_echo(item: Any) -> bool:
    return getattr(item, "source", "") == ECHO_SOURCE or item.content.startswith(ECHO_PREFIX)


def _topic_words(query: str) -> list:
    return [w for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if w not in _STOPWORDS]


def _entry(item: Any) -> dict:
    return {
        "id": item.id,
        "content": item.content,
        "scope": item.scope.value,
        "type": item.memory_type.value,
        "source": item.source,
        "project_id": item.project_id,
        "confidence": item.confidence,
        # When it was recorded, not just that it was. A date-blind answer about
        # "yesterday" was the whole defect.
        "created_at": item.created_at.isoformat(),
        "is_echo": _is_echo(item),
    }


async def search_memory(ctx: ToolContext, query: str = "", since: str = "",
                        until: str = "") -> Any:
    """Recall memories, optionally inside a recording-date window.

    Two retrieval paths on purpose. With a window, the store is asked for that range
    exactly -- filtering after a top-k ranking would answer "what did I do yesterday"
    with a confident nothing whenever yesterday's entry ranked sixth today. Without
    one, hybrid retrieval ranks as before.
    """
    window = {"since": since or "", "until": until or since or ""}

    if since:
        items = ctx.memory.in_window(since, until or since)
        words = _topic_words(query)
        if words:
            items = [m for m in items if any(w in m.content.lower() for w in words)]
        results = [_entry(m) for m in items]
        day = since if since == (until or since) else f"{since} to {until}"

        if not results:
            return ok(
                "search_memory",
                f"Nothing was recorded in memory on {day}.",
                device=ctx.device_id,
                query=query,
                window=window,
                results=[],
                top_is_echo=False,
            )

        top = results[0]
        clause = (
            ", which is my own activity log rather than something you told me"
            if top["is_echo"] else ""
        )
        return ok(
            "search_memory",
            f"On {day} I recorded {len(results)} thing(s). Most recent"
            f"{clause}: {top['content']}",
            device=ctx.device_id,
            verified=True,
            query=query,
            window=window,
            results=results,
            top_is_echo=top["is_echo"],
        )

    if not query:
        return fail("search_memory", "What should I look for?", device=ctx.device_id)

    # v0.9: hybrid retrieval (keyword + vector, fused with RRF). If the vector
    # side is unavailable this degrades to keyword search and says so.
    from ..memory.hybrid import hybrid_search

    outcome = hybrid_search(query, limit=5, store=ctx.memory)
    ranked = outcome["results"]
    retrieval = outcome["retrieval"]
    # The retrieval block promised to say which retrievers contributed; the reason
    # one of them did not was being discarded two layers down. A recalled fact and a
    # recall that lost its semantic half deserve different sentences.
    #
    # It is returned as *data*, not appended to the sentence. This used to read
    # "… ranking algorithm. (semantic search was unavailable, so this is
    # keyword-only: HTTP Error 400: Bad Request)" — measured in a live reply on
    # 2026-11-26. An HTTP status in a chat answer is noise to the reader and
    # invites the model to reason about transport instead of the question. The
    # detail still reaches the surface through `retrieval` and `degraded_note`,
    # where an inspector can show it and the answer text stays clean.
    degraded_note = ""
    if retrieval.get("error"):
        degraded_note = (
            "Semantic search is unavailable, so this used keyword matching only. "
            f"Reason: {retrieval['error']}"
        )

    if not ranked:
        return ok(
            "search_memory",
            f"I have nothing stored about {query!r} yet.",
            device=ctx.device_id,
            results=[],
            retrieval=retrieval,
            degraded_note=degraded_note,
            top_is_echo=False,
        )

    results = []
    for h in ranked:
        entry = _entry(h.item)
        entry["found_by"] = [
            name for name, rank in (("keyword", h.keyword_rank), ("vector", h.vector_rank))
            if rank is not None
        ]
        results.append(entry)
    top = results[0]
    clause = (
        " (this is my own activity log, not something you told me)"
        if top["is_echo"] else ""
    )
    return ok(
        "search_memory",
        f"Here is what I remember{clause}: {top['content']}",
        device=ctx.device_id,
        query=query,
        results=results,
        retrieval=retrieval,
        degraded_note=degraded_note,
        top_is_echo=top["is_echo"],
    )


async def create_project(ctx: ToolContext, name: str = "", description: str = "") -> Any:
    """Create or fetch a project in the project-state graph."""
    if not name:
        return fail("create_project", "I need a project name.", device=ctx.device_id)
    project_id = ctx.graph.get_or_create_project(name, description)
    return ok(
        "create_project",
        f"Project {name!r} is ready.",
        device=ctx.device_id,
        project_id=project_id,
        name=name,
    )


async def add_project_node(
    ctx: ToolContext,
    project: str = "",
    kind: str = "",
    label: str = "",
    detail: str = "",
) -> Any:
    """Add a node (COMPONENT, EXPERIMENT, FAILURE, FIX, ...) to a project."""
    if not (project and kind and label):
        return fail(
            "add_project_node",
            "I need a project, a node kind and a label.",
            device=ctx.device_id,
        )
    project_id = ctx.graph.get_or_create_project(project)
    try:
        node = ctx.graph.add_node(project_id, kind, label, {"detail": detail} if detail else {})
    except ValueError as exc:
        return fail("add_project_node", str(exc), device=ctx.device_id)

    return ok(
        "add_project_node",
        f"Linked {kind.upper()} {label!r} to project {project!r}.",
        device=ctx.device_id,
        node_id=node.node_id,
        project_id=project_id,
    )


async def explain_failures(ctx: ToolContext, project: str = "") -> Any:
    """Explain previously recorded failures for a project."""
    if not project:
        return fail("explain_failures", "Which project?", device=ctx.device_id)

    record = ctx.graph.find_project(project)
    if record is None:
        return fail("explain_failures", f"I have no project called {project!r}.", device=ctx.device_id)

    failures = ctx.graph.explain_failures(record["project_id"])
    if not failures:
        return ok(
            "explain_failures",
            f"I have no recorded failures for {record['name']}.",
            device=ctx.device_id,
            failures=[],
        )

    first = failures[0]
    related = ", ".join(f"{r['kind']}: {r['label']}" for r in first["related"]) or "nothing linked"
    return ok(
        "explain_failures",
        f"Last recorded failure in {record['name']}: {first['failure']}. Linked context: {related}.",
        device=ctx.device_id,
        failures=failures,
    )


async def project_summary(ctx: ToolContext, project: str = "") -> Any:
    """Summarise a project's graph."""
    record = ctx.graph.find_project(project) if project else None
    if record is None:
        projects = ctx.graph.list_projects()
        if not projects:
            return ok(
                "project_summary",
                "You have no projects tracked yet.",
                device=ctx.device_id,
                projects=[],
            )
        record = projects[0]

    summary = ctx.graph.summarize(record["project_id"])
    parts = [f"{kind.lower()}: {len(items)}" for kind, items in summary.items()]
    return ok(
        "project_summary",
        f"Project {record['name']} — " + (", ".join(parts) if parts else "no linked artefacts yet."),
        device=ctx.device_id,
        project_id=record["project_id"],
        summary=summary,
    )


SPECS = [
    (
        ToolSpec(
            name="remember_fact",
            description="Store a durable fact about the user or a project.",
            risk=RiskLevel.LOW,
            parameters={"content": "string", "scope": "string", "project": "string", "privacy": "string"},
            required_parameters=["content"],
            agent="memory",
            tags=["memory", "write"],
        ),
        remember_fact,
    ),
    (
        ToolSpec(
            name="search_memory",
            description="Recall stored facts, optionally within a recording-date window.",
            risk=RiskLevel.READ,
            parameters={"query": "string", "since": "ISO date", "until": "ISO date"},
            # Query is not required any more: a dated question ("what did I work on
            # yesterday") is a request to read a range, and demanding a search phrase
            # for it is what produced a fake one. The tool still refuses when given
            # neither a query nor a window.
            required_parameters=[],
            agent="memory",
            tags=["memory", "read"],
        ),
        search_memory,
    ),
    (
        ToolSpec(
            name="create_project",
            description="Create or fetch a project in the project-state graph.",
            risk=RiskLevel.LOW,
            parameters={"name": "string", "description": "string"},
            required_parameters=["name"],
            agent="memory",
            tags=["memory", "project"],
        ),
        create_project,
    ),
    (
        ToolSpec(
            name="add_project_node",
            description="Link a component/experiment/failure/fix to a project.",
            risk=RiskLevel.LOW,
            parameters={"project": "string", "kind": "string", "label": "string", "detail": "string"},
            required_parameters=["project", "kind", "label"],
            agent="memory",
            tags=["memory", "project"],
        ),
        add_project_node,
    ),
    (
        ToolSpec(
            name="explain_failures",
            description="Explain previously recorded failures for a project.",
            risk=RiskLevel.READ,
            parameters={"project": "string"},
            required_parameters=["project"],
            agent="memory",
            tags=["memory", "read"],
        ),
        explain_failures,
    ),
    (
        ToolSpec(
            name="project_summary",
            description="Summarise the linked artefacts of a project.",
            risk=RiskLevel.READ,
            parameters={"project": "string"},
            agent="memory",
            tags=["memory", "read"],
        ),
        project_summary,
    ),
]
