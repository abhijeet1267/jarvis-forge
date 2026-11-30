"""Acceptance tests for the real Word document writer.

The point of these tests is that a file merely *existing* is not acceptance.
Each test writes into a fresh temp directory, then **reopens the file with
python-docx** and asserts the content it was asked for is actually inside the
document: heading text, paragraph text, bullet items, table cell values, the
metadata block, and the embedded image.

Run: ``.venv/bin/python -m pytest tests/test_document_generation.py -q -p no:cacheprovider``
"""

from __future__ import annotations

import struct
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import List

import pytest

docx = pytest.importorskip("docx", reason="python-docx is not installed")

from jarvis.design.docs import documentation, write_document  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _all_text(document) -> str:
    """Every piece of text in the document, paragraphs and tables alike."""
    parts: List[str] = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _paragraph_texts(document) -> List[str]:
    return [p.text for p in document.paragraphs]


def _write_png(path: Path, width: int = 64, height: int = 64) -> Path:
    """Write a tiny valid PNG so the embed path is exercised for real.

    Built with the standard library only: a PNG signature, IHDR, a zlib-
    compressed unfiltered RGB image, and IEND. No Pillow dependency.
    """
    signature = b"\x89PNG\r\n\x1a\n"

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes([40, 90, 200]) * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        signature + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    )
    return path


# ---------------------------------------------------------------------------
# Legacy outline is preserved (it has callers)
# ---------------------------------------------------------------------------
def test_outline_function_still_works_for_existing_callers() -> None:
    result = documentation("Guide", "Overview, Setup")
    assert result["ok"]
    assert result["markdown"].startswith("# Guide")
    assert result["sections"] == ["Overview", "Setup"]


# ---------------------------------------------------------------------------
# The real document
# ---------------------------------------------------------------------------
def test_write_document_creates_a_non_trivial_docx(tmp_path: Path) -> None:
    target = tmp_path / "report.docx"
    result = write_document("Quarterly Report", "Overview, Results", "Leads", path=target)

    assert result["ok"] is True
    assert result["path"] == str(target)
    assert target.is_file()
    assert target.stat().st_size > 4000, "a real docx is far larger than a stub"
    # A .docx is a ZIP container; its first bytes are the local file header.
    assert target.read_bytes()[:2] == b"PK"


def test_written_headings_and_paragraphs_read_back(tmp_path: Path) -> None:
    target = tmp_path / "detailed.docx"
    write_document(
        "Detailed Doc",
        [
            {"heading": "Introduction", "paragraphs": ["First paragraph body.", "Second paragraph body."]},
            {"heading": "Method", "paragraphs": "A single multiline string body."},
        ],
        audience="Engineers",
        path=target,
    )

    document = docx.Document(str(target))
    text = _all_text(document)

    assert "Detailed Doc" in text
    assert "Introduction" in text
    assert "First paragraph body." in text
    assert "Second paragraph body." in text
    assert "Method" in text
    assert "A single multiline string body." in text

    styles = {p.style.name for p in document.paragraphs if p.text == "Introduction"}
    assert styles == {"Heading 1"}, "section names are real headings, not bold body text"


def test_bullets_are_list_paragraphs_with_the_right_text(tmp_path: Path) -> None:
    target = tmp_path / "bullets.docx"
    write_document(
        "Bullet Doc",
        [{"heading": "Points", "bullets": ["Alpha point", "Beta point", "Gamma point"]}],
        path=target,
    )

    document = docx.Document(str(target))
    bullets = [
        (p.text, p.style.name)
        for p in document.paragraphs
        if p.text in {"Alpha point", "Beta point", "Gamma point"}
    ]
    assert len(bullets) == 3
    assert all(style == "List Bullet" for _, style in bullets), bullets


def test_real_table_cells_read_back(tmp_path: Path) -> None:
    target = tmp_path / "table.docx"
    write_document(
        "Table Doc",
        [
            {
                "heading": "Metrics",
                "table": {
                    "headers": ["Metric", "Q1", "Q2"],
                    "rows": [["Latency", "12", "9"], ["Errors", "4", "1"]],
                },
            }
        ],
        path=target,
    )

    document = docx.Document(str(target))
    # The metrics table is the last one written.
    table = document.tables[-1]
    assert len(table.rows) == 3
    assert len(table.columns) == 3
    assert [c.text for c in table.rows[0].cells] == ["Metric", "Q1", "Q2"]
    assert [c.text for c in table.rows[1].cells] == ["Latency", "12", "9"]
    assert [c.text for c in table.rows[2].cells] == ["Errors", "4", "1"]


def test_metadata_block_carries_title_audience_and_author(tmp_path: Path) -> None:
    target = tmp_path / "meta.docx"
    when = datetime(2026, 1, 2, tzinfo=timezone.utc)
    write_document(
        "Metadata Doc",
        "Overview",
        "Operators",
        author="Test Author",
        created_at=when,
        path=target,
    )

    document = docx.Document(str(target))
    meta = document.tables[0]
    rows = {row.cells[0].text: row.cells[1].text for row in meta.rows}
    assert rows["Title"] == "Metadata Doc"
    assert rows["Audience"] == "Operators"
    assert rows["Author"] == "Test Author"
    assert rows["Created"] == "2026-01-02"

    # Core properties are set too, so the file identifies itself outside Word.
    assert document.core_properties.title == "Metadata Doc"
    assert document.core_properties.author == "Test Author"


def test_embedded_image_is_actually_in_the_document(tmp_path: Path) -> None:
    image = _write_png(tmp_path / "figure.png")
    target = tmp_path / "with-image.docx"
    result = write_document(
        "Illustrated Doc", "Overview", path=target, image=image
    )

    assert result["problems"] == []
    document = docx.Document(str(target))
    assert document.inline_shapes, "the picture was embedded as a real inline shape"
    # The image bytes are stored verbatim inside the docx zip.
    import zipfile

    with zipfile.ZipFile(target) as archive:
        media = [n for n in archive.namelist() if n.startswith("word/media/")]
        assert media, "docx contains a media part"
        assert any(archive.read(n) == image.read_bytes() for n in media)


def test_a_missing_image_is_reported_not_swallowed(tmp_path: Path) -> None:
    target = tmp_path / "missing-image.docx"
    result = write_document(
        "Doc", "Overview", path=target, image=tmp_path / "nope.png"
    )

    assert result["ok"] is True, "the rest of the document is still written"
    assert any("nope.png" in problem for problem in result["problems"])
    assert docx.Document(str(target)).paragraphs, "file is still a valid document"


def test_empty_sections_are_labelled_as_placeholders(tmp_path: Path) -> None:
    target = tmp_path / "placeholders.docx"
    write_document("Placeholder Doc", "Overview, Usage", path=target)

    document = docx.Document(str(target))
    text = _all_text(document)
    assert "Overview" in text and "Usage" in text
    assert text.count("This section is a placeholder") == 2, (
        "an unwritten section says so instead of looking finished"
    )


def test_missing_title_and_path_are_errors_not_silent_success(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        write_document("", "Overview", path=tmp_path / "x.docx")
    with pytest.raises(ValueError):
        write_document("Has Title", "Overview")


def test_extension_is_forced_to_docx(tmp_path: Path) -> None:
    target = tmp_path / "no-suffix"
    result = write_document("Suffix Doc", "Overview", path=target)
    written = Path(result["path"])
    assert written.suffix == ".docx"
    assert written.is_file()