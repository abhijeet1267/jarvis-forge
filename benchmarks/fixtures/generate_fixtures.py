#!/usr/bin/env python3
"""Deterministic PNG fixture generator for Vantage M1 vision benchmarks.

Creates:
- benchmarks/fixtures/vision_01_ui_card.png
- benchmarks/fixtures/vision_02_chart.png

Uses Pillow when installed in the active virtualenv, with a pure-stdlib PNG
fallback so fixture generation never requires network access or extra deps.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent


def _write_raw_png(path: Path, width: int, height: int, rgb_rows: list[bytes]) -> None:
    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + row for row in rgb_rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=9))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def _generate_with_pillow() -> bool:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return False

    # 1. UI Card Fixture
    img1 = Image.new("RGB", (480, 240), (248, 249, 252))
    d1 = ImageDraw.Draw(img1)
    d1.rounded_rectangle([24, 24, 456, 216], radius=14, fill=(255, 255, 255), outline=(210, 216, 226), width=2)
    d1.rectangle([24, 24, 456, 72], fill=(24, 34, 56))
    d1.text((42, 42), "Vantage Approval", fill=(255, 255, 255))
    d1.text((42, 92), "Confirm local model action?", fill=(35, 42, 54))
    d1.rounded_rectangle([42, 146, 186, 190], radius=8, fill=(22, 163, 74))
    d1.text((88, 162), "Approve", fill=(255, 255, 255))
    d1.rounded_rectangle([206, 146, 350, 190], radius=8, fill=(226, 232, 240))
    d1.text((258, 162), "Cancel", fill=(30, 41, 59))
    img1.save(FIXTURES_DIR / "vision_01_ui_card.png", format="PNG")

    # 2. Latency Bar Chart Fixture
    img2 = Image.new("RGB", (480, 240), (255, 255, 255))
    d2 = ImageDraw.Draw(img2)
    d2.text((24, 18), "Model Latency (ms)", fill=(15, 23, 42))
    bars = [
        ("fast-4b (85 ms)", 80, (34, 197, 94)),
        ("mid-9b (240 ms)", 175, (59, 130, 246)),
        ("deep-27b (1420 ms)", 340, (239, 68, 68)),
    ]
    y = 64
    for label, width_px, color in bars:
        d2.text((24, y), label, fill=(30, 41, 59))
        d2.rectangle([24, y + 18, 24 + width_px, y + 40], fill=color)
        y += 54
    img2.save(FIXTURES_DIR / "vision_02_chart.png", format="PNG")
    return True


def _generate_stdlib_fallback() -> None:
    # Deterministic 240x120 RGB patterns with clear color blocks
    w, h = 240, 120
    rows1: list[bytes] = []
    for y in range(h):
        row = bytearray()
        for x in range(w):
            if y < 28:
                row.extend((24, 34, 56))
            elif 72 <= y <= 104 and 20 <= x <= 105:
                row.extend((22, 163, 74))
            elif 72 <= y <= 104 and 125 <= x <= 210:
                row.extend((226, 232, 240))
            else:
                row.extend((250, 251, 254))
        rows1.append(bytes(row))
    _write_raw_png(FIXTURES_DIR / "vision_01_ui_card.png", w, h, rows1)

    rows2: list[bytes] = []
    for y in range(h):
        row = bytearray()
        for x in range(w):
            if 20 <= y <= 40 and 16 <= x <= 64:
                row.extend((34, 197, 94))
            elif 52 <= y <= 72 and 16 <= x <= 130:
                row.extend((59, 130, 246))
            elif 84 <= y <= 104 and 16 <= x <= 215:
                row.extend((239, 68, 68))
            else:
                row.extend((255, 255, 255))
        rows2.append(bytes(row))
    _write_raw_png(FIXTURES_DIR / "vision_02_chart.png", w, h, rows2)


def main() -> int:
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    if not _generate_with_pillow():
        _generate_stdlib_fallback()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
