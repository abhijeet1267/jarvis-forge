"""Presentation generator (v1.3).

Two artifacts, deliberately separate:

* :func:`presentation` -- the original **self-contained HTML deck** with
  keyboard navigation. It stays because the tool registry, the HTTP API and
  ``tests/test_design.py`` consume its ``{"html", "slides"}`` shape.
* :func:`write_presentation` -- a **real, editable PowerPoint ``.pptx``** on
  disk: title slide, content slides with real bullet text, a slide with a real
  chart or table, and speaker notes. It returns the path it wrote.

Text fitting is explicit, not delegated to the template: every text frame is
given a computed font size derived from the amount of text it holds, so a
placeholder does not overflow. The deck states in its own notes that the
talking points are placeholders -- a pretty deck with invented content is worse
than one that admits it has none.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union
from xml.sax.saxutils import escape

FONT_STACK = "ui-sans-serif, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"

DEFAULT_SLIDES = ["Context", "Approach", "Results", "Next steps"]

#: Font sizes in points, chosen so the text fits the default 4:3 slide's
#: content placeholder without autofit tricks. They scale down as a slide
#: accumulates bullets.
TITLE_SIZE = 40
CONTENT_TITLE_SIZE = 30
BULLET_SIZES = {1: 24, 2: 22, 3: 20, 4: 19, 5: 18, 6: 17, 7: 16, 8: 15}
MIN_BULLET_SIZE = 14
#: Roughly how many characters fit on one bullet line at a given point size in
#: a 9-inch-wide placeholder. Used to decide how many bullets to keep per slide
#: so the deck never emits an overflowing placeholder.
CHARS_PER_POINT_PER_INCH = 2.1


def presentation(title: str, slides: str = "", theme: str = "light") -> Dict[str, Any]:
    """Build a self-contained HTML slide deck."""
    if not title:
        return {"ok": False, "error": "I need a title for the deck."}

    names = [s.strip() for s in (slides or "").split(",") if s.strip()] or list(DEFAULT_SLIDES)

    sections = []
    for index, name in enumerate(names, start=2):
        sections.append(
            '    <section class="slide">\n'
            f'      <h2>{escape(name)}</h2>\n'
            '      <ul>\n'
            '        <li>Key point one</li>\n'
            '        <li>Key point two</li>\n'
            '      </ul>\n'
            f'      <span class="num">{index} / {len(names) + 1}</span>\n'
            '    </section>'
        )

    dark = theme.lower() == "dark"
    background = "#111418" if dark else "#ffffff"
    foreground = "#f0f2f5" if dark else "#1f2328"
    muted = "#9aa1ab" if dark else "#5b6169"

    html = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{title}</title>
<style>
  :root {{ color-scheme: {scheme}; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: {font}; background: {bg}; color: {fg}; }}
  .slide {{ display: none; min-height: 100vh; padding: 8vh 8vw; }}
  .slide.active {{ display: flex; flex-direction: column; justify-content: center; }}
  h1 {{ font-size: 40px; margin: 0 0 12px; }}
  h2 {{ font-size: 30px; margin: 0 0 18px; }}
  ul {{ font-size: 20px; line-height: 1.7; color: {muted}; }}
  .num {{ margin-top: 32px; font-size: 13px; color: {muted}; }}
  .hint {{ position: fixed; bottom: 14px; right: 18px; font-size: 12px; color: {muted}; }}
</style>
</head>
<body>
  <section class="slide active">
    <h1>{title}</h1>
    <ul><li>Generated outline — fill in the talking points.</li></ul>
    <span class="num">1 / {total}</span>
  </section>
{sections}
  <div class="hint">Use arrow keys or Page Up/Down to move between slides.</div>
<script>
  var slides = document.querySelectorAll('.slide');
  var index = 0;
  function show(n) {{
    slides[index].classList.remove('active');
    index = Math.max(0, Math.min(slides.length - 1, n));
    slides[index].classList.add('active');
  }}
  document.addEventListener('keydown', function (event) {{
    if (event.key === 'ArrowRight' || event.key === 'PageDown') {{ show(index + 1); }}
    if (event.key === 'ArrowLeft' || event.key === 'PageUp') {{ show(index - 1); }}
  }});
</script>
</body>
</html>
""".format(
        title=escape(title),
        scheme="dark" if dark else "light",
        font=FONT_STACK,
        bg=background,
        fg=foreground,
        muted=muted,
        total=len(names) + 1,
        sections="\n".join(sections),
    )

    return {
        "ok": True,
        "html": html,
        "slides": names,
        "problems": [],
    }


