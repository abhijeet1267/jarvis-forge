"""Phase 28.1 -- the multi-step file operator (``jarvis.tools.files_ops``).

Every test below operates on *real* files under pytest's ``tmp_path`` (never the
real profile: a ``Settings`` with an explicit ``file_workspace`` is injected, so
the module's containment check and the OS guard both point at the temp tree).

The headline test is the full operator chain the task specifies:

    create -> copy to backup -> archive both -> verify entries
    -> trash the copy -> restore it -> assert the bytes are identical again

with a preview asserting it changed nothing before each destructive step.
"""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path

import pytest

from jarvis.config import Settings
from jarvis.core.models import RiskLevel
from jarvis.tools import files_ops
from jarvis.tools.base import ToolContext


def _ctx(workspace: Path) -> ToolContext:
    # file_workspace is passed explicitly; init settings outrank env/.env, so a
    # stray JARVIS_FILE_WORKSPACE cannot redirect the test.
    return ToolContext(settings=Settings(file_workspace=str(workspace)))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# The full acceptance chain
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_operator_chain_on_real_disk(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)

    notes = ws / "notes.txt"
    backup = ws / "notes.backup.txt"
    bundle = ws / "bundle.zip"
    original_bytes = b"line one\nline two\n"

    # 1. Create notes.txt on real disk.
    notes.write_bytes(original_bytes)
    assert notes.read_bytes() == original_bytes

    # 2. Copy to backup (real copy, bytes equal, independent inode).
    backup.write_bytes(notes.read_bytes())
    assert backup.read_bytes() == original_bytes

    # 3. PREVIEW the archive before running it: must change nothing.
    listed_before = sorted(p.name for p in ws.iterdir())
    preview = await files_ops.preview_operation(
        ctx, operation="archive", paths=[str(notes), str(backup)],
        destination=str(bundle),
    )
    assert preview.ok and preview.output["would_succeed"] is True
    assert preview.output["entry_count"] == 2
    assert sorted(p.name for p in ws.iterdir()) == listed_before  # no bundle yet
    assert not bundle.exists()

    # 4. ARCHIVE both into bundle.zip.
    archived = await files_ops.archive(
        ctx, paths=[str(notes), str(backup)], destination=str(bundle),
    )
    assert archived.ok, archived.error
    assert archived.verified is True
    assert bundle.is_file()

    # 5. VERIFY entries are exactly the two sources, with the original bytes.
    with zipfile.ZipFile(bundle) as zf:
        names = sorted(zf.namelist())
        assert names == ["notes.backup.txt", "notes.txt"]
        assert zf.read("notes.txt") == original_bytes
        assert zf.read("notes.backup.txt") == original_bytes

    # 6. PREVIEW + TRASH the copy: preview must not move it.
    pre_trash = await files_ops.preview_operation(ctx, operation="trash",
                                                  path=str(backup))
    assert pre_trash.ok and pre_trash.output["would_succeed"] is True
    assert backup.exists()

    trashed = await files_ops.trash(ctx, path=str(backup))
    assert trashed.ok, trashed.error
    assert trashed.verified is True
    assert not backup.exists()                       # gone from its place
    assert Path(trashed.output["stored"]).exists()   # but not deleted
    trash_bytes = Path(trashed.output["stored"]).read_bytes()
    assert _sha(trash_bytes) == trashed.output["sha256"]

    # 7. RESTORE it, and assert the bytes are byte-for-byte identical.
    restored = await files_ops.restore_from_trash(ctx, path=str(backup))
    assert restored.ok, restored.error
    assert restored.verified is True                 # verified by sha256 match
    assert backup.read_bytes() == original_bytes
    assert _sha(backup.read_bytes()) == _sha(original_bytes)
    # The manifest no longer records the restored item.
    manifest = json.loads((ws / ".trash" / "manifest.json").read_text())
    assert all(rec.get("stored") != backup.name for rec in manifest)


