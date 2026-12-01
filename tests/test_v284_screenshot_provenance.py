"""The screenshot tool writes inside its profile, names files by timestamp, and
records enough provenance to attribute a stray capture.

These tests assert properties of the *current* candidate code, not a conclusion
about any particular file on disk. They never open, move, or inspect the pixels
of an existing Desktop screenshot, and they never run the real ``screencapture``:
the capture step is replaced with a fake that writes a few bytes to the path the
tool chose, which is exactly what the isolation assertions need to examine.
"""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
from pathlib import Path

import jarvis.tools.system as sys_tools


def _executable_source(fn) -> str:
    """The function's code with docstrings removed.

    The docstring explains the old ``Path.home() / "Desktop"`` defect, so a plain
    text search finds the explanation and calls it a regression. Only executable
    statements are what actually choose a file path or run a command.
    """
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                node.body = body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def _ctx(home: Path):
    """A ToolContext bound to a disposable profile, on macOS."""
    from jarvis.tools.base import ToolContext

    class _Settings:
        def __init__(self, h: Path):
            self.home = h

    return ToolContext(settings=_Settings(home), device_id="laptop_main")


def _fake_capture(monkeypatch):
    """Replace the real screen capture with one that writes the chosen path."""
    calls = {"argv": []}

    async def fake_run_command(argv, timeout=None):
        calls["argv"].append(list(argv))
        target = Path(argv[-1])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\n")  # a marker, not real pixels
        return 0, "", ""

    monkeypatch.setattr(sys_tools, "run_command", fake_run_command)
    return calls


def test_the_default_destination_is_inside_the_profile(tmp_path, monkeypatch):
    """With no explicit path, the capture lands under <home>/artifacts, never elsewhere."""
    import asyncio

    _fake_capture(monkeypatch)
    a, b = tmp_path / "profileA", tmp_path / "profileB"
    ra = asyncio.run(sys_tools.take_screenshot(_ctx(a)))
    rb = asyncio.run(sys_tools.take_screenshot(_ctx(b)))

    assert ra.ok and rb.ok
    pa, pb = Path(ra.output["path"]), Path(rb.output["path"])
    assert pa.parent == a / "artifacts", pa
    assert pb.parent == b / "artifacts", pb
    assert pa.parent != pb.parent, "two profiles must not share an artifacts directory"
    # The real user's Desktop is nowhere in the chosen path.
    assert "Desktop" not in str(pa) and "Desktop" not in str(pb)


def test_the_current_filename_scheme_is_the_timestamped_one(tmp_path, monkeypatch):
    """Default names are jarvis_YYYYMMDD-HHMMSS_mmm.png, not a bare unix epoch."""
    import asyncio

    _fake_capture(monkeypatch)
    result = asyncio.run(sys_tools.take_screenshot(_ctx(tmp_path / "p")))
    name = Path(result.output["path"]).name

    assert re.fullmatch(r"jarvis_\d{8}-\d{6}_\d{3}\.png", name), name
    # The old scheme was `jarvis_{int(time.time())}.png`: a bare 10-digit epoch.
    assert not re.fullmatch(r"jarvis_\d{10}\.png", name)


def test_the_old_desktop_and_epoch_scheme_are_absent_from_current_code():
    """The executable code must not reintroduce the isolated-profile Desktop write."""
    code = _executable_source(sys_tools.take_screenshot)

    assert 'Path.home() / "Desktop"' not in code, "screenshot tool writes into the real Desktop again"
    assert 'f"jarvis_{int(time.time())}.png"' not in code, "screenshot tool is back to the bare-epoch name"
    assert "artifacts" in code, "default destination no longer targets the profile artifacts dir"
    assert "settings" in code and "home" in code, "profile seam (settings.home) is no longer used"


def test_the_result_records_attribution_in_its_normal_payload(tmp_path, monkeypatch):
    """A capture reports which profile and process produced it, without touching pixels or a side log."""
    import asyncio
    import os

    _fake_capture(monkeypatch)
    home = tmp_path / "profile"
    result = asyncio.run(sys_tools.take_screenshot(_ctx(home)))
    out = result.output

    assert out["creator"] == "jarvis.tools.system.take_screenshot"
    assert Path(out["profile_home"]) == home
    assert Path(out["output_path"]) == Path(out["path"])
    assert out["process"]["pid"] == os.getpid()
    assert "argv0" in out["process"]
    # Provenance must not smuggle the environment (which can hold credentials).
    assert "env" not in out["process"]