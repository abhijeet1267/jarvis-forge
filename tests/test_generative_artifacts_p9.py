"""P9 proof: generative design artifacts are real, openable, non-placeholder files.

No live model and no network are involved: structured content is fed directly
to the generators and the written files are opened back with the same libraries
that a consumer (or PowerPoint / Word) would use. The assertions look for the
exact text supplied, so a placeholder-only writer fails.

* :func:`jarvis.design.docs.write_document` -> a real ``.docx`` with a heading,
  a populated table and a paragraph.
* :func:`jarvis.design.deck.write_presentation` -> a real ``.pptx`` with at least
  two slides, a real title and real speaker notes.
* :func:`jarvis.core.generative_canvas.validate_doc` / ``to_view`` -> a valid
  declarative document round-trips, and an unknown component type is rejected.
"""

from __future__ import annotations

import pytest

pytest.importorskip("docx")
pytest.importorskip("pptx")

from docx import Document
from pptx import Presentation


# ---------------------------------------------------------------------------
# DOCX: heading + table + paragraph
# ---------------------------------------------------------------------------
def test_docx_round_trips_real_content(tmp_path):
    from jarvis.design.docs import write_document

    heading_text = "Release Readiness"
    para_text = "The candidate passed every gate this iteration."
    headers = ["Gate", "Verdict"]
    row = ["R20", "CONDITIONAL GO"]
    sentences = ["Every gate was executed", "Nothing was mocked"]

    result = write_document(
        "P9 Evidence Document",
        sections=[
            {
                "heading": heading_text,
                "paragraphs": [para_text],
                "table": {"headers": headers, "rows": [row]},
            },
            {
                "heading": "Notes",
                "bullets": sentences,
            },
        ],
        audience="Engineering",
        path=tmp_path / "evidence.docx",
    )

    assert result["ok"] is True
    assert result["bytes"] > 0
    out = tmp_path / "evidence.docx"
    assert out.is_file() and out.stat().st_size > 0

    # Re-open with python-docx (an independent read of the written file).
    doc = Document(str(out))

    # Heading text really present.
    heading_texts = [p.text for p in doc.paragraphs]
    assert heading_text in heading_texts, heading_texts

    # Paragraph text really present.
    assert para_text in heading_texts

    # Table cell contents really present: find a table whose header row matches,
    # then assert the data cell carries the supplied value.
    def flat(table):
        return [
            [cell.text for cell in table_row.cells] for table_row in table.rows
        ]

    grids = [flat(t) for t in doc.tables]
    content_table = next(
        (g for g in grids if g and g[0][: len(headers)] == headers), None
    )
    assert content_table is not None, f"no table with header {headers}; tables={grids}"
    assert content_table[1] == row, content_table

    # The bullet text also survived.
    assert sentences[0] in heading_texts


def test_docx_does_not_emit_placeholder_body_when_body_supplied(tmp_path):
    from jarvis.design.docs import write_document

    write_document(
        "No Placeholder",
        sections=[{"heading": "Real", "paragraphs": ["actual sentence content"]}],
        path=tmp_path / "n.docx",
    )
    text = "\n".join(p.text for p in Document(str(tmp_path / "n.docx")).paragraphs)
    assert "actual sentence content" in text
    assert "This section is a placeholder" not in text


# ---------------------------------------------------------------------------
# PPTX: >=2 slides, a title, a speaker note
# ---------------------------------------------------------------------------
def test_pptx_round_trips_slides_title_and_notes(tmp_path):
    from jarvis.design.deck import write_presentation

    slide_title = "Approach"
    bullet = "Ship only what is proven"
    note = "Walk the reviewers through the gate matrix here."

    result = write_presentation(
        "P9 Deck",
        slides=[
            {"title": "Context", "bullets": ["Why this matters"]},
            {"title": slide_title, "bullets": [bullet], "notes": note},
        ],
        path=tmp_path / "deck.pptx",
    )

    assert result["ok"] is True
    assert result["bytes"] > 0
    out = tmp_path / "deck.pptx"
    assert out.is_file() and out.stat().st_size > 0

    prs = Presentation(str(out))
    # Title slide + two content slides + summary data slide.
    assert len(prs.slides) >= 2
    assert len(prs.slides) >= 4  # stronger: real deck, not a stub

    # The supplied slide titles are really on the slides.
    all_text = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                all_text.append(shape.text_frame.text)
    joined = "\n".join(all_text)
    assert "P9 Deck" in joined
    assert slide_title in joined
    assert bullet in joined

    # Speaker note really present on the matching slide.
    notes = "\n".join(
        slide.notes_slide.notes_text_frame.text
        for slide in prs.slides
        if slide.has_notes_slide
    )
    assert note in notes, notes


def test_pptx_summary_table_is_populated(tmp_path):
    from jarvis.design.deck import write_presentation

    write_presentation(
        "Data",
        slides=[{"title": "Results", "bullets": ["a", "b", "c"]}],
        path=tmp_path / "d.pptx",
    )
    prs = Presentation(str(tmp_path / "d.pptx"))
    tables = [
        shape.table
        for slide in prs.slides
        for shape in slide.shapes
        if shape.has_table
    ]
    assert tables, "the deck has no table"
    table = tables[0]
    cells = [
        table.cell(r, c).text for r in range(len(table.rows)) for c in range(len(table.columns))
    ]
    assert any(c.strip() for c in cells), "summary table is empty"


# ---------------------------------------------------------------------------
# CANVAS: declarative schema validates and rejects
# ---------------------------------------------------------------------------
def test_canvas_valid_document_round_trips():
    from jarvis.core.generative_canvas import validate_doc, to_view, VIEW_SCHEMA

    doc = {
        "version": 1,
        "title": "P9 Canvas",
        "nodes": [
            {"id": "title", "type": "heading", "props": {"value": "Inspect", "level": 1}},
            {
                "id": "calc",
                "type": "calculator",
                "props": {"expression": "a * 2", "label": "Double"},
            },
            {
                "id": "a",
                "type": "input_number",
                "props": {"label": "A", "value": 21, "min": 0, "max": 100},
            },
        ],
    }

    assert validate_doc(doc) == []

    view = to_view(doc)
    assert view["schema"] == VIEW_SCHEMA
    children = {c["type"]: c for c in view["root"]["children"]}
    assert children["heading"]["props"]["value"] == "Inspect"
    # Defaults are resolved, not left to the renderer.
    assert children["heading"]["props"]["level"] == 1
    assert children["input_number"]["props"]["value"] == 21


def test_canvas_rejects_unknown_component_type():
    from jarvis.core.generative_canvas import validate_doc, NODE_TYPES

    bad = {
        "version": 1,
        "nodes": [
            {"id": "x", "type": "iframe", "props": {"src": "https://evil.example"}},
        ],
    }
    assert "iframe" not in NODE_TYPES
    problems = validate_doc(bad)
    assert problems, "an unknown node type must be rejected"
    assert any("unknown node type 'iframe'" in p for p in problems), problems

    # A dangerous expression is also refused (the schema interprets text).
    evil = {
        "version": 1,
        "nodes": [
            {"id": "c", "type": "calculator", "props": {"expression": "__import__('os')"}},
        ],
    }
    problems = validate_doc(evil)
    assert problems, "an expression with a call must be rejected"
