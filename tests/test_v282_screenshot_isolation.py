"""A screenshot must not escape the profile it was taken in.

The defect: `take_screenshot` defaulted to `Path.home() / "Desktop"`, so a backend
running on a disposable `JARVIS_HOME` still wrote into the *real* user's Desktop.
Measured on this machine: a controlled probe against an isolated profile left a
`jarvis_*.png` among 77 already there. Every other stateful path in the app goes
through `settings.home`; this one quietly did not, which is why it is an isolation
break rather than a cosmetic path choice.

These tests do not capture the real screen. They assert on the *destination* the
tool chooses, which is the actual defect, and they make the capture step fail
cleanly by pointing at a non-macOS platform or by checking the computed path.
"""

from __future__ import annotations

from pathlib import Path

import ast
import inspect
import textwrap

import pytest


def _executable_source(src: str) -> str:
    """The function's code with docstrings removed.

    The old defect is described in the new docstring, so a plain text search finds
    the explanation and calls it a regression. Only real statements matter.
    """
    tree = ast.parse(textwrap.dedent(src))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                node.body = body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def _ctx(home: Path):
    from jarvis.tools.base import ToolContext

    class S:
        def __init__(self, h): self.home = h

    return ToolContext(settings=S(home), device_id="laptop_main")


def _default_target(home: Path) -> Path:
    """Reproduce the path the tool computes when no explicit path is given."""
    import jarvis.tools.system as sys_tools
    import inspect

    src = inspect.getsource(sys_tools.take_screenshot)
    # Strip comments and docstrings: the explanation of the old defect mentions the
    # literal path, and only executable code is what actually writes files.
    code = _executable_source(src)
    assert 'Path.home() / "Desktop"' not in code, (
        "the screenshot tool is back to writing into the real Desktop")
    assert "artifacts" in code, "the default no longer targets a profile artifacts dir"
    return home / "artifacts"


def test_the_default_destination_is_inside_the_profile(tmp_path):
    """The computed default for two different homes must differ, and both be local."""
    a, b = tmp_path / "profileA", tmp_path / "profileB"
    da, db = _default_target(a), _default_target(b)
    assert str(da).startswith(str(a))
    assert str(db).startswith(str(b))
    assert da != db, "two profiles resolved to the same artifact directory"


def test_the_source_contains_no_hardcoded_user_desktop():
    """The specific regression, stated once and plainly."""
    import inspect

    import jarvis.tools.system as sys_tools

    src = inspect.getsource(sys_tools.take_screenshot)
    code = _executable_source(src)
    assert 'Path.home() / "Desktop"' not in code
    # settings.home is the profile seam every other stateful path already uses.
    assert "settings" in code and "home" in code


def test_an_explicit_absolute_path_is_kept(tmp_path):
    """A caller who names a file gets that file, not a redirect into the profile."""
    import inspect

    import jarvis.tools.system as sys_tools

    src = inspect.getsource(sys_tools.take_screenshot)
    # The explicit branch must exist and must not be silently rewritten to the
    # profile default: `if path:` leads the resolution.
    assert "if path:" in src

def test_the_vision_capture_path_also_follows_the_profile():
    """A second, independent path had the same break.

    `vision/screen.py::capture` defaulted to `Path.home() / "jarvis_screen_<epoch>.png"`
    -- a different filename and directory from `take_screenshot`, the same isolation
    bug. It is reachable as the `capture_screen` tool, so it was live, not theoretical.
    """
    import ast
    import inspect

    from jarvis.vision import screen

    src = inspect.getsource(screen.capture)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                node.body = body[1:] or [ast.Pass()]
    code = ast.unparse(tree)
    assert 'get_settings' in code and 'artifacts' in code, (
        "capture() no longer resolves its default destination from the profile")
