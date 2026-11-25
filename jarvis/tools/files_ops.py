"""Multi-step file operator: archive, reversible trash/restore, and previews.

The catalogue already has ``write_file``, ``copy_file``, ``move_file``,
``search_files`` and ``delete_file``. What it lacked was a *coherent operator*
for the multi-step workflows a person actually describes ("zip these two files",
"put the copy in the bin so I can get it back", "show me what this would do
first"). This module adds exactly that, and nothing else:

* :func:`archive` -- build a real ``.zip``/``.tar``/``.tar.gz`` from an explicit
  list of paths, then *reopen it* and assert the entries are the ones intended.
* :func:`trash` / :func:`restore_from_trash` -- a reversible move into a
  workspace-scoped ``.trash/`` with a manifest, so "trash" is never a permanent
  delete and restore can prove the bytes came back.
* :func:`preview_operation` -- report source -> destination, bytes and overwrite
  risk for any of the above **without touching disk**.

Safety rules baked in (the same ones ``files.py`` enforces, reused rather than
re-implemented):

* Every path must resolve inside the configured ``file_workspace``. A path that
  is lexically inside but resolves outside (a symlink escape) is refused with a
  distinct message rather than silently followed.
* ``jarvis.security.paths`` remains the single authority on OS-protected
  locations; every target is checked against it too.
* Archives never follow symlinks -- a link inside the workspace could point at
  an unrelated file outside it, and zipping the target's contents would move
  that file's data into the archive.
* Nothing here permanently deletes. ``trash`` moves; the only way data leaves
  the trash is the operator removing the ``.trash/`` directory by hand.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..core.models import RiskLevel, ToolSpec
from ..logging_setup import get_logger
from ..security.paths import protection_reason
from .base import ToolContext, fail, human_size, ok

log = get_logger("tools.files_ops")

#: Where the reversible trash lives, relative to the workspace.
TRASH_DIRNAME = ".trash"
MANIFEST_NAME = "manifest.json"

#: Archive formats this operator can write. Keyed by the name a caller passes.
_ARCHIVE_SUFFIX = {
    "zip": ".zip",
    "tar": ".tar",
    "tar.gz": ".tar.gz",
    "tgz": ".tar.gz",
}

# ---------------------------------------------------------------------------
# Path policy -- one implementation shared by the planners and the actors
# ---------------------------------------------------------------------------
def _resolve(path: str) -> Path:
    return Path(os.path.expanduser(path)).resolve()


def _workspace(ctx: ToolContext) -> Path:
    raw = getattr(ctx.settings, "file_workspace", "") or "~/JARVIS_REAL_TEST"
    return Path(os.path.expanduser(str(raw))).resolve()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _contained_reason(raw: str, workspace: Path) -> Optional[str]:
    """Why ``raw`` may not be touched, or None when it is safely inside.

    Two checks, and they must be made in the *same* normalised form as
    ``workspace`` or a correct path is refused for the wrong reason:

    * the lexical path -- a symlink inside the workspace that points elsewhere
      is lexically inside but resolves out, and following it would touch a file
      the workspace does not contain;
    * the resolved path -- catches the same escape after every link is followed.

    ``_workspace`` returns a *resolved* root. Comparing an unresolved lexical
    path against it fails for every workspace reached through a symlinked
    prefix: macOS maps ``/var`` to ``/private/var`` and ``/tmp`` to
    ``/private/tmp``, so a workspace under either refused its own files
    ("…/projectB/note.txt is outside the file workspace (…/projectB)"). Only the
    default ``~/JARVIS_REAL_TEST`` root, which has no aliased prefix, hid it.
    The lexical form is therefore anchored to the resolved parent of its own
    directory, which keeps the escape check meaningful while making the alias
    invisible to the comparison.
    """
    lexical = Path(os.path.abspath(os.path.expanduser(raw)))
    resolved = lexical.resolve()
    anchored = lexical.parent.resolve() / lexical.name
    if not _inside(anchored, workspace):
        return f"{resolved} is outside the file workspace ({workspace})."
    if not _inside(resolved, workspace):
        return (
            f"{resolved} resolves outside the file workspace ({workspace}); "
            "refused a symlink escape."
        )
    return None


def _refusal(raw: str, workspace: Path) -> Optional[str]:
    """The combined OS-protection + workspace-containment refusal, if any."""
    return protection_reason(raw) or _contained_reason(raw, workspace)


def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _tree_bytes_and_files(root: Path) -> Tuple[int, int]:
    """Total bytes and file count under ``root`` without following symlinks."""
    total, count = 0, 0
    for path in _iter_archive_files(root):
        try:
            total += path.stat().st_size
        except OSError:
            continue
        count += 1
    return total, count


def _iter_archive_files(root: Path) -> Iterable[Path]:
    """Yield the regular files to archive under ``root``, never symlinks.

    ``os.walk(followlinks=False)`` plus an explicit symlink check means a link
    is neither descended into nor copied as its target's content.
    """
    if root.is_symlink():
        return
    if root.is_file():
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not (base / d).is_symlink()]
        for name in filenames:
            candidate = base / name
            if candidate.is_symlink():
                continue
            yield candidate


# ---------------------------------------------------------------------------
# Plans -- computed the same way by the preview and by the actor
# ---------------------------------------------------------------------------
def _normalise_paths(paths: Any) -> List[str]:
    if paths is None:
        return []
    if isinstance(paths, str):
        return [p.strip() for p in paths.split(",") if p.strip()]
    if isinstance(paths, (list, tuple)):
        return [str(p).strip() for p in paths if str(p).strip()]
    return [str(paths)]


def _plan_archive(
    ctx: ToolContext,
    paths: Any,
    destination: str,
    fmt: str,
    overwrite: bool,
) -> Dict[str, Any]:
    workspace = _workspace(ctx)
    fmt = (fmt or "zip").strip().lower()
    if fmt not in _ARCHIVE_SUFFIX:
        return {"error": f"Unsupported archive format {fmt!r}. Use zip, tar or tar.gz."}

    sources = _normalise_paths(paths)
    if not sources:
        return {"error": "I need at least one path to archive."}

    changes: List[Dict[str, Any]] = []
    total_bytes = 0
    for raw in sources:
        refusal = _refusal(raw, workspace)
        if refusal:
            return {"error": refusal}
        src = _resolve(raw)
        if not src.exists():
            return {"error": f"Source not found: {src}"}

        # Arcnames are workspace-relative, so two files with the same basename in
        # different folders cannot collide, and restore-from-archive keeps its
        # layout. A source equal to the workspace itself is refused rather than
        # producing empty arcnames.
        if src == workspace:
            return {"error": f"I will not archive the whole workspace ({workspace})."}
        arcname = str(src.relative_to(workspace))
        for file in _iter_archive_files(src):
            try:
                size = file.stat().st_size
            except OSError:
                size = 0
            total_bytes += size
            entry_arc = (
                f"{arcname}/{file.relative_to(src)}" if src.is_dir() else arcname
            )
            changes.append(
                {
                    "action": "archive",
                    "source": str(src),
                    "file": str(file),
                    "arcname": entry_arc,
                    "destination": (
                        str(_resolve(destination)) if destination else ""
                    ),
                    "bytes": size,
                }
            )

    if not changes:
        return {"error": "Those paths contain no regular files to archive."}

    if destination:
        dest_raw = destination
    else:
        dest_raw = str(workspace / f"archive{_ARCHIVE_SUFFIX[fmt]}")
    refusal = _refusal(dest_raw, workspace)
    if refusal:
        return {"error": refusal}
    dest = _resolve(dest_raw)
    # Whether the destination already exists is *reported*, not treated as a
    # plan-time error: the preview must be able to say "this would overwrite an
    # existing archive". The actor refuses the clobber when ``overwrite`` is off.
    dest_exists = dest.exists()

    return {
        "operation": "archive",
        "format": fmt,
        "destination": str(dest),
        "destination_exists": dest_exists,
        "overwrite_risk": dest_exists,
        "estimated_bytes": total_bytes,
        "entry_count": len(changes),
        "changes": changes,
    }


def _trash_records(trash_dir: Path) -> List[Dict[str, Any]]:
    manifest = trash_dir / MANIFEST_NAME
    try:
        raw = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return raw if isinstance(raw, list) else []


def _plan_trash(ctx: ToolContext, path: str) -> Dict[str, Any]:
    workspace = _workspace(ctx)
    if not path:
        return {"error": "Which path should go to the trash?"}
    target = _resolve(path)
    refusal = _refusal(path, workspace)
    if refusal:
        return {"error": refusal}
    if not target.exists():
        return {"error": f"Nothing to trash at {target}"}

    trash_dir = workspace / TRASH_DIRNAME
    if _inside(target, trash_dir):
        return {"error": f"{target} is already in the trash."}

    if target.is_dir():
        size, count = _tree_bytes_and_files(target)
        kind = "dir"
    else:
        try:
            size = target.stat().st_size
        except OSError:
            size = 0
        count = 1
        kind = "file"

    # The exact stored name is finalised by ``trash`` (which uniquifies against
    # the live trash); the preview can only say "into .trash/".
    return {
        "operation": "trash",
        "source": str(target),
        "destination": str(trash_dir / target.name),
        "kind": kind,
        "bytes": size,
        "file_count": count,
        "trash_dir": str(trash_dir),
        "reversible": True,
        "changes": [
            {
                "action": "move_to_trash",
                "source": str(target),
                "destination": str(trash_dir / target.name),
                "bytes": size,
            }
        ],
    }


def _plan_restore(ctx: ToolContext, path: str) -> Dict[str, Any]:
    workspace = _workspace(ctx)
    trash_dir = workspace / TRASH_DIRNAME
    records = _trash_records(trash_dir)
    if not records:
        return {"error": f"The trash at {trash_dir} is empty or has no manifest."}
    if not path:
        return {"error": "Which trashed item should I restore?"}

    wanted = str(_resolve(path))
    matches = [
        r for r in records
        if str(_resolve(r.get("original", ""))) == wanted
        or str(_resolve(trash_dir / str(r.get("stored", "")))) == wanted
    ]
    if not matches:
        return {"error": f"No trashed item matches {path}."}
    record = max(matches, key=lambda r: r.get("trashed_at", 0))

    stored = trash_dir / str(record.get("stored", ""))
    original = Path(str(record.get("original", "")))
    if not stored.exists():
        return {"error": f"The trashed copy is missing: {stored}"}
    if original.exists():
        return {
            "error": (
                f"{original} already exists, so restoring over it would clobber it. "
                "Move the existing file away first."
            ),
            "destination": str(original),
            "destination_exists": True,
        }

    return {
        "operation": "restore",
        "source": str(stored),
        "destination": str(original),
        "bytes": int(record.get("bytes", 0)),
        "content_sha256": record.get("sha256", ""),
        "kind": record.get("kind", "file"),
        "destination_exists": False,
        "overwrite_risk": False,
        "changes": [
            {
                "action": "restore_from_trash",
                "source": str(stored),
                "destination": str(original),
                "bytes": int(record.get("bytes", 0)),
            }
        ],
    }


# ---------------------------------------------------------------------------
# Archive
# ---------------------------------------------------------------------------
def _write_archive(dest: Path, fmt: str, entries: List[Tuple[Path, str]]) -> None:
    """Write the archive atomically, so a failure never leaves a broken one."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".archive-", suffix=_ARCHIVE_SUFFIX[fmt],
                                    dir=str(dest.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        if fmt == "zip":
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
                for file, arcname in entries:
                    zf.write(file, arcname)
        else:
            mode = "w:gz" if fmt in ("tar.gz", "tgz") else "w"
            with tarfile.open(tmp, mode) as tf:
                for file, arcname in entries:
                    tf.add(file, arcname=arcname, recursive=False)
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _archive_names(archive: Path, fmt: str) -> List[str]:
    if fmt == "zip":
        with zipfile.ZipFile(archive) as zf:
            return zf.namelist()
    with tarfile.open(archive) as tf:
        return tf.getnames()


async def archive(
    ctx: ToolContext,
    paths: Any = None,
    destination: str = "",
    format: str = "zip",
    overwrite: bool = False,
) -> Any:
    """Create a zip/tar from an explicit list of paths and verify its entries.

    Verification is the point: the archive is reopened and its entry set is
    compared against what was written. A mismatch deletes the archive and
    reports failure, so a caller never receives a "success" for an archive that
    is missing a file.
    """
    plan = _plan_archive(ctx, paths, destination, format, overwrite)
    if "error" in plan:
        return fail("archive", plan["error"], device=ctx.device_id)

    dest = Path(plan["destination"])
    if plan["destination_exists"] and not overwrite:
        return fail(
            "archive",
            f"{dest} already exists. Pass overwrite=true to replace it, or "
            "choose another destination.",
            device=ctx.device_id,
            destination=str(dest),
            destination_exists=True,
        )
    entries: List[Tuple[Path, str]] = [
        (Path(change["file"]), change["arcname"]) for change in plan["changes"]
    ]
    expected = sorted(arcname for _, arcname in entries)

    try:
        _write_archive(dest, plan["format"], entries)
        actual = sorted(_archive_names(dest, plan["format"]))
    except (OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
        if dest.exists():
            try:
                dest.unlink()
            except OSError:
                pass
        return fail("archive", f"Archive failed: {exc}", device=ctx.device_id)

    if actual != expected:
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        try:
            dest.unlink()
        except OSError:
            pass
        return fail(
            "archive",
            f"Archive verification failed (missing={missing}, extra={extra}); "
            "the partial archive was removed.",
            device=ctx.device_id,
        )

    size = dest.stat().st_size
    return ok(
        "archive",
        f"Archived {len(expected)} file(s) into {dest.name} ({human_size(size)}).",
        device=ctx.device_id,
        verified=True,
        destination=str(dest),
        format=plan["format"],
        entries=actual,
        entry_count=len(actual),
        archive_bytes=size,
        source_bytes=plan["estimated_bytes"],
    )


# ---------------------------------------------------------------------------
# Trash / restore
# ---------------------------------------------------------------------------
def _write_manifest(trash_dir: Path, records: List[Dict[str, Any]]) -> None:
    trash_dir.mkdir(parents=True, exist_ok=True)
    manifest = trash_dir / MANIFEST_NAME
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest-", suffix=".json", dir=str(trash_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(records, handle, indent=2, sort_keys=True)
        os.replace(tmp_name, manifest)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _unique_stored_name(trash_dir: Path, name: str) -> str:
    """Pick a stored name that is free and is not the manifest's own name.

    ``manifest.json`` is reserved: without this guard, trashing a file that
    happens to be called that would store it *as* the manifest and the next
    ``_write_manifest`` would overwrite the user's file with bookkeeping.
    """
    reserved = {MANIFEST_NAME}

    def taken(candidate_name: str) -> bool:
        return candidate_name in reserved or (trash_dir / candidate_name).exists()

    if not taken(name):
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    counter = 1
    while True:
        candidate_name = f"{stem} ({counter}){suffix}"
        if not taken(candidate_name):
            return candidate_name
        counter += 1


async def trash(ctx: ToolContext, path: str = "") -> Any:
    """Move a workspace path into ``.trash/`` and record it in the manifest.

    This is a *move*, never a delete. The manifest stores the original absolute
    path, the stored name, byte count and (for a file) its SHA-256, which is what
    lets :func:`restore_from_trash` prove the bytes came back unchanged.
    """
    plan = _plan_trash(ctx, path)
    if "error" in plan:
        return fail("trash", plan["error"], device=ctx.device_id)

    source = Path(plan["source"])
    trash_dir = Path(plan["trash_dir"])
    stored_name = _unique_stored_name(trash_dir, source.name)
    stored = trash_dir / stored_name

    digest = ""
    if plan["kind"] == "file":
        try:
            digest = _sha256(source)
        except OSError as exc:
            return fail("trash", f"Could not read {source} before trashing it: {exc}",
                        device=ctx.device_id)

    try:
        trash_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(stored))
    except OSError as exc:
        return fail("trash", f"Trash failed: {exc}", device=ctx.device_id)

    record = {
        "id": f"{int(time.time() * 1000)}-{stored_name}",
        "original": str(source),
        "stored": stored_name,
        "kind": plan["kind"],
        "bytes": plan["bytes"],
        "file_count": plan["file_count"],
        "sha256": digest,
        "trashed_at": time.time(),
    }
    records = _trash_records(trash_dir)
    records.append(record)
    try:
        _write_manifest(trash_dir, records)
    except OSError as exc:
        # The move already happened; put the item back rather than leave it
        # untracked and un-restorable.
        try:
            shutil.move(str(stored), str(source))
        except OSError:
            pass
        return fail("trash", f"Could not record the trash manifest: {exc}",
                    device=ctx.device_id)

    return ok(
        "trash",
        f"Moved {source.name} to the trash ({human_size(plan['bytes'])}). "
        "It can be restored.",
        device=ctx.device_id,
        verified=(not source.exists() and stored.exists()),
        original=str(source),
        stored=str(stored),
        record_id=record["id"],
        bytes=plan["bytes"],
        sha256=digest,
    )


async def restore_from_trash(ctx: ToolContext, path: str = "") -> Any:
    """Restore a previously trashed item and verify a file's bytes are unchanged."""
    plan = _plan_restore(ctx, path)
    if "error" in plan:
        return fail("restore_from_trash", plan["error"], device=ctx.device_id)

    source = Path(plan["source"])
    destination = Path(plan["destination"])
    trash_dir = _workspace(ctx) / TRASH_DIRNAME

    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))
    except OSError as exc:
        return fail("restore_from_trash", f"Restore failed: {exc}", device=ctx.device_id)

    # Remove the record now the item is back. The manifest write is best-effort:
    # the restore itself already succeeded, and a stale record must not turn a
    # real success into a reported failure.
    records = [
        r for r in _trash_records(trash_dir)
        if str(trash_dir / str(r.get("stored", ""))) != str(source)
    ]
    try:
        _write_manifest(trash_dir, records)
    except OSError as exc:
        log.info("manifest not updated after restore",
                 extra_fields={"error": str(exc), "path": str(destination)})

    digest = ""
    verified = destination.exists()
    if plan["kind"] == "file" and verified:
        try:
            digest = _sha256(destination)
        except OSError:
            digest = ""
        expected = plan.get("content_sha256", "")
        verified = bool(expected) and digest == expected

    return ok(
        "restore_from_trash",
        f"Restored {destination.name} from the trash."
        + ("" if verified else " (content could not be verified byte-for-byte)"),
        device=ctx.device_id,
        verified=verified,
        destination=str(destination),
        stored=str(source),
        sha256=digest,
        restored_bytes=plan["bytes"],
    )


