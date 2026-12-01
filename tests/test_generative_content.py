"""Tests for the generative content layer.

The defect this layer fixes: ``write_document`` and ``write_presentation``
produce valid files, but a caller supplying only section NAMES got placeholder
bodies. These tests pin the three properties that matter:

1. A good model reply produces **real** content -- no placeholders anywhere.
2. An unreachable or malformed model produces ``ok=False`` and **nothing
   fabricated** -- no sections, no slides, no silent defaults.
3. The generated content survives the trip through the real formatter and is
   readable back out of the ``.docx`` -- generation to formatting to artifact.

No network: every model call is a fake ``complete`` callable.

Run: ``.venv/bin/python -m pytest tests/test_generative_content.py -q -p no:cacheprovider``
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

docx = pytest.importorskip("docx", reason="python-docx is not installed")

from jarvis.design.docs import write_document  # noqa: E402
from jarvis.design.generative import (  # noqa: E402
    generate_document_content,
    generate_slide_content,
)


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------
class FakeModel:
    """Records what it was asked and answers with a fixed payload."""

    def __init__(self, reply: Any) -> None:
        self.reply = reply
        self.calls: List[Dict[str, Any]] = []

    async def __call__(self, system: str, user: str, **kwargs: Any) -> Optional[Dict[str, Any]]:
        self.calls.append({"system": system, "user": user, **kwargs})
        return self.reply


def _doc_reply() -> Dict[str, Any]:
    return {
        "sections": [
            {
                "heading": "Overview",
                "body": (
                    "Vantage is a personal AI operating system that keeps the "
                    "operator in control of every consequential action it takes. "
                    "It runs on the operator's own machine, which means the "
                    "model call, the permission decision and the file write all "
                    "happen under one roof. The design goal is that nothing "
                    "irreversible happens without an explicit signature."
                ),
            },
            {
                "heading": "Architecture",
                "body": (
                    "The system is split into a gateway, a permission engine and "
                    "a set of tools that carry their own risk tiers. The gateway "
                    "chooses a model for the task at hand, and the permission "
                    "engine refuses any action whose tier it cannot approve. "
                    "Tools are the only path to a side effect, so the approval "
                    "check cannot be routed around by calling them directly."
                ),
            },
        ]
    }


def _slide_reply() -> Dict[str, Any]:
    return {
        "slides": [
            {
                "title": "Context",
                "bullets": [
                    "Operators want an assistant that acts, not one that only advises.",
                    "The existing stack already separates formatting from content.",
                    "Every consequential action must clear an approval gate.",
                    "Local models are good enough for drafting prose.",
                ],
                "notes": (
                    "Open by naming the gap: we can write the file, but we "
                    "cannot fill it. This is where the demo lands."
                ),
            },
            {
                "title": "Approach",
                "bullets": [
                    "Ask the configured provider for content shaped to the request.",
                    "Validate every body against the shape we promised to write.",
                    "Refuse placeholder text rather than silently shipping it.",
                    "Feed the result straight into the existing formatters.",
                    "Keep the model id out of the code and in the configuration.",
                ],
                "notes": (
                    "The validation step is the interesting one: an unusable "
                    "answer is reported, not repaired."
                ),
            },
        ]
    }


def _run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Document generation
# ---------------------------------------------------------------------------
def test_good_reply_yields_real_bodies() -> None:
    model = FakeModel(_doc_reply())
    result = _run(generate_document_content("Vantage", "Describe the system", ["Overview", "Architecture"], complete=model))

    assert result["ok"] is True
    assert result["error"] == ""
    assert [s["heading"] for s in result["sections"]] == ["Overview", "Architecture"]

    for section in result["sections"]:
        body = section["body"]
        assert len(body) > 120, f"{section['heading']} body is not prose: {body!r}"
        assert body.count(". ") >= 2, f"{section['heading']} body is not several sentences"
        assert "To be written" not in body
        assert "Key point" not in body
        assert "placeholder" not in body.casefold()

    assert "Overview" in model.calls[0]["user"]
    assert "Architecture" in model.calls[0]["user"]


def test_sections_may_be_a_comma_separated_string() -> None:
    model = FakeModel(_doc_reply())
    result = _run(generate_document_content("Vantage", "Describe the system", "Overview, Architecture", complete=model))
    assert result["ok"] is True
    assert [s["heading"] for s in result["sections"]] == ["Overview", "Architecture"]


def test_unreachable_model_yields_failure_and_no_fabricated_sections() -> None:
    model = FakeModel(None)
    result = _run(generate_document_content("Vantage", "Describe the system", ["Overview", "Architecture"], complete=model))

    assert result["ok"] is False
    assert result["sections"] == [], "no sections may be fabricated when the model is unreachable"
    assert result["error"], "the failure must name a reason"


def test_malformed_json_reply_yields_failure() -> None:
    class MalformedModel:
        async def __call__(self, system: str, user: str, **kwargs: Any) -> Any:
            # What a model that ignored "reply with JSON" produces: text, not
            # an object. The router's complete_json parses defensively and
            # yields None for this, so the failure must propagate.
            return None

    result = _run(generate_document_content("Vantage", "Describe the system", ["Overview"], complete=MalformedModel()))
    assert result["ok"] is False
    assert result["sections"] == []
    assert result["error"]


def test_a_model_raising_is_reported_not_fabricated() -> None:
    class BrokenModel:
        async def __call__(self, system: str, user: str, **kwargs: Any) -> Any:
            raise ConnectionError("connection refused")

    result = _run(generate_document_content("Vantage", "Describe the system", ["Overview"], complete=BrokenModel()))
    assert result["ok"] is False
    assert result["sections"] == []
    assert "connection refused" in result["error"]


def test_placeholder_bodies_are_refused() -> None:
    reply = {
        "sections": [
            {
                "heading": "Overview",
                "body": "To be written. Key point one. Key point two. Key point three.",
            },
            {
                "heading": "Architecture",
                "body": "Vantage is split into a gateway and a permission engine. The gateway picks a model. The permission engine refuses risky tiers.",
            },
        ]
    }
    result = _run(generate_document_content("Vantage", "Describe the system", ["Overview", "Architecture"], complete=FakeModel(reply)))
    assert result["ok"] is False
    assert result["sections"] == []
    assert "placeholder" in result["error"].casefold()


def test_wrong_shape_is_refused_and_named() -> None:
    reply = {"sections": [{"heading": "Overview", "body": 17}]}
    result = _run(generate_document_content("Vantage", "Describe the system", ["Overview"], complete=FakeModel(reply)))
    assert result["ok"] is False
    assert result["sections"] == []
    assert "Overview" in result["error"]


def test_a_real_sentence_may_discuss_placeholders() -> None:
    # Regression: the bare word "placeholder" is vocabulary, not a placeholder.
    # A real body that argues *against* placeholder text must be accepted --
    # otherwise a correct model answer is refused as if it were the defect.
    reply = {
        "sections": [
            {
                "heading": "Overview",
                "body": (
                    "This layer refuses placeholder text rather than shipping it. "
                    "When a body is unusable it reports the problem and writes nothing. "
                    "That keeps a full file from ever looking finished while being empty."
                ),
            }
        ]
    }
    result = _run(generate_document_content("Vantage", "Describe the system", ["Overview"], complete=FakeModel(reply)))
    assert result["ok"] is True, result["error"]


def test_a_skipped_section_is_refused() -> None:
    reply = {"sections": [{"heading": "Overview", "body": "One sentence here. Two sentences here. Three to finish."}]}
    result = _run(generate_document_content("Vantage", "Describe the system", ["Overview", "Architecture"], complete=FakeModel(reply)))
    assert result["ok"] is False
    assert result["sections"] == []
    assert "Architecture" in result["error"]


# ---------------------------------------------------------------------------
# Slide generation
# ---------------------------------------------------------------------------
def test_good_slide_reply_yields_real_bullets() -> None:
    model = FakeModel(_slide_reply())
    result = _run(generate_slide_content("Vantage", "Pitch the work", ["Context", "Approach"], complete=model))

    assert result["ok"] is True
    assert result["error"] == ""
    assert [s["title"] for s in result["slides"]] == ["Context", "Approach"]

    for slide in result["slides"]:
        bullets = slide["bullets"]
        assert 3 <= len(bullets) <= 5, bullets
        for bullet in bullets:
            assert bullet.strip()
            assert "Key point" not in bullet
            assert "To be written" not in bullet
        assert slide["notes"]
        assert "placeholder" not in slide["notes"].casefold()


def test_unreachable_model_yields_failure_and_no_fabricated_slides() -> None:
    result = _run(generate_slide_content("Vantage", "Pitch the work", ["Context", "Approach"], complete=FakeModel(None)))
    assert result["ok"] is False
    assert result["slides"] == []
    assert result["error"]


def test_malformed_json_slide_reply_yields_failure() -> None:
    class MalformedModel:
        async def __call__(self, system: str, user: str, **kwargs: Any) -> Any:
            return {"slides": "not a list"}

    result = _run(generate_slide_content("Vantage", "Pitch the work", ["Context"], complete=MalformedModel()))
    assert result["ok"] is False
    assert result["slides"] == []
    assert "list" in result["error"].casefold()


def test_too_few_bullets_are_refused() -> None:
    reply = {
        "slides": [
            {
                "title": "Context",
                "bullets": ["Only one real point about the context of the work."],
                "notes": "Some real speaker notes about this slide here.",
            }
        ]
    }
    result = _run(generate_slide_content("Vantage", "Pitch the work", ["Context"], complete=FakeModel(reply)))
    assert result["ok"] is False
    assert result["slides"] == []
    assert "bullet" in result["error"].casefold()


def test_placeholder_bullets_are_refused() -> None:
    reply = {
        "slides": [
            {
                "title": "Context",
                "bullets": [
                    "Key point one is here.",
                    "Key point two is here.",
                    "Key point three is here.",
                ],
                "notes": "Some real speaker notes about this slide here.",
            }
        ]
    }
    result = _run(generate_slide_content("Vantage", "Pitch the work", ["Context"], complete=FakeModel(reply)))
    assert result["ok"] is False
    assert result["slides"] == []


# ---------------------------------------------------------------------------
# Integration: generation -> formatting -> a readable artifact
# ---------------------------------------------------------------------------
def test_generated_content_lands_in_a_real_docx(tmp_path: Path) -> None:
    generated = _run(
        generate_document_content(
            "Vantage Design Brief",
            "A short brief explaining how Vantage generates document content.",
            ["Overview", "Architecture"],
            complete=FakeModel(_doc_reply()),
        )
    )
    assert generated["ok"] is True

    target = tmp_path / "brief.docx"
    written = write_document(
        "Vantage Design Brief",
        [
            {"heading": s["heading"], "paragraphs": [s["body"]]}
            for s in generated["sections"]
        ],
        audience="Engineering",
        path=target,
    )
    assert written["ok"] is True

    document = docx.Document(str(target))
    texts = "\n".join(p.text for p in document.paragraphs)

    for section in generated["sections"]:
        assert section["heading"] in texts
        # The model's actual sentences must be IN the file, verbatim.
        assert section["body"] in texts

    assert "This section is a placeholder" not in texts
    assert "To be written" not in texts
    assert "Key point" not in texts


def test_generated_slides_land_in_a_real_pptx(tmp_path: Path) -> None:
    pptx = pytest.importorskip("pptx", reason="python-pptx is not installed")
    from jarvis.design.deck import write_presentation

    generated = _run(
        generate_slide_content(
            "Vantage Design Brief",
            "A short deck explaining the same work.",
            ["Context", "Approach"],
            complete=FakeModel(_slide_reply()),
        )
    )
    assert generated["ok"] is True

    target = tmp_path / "brief.pptx"
    written = write_presentation(
        "Vantage Design Brief",
        [
            {"title": s["title"], "bullets": s["bullets"], "notes": s["notes"]}
            for s in generated["slides"]
        ],
        path=target,
    )
    assert written["ok"] is True

    presentation = pptx.Presentation(str(target))
    all_text: List[str] = []
    for slide in presentation.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                all_text.append(shape.text_frame.text)
        if slide.has_notes_slide:
            all_text.append(slide.notes_slide.notes_text_frame.text)
    joined = "\n".join(all_text)

    for slide_spec in generated["slides"]:
        assert slide_spec["title"] in joined
        for bullet in slide_spec["bullets"]:
            assert bullet in joined
        assert slide_spec["notes"] in joined

    assert "Placeholder: the argument" not in joined
    assert "Key point one" not in joined
