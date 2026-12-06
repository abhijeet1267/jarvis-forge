"""Design tools (v1.2).

Generates real artifacts — valid SVG diagrams, self-contained HTML mockups and
decks, and Markdown documentation — and keeps them as linkable assets.

Honesty rules carried through from the rest of the system:

* **Outlines are labelled as outlines.** Generated docs and decks contain
  placeholders and say so, rather than looking finished.
* **Every asset records its origin.** ``created_by`` is ``local`` unless an
  external integration produced it; nothing is passed off as coming from a tool
  that was not used.
* **Output stays in JARVIS's own design directory.** No arbitrary write paths.
* **Delete only removes assets this store created**, addressed by id.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..core.models import RiskLevel, ToolSpec
from ..logging_setup import get_logger
from ..design.assets import DesignAssetStore
from ..design.deck import presentation
from ..design.diagrams import architecture_diagram, flowchart
from ..design.docs import documentation
from ..design.integrations import describe_integrations, usable_integrations
from ..design.review import analyze
from ..design.ui import ui_concept
from .base import ToolContext, fail, ok

log = get_logger("tools.design")


def _store(settings=None) -> DesignAssetStore:
    return DesignAssetStore(settings)


def _finish(ctx: ToolContext, store: DesignAssetStore, asset, extra: Dict[str, Any]) -> Any:
    """Build the success result for a generated asset."""
    return ok(
        asset.kind + "_created",
        f"Created {asset.kind}: {asset.title} ({asset.format}) — {asset.filename}",
        device=ctx.device_id,
        verified=True,
        asset=asset.as_dict(),
        path=str(store.path_of(asset)),
        **extra,
    )


# ---------------------------------------------------------------------------
# Diagram
# ---------------------------------------------------------------------------
async def create_architecture_diagram(
    ctx: ToolContext,
    title: str = "",
    components: str = "",
    links: str = "",
) -> Any:
    """Build an architecture diagram as SVG."""
    if not title:
        return fail(
            "create_architecture_diagram", "What should I call the diagram?", device=ctx.device_id
        )
    if not components:
        return fail(
            "create_architecture_diagram",
            "Which components? Use 'id:Label:tier' separated by commas.",
            device=ctx.device_id,
        )

    result = architecture_diagram(title, components, links)
    if not result["ok"]:
        return fail("create_architecture_diagram", result["error"], device=ctx.device_id)

    store = _store(ctx.settings)
    asset = store.save(
        title, "diagram", result["svg"], format="svg",
        summary=f"{result['components']} component(s), {result['links']} link(s)",
    )
    return _finish(
        ctx, store, asset,
        {"problems": result["problems"], "components": result["components"], "links": result["links"]},
    )


async def create_flowchart(
    ctx: ToolContext,
    title: str = "",
    steps: str = "",
    decisions: str = "",
) -> Any:
    """Build a flowchart as SVG."""
    if not title:
        return fail("create_flowchart", "What should I call the diagram?", device=ctx.device_id)
    if not steps:
        return fail(
            "create_flowchart",
            "Which steps? Give me them in order, separated by commas.",
            device=ctx.device_id,
        )

    result = flowchart(title, steps, decisions)
    if not result["ok"]:
        return fail("create_flowchart", result["error"], device=ctx.device_id)

    store = _store(ctx.settings)
    asset = store.save(title, "diagram", result["svg"], format="svg", summary=f"{result['steps']} step(s)")
    return _finish(ctx, store, asset, {"steps": result["steps"]})


# ---------------------------------------------------------------------------
# UI, docs, deck
# ---------------------------------------------------------------------------
async def create_ui_concept(
    ctx: ToolContext,
    title: str = "",
    sections: str = "",
    notes: str = "",
) -> Any:
    """Build a UI wireframe as self-contained HTML."""
    if not title:
        return fail("create_ui_concept", "What should I call the concept?", device=ctx.device_id)

    result = ui_concept(title, sections, notes)
    if not result["ok"]:
        return fail("create_ui_concept", result["error"], device=ctx.device_id)

    store = _store(ctx.settings)
    asset = store.save(
        title, "ui_concept", result["html"], format="html",
        summary="Wireframe: " + ", ".join(result["sections"]),
    )
    return _finish(
        ctx, store, asset, {"sections": result["sections"], "unknown": result["unknown"]}
    )


async def create_documentation(
    ctx: ToolContext,
    title: str = "",
    sections: str = "",
    audience: str = "",
) -> Any:
    """Build a Markdown document outline."""
    if not title:
        return fail("create_documentation", "What is the document called?", device=ctx.device_id)

    result = documentation(title, sections, audience)
    if not result["ok"]:
        return fail("create_documentation", result["error"], device=ctx.device_id)

    store = _store(ctx.settings)
    asset = store.save(
        title, "documentation", result["markdown"], format="markdown", extension="md",
        summary="Outline: " + ", ".join(result["sections"]),
    )

    # Also write the real .docx. The outline above is what this tool used to
    # produce and call a "document"; the writer existed but nothing called it,
    # so the user got skeletons. Measured 2026-11-30 by an independent
    # reviewer: write_document had zero callers outside its own module.
    #
    # Written BESIDE the outline rather than instead of it: /design/documentation
    # and existing callers read the Markdown, and replacing it would break them.
    docx_path = ""
    try:
        from ..design.docs import write_document
        from ..design.assets import safe_filename
        out = store.directory / safe_filename(title, "docx")
        written = write_document(title, result["sections"], audience, path=out)
        docx_path = written.get("path", "") if isinstance(written, dict) else str(written)
    except Exception as exc:  # noqa: BLE001 - the outline is still a real result
        docx_path = ""
        log = getattr(ctx, "log", None)
        if log is not None:
            log.warning("docx generation failed", extra_fields={"error": str(exc)})

    return _finish(ctx, store, asset,
                   {"sections": result["sections"], "docx": docx_path})


async def create_spreadsheet(
    ctx: ToolContext,
    title: str = "",
    headers: str = "",
    rows: str = "",
) -> Any:
    """Build a real editable .xlsx workbook.

    ``headers`` is a comma-separated column list; ``rows`` is newline-separated,
    comma-separated values (numbers kept numeric). This is the spreadsheet
    counterpart to create_documentation/create_presentation: without it a
    "generate a spreadsheet" request had no tool to reach and fell through the
    planner as not-understood.
    """
    if not title:
        return fail("create_spreadsheet", "What is the spreadsheet called?",
                    device=ctx.device_id)

    def _split_headers(text: str) -> list[str]:
        return [h.strip() for h in text.split(",") if h.strip()]

    def _parse_rows(text: str) -> list[list[Any]]:
        out: list[list[Any]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            cells: list[Any] = []
            for cell in line.split(","):
                cell = cell.strip()
                try:
                    cells.append(int(cell))
                except ValueError:
                    try:
                        cells.append(float(cell))
                    except ValueError:
                        cells.append(cell)
            out.append(cells)
        return out

    cols = _split_headers(headers)
    data = _parse_rows(rows)
    if not cols:
        return fail("create_spreadsheet",
                    "Which columns should the spreadsheet have?", device=ctx.device_id)

    from ..design.sheets import write_spreadsheet

    store = _store(ctx.settings)

    def _write(tmp: "Path") -> None:
        res = write_spreadsheet(
            title, [{"name": "Sheet1", "headers": cols, "rows": data, "summary": True}],
            path=tmp)
        if not res.get("ok"):
            raise RuntimeError("; ".join(res.get("problems") or ["workbook write failed"]))

    def _validate(tmp: "Path") -> None:
        # Prove the bytes are a real workbook before it is presented as one.
        import openpyxl
        wb = openpyxl.load_workbook(tmp)
        wb.close()

    try:
        asset = store.save_bytes(
            title, "spreadsheet", _write, format="xlsx", extension="xlsx",
            validate=_validate,
            summary=f"Workbook: {len(cols)} column(s), {len(data)} row(s)")
    except Exception as exc:
        return fail("create_spreadsheet", f"could not write the workbook: {exc}",
                    device=ctx.device_id)
    out = store.directory / asset.filename
    return _finish(ctx, store, asset,
                   {"sheets": None, "columns": cols, "rows": len(data), "xlsx": str(out)})


async def create_presentation(
    ctx: ToolContext,
    title: str = "",
    slides: str = "",
    theme: str = "light",
) -> Any:
    """Build a slide deck as self-contained HTML."""
    if not title:
        return fail("create_presentation", "What is the presentation called?", device=ctx.device_id)

    result = presentation(title, slides, theme)
    if not result["ok"]:
        return fail("create_presentation", result["error"], device=ctx.device_id)

    store = _store(ctx.settings)
    asset = store.save(
        title, "presentation", result["html"], format="html",
        summary="Deck: " + ", ".join(result["slides"]),
    )

    # Also write the real, editable .pptx -- for the same reason as the docx
    # above: the writer existed and nothing reached it.
    pptx_path = ""
    try:
        from ..design.deck import write_presentation
        from ..design.assets import safe_filename
        out = store.directory / safe_filename(title, "pptx")
        written = write_presentation(
            title, [{"title": s} for s in result["slides"]], theme=theme, path=out)
        pptx_path = written.get("path", "") if isinstance(written, dict) else str(written)
    except Exception as exc:  # noqa: BLE001 - the HTML deck is still a real result
        pptx_path = ""
        log = getattr(ctx, "log", None)
        if log is not None:
            log.warning("pptx generation failed", extra_fields={"error": str(exc)})
    return _finish(ctx, store, asset, {"slides": result["slides"]})


# ---------------------------------------------------------------------------
# Manage
# ---------------------------------------------------------------------------
async def list_design_assets(
    ctx: ToolContext, project_id: str = "", kind: str = "", query: str = ""
) -> Any:
    """List generated assets.

    A ``query`` narrows the list to the assets whose title or summary
    contains it, so a lookup that is *searched* by the name the person gave
    answers "which one did you mean" rather than "what exists".
    """
    store = _store(ctx.settings)
    assets = store.all(project_id=project_id or None, kind=kind or None)
    needle = (query or "").strip().lower()
    if needle:
        assets = [
            a for a in assets
            if needle in a.title.lower()
            or needle in (a.summary or "").lower()
            or needle in a.filename.lower()
        ]
    if not assets:
        return ok(
            "list_design_assets",
            f"No design assets match {query!r}." if needle else "No design assets yet.",
            device=ctx.device_id, assets=[]
        )
    return ok(
        "list_design_assets",
        f"{len(assets)} asset(s).",
        device=ctx.device_id,
        assets=[a.as_dict() for a in assets],
        stats=store.stats(),
    )


async def read_design_asset(ctx: ToolContext, asset_id: str = "") -> Any:
    """Read a generated asset's contents."""
    if not asset_id:
        return fail("read_design_asset", "Which asset should I read?", device=ctx.device_id)

    store = _store(ctx.settings)
    content = store.read(asset_id)
    if content is None:
        return fail("read_design_asset", f"No asset {asset_id!r}.", device=ctx.device_id)

    asset = store.get(asset_id)
    return ok(
        "read_design_asset",
        f"{asset.title} ({asset.format}, {len(content)} bytes)",
        device=ctx.device_id,
        asset=asset.as_dict(),
        content=content[:8000],
    )


