"""Contract guard for the Create Studio screen.

The measured defect this file defends against: the app had **zero** Swift
references to ``project_brain``, ``generative_canvas``, ``write_document`` or
``write_presentation``. The generative capabilities existed only in Python, so
no screen could reach them. ``CreateStudioView.swift`` is that screen.

These are cheap source-reading assertions, not a build. They exist to catch the
"button that does nothing" regression: a control that is drawn but whose action
never reaches an endpoint, or a fabricated sample result shown as if real.

Run: ``.venv/bin/python -m pytest tests/test_create_studio_contract.py -q -p no:cacheprovider``
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIEW = ROOT / "macos" / "Vantage" / "Sources" / "Views" / "CreateStudioView.swift"


def _source() -> str:
    assert VIEW.exists(), f"CreateStudioView.swift is missing at {VIEW}"
    return VIEW.read_text(encoding="utf-8")


def test_every_generative_endpoint_is_present():
    """All three backend surfaces the screen claims to drive are actually called."""
    src = _source()
    for path in ("/generative/document", "/generative/presentation",
                 "/canvas/validate", "/canvas/run"):
        assert path in src, f"endpoint {path} is not referenced in CreateStudioView.swift"


def test_each_button_label_maps_to_a_real_endpoint():
    """Every action button sits next to a call to one of the real routes.

    This is the core "decorative button" guard. The screen has three primary
    generate actions (report, deck, canvas) and an Open action for a written
    file. The three generate actions must each be followed, within the same
    function, by a POST to the matching route.
    """
    src = _source()

    # The three primary generate controls, by their user-visible labels.
    primary_labels = ["Generate report", "Generate deck", "Generate"]
    for label in primary_labels:
        assert f'"{label}"' in src or f'? "{label}"' in src or f': "{label}"' in src, \
            f"expected a control labelled {label!r}"

    # Every one of these generate functions must call api.post on a real route.
    # Bound the check to a window after each label to keep it meaningful.
    for label, endpoint in (("Generate report", "/generative/document"),
                            ("Generate deck", "/generative/presentation"),
                            ("Generate", "/canvas/validate")):
        idx = src.find(f'"{label}"')
        assert idx != -1, f"missing button {label!r}"
        window = src[idx: idx + 2000]
        assert endpoint in window, (
            f"button {label!r} does not reach {endpoint} nearby; "
            "it may be a control that does nothing")

    # The Open button must actually open the written file, not be decorative.
    assert 'Button("Open")' in src, "expected an Open button for the generated file"
    assert "NSWorkspace.shared.open(" in src, "Open must open the file via NSWorkspace"


def test_no_placeholder_or_fabricated_result():
    """No TODO stub, and no client-side sample result presented as real output."""
    src = _source()
    upper = src.upper()
    for marker in ("TODO", "FIXME", "XXX", "PLACEHOLDER_RESULT", "SAMPLE_RESULT"):
        assert marker not in upper, f"placeholder marker {marker!r} found in the view"

    # A "generate" screen must never hardcode a fake path or a fake answer that
    # it displays as though the backend produced it. The only file paths the
    # view knows are the ones it receives; it must not declare a literal result
    # path/answer as state.
    forbidden = [
        'let samplePath', 'var samplePath', 'let fakePath', 'var fakePath',
        'let mockResult', 'var mockResult', 'let placeholderResult',
    ]
    for needle in forbidden:
        assert needle not in src, f"fabricated-result declaration {needle!r} found"

    # The displayed path comes from the decoded response, not an inline literal
    # .docx/.pptx string presented as the result.
    assert re.search(r'result\.path', src), \
        "the shown path must come from the decoded response (result.path)"


def test_failure_path_is_handled_and_shown():
    """An error state must exist and be rendered, so a server error is not swallowed."""
    src = _source()

    # A declared error state...
    assert re.search(r'@State private var (error|runError): String\?', src), \
        "expected a String? error state property"
    # ...that every tab can populate from a thrown error...
    assert "catch {" in src and "localizedDescription" in src, \
        "expected thrown errors to be caught and read into the error state"
    # ...and that is actually shown to the person.
    assert src.count("Notice(kind: .error") >= 3, \
        "each tab must surface its error in a Notice(kind: .error, ...)"

    # A refusal (ok: false) must be shown, not treated as success. The backend
    # returns {ok: false, path: "", reason: ...}; the view must branch on ok and
    # read the reason.
    assert "answer.ok" in src, "the view must branch on the response's ok flag"
    assert "failureReason" in src, "a refusal must surface the backend's reason"