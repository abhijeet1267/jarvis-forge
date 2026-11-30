"""Acceptance tests for the real PowerPoint deck writer.

A file existing is not acceptance. Each test writes into a fresh temp directory,
then **reopens the file with python-pptx** and asserts the deck's content is
really there: slide count, slide titles, the exact bullet text, table cell
values, and speaker notes.

Text fitting is asserted by behaviour, not by a magic number: the point size
chosen for a dense slide must be *smaller* than for a sparse one, and the text
we set must be exactly what reads back (no truncation, no autofit discard).

Run: ``.venv/bin/python -m pytest tests/test_deck_generation.py -q -p no:cacheprovider``
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import List

import pytest

pptx = pytest.importorskip("pptx", reason="python-pptx is not installed")

from jarvis.design.deck import BULLET_SIZES, MIN_BULLET_SIZE, presentation, write_presentation  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _titles(slides) -> List[str]:
    return [slide.shapes.title.text if slide.shapes.title else "" for slide in slides]


def _body_text(slide) -> str:
    """The text of the content placeholder, not the title."""
    for shape in slide.shapes:
        if shape.has_text_frame and shape != slide.shapes.title:
            return shape.text_frame.text
    return ""


def _body_frame(slide):
    for shape in slide.shapes:
        if shape.has_text_frame and shape != slide.shapes.title:
            return shape.text_frame
    return None


def _bullet_sizes(slide) -> List[float]:
    frame = _body_frame(slide)
    if frame is None:
        return []
    sizes = []
    for para in frame.paragraphs:
        for run in para.runs:
            if run.font.size is not None:
                sizes.append(run.font.size.pt)
    return sizes


def _all_tables(slides):
    return [shape.table for slide in slides for shape in slide.shapes if shape.has_table]


# ---------------------------------------------------------------------------
# Legacy HTML deck is preserved (it has callers)
# ---------------------------------------------------------------------------
def test_html_deck_still_works_for_existing_callers() -> None:
    result = presentation("Update", "Context, Results")
    assert result["ok"]
    assert 'class="slide"' in result["html"]
    assert result["slides"] == ["Context", "Results"]


# ---------------------------------------------------------------------------
# The real deck
# ---------------------------------------------------------------------------
def test_write_presentation_creates_a_non_trivial_pptx(tmp_path: Path) -> None:
    target = tmp_path / "deck.pptx"
    result = write_presentation("Roadmap", "Context, Approach", path=target)

    assert result["ok"] is True
    assert result["path"] == str(target)
    assert target.is_file()
    assert target.stat().st_size > 20000, "a real pptx with 4 slides is far larger than a stub"
    assert target.read_bytes()[:2] == b"PK", "pptx is an OOXML zip"


def test_slide_count_and_titles_read_back(tmp_path: Path) -> None:
    target = tmp_path / "counted.pptx"
    write_presentation("Counted", ["Intro", "Body", "Close"], path=target)

    prs = pptx.Presentation(str(target))
    # title + three content slides + the data slide
    assert len(prs.slides) == 5
    titles = _titles(prs.slides)
    assert titles[0] == "Counted"
    assert titles[1:4] == ["Intro", "Body", "Close"]
    assert titles[4] == "Summary"


def test_bullet_text_is_exactly_what_was_set(tmp_path: Path) -> None:
    target = tmp_path / "bullets.pptx"
    points = ["First real point", "Second real point", "Third real point"]
    write_presentation(
        "Bulleted", [{"title": "Findings", "bullets": points}], path=target
    )

    prs = pptx.Presentation(str(target))
    slide = prs.slides[1]
    assert slide.shapes.title.text == "Findings"
    assert _body_text(slide) == "\n".join(points), "the text read back is the text written"
    assert _body_frame(slide).word_wrap is True, "wrapping is on, so long lines wrap not clip"


def test_dense_slides_get_smaller_text_than_sparse_ones(tmp_path: Path) -> None:
    target = tmp_path / "fitting.pptx"
    sparse = ["One short point"]
    dense = [f"Point number {i} with a reasonably long explanation attached to it" for i in range(7)]
    write_presentation(
        "Fitting",
        [{"title": "Sparse", "bullets": sparse}, {"title": "Dense", "bullets": dense}],
        path=target,
    )

    prs = pptx.Presentation(str(target))
    sparse_sizes = _bullet_sizes(prs.slides[1])
    dense_sizes = _bullet_sizes(prs.slides[2])

    assert sparse_sizes and dense_sizes
    assert max(dense_sizes) < max(sparse_sizes), (
        "more bullets must be set at a smaller size so they fit the placeholder"
    )
    assert min(dense_sizes) >= MIN_BULLET_SIZE
    assert max(sparse_sizes) <= BULLET_SIZES[1]

    # And no bullet chose a size above the table's ceiling for its count.
    assert max(dense_sizes) <= BULLET_SIZES[len(dense)]


def test_long_bullets_are_never_truncated_by_fitting(tmp_path: Path) -> None:
    target = tmp_path / "long.pptx"
    long_point = "x" * 500
    write_presentation(
        "Long", [{"title": "Long point", "bullets": [long_point]}], path=target
    )

    prs = pptx.Presentation(str(target))
    assert _body_text(prs.slides[1]) == long_point, (
        "shrinking the font must not drop characters from the text"
    )


def test_data_slide_has_a_real_editable_table(tmp_path: Path) -> None:
    target = tmp_path / "table.pptx"
    write_presentation(
        "Tabled",
        [
            {
                "title": "Results",
                "table": {
                    "headers": ["Metric", "Before", "After"],
                    "rows": [["P95 latency", "40ms", "12ms"], ["Error rate", "2%", "0.1%"]],
                },
            }
        ],
        path=target,
    )

    prs = pptx.Presentation(str(target))
    tables = _all_tables(prs.slides)
    assert len(tables) == 1
    table = tables[0]

    assert len(table.rows) == 3
    assert len(table.columns) == 3
    assert [table.cell(0, c).text for c in range(3)] == ["Metric", "Before", "After"]
    assert [table.cell(1, c).text for c in range(3)] == ["P95 latency", "40ms", "12ms"]
    assert [table.cell(2, c).text for c in range(3)] == ["Error rate", "2%", "0.1%"]


def test_summary_table_is_emitted_when_no_data_supplied(tmp_path: Path) -> None:
    target = tmp_path / "summary.pptx"
    write_presentation("Summarised", "One, Two", path=target)

    prs = pptx.Presentation(str(target))
    tables = _all_tables(prs.slides)
    assert len(tables) == 1, "the deck never ships a data slide with an empty placeholder"
    table = tables[0]
    assert table.cell(0, 0).text == "Slide"
    assert table.cell(0, 1).text == "Points"
    assert table.cell(1, 0).text == "2. One"
    assert table.cell(2, 0).text == "3. Two"


def test_speaker_notes_are_present_and_read_back(tmp_path: Path) -> None:
    target = tmp_path / "notes.pptx"
    write_presentation(
        "Noted",
        [{"title": "Narrated", "bullets": ["A point"], "notes": "Pause here; the numbers matter."}],
        path=target,
    )

    prs = pptx.Presentation(str(target))
    narrated = prs.slides[1]
    assert narrated.has_notes_slide
    assert "Pause here; the numbers matter." in narrated.notes_slide.notes_text_frame.text

    # Every slide has notes -- the title slide states the deck's status, and a
    # slide written without notes says so rather than pretending it is ready.
    for slide in prs.slides:
        assert slide.has_notes_slide
        assert slide.notes_slide.notes_text_frame.text.strip(), "no slide ships silent notes"


def test_a_slide_without_bullets_says_it_is_a_placeholder(tmp_path: Path) -> None:
    target = tmp_path / "placeholder.pptx"
    write_presentation("Bare", "Only Title", path=target)

    prs = pptx.Presentation(str(target))
    body = _body_text(prs.slides[1])
    assert "Placeholder" in body, "an unwritten slide admits it instead of looking complete"


def test_metadata_and_errors(tmp_path: Path) -> None:
    target = tmp_path / "meta.pptx"
    when = datetime(2026, 3, 4, tzinfo=timezone.utc)
    write_presentation("Meta Deck", "One", path=target, author="Test Author", created_at=when)

    prs = pptx.Presentation(str(target))
    assert prs.core_properties.title == "Meta Deck"
    assert prs.core_properties.author == "Test Author"
    assert "2026-03-04" in prs.slides[0].placeholders[1].text_frame.text

    with pytest.raises(ValueError):
        write_presentation("", "One", path=tmp_path / "x.pptx")
    with pytest.raises(ValueError):
        write_presentation("Has Title", "One")


def test_extension_is_forced_to_pptx(tmp_path: Path) -> None:
    result = write_presentation("Suffix", "One", path=tmp_path / "no-suffix")
    written = Path(result["path"])
    assert written.suffix == ".pptx"
    assert written.is_file()