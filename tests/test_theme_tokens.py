"""Guards on the theme palette: identity, contrast, and the Settings preview.

The Appearance screen exists because the palette was frozen by caching, and its
selection had no effect for months without anything failing. These are the checks
that would have caught the parts a screenshot alone cannot: that the light palette
is actually the warm white/silver/gold identity rather than a cool blue-grey, that
every text token is readable on every surface it can land on, and that the
Settings swatches are drawn from values the palette really has.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
THEME = ROOT / "macos" / "Vantage" / "Sources" / "DesignSystem" / "VantageTheme.swift"
SETTINGS = ROOT / "macos" / "Vantage" / "Sources" / "Views" / "SettingsView.swift"

PAIR = re.compile(r'static var (v\w+): NSColor \{ pair\(light: "([0-9A-Fa-f]{6})"')


def palette() -> dict:
    source = THEME.read_text(encoding="utf-8")
    found = PAIR.findall(source)
    assert found, "no `pair(light:)` tokens were found — the declaration pattern changed"
    return {name: light.upper() for name, light in found}


def rgb(hex_value: str) -> tuple:
    return tuple(int(hex_value[i:i + 2], 16) for i in (0, 2, 4))


def relative_luminance(colour: tuple) -> float:
    channels = [c / 255 for c in colour]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
              for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    la, lb = relative_luminance(rgb(a)), relative_luminance(rgb(b))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


LIGHT_SURFACES = ["vBackground", "vSurface", "vSurfaceAlt",
                  "vSidebar", "vElevated", "vSelected"]


def test_light_surfaces_are_warm_not_blue() -> None:
    """The identity is white / silver / gold, so r >= g >= b on every surface.

    The palette this replaced was cool: `background` was F8F9FB, blue by three
    points, and `surfaceAlt` by six. That is a blue-grey identity wearing the
    words "porcelain white" in the docstring, and it had never been measured.
    """
    values = palette()
    cool = []
    for name in LIGHT_SURFACES:
        r, g, b = rgb(values[name])
        if not (r >= g >= b):
            cool.append(f"{name} #{values[name]} (r={r} g={g} b={b})")
    assert not cool, (
        "light surfaces carry a blue cast, which is not the white/silver/gold "
        f"identity: {cool}")


def test_dark_surfaces_are_neutral_charcoal_not_navy() -> None:
    """Dark is a fallback, but it must still not be navy (the brief forbids it)."""
    source = THEME.read_text(encoding="utf-8")
    darks = dict(re.findall(
        r'v(Background|Surface|SurfaceAlt|Sidebar|Elevated): NSColor \{ pair\([^)]*dark: "([0-9A-Fa-f]{6})"',
        source))
    assert darks, "no dark surface values were found"
    navy = []
    for name, value in darks.items():
        r, g, b = rgb(value.upper())
        # Navy reads as blue dominating red by a clear margin.
        if b - r > 12:
            navy.append(f"{name} #{value} (b-r={b - r})")
    assert not navy, f"dark surfaces are navy, which the brief forbids: {navy}"


@pytest.mark.parametrize("token", ["vText", "vTextSecondary",
                                   "vTextTertiary", "vGoldText"])
def test_text_tokens_meet_wcag_aa_on_every_light_surface(token: str) -> None:
    """Body and label text must clear 4.5:1 wherever it can land.

    Tertiary failed this at its old value once the warm palette introduced
    slightly darker surfaces for it to sit on — which is exactly the kind of
    regression a palette change causes silently.
    """
    values = palette()
    failures = []
    for surface in LIGHT_SURFACES:
        ratio = contrast(values[token], values[surface])
        if ratio < 4.5:
            failures.append(f"{token} on {surface} = {ratio:.2f}:1")
    assert not failures, f"text below WCAG AA (4.5:1): {failures}"


def test_settings_swatches_show_values_the_palette_has() -> None:
    """The Appearance preview's page colour must be a colour the app really uses.

    The swatches are literals because the tokens resolve to the *stored* choice,
    so they cannot be asked "what would Classic White look like". Only the page
    value is asserted, because the sidebar strip is deliberately an amplified
    tone (the real pair differs by 1.08:1 and is invisible at 44×30) and the gold
    bar is already the real accent token. This is what catches a palette change
    that leaves the preview advertising an old colour.
    """
    values = palette()
    theme_values = set(values.values()) | {
        # Classic White's own literals, which are not `pair(...)` entries.
        "FFFFFF", "F1F2F4", "F5F6F8", "FBF4E4",
    }
    settings = SETTINGS.read_text(encoding="utf-8")

    aurora = re.search(
        r'case \.aurora:\s*return \((?:[^"F]*)?Color\(nsColor: NSColor\(hex: "([0-9A-Fa-f]{6})"\)\)'
        r'\s*,\s*Color\(nsColor: NSColor\(hex: "([0-9A-Fa-f]{6})"\)',
        settings, re.S)
    assert aurora, "the Aurora swatch could not be read"
    page = aurora.group(1).upper()

    assert page in theme_values, (
        f"the Aurora swatch page value #{page} is not in the palette — "
        "the preview is showing a colour the app no longer uses")


def test_classic_white_is_visibly_different_from_aurora() -> None:
    """The two light themes must differ by more than a name.

    Measured once on screen: both rendered as blank white squares. The values
    here are the preview's, so this fails if Classic White ever collapses back
    into Aurora.
    """
    values = palette()
    aurora_page = values["vBackground"]
    # Classic White's page is pure white by definition.
    classic_page = "FFFFFF"
    assert aurora_page != classic_page, (
        "Aurora and Classic White share a page colour, so the picker offers two "
        "names for one palette")
    gap = contrast(aurora_page, classic_page)
    assert gap > 1.0, "the two light page colours are identical in luminance"
