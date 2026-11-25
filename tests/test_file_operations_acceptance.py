"""Acceptance: the file-operation surface against a real temporary disk.

Every test drives a handler that is actually registered in
``build_default_registry()`` -- not a module function called in isolation -- so a
capability that is missing from the catalogue fails here even if its
implementation is sound. Handlers are called directly, which bypasses the
permission engine's confirmation gate; that is deliberate, because these tests
are about the filesystem effect the handler produces once it is allowed to run.
The gate itself is covered elsewhere.

Nothing touches the real profile: ``JARVIS_HOME`` is isolated (the suite's
conftest already does this; the fallback keeps the module self-contained) and
every path lives under pytest's ``tmp_path``.

Two security properties are asserted directly rather than assumed:

* the workspace containment rule in ``jarvis/tools/files_ops.py``
  (``_contained_reason``) refuses an outside path and a symlink that escapes;
* the OS-protection guard in ``jarvis/tools/files.py`` refuses a protected
  location at *either* end of a copy/move/compress -- a destination was
  previously unchecked (fixed 2026-11-25, pinned below).
"""

from __future__ import annotations

import asyncio
import os
import tempfile

# Must be set before any jarvis import so a standalone run never reads the real
# profile. Under the suite, tests/conftest.py has already set it; this is the
# fallback, not an override.
if "JARVIS_HOME" not in os.environ:
    os.environ["JARVIS_HOME"] = tempfile.mkdtemp(prefix="jarvis-file-ops-")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from jarvis.config import Settings  # noqa: E402
from jarvis.tools import build_default_registry  # noqa: E402
from jarvis.tools.base import ToolContext  # noqa: E402


@pytest.fixture(scope="module")
def registry():
    return build_default_registry()


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()
    return ws


@pytest.fixture()
def outside(tmp_path: Path) -> Path:
    area = tmp_path / "outside"
    area.mkdir()
    return area


@pytest.fixture()
def ctx(workspace: Path) -> ToolContext:
    # The explicit Settings outranks env/.env, so a stray JARVIS_FILE_WORKSPACE
    # cannot point the tests at the real profile's workspace.
    return ToolContext(device_id="test", settings=Settings(file_workspace=str(workspace)))


def call(registry, name: str, ctx: ToolContext, **params):
    """Run a registered handler directly and return its ActionResult.

    Direct invocation bypasses the confirmation gate by design: these tests
    verify the filesystem effect, not the permission engine. A tool missing
    from the registry fails loudly instead of being silently skipped.
    """
    handler = registry.handler(name)
    assert handler is not None, f"{name!r} is not registered in the tool catalogue"
    return asyncio.run(handler(ctx, **params))


# ---------------------------------------------------------------------------
# 1. search_files / list_files -- real results for a real directory
# ---------------------------------------------------------------------------
def test_search_files_returns_a_real_result(registry, ctx, workspace):
    target = workspace / "quarterly report.txt"
    target.write_text("report body", encoding="utf-8")

    result = call(registry, "search_files", ctx, query="quarterly", directory=str(workspace))

    assert result.ok, result.error
    names = [r["name"] for r in result.output["results"]]
    assert "quarterly report.txt" in names
    matched = next(r for r in result.output["results"] if r["name"] == "quarterly report.txt")
    assert Path(matched["path"]).is_file()


def test_list_files_is_a_registered_spelling_and_lists_real_entries(registry, ctx, workspace):
    (workspace / "notes.txt").write_text("a", encoding="utf-8")
    (workspace / "sand and stone.md").write_text("b", encoding="utf-8")

    assert registry.has("list_files"), "list_files is not a resolvable tool name"
    assert registry.canonical("list_files") == "list_directory"

    result = call(registry, "list_files", ctx, path=str(workspace))

    assert result.ok, result.error
    names = {entry["name"] for entry in result.output["entries"]}
    assert names == {"notes.txt", "sand and stone.md"}
    for entry in result.output["entries"]:
        assert Path(entry["path"]).exists()