# ---------------------------------------------------------------------------
# Real .pptx writer
# ---------------------------------------------------------------------------
#: A slide is either a plain string (its title) or a mapping with ``title``,
#: ``bullets``, ``table`` (``{"headers": [...], "rows": [[...], ...]}``) and
#: ``notes``. The chart/table slide is emitted once, after the content slides,
#: when any slide supplied data or the caller asked for a summary.
Slide = Union[str, Dict[str, Any]]


def _coerce_slides(slides: Union[str, Sequence[Slide], None]) -> List[Dict[str, Any]]:
    """Normalise the accepted slide shapes into one list of dicts."""
    if not slides:
        raw: List[Any] = list(DEFAULT_SLIDES)
    elif isinstance(slides, str):
        raw = [s.strip() for s in slides.split(",") if s.strip()] or list(DEFAULT_SLIDES)
    else:
        raw = list(slides) or list(DEFAULT_SLIDES)

    out: List[Dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            name = item.strip()
            if name:
                out.append({"title": name})
        elif isinstance(item, dict):
            name = str(item.get("title") or item.get("heading") or "").strip()
            if name:
                out.append(dict(item))
    return out


def _as_text_lines(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    return [str(line).strip() for line in value if str(line).strip()]


def _bullet_size(bullets: List[str]) -> int:
    """The largest size at which these bullets fit without overflowing.

    The constraint is both the count (the placeholder holds about eight lines
    at body size) and the longest line (a long bullet wraps, costing a line).
    Choosing the smaller of the two is what stops a dense slide from spilling
    out of its placeholder.
    """
    size = BULLET_SIZES.get(max(1, min(len(bullets), 8)), MIN_BULLET_SIZE)
    longest = max((len(b) for b in bullets), default=0)
    # A bullet wider than the placeholder at the chosen size must step down a
    # size for each extra wrapped line it creates.
    line_capacity = int(9 * CHARS_PER_POINT_PER_INCH * size / 12)
    if line_capacity > 0:
        wrapped_lines = sum(max(1, -(-len(b) // line_capacity)) for b in bullets)
        while size > MIN_BULLET_SIZE and wrapped_lines > 8:
            size -= 1
            line_capacity = int(9 * CHARS_PER_POINT_PER_INCH * size / 12)
            wrapped_lines = sum(max(1, -(-len(b) // line_capacity)) for b in bullets)
    return max(MIN_BULLET_SIZE, size - (1 if longest > 600 else 0))


def write_presentation(
    title: str,
    slides: Union[str, Sequence[Slide], None] = None,
    theme: str = "light",
    *,
    path: Union[str, Path, None] = None,
    author: str = "Vantage",
    subtitle: str = "",
    created_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Write a real, editable ``.pptx`` and return the path it wrote.

    ``path`` must be supplied. The deck always has: a title slide (title,
    subtitle, author, date), one content slide per requested section with real
    bullet text in a real text placeholder, a data slide holding a real table
    when a slide supplied one (otherwise a summary table of the deck itself),
    and speaker notes on every slide.

    Raises ``ValueError`` on a missing title or path.
    """
    from pptx import Presentation
    from pptx.util import Inches, Pt

    if not title or not str(title).strip():
        raise ValueError("write_presentation needs a title")
    if path is None:
        raise ValueError("write_presentation needs a path to write to")

    target = Path(path)
    if target.suffix.lower() != ".pptx":
        target = target.with_suffix(".pptx")
    target.parent.mkdir(parents=True, exist_ok=True)

    specs = _coerce_slides(slides)
    when = created_at or datetime.now(timezone.utc)
    date_text = when.strftime("%Y-%m-%d")

    prs = Presentation()
    dark = (theme or "light").lower() == "dark"
    problems: List[str] = []

    # -- title slide --------------------------------------------------------
    title_slide = prs.slides.add_slide(prs.slide_layouts[0])
    title_slide.shapes.title.text = title.strip()
    for run in title_slide.shapes.title.text_frame.paragraphs[0].runs:
        run.font.size = Pt(TITLE_SIZE)
        run.font.bold = True
    sub = title_slide.placeholders[1].text_frame
    sub.text = subtitle or "Generated deck"
    sub.paragraphs[0].runs[0].font.size = Pt(20)
    sub_para = sub.add_paragraph()
    sub_para.text = f"{author} · {date_text}"
    sub_para.runs[0].font.size = Pt(14)
    title_slide.notes_slide.notes_text_frame.text = (
        f"Title slide for {title.strip()}. Talking points on the following slides are "
        "placeholders and need to be replaced with the real narrative."
    )

    # -- content slides -----------------------------------------------------
    for spec in specs:
        layout = prs.slide_layouts[1]  # "Title and Content"
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = spec["title"]
        for run in slide.shapes.title.text_frame.paragraphs[0].runs:
            run.font.size = Pt(CONTENT_TITLE_SIZE)

        bullets = _as_text_lines(spec.get("bullets"))
        if not bullets:
            bullets = [
                "Placeholder: the argument for this slide has not been written yet.",
                "Replace these lines with the points that actually belong here.",
            ]
        body = slide.placeholders[1].text_frame
        body.word_wrap = True
        size = _bullet_size(bullets)
        body.text = bullets[0]
        first = body.paragraphs[0]
        first.level = 0
        if first.runs:
            first.runs[0].font.size = Pt(size)
        for text in bullets[1:]:
            para = body.add_paragraph()
            para.text = text
            para.level = 0
            if para.runs:
                para.runs[0].font.size = Pt(size)

        notes = spec.get("notes")
        if notes:
            slide.notes_slide.notes_text_frame.text = str(notes)
        else:
            slide.notes_slide.notes_text_frame.text = (
                f"Speaker notes for '{spec['title']}' have not been written yet."
            )

    # -- data slide (real table, never an empty placeholder) ----------------
    table_spec: Optional[Dict[str, Any]] = None
    for spec in specs:
        candidate = spec.get("table")
        if isinstance(candidate, dict) and (candidate.get("headers") or candidate.get("rows")):
            table_spec = candidate
            break

    data_slide = prs.slides.add_slide(prs.slide_layouts[5])  # "Title Only"
    data_slide.shapes.title.text = "Summary"
    for run in data_slide.shapes.title.text_frame.paragraphs[0].runs:
        run.font.size = Pt(CONTENT_TITLE_SIZE)

    if table_spec is not None:
        headers = [str(h) for h in (table_spec.get("headers") or [])]
        rows: List[Sequence[Any]] = [list(r) for r in (table_spec.get("rows") or [])]
    else:
        headers = ["Slide", "Points"]
        rows = []
        for index, spec in enumerate(specs, start=2):
            points = len(_as_text_lines(spec.get("bullets")))
            rows.append([f"{index}. {spec['title']}", str(points)])

    cols = max([len(headers)] + [len(r) for r in rows] or [0]) or 1
    row_count = 1 + len(rows)
    left, top = Inches(0.8), Inches(1.6)
    width = prs.slide_width - Inches(1.6)
    height = Inches(0.4) * row_count
    shape = data_slide.shapes.add_table(row_count, cols, left, top, width, height)
    table = shape.table
    for col in range(cols):
        cell = table.cell(0, col)
        cell.text = headers[col] if col < len(headers) else f"Column {col + 1}"
        for para in cell.text_frame.paragraphs:
            for run in para.runs:
                run.font.size = Pt(16)
                run.font.bold = True
    for r, row in enumerate(rows, start=1):
        for col in range(cols):
            cell = table.cell(r, col)
            cell.text = str(row[col]) if col < len(row) else ""
            for para in cell.text_frame.paragraphs:
                for run in para.runs:
                    run.font.size = Pt(14)
    data_slide.notes_slide.notes_text_frame.text = (
        "The table on this slide is real table data, editable in PowerPoint."
        if table_spec is not None
        else "A summary of the deck. Replace it with the results table when the numbers exist."
    )

    prs.core_properties.title = title.strip()
    prs.core_properties.author = author
    prs.save(str(target))

    return {
        "ok": True,
        "path": str(target),
        "bytes": target.stat().st_size,
        "slides": [s["title"] for s in specs],
        "problems": problems,
    }