async def analyze_design(ctx: ToolContext, asset_id: str = "") -> Any:
    """Review an asset's measurable properties."""
    if not asset_id:
        return fail("analyze_design", "Which asset should I analyze?", device=ctx.device_id)

    store = _store(ctx.settings)
    asset = store.get(asset_id)
    if asset is None:
        return fail("analyze_design", f"No asset {asset_id!r}.", device=ctx.device_id)

    content = store.read(asset_id)
    if content is None:
        return fail("analyze_design", "I could not read that asset.", device=ctx.device_id)

    result = analyze(content, asset.format, asset.title)
    if not result["ok"]:
        return fail("analyze_design", result["error"], device=ctx.device_id)

    lines = [f"{asset.title} — {result['summary']}"]
    for finding in result["findings"]:
        lines.append(f"  [{finding['severity']}] {finding['check']}: {finding['detail']}")
    return ok("analyze_design", "\n".join(lines), device=ctx.device_id, analysis=result)


async def link_asset_to_project(
    ctx: ToolContext, asset_id: str = "", project_id: str = ""
) -> Any:
    """Connect an asset to a project in the graph."""
    if not asset_id or not project_id:
        return fail(
            "link_asset_to_project", "I need both an asset id and a project id.", device=ctx.device_id
        )

    store = _store(ctx.settings)
    asset = store.get(asset_id)
    if asset is None:
        return fail("link_asset_to_project", f"No asset {asset_id!r}.", device=ctx.device_id)

    store.link_project(asset_id, project_id)
    node = ctx.graph.add_node(
        project_id=project_id,
        kind="design_asset",
        label=asset.title,
        data={"asset_id": asset_id, "asset_kind": asset.kind, "format": asset.format},
    )
    return ok(
        "link_asset_to_project",
        f"Linked {asset.title} to {project_id}.",
        device=ctx.device_id,
        asset_id=asset_id,
        project_id=project_id,
        node=node,
    )