# ---------------------------------------------------------------------------
# 2. check_path_exists -- exact existence, and honest absence
# ---------------------------------------------------------------------------
def test_check_path_exists_finds_a_real_file(registry, ctx, workspace):
    target = workspace / "present.txt"
    target.write_text("here", encoding="utf-8")

    result = call(registry, "check_path_exists", ctx, path=str(target))

    assert result.ok, result.error
    assert result.output["exists"] is True
    assert result.output["path"] == str(target.resolve())


def test_check_path_exists_reports_a_missing_file_absent(registry, ctx, workspace):
    (workspace / "unrelated-notes.md").write_text("x", encoding="utf-8")

    result = call(registry, "check_path_exists", ctx, path=str(workspace / "definitely-not-there.txt"))

    assert result.ok, result.error
    assert result.output["exists"] is False
    assert "resolved" not in result.output, (
        "a genuinely absent name must be reported absent, not as an unresolved guess")
    assert "No" in result.message


# ---------------------------------------------------------------------------
# 3. read_file -- real content
# ---------------------------------------------------------------------------
def test_read_file_returns_the_bytes_on_disk(registry, ctx, workspace):
    target = workspace / "reader.txt"
    target.write_text("line one\nline two\n", encoding="utf-8")

    result = call(registry, "read_file", ctx, path=str(target))

    assert result.ok, result.error
    assert result.output["content"] == "line one\nline two\n"
    assert result.output["path"] == str(target.resolve())


# ---------------------------------------------------------------------------
# 4. write_file -- writes, and the file is readable back
# ---------------------------------------------------------------------------
def test_write_file_writes_and_reads_back(registry, ctx, workspace):
    target = workspace / "written file.txt"

    written = call(registry, "write_file", ctx, path=str(target), content="hello disk")

    assert written.ok, written.error
    # ``verified`` is an ActionResult field, not an output key (base.ok()'s
    # docstring records why: the field used to be swallowed by **output).
    assert written.verified is True
    assert target.read_text(encoding="utf-8") == "hello disk"

    read_back = call(registry, "read_file", ctx, path=str(target))
    assert read_back.ok, read_back.error
    assert read_back.output["content"] == "hello disk"


# ---------------------------------------------------------------------------
# 5. copy_file / move_file -- real filesystem effects
# ---------------------------------------------------------------------------
def test_copy_file_creates_a_second_file_with_the_same_bytes(registry, ctx, workspace):
    source = workspace / "source.txt"
    source.write_text("copy me", encoding="utf-8")
    destination = workspace / "copy and pasted.txt"

    result = call(registry, "copy_file", ctx, source=str(source), destination=str(destination))

    assert result.ok, result.error
    assert source.exists() and destination.exists()
    assert destination.read_text(encoding="utf-8") == "copy me"
    assert source.stat().st_ino != destination.stat().st_ino


def test_move_file_moves_the_bytes_and_leaves_no_source(registry, ctx, workspace):
    source = workspace / "move me.txt"
    source.write_text("moved bytes", encoding="utf-8")
    destination = workspace / "moved and renamed.txt"

    result = call(registry, "move_file", ctx, source=str(source), destination=str(destination))

    assert result.ok, result.error
    assert not source.exists()
    assert destination.read_text(encoding="utf-8") == "moved bytes"


# ---------------------------------------------------------------------------
# 6. names containing spaces and the word "and", end to end
# ---------------------------------------------------------------------------
def test_a_name_with_spaces_and_the_word_and_round_trips(registry, ctx, workspace):
    name = "sand and stone.txt"
    target = workspace / name
    target.write_text("grains", encoding="utf-8")

    exists = call(registry, "check_path_exists", ctx, path=str(target))
    assert exists.output["exists"] is True and exists.output["path"] == str(target.resolve())

    read = call(registry, "read_file", ctx, path=str(target))
    assert read.ok and read.output["content"] == "grains"

    written = call(registry, "write_file", ctx,
                   path=str(workspace / "rock and roll.txt"), content="music")
    assert written.ok and (workspace / "rock and roll.txt").read_text() == "music"

    copied = call(registry, "copy_file", ctx, source=str(target),
                  destination=str(workspace / "sand and gravel.txt"))
    assert copied.ok and (workspace / "sand and gravel.txt").read_text() == "grains"

    moved = call(registry, "move_file", ctx, source=str(workspace / "sand and gravel.txt"),
                 destination=str(workspace / "sand and pebbles.txt"))
    assert moved.ok and (workspace / "sand and pebbles.txt").read_text() == "grains"