# ---------------------------------------------------------------------------
# Preview -- deliberately read-only
# ---------------------------------------------------------------------------
async def preview_operation(
    ctx: ToolContext,
    operation: str = "",
    path: str = "",
    paths: Any = None,
    destination: str = "",
    format: str = "zip",
    overwrite: bool = False,
) -> Any:
    """Report exactly what an operation *would* change, without changing anything.

    It runs the same planners the actors use, so the sources, destinations,
    byte counts and overwrite risk it reports are the ones the real call will
    act on -- not a second, drifting description. Only ``stat``/``read`` calls
    happen here: no directory is created, no file is opened for writing.
    """
    op = (operation or "").strip().lower()
    if op in ("archive", "zip", "compress"):
        plan = _plan_archive(ctx, paths, destination, format, overwrite)
    elif op in ("trash", "delete", "remove"):
        plan = _plan_trash(ctx, path)
    elif op in ("restore", "restore_from_trash", "untrash"):
        plan = _plan_restore(ctx, path)
    else:
        return fail(
            "preview_operation",
            f"Unknown operation {operation!r}. Use archive, trash or restore.",
            device=ctx.device_id,
        )

    if "error" in plan:
        # A preview of an operation that would be refused is still an answer:
        # it says the operation cannot run and why. It is reported as a normal
        # result carrying ``would_succeed: false`` rather than a tool failure.
        return ok(
            "preview_operation",
            f"Preview: this would be refused -- {plan['error']}",
            device=ctx.device_id,
            verified=True,
            would_succeed=False,
            operation=op,
            reason=plan["error"],
        )

    changes = plan.get("changes", [])
    bytes_total = sum(int(c.get("bytes", 0)) for c in changes)
    summary = {
        "archive": (
            f"Would archive {len(changes)} file(s) ({human_size(bytes_total)}) into "
            f"{plan.get('destination')}"
            + (" -- OVERWRITES an existing archive." if plan.get("overwrite_risk") else ".")
        ),
        "trash": (
            f"Would move {plan.get('source')} to the trash "
            f"({human_size(plan.get('bytes', 0))}); reversible."
        ),
        "restore": (
            f"Would restore {plan.get('source')} to {plan.get('destination')} "
            f"({human_size(plan.get('bytes', 0))})."
        ),
    }.get(op, "Preview ready.")

    return ok(
        "preview_operation",
        summary,
        device=ctx.device_id,
        verified=True,
        would_succeed=True,
        **plan,
    )


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------
SPECS: List[Tuple[ToolSpec, Any]] = [
    (
        ToolSpec(
            name="archive",
            description=(
                "Create a zip/tar/tar.gz from an explicit list of files or folders "
                "and verify the archive contains exactly those entries."
            ),
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            reversible=True,
            parameters={
                "paths": "list",
                "destination": "string",
                "format": "string",
                "overwrite": "bool",
            },
            required_parameters=["paths"],
            tags=["files", "write", "archive"],
        ),
        archive,
    ),
    (
        ToolSpec(
            name="trash",
            description=(
                "Move a file or folder into the workspace .trash/ (reversible, "
                "recorded in a manifest). This never permanently deletes."
            ),
            risk=RiskLevel.DESTRUCTIVE,
            requires_confirmation=True,
            reversible=True,
            parameters={"path": "string"},
            required_parameters=["path"],
            tags=["files", "destructive", "reversible"],
        ),
        trash,
    ),
    (
        ToolSpec(
            name="restore_from_trash",
            description=(
                "Restore an item previously moved to the workspace .trash/, "
                "verifying a file's bytes match what was trashed."
            ),
            # It puts a file back on disk, so it is a write and it asks first. The
            # earlier EXTERNAL/unconfirmed pair was contradictory: EXTERNAL means it
            # changes something outside, and the project invariant is that every
            # EXTERNAL or DESTRUCTIVE action asks. `trash` (DESTRUCTIVE, confirmed)
            # is the mirror of this operation and was already right; the un-confirmed
            # restore was the odd one out, not a deliberate exception.
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            reversible=True,
            parameters={"path": "string"},
            required_parameters=["path"],
            tags=["files", "write", "reversible"],
        ),
        restore_from_trash,
    ),
    (
        ToolSpec(
            name="preview_operation",
            description=(
                "Show what archive/trash/restore would change -- source, "
                "destination, bytes and overwrite risk -- without touching disk."
            ),
            risk=RiskLevel.READ,
            requires_confirmation=False,
            reversible=True,
            parameters={
                "operation": "string",
                "path": "string",
                "paths": "list",
                "destination": "string",
                "format": "string",
                "overwrite": "bool",
            },
            required_parameters=["operation"],
            tags=["files", "read", "preview"],
        ),
        preview_operation,
    ),
]