async def delete_design_asset(ctx: ToolContext, asset_id: str = "") -> Any:
    """Delete an asset JARVIS created."""
    if not asset_id:
        return fail("delete_design_asset", "Which asset should I delete?", device=ctx.device_id)

    store = _store(ctx.settings)
    asset = store.get(asset_id)
    if asset is None:
        return fail("delete_design_asset", f"No asset {asset_id!r}.", device=ctx.device_id)

    title = asset.title
    store.forget(asset_id)
    return ok("delete_design_asset", f"Deleted {title}.", device=ctx.device_id, asset_id=asset_id)


async def design_integrations(ctx: ToolContext) -> Any:
    """Report which external design tools are available."""
    info = describe_integrations(ctx.settings)
    usable = [i["name"] for i in info["integrations"] if i["usable"]]
    return ok(
        "design_integrations",
        (
            f"Generating locally. External tools available: {', '.join(usable) if usable else 'none'}."
        ),
        device=ctx.device_id,
        integrations=info,
    )


# ---------------------------------------------------------------------------
# Asset revisions / versioning (B5)
# ---------------------------------------------------------------------------
def _revisions_dir(store: DesignAssetStore, asset_id: str):
    """Directory storing immutable snapshots for one design asset."""
    safe_id = "".join(c for c in str(asset_id) if c.isalnum() or c in ("-", "_"))
    return store.directory / ".revisions" / safe_id