# ---------------------------------------------------------------------------
# 7. A path outside the allowed workspace is refused
# ---------------------------------------------------------------------------
def test_an_outside_path_is_refused_by_the_operator(registry, ctx, workspace, outside):
    secret = outside / "secret.txt"
    secret.write_text("not yours", encoding="utf-8")
    archive = workspace / "leak.zip"

    archived = call(registry, "archive", ctx, paths=[str(secret)], destination=str(archive))
    assert archived.ok is False
    assert "outside the file workspace" in (archived.error or "")
    assert not archive.exists()

    trashed = call(registry, "trash", ctx, path=str(secret))
    assert trashed.ok is False
    assert "outside the file workspace" in (trashed.error or "")
    assert secret.exists()  # untouched


def test_an_outside_path_preview_is_refused_without_touching_disk(
        registry, ctx, workspace, outside):
    secret = outside / "secret.txt"
    secret.write_text("not yours", encoding="utf-8")

    preview = call(registry, "preview_operation", ctx, operation="archive",
                   paths=[str(secret)], destination=str(workspace / "leak.zip"))

    assert preview.ok
    assert preview.output["would_succeed"] is False
    assert "outside the file workspace" in preview.output["reason"]
    assert not (workspace / "leak.zip").exists()


def test_a_copy_move_or_compress_into_a_protected_location_is_refused(
        registry, ctx, workspace, tmp_path):
    """The guard must cover the destination, not only the source.

    Measured 2026-11-25 before the fix: ``copy_file`` checked only its source,
    so a copy whose destination sat in a protected tree (a directory whose path
    component is ``.ssh``, or ``/etc``) was written there anyway.
    """
    source = workspace / "in.txt"
    source.write_text("payload", encoding="utf-8")
    protected = tmp_path / ".ssh"  # any path containing a PROTECTED_SUBPATHS component
    protected.mkdir()

    copied = call(registry, "copy_file", ctx, source=str(source),
                  destination=str(protected / "copied.txt"))
    assert copied.ok is False
    assert "protected" in (copied.error or "")
    assert not (protected / "copied.txt").exists()

    moved = call(registry, "move_file", ctx, source=str(source),
                 destination=str(protected / "moved.txt"))
    assert moved.ok is False
    assert "protected" in (moved.error or "")
    assert source.exists() and not (protected / "moved.txt").exists()

    zipped = call(registry, "compress_path", ctx, path=str(source),
                  destination=str(protected / "z.zip"))
    assert zipped.ok is False
    assert "protected" in (zipped.error or "")
    assert not (protected / "z.zip").exists()


# ---------------------------------------------------------------------------
# 8. A symlink inside the workspace pointing outside is refused
# ---------------------------------------------------------------------------
def test_a_symlink_escape_is_refused_and_nothing_is_written(
        registry, ctx, workspace, outside):
    secret = outside / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")
    link = workspace / "escape link.txt"
    try:
        link.symlink_to(secret)
    except OSError:
        pytest.skip("this filesystem does not allow the symlink the test needs")

    archived = call(registry, "archive", ctx, paths=[str(link)],
                    destination=str(workspace / "escape.zip"))
    assert archived.ok is False
    assert "symlink escape" in (archived.error or "")
    assert not (workspace / "escape.zip").exists()

    trashed = call(registry, "trash", ctx, path=str(link))
    assert trashed.ok is False
    assert "symlink escape" in (trashed.error or "")
    assert link.is_symlink() and secret.read_text() == "top secret"


def test_a_directory_symlink_escape_is_refused(registry, ctx, workspace, outside):
    (outside / "inner.txt").write_text("inner", encoding="utf-8")
    link = workspace / "escape dir"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this filesystem does not allow the symlink the test needs")

    trashed = call(registry, "trash", ctx, path=str(link))
    assert trashed.ok is False
    assert "symlink escape" in (trashed.error or "")
    assert link.is_symlink()
    assert (outside / "inner.txt").exists()
