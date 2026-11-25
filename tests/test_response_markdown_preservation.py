"""The answer path must hand the model's Markdown to the transcript intact.

Measured defect this file guards (2026-11-26): ``" ".join(str(answer).split())[:600]``
flattened every answer onto one line and truncated it at 600 characters. A real
gpt-oss-120b reply stored with 16 table pipes and zero newlines — the table and
the fenced code block were unreadable, and the transcript renderer had nothing
to render.

These tests are deliberately about the *text contract*, not about pixels, so they
run without a display and without a provider.
"""

from __future__ import annotations

import pytest

from jarvis.core.orchestrator import JarvisCore


@pytest.fixture(scope="module")
def preserve():
    return staticmethod(JarvisCore._preserve_markdown).__func__


MARKDOWN_ANSWER = """## Language Comparison

| Feature | Python | Rust |
|---|---|---|
| Speed | Interpreted, slower | Compiled, fast |

```python
def greet(name):
    print(f"Hello, {name}!")
```
"""


def test_structure_survives(preserve):
    out = preserve(MARKDOWN_ANSWER)
    assert out.count("\n") >= 8, "newlines must survive the handler"
    assert "```python" in out, "fence must survive"
    assert "| Feature | Python | Rust |" in out, "table row must stay on its own line"
    assert "    print(" in out, "code indentation must be byte-exact"


def test_answer_is_not_truncated(preserve):
    long_answer = "\n".join(f"line {i}" for i in range(400))
    out = preserve(long_answer)
    assert len(out) > 3000, f"long answers must not be cut off (got {len(out)})"
    assert out.endswith("line 399")


def test_blank_line_runs_are_reduced(preserve):
    assert preserve("a\n\n\n\n\nb") == "a\n\nb"


def test_two_space_hard_break_is_kept(preserve):
    assert preserve("a  \nb") == "a  \nb", "exactly two spaces is a Markdown hard break"


def test_three_spaces_are_trimmed(preserve):
    # A first implementation used `endswith("  ")`, which kept every run of
    # spaces alive. Only exactly two is meaningful.
    assert preserve("a   \nb") == "a\nb"


def test_outer_blank_lines_trimmed_indentation_kept(preserve):
    assert preserve("\n\n  code line\n\n") == "  code line"


def test_crlf_is_normalised(preserve):
    assert preserve("a\r\nb") == "a\nb"


def test_empty_stays_empty(preserve):
    assert preserve("") == ""


def test_heading_levels_are_not_rewritten(preserve):
    source = "# One\n\n## Two\n\n###### Six"
    assert preserve(source) == source