def save_asset_revision(
    asset_id: str, *, note: str = "", settings=None
) -> Dict[str, Any]:
    """Snapshot the current on-disk bytes of a design asset for lossless restore."""
    import hashlib
    import json as _json
    import time as _time

    store = _store(settings)
    asset = store.get(asset_id)
    if asset is None:
        return {"ok": False, "error": f"No asset {asset_id!r}."}
    src = store.path_of(asset)
    if not src.is_file():
        return {"ok": False, "error": f"Asset file is missing on disk: {src.name}"}

    raw = src.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    rev_dir = _revisions_dir(store, asset.asset_id)
    rev_dir.mkdir(parents=True, exist_ok=True)
    index_path = rev_dir / "revisions.json"
    entries: List[Dict[str, Any]] = []
    if index_path.is_file():
        try:
            loaded = _json.loads(index_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                entries = loaded
        except Exception:
            entries = []

    rev_num = len(entries) + 1
    rev_id = f"rev-{rev_num:04d}"
    snap_name = f"{rev_id}{src.suffix or '.bin'}"
    (rev_dir / snap_name).write_bytes(raw)
    record = {
        "revision_id": rev_id,
        "asset_id": asset.asset_id,
        "filename": snap_name,
        "sha256": digest,
        "size_bytes": len(raw),
        "note": str(note or ""),
        "created_at": _time.time(),
    }
    entries.append(record)
    index_path.write_text(_json.dumps(entries, indent=2), encoding="utf-8")
    return {"ok": True, "revision": record, "count": len(entries)}


def list_asset_revisions(asset_id: str, *, settings=None) -> List[Dict[str, Any]]:
    """Return recorded revisions for a design asset in chronological order."""
    import json as _json

    store = _store(settings)
    rev_dir = _revisions_dir(store, asset_id)
    index_path = rev_dir / "revisions.json"
    if not index_path.is_file():
        return []
    try:
        loaded = _json.loads(index_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, list) else []
    except Exception:
        return []


def restore_asset_revision(
    asset_id: str, revision_id: str, *, settings=None
) -> Dict[str, Any]:
    """Losslessly restore a design asset's file from a saved revision snapshot."""
    import hashlib

    store = _store(settings)
    asset = store.get(asset_id)
    if asset is None:
        return {"ok": False, "error": f"No asset {asset_id!r}."}
    entries = list_asset_revisions(asset.asset_id, settings=settings)
    match = next((e for e in entries if e.get("revision_id") == revision_id), None)
    if match is None:
        return {"ok": False, "error": f"No revision {revision_id!r} for asset {asset_id!r}."}
    snap_path = _revisions_dir(store, asset.asset_id) / str(match["filename"])
    if not snap_path.is_file():
        return {"ok": False, "error": f"Revision snapshot is missing: {snap_path.name}"}
    raw = snap_path.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    if match.get("sha256") and actual_sha != match["sha256"]:
        return {"ok": False, "error": "Revision snapshot failed integrity verification (SHA-256 mismatch)."}
    dest = store.path_of(asset)
    dest.write_bytes(raw)
    return {
        "ok": True,
        "asset_id": asset.asset_id,
        "revision_id": revision_id,
        "sha256": actual_sha,
        "size_bytes": len(raw),
        "path": str(dest),
    }


SPECS = [
    (
        ToolSpec(
            name="create_architecture_diagram",
            description="Create a tiered architecture diagram as SVG.",
            agent="design",
            risk=RiskLevel.LOW,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"title": "string", "components": "string", "links": "string"},
            required_parameters=["title", "components"],
            tags=["design", "diagram"],
        ),
        create_architecture_diagram,
    ),
    (
        ToolSpec(
            name="create_flowchart",
            description="Create a flowchart as SVG.",
            agent="design",
            risk=RiskLevel.LOW,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"title": "string", "steps": "string", "decisions": "string"},
            required_parameters=["title", "steps"],
            tags=["design", "diagram"],
        ),
        create_flowchart,
    ),
    (
        ToolSpec(
            name="create_ui_concept",
            description="Create a UI wireframe as self-contained HTML.",
            agent="design",
            risk=RiskLevel.LOW,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"title": "string", "sections": "string", "notes": "string"},
            required_parameters=["title"],
            tags=["design", "ui"],
        ),
        create_ui_concept,
    ),
    (
        ToolSpec(
            name="create_documentation",
            description="Create a Markdown document outline.",
            agent="design",
            risk=RiskLevel.LOW,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"title": "string", "sections": "string", "audience": "string"},
            required_parameters=["title"],
            tags=["design", "docs"],
        ),
        create_documentation,
    ),
    (
        ToolSpec(
            name="create_spreadsheet",
            description="Create a real editable .xlsx workbook from columns and rows.",
            agent="design",
            risk=RiskLevel.LOW,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"title": "string", "headers": "string", "rows": "string"},
            required_parameters=["title"],
            tags=["design", "sheets"],
        ),
        create_spreadsheet,
    ),
    (
        ToolSpec(
            name="create_presentation",
            description="Create a slide deck as self-contained HTML.",
            agent="design",
            risk=RiskLevel.LOW,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"title": "string", "slides": "string", "theme": "string"},
            required_parameters=["title"],
            tags=["design", "deck"],
        ),
        create_presentation,
    ),
    (
        ToolSpec(
            name="list_design_assets",
            description="List generated design assets.",
            agent="design",
            risk=RiskLevel.READ,
            allowed_devices=["laptop_main"],
            parameters={"project_id": "string", "kind": "string", "query": "string"},
            tags=["design", "read"],
            provides_identifiers={"asset_id": {"items": "assets", "id": "asset_id",
                                              "label": "title",
                                              "lookup": "query"}},
        ),
        list_design_assets,
    ),
    (
        ToolSpec(
            name="read_design_asset",
            description="Read a generated asset.",
            agent="design",
            risk=RiskLevel.READ,
            allowed_devices=["laptop_main"],
            parameters={"asset_id": "string"},
            required_parameters=["asset_id"],
            tags=["design", "read"],
        ),
        read_design_asset,
    ),
    (
        ToolSpec(
            name="analyze_design",
            description="Review an asset's measurable properties.",
            agent="design",
            risk=RiskLevel.READ,
            allowed_devices=["laptop_main"],
            parameters={"asset_id": "string"},
            required_parameters=["asset_id"],
            tags=["design", "read"],
        ),
        analyze_design,
    ),
    (
        ToolSpec(
            name="link_asset_to_project",
            description="Connect an asset to a project in the graph.",
            agent="design",
            risk=RiskLevel.LOW,
            reversible=True,
            allowed_devices=["laptop_main"],
            parameters={"asset_id": "string", "project_id": "string"},
            required_parameters=["asset_id", "project_id"],
            tags=["design", "graph"],
        ),
        link_asset_to_project,
    ),
    (
        ToolSpec(
            name="design_integrations",
            description="Report available external design tools.",
            agent="design",
            risk=RiskLevel.READ,
            allowed_devices=["laptop_main"],
            parameters={},
            tags=["design", "read"],
        ),
        design_integrations,
    ),
    (
        ToolSpec(
            name="delete_design_asset",
            description="Delete an asset JARVIS created.",
            agent="design",
            risk=RiskLevel.DESTRUCTIVE,
            requires_confirmation=True,
            reversible=False,
            allowed_devices=["laptop_main"],
            parameters={"asset_id": "string"},
            required_parameters=["asset_id"],
            tags=["design", "destructive"],
        ),
        delete_design_asset,
    ),
]