# ---------------------------------------------------------------------------
# Preview really is read-only
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_preview_creates_nothing_and_reports_overwrite_risk(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    src = ws / "a.txt"
    src.write_bytes(b"hello")
    bundle = ws / "bundle.zip"
    bundle.write_bytes(b"old archive")  # pre-existing -> overwrite risk

    result = await files_ops.preview_operation(
        ctx, operation="archive", paths=[str(src)], destination=str(bundle),
    )
    assert result.ok
    assert result.output["overwrite_risk"] is True
    assert result.output["destination_exists"] is True
    # Nothing was overwritten.
    assert bundle.read_bytes() == b"old archive"

    # And the real archive refuses to clobber without overwrite=True.
    blocked = await files_ops.archive(ctx, paths=[str(src)], destination=str(bundle))
    assert blocked.ok is False
    assert "already exists" in (blocked.error or "")
    assert bundle.read_bytes() == b"old archive"

    # With overwrite=True it replaces, and verifies real entries.
    replaced = await files_ops.archive(
        ctx, paths=[str(src)], destination=str(bundle), overwrite=True,
    )
    assert replaced.ok, replaced.error
    with zipfile.ZipFile(bundle) as zf:
        assert zf.namelist() == ["a.txt"]
        assert zf.read("a.txt") == b"hello"


@pytest.mark.asyncio
async def test_preview_of_refused_operation_reports_why(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"nope")

    result = await files_ops.preview_operation(
        ctx, operation="archive", paths=[str(outside)], destination=str(ws / "x.zip"),
    )
    # A refusal is a valid, honest preview answer -- not a crash.
    assert result.ok
    assert result.output["would_succeed"] is False
    assert "outside the file workspace" in result.output["reason"]
    assert not (ws / "x.zip").exists()


# ---------------------------------------------------------------------------
# Path containment: outside workspace and symlink escape
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_outside_workspace_is_refused(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    outside = tmp_path / "secret.txt"
    outside.write_bytes(b"x")

    result = await files_ops.archive(ctx, paths=[str(outside)],
                                     destination=str(ws / "bad.zip"))
    assert result.ok is False
    assert "outside the file workspace" in (result.error or "")
    assert not (ws / "bad.zip").exists()

    trashed = await files_ops.trash(ctx, path=str(outside))
    assert trashed.ok is False
    assert outside.exists()  # untouched


@pytest.mark.asyncio
async def test_symlink_escape_is_refused(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"top secret")
    link = ws / "link.txt"
    link.symlink_to(secret)

    result = await files_ops.archive(ctx, paths=[str(link)],
                                     destination=str(ws / "leak.zip"))
    assert result.ok is False
    assert "symlink escape" in (result.error or "")
    assert not (ws / "leak.zip").exists()


@pytest.mark.asyncio
async def test_archive_skips_symlinks_inside_a_folder(tmp_path: Path) -> None:
    """A symlink in an archived folder must not pull its target's bytes in."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    folder = ws / "dir"
    folder.mkdir()
    (folder / "real.txt").write_bytes(b"real")
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"secret-data")
    (folder / "link.txt").symlink_to(secret)

    bundle = ws / "dir.zip"
    result = await files_ops.archive(ctx, paths=[str(folder)], destination=str(bundle))
    assert result.ok, result.error
    with zipfile.ZipFile(bundle) as zf:
        assert zf.namelist() == ["dir/real.txt"]
        assert b"secret-data" not in zf.read("dir/real.txt")


# ---------------------------------------------------------------------------
# Trash / restore edge cases
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_restore_refuses_to_clobber_existing_file(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    target = ws / "doc.txt"
    target.write_bytes(b"v1")

    assert (await files_ops.trash(ctx, path=str(target))).ok
    target.write_bytes(b"v2-recreated")  # something new at the original path

    restored = await files_ops.restore_from_trash(ctx, path=str(target))
    assert restored.ok is False
    assert "already exists" in (restored.error or "")
    assert target.read_bytes() == b"v2-recreated"  # existing kept intact


@pytest.mark.asyncio
async def test_trashing_a_file_named_manifest_does_not_clobber_manifest(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    # Something else is trashed first, so a manifest already exists.
    first = ws / "first.txt"
    first.write_bytes(b"1")
    assert (await files_ops.trash(ctx, path=str(first))).ok

    tricky = ws / "manifest.json"
    tricky.write_bytes(b"user content")
    trashed = await files_ops.trash(ctx, path=str(tricky))
    assert trashed.ok, trashed.error
    stored = Path(trashed.output["stored"])
    assert stored.name != "manifest.json"
    assert stored.read_bytes() == b"user content"
    # The manifest still parses and lists both records.
    records = json.loads((ws / ".trash" / "manifest.json").read_text())
    assert len(records) == 2


@pytest.mark.asyncio
async def test_restore_unrecorded_path_reports_clearly(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    # Seed a non-empty manifest so we exercise the "no match" branch, not the
    # "empty trash" branch.
    other = ws / "other.txt"
    other.write_bytes(b"other")
    assert (await files_ops.trash(ctx, path=str(other))).ok

    result = await files_ops.restore_from_trash(ctx, path=str(ws / "never-trashed.txt"))
    assert result.ok is False
    assert "No trashed item matches" in (result.error or "")


# ---------------------------------------------------------------------------
# Tar formats and the spec contract
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_tar_gz_archive(tmp_path: Path) -> None:
    import tarfile

    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = _ctx(ws)
    a = ws / "a.txt"
    a.write_bytes(b"aaa")
    bundle = ws / "bundle.tar.gz"

    result = await files_ops.archive(ctx, paths=[str(a)], destination=str(bundle),
                                     format="tar.gz")
    assert result.ok, result.error
    with tarfile.open(bundle, "r:gz") as tf:
        assert tf.getnames() == ["a.txt"]


def test_specs_contract() -> None:
    by_name = {spec.name: spec for spec, _handler in files_ops.SPECS}
    assert set(by_name) == {"archive", "trash", "restore_from_trash", "preview_operation"}

    # Destructive/bulk ops are confirmation-gated...
    assert by_name["archive"].risk >= RiskLevel.EXTERNAL
    assert by_name["archive"].requires_confirmation is True
    assert by_name["trash"].risk == RiskLevel.DESTRUCTIVE
    assert by_name["trash"].requires_confirmation is True
    assert by_name["trash"].reversible is True
    # ...while the preview is a pure read that never confirms.
    assert by_name["preview_operation"].risk == RiskLevel.READ
    assert by_name["preview_operation"].requires_confirmation is False
    # Every handler is the function named in its spec.
    for spec, handler in files_ops.SPECS:
        assert handler.__name__ == spec.name
        assert spec.required_parameters

# ---------------------------------------------------------------------------
# Containment must not refuse a path for the shape of its prefix
# ---------------------------------------------------------------------------

def test_a_workspace_reached_through_a_symlinked_prefix_accepts_its_own_files(
        tmp_path: Path) -> None:
    """macOS maps /var -> /private/var and /tmp -> /private/tmp.

    ``_workspace`` resolves the root, but the containment check used to compare
    that resolved root against an *unresolved* lexical path. A workspace under
    either prefix was therefore told its own files were outside it:

        /var/folders/.../projectB/note.txt is outside the file workspace
        (/private/var/folders/.../ws_.../projectB)

    Every archive, trash and restore under ``tempfile`` was refused, and only
    the default ``~/JARVIS_REAL_TEST`` root -- which has no aliased prefix --
    kept the suite green.

    ``tmp_path`` arrives already resolved, so the aliased form is rebuilt here
    explicitly. That is the shape a caller actually holds: ``tempfile.mkdtemp()``
    returns ``/var/folders/...`` on macOS, not ``/private/var/folders/...``.
    """
    resolved = Path(os.path.realpath(str(tmp_path)))
    aliased = Path("/var") / resolved.relative_to("/private/var")
    assert str(aliased) != str(resolved), (
        "this machine does not alias /var, so the test would prove nothing; it "
        "is expected to run where /var is a symlink to /private/var"
    )

    workspace = resolved
    ctx = _ctx(aliased)

    # The root is the resolved form...
    assert files_ops._workspace(ctx) == workspace
    # ...and a file named through the unresolved prefix is still inside it.
    assert files_ops._contained_reason(str(aliased / "note.txt"),
                                       workspace) is None
    assert files_ops._contained_reason(str(aliased / "deep" / "b.txt"),
                                       workspace) is None

    # Containment still refuses what genuinely leaves the workspace, and a
    # symlink inside it that points out is named as an escape rather than
    # quietly followed.
    elsewhere = Path("/etc/hosts")
    assert files_ops._contained_reason(str(elsewhere), workspace) is not None

    link = Path(tmp_path) / "escape"
    link.symlink_to("/etc/hosts")
    reason = files_ops._contained_reason(str(link), workspace)
    assert reason is not None
    assert "symlink escape" in reason
