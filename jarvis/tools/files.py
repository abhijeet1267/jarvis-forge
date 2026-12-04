"""File operation tools (section 12).

Safety rules baked in:

* Deletion goes to the OS Trash by default; permanent deletion is a separate,
  always-confirmed path.
* System/protected roots are refused outright.
* Recursive/broad deletes are never inferred from a vague request.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core.models import RiskLevel, ToolSpec
from ..logging_setup import get_logger
from .base import ToolContext, fail, human_size, ok, run_command, unverified

log = get_logger("tools.files")

# Directories JARVIS must never touch live in one place so the permission
# engine and the tools always agree.
from ..security.paths import PROTECTED_ROOTS, PROTECTED_SUBPATHS, protection_reason

MAX_SEARCH_RESULTS = 50

#: A search that matches nothing must cost about as much as one that matches
#: something. Before this, the walk only stopped early on a find, so an unmatched
#: query descended into ~/Library -- macOS' largest tree -- and took 6.9 s against
#: a home directory, where a matching query took 0.36 s.
PRUNED_DIRS = {
    "Library", "Applications", "node_modules", "__pycache__", "dist", "build",
    "venv", ".venv", ".cache", "Caches", ".npm", ".gradle", ".mypy_cache",
    ".pytest_cache", ".Trash",
}
SEARCH_SCAN_CAP = 60_000
SEARCH_TIME_BUDGET_S = 2.5
MAX_READ_BYTES = 200_000

#: How much of a read file goes into the reply -- which is also what gets
#: remembered, so an uncapped read would copy the whole file into memory.
MAX_READ_EXCERPT = 1200


def _resolve(path: str) -> Path:
    """Resolve a caller-supplied path against the home folder.

    An absolute path is taken as-is. A relative one is anchored to home, not
    to the process working directory: the backend runs out of the app bundle,
    so `Path.resolve()` turned "Documents/notes.txt" into
    `Vantage.app/Contents/Resources/Documents/notes.txt` and reported files
    that exist as missing. Measured 2026-11-24 with
    "check whether /tmp/x/voice-test.txt exists".
    """
    expanded = os.path.expanduser(path)
    target = Path(expanded)
    if not target.is_absolute():
        target = Path.home() / target
    return target.resolve()


def _guard(path: Path) -> Optional[str]:
    """Return a refusal reason if ``path`` is protected, else None."""
    return protection_reason(str(path))


def _trash_dir() -> Path:
    """The OS trash directory to use for reversible deletes."""
    return Path.home() / ".Trash"


def _move_to_trash(target: Path) -> Optional[str]:
    """Move a path to the trash. Returns an error string on failure."""
    trash = _trash_dir()
    try:
        trash.mkdir(parents=True, exist_ok=True)
        destination = trash / target.name
        # Avoid clobbering an existing item with the same name.
        if destination.exists():
            stem, suffix = target.stem, target.suffix
            counter = 1
            while destination.exists():
                destination = trash / f"{stem} {counter}{suffix}"
                counter += 1
        shutil.move(str(target), str(destination))
        return None
    except OSError as exc:
        return str(exc)


def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Search & read
# ---------------------------------------------------------------------------
async def search_files(
    ctx: ToolContext,
    query: str = "",
    directory: str = "~",
    limit: int = 10,
    sort: str = "relevance",
    extension: str = "",
) -> Any:
    """Find files by name, or by extension.

    Results are ranked rather than returned in filesystem order, because
    "find my latest report" is only answered correctly if the newest match
    comes first. ``sort`` is one of ``relevance`` (default) or ``recent``.

    ``extension`` is a comma-separated list ("pdf" or "png,jpg") and matches the
    file's own suffix. It exists because a type word is a filter, not a name:
    searching names for "pdf" also matches `pdfkit.js`.
    """
    wanted_ext = {
        e.strip().lower().lstrip(".") for e in (extension or "").split(",") if e.strip()
    }
    if not query and not wanted_ext:
        return fail("search_files", "I need something to search for.", device=ctx.device_id)

    base = _resolve(directory)
    if not base.exists():
        return fail("search_files", f"Directory not found: {base}", device=ctx.device_id)

    limit = max(1, min(int(limit), MAX_SEARCH_RESULTS))
    candidates: List[Path] = []

    # Preferred path: Spotlight index (fast, no full-disk walk). A type filter
    # becomes a content-type predicate, so it does not depend on the name at all.
    if ctx.platform == "macos" and shutil.which("mdfind"):
        predicate = (
            f"kMDItemFSName == '*{query}*'cd" if query
            else "kMDItemFSName == '*'"
        )
        if wanted_ext:
            types = " || ".join(
                f'kMDItemFSName == "*.{e}"cd' for e in sorted(wanted_ext))
            predicate = f"({predicate}) && ({types})" if query else types
        code, out, _err = await run_command(
            ["mdfind", "-onlyin", str(base), predicate],
            timeout=15.0,
        )
        if code == 0 and out:
            candidates = [Path(line) for line in out.splitlines() if Path(line).exists()]

    # Fallback: bounded filesystem walk. Collect a wider pool so ranking has
    # something to work with, then trim.
    scanned = 0
    skipped: set = set()
    truncated = False
    if not candidates:
        needle = query.lower()
        pool_limit = max(limit * 6, 60)
        deadline = time.perf_counter() + SEARCH_TIME_BUDGET_S
        for root, dirs, files in os.walk(base):
            kept = []
            for name in dirs:
                if name.startswith(".") or name in PRUNED_DIRS:
                    skipped.add(name)
                else:
                    kept.append(name)
            dirs[:] = kept
            for name in files:
                scanned += 1
                if wanted_ext:
                    # The suffix decides, not the name: `pdfkit.js` is not a PDF.
                    if Path(name).suffix.lower().lstrip(".") in wanted_ext:
                        candidates.append(Path(root) / name)
                elif needle in name.lower():
                    candidates.append(Path(root) / name)
                if len(candidates) >= pool_limit or scanned >= SEARCH_SCAN_CAP:
                    break
            if len(candidates) >= pool_limit or scanned >= SEARCH_SCAN_CAP:
                truncated = scanned >= SEARCH_SCAN_CAP and len(candidates) < pool_limit
                break
            if time.perf_counter() > deadline:
                truncated = True
                break

    # Spotlight answers from an index the walk's dot-directory pruning never
    # touches, so a home-rooted search could still name a file inside ~/.ssh.
    # Both sources are filtered here, in one place, rather than each backend
    # being trusted to remember the boundary.
    candidates = [path for path in candidates if not protection_reason(str(path))]

    if not candidates:
        # "nothing matched" and "I stopped looking" are different claims, and only
        # the first one is safe to make from a bounded walk.
        sentence = (
            f"I searched {scanned} entries under {base} and stopped early, so this is "
            "not exhaustive: no file matching " + repr(query) + " turned up."
            if truncated
            else f"I could not find any file matching {query!r} under {base}."
        )
        return ok(
            "search_files",
            sentence,
            device=ctx.device_id,
            query=query,
            results=[],
            scanned=scanned,
            truncated=truncated,
            skipped=sorted(skipped),
        )

    results = _rank(candidates, query, sort=sort)[:limit]

    newest = results[0]
    # Say what was actually filtered on: an extension search has no query text,
    # and "matching ''" told the person nothing about why those files matched.
    if wanted_ext:
        what = "/".join(sorted(wanted_ext)) + " file(s)"
    else:
        what = f"file(s) matching {query!r}"
    return ok(
        "search_files",
        (
            f"I found {len(candidates)} {what}. "
            f"Most recent: {newest['name']} ({newest['modified_human']})."
            if len(candidates) > 1
            else f"I found {newest['name']}."
        ),
        device=ctx.device_id,
        query=query,
        extension=extension,
        sort=sort,
        results=results,
        scanned=scanned,
        truncated=truncated,
        skipped=sorted(skipped),
    )


async def find_and_open(ctx: ToolContext, query: str = "", directory: str = "~") -> Any:
    """Find the best-matching file and hand it to the system, in one sentence.

    "find my resume and open it" was two capabilities the build already had and no route
    between them. The finding is verified the way `search_files` verifies; the opening is
    not, because `open` exiting 0 only proves LaunchServices accepted the request -- no
    channel here says a window took the file. So the answer is UNKNOWN about the open,
    and says which half is which.
    """
    if not str(query).strip():
        return fail("find_and_open", "Which file should I look for?", device=ctx.device_id)

    found = await search_files(ctx, query=query, directory=directory)
    if not found.ok:
        return fail("find_and_open", found.error, device=ctx.device_id)
    results = found.output.get("results") or []
    if not results:
        return fail(
            "find_and_open",
            f"I found nothing matching {query!r}, so there is nothing to open.",
            device=ctx.device_id, query=query,
        )

    top = results[0]
    path = str(top.get("path") or "")
    if not path or not Path(path).is_file():
        return fail("find_and_open",
                    f"The best match, {top.get('name') or path!r}, is not a file I can open.",
                    device=ctx.device_id)

    code, _out, err = await run_command(["open", path])
    if code != 0:
        return fail("find_and_open", f"Could not open {Path(path).name}: "
                    f"{err or 'the system refused'}", device=ctx.device_id, path=path)

    runner_up = results[1]["name"] if len(results) > 1 else ""
    return unverified(
        "find_and_open",
        f"Asked your Mac to open {Path(path).name}"
        + (f" (other match: {runner_up})" if runner_up else "")
        + ". I could not confirm a window took it.",
        device=ctx.device_id, path=path, name=Path(path).name,
        matches=[r.get("path") for r in results[:5]],
    )


def _rank(paths: List[Path], query: str, sort: str = "relevance") -> List[Dict[str, Any]]:
    """Order matches so the most useful result is first.

    Relevance combines how well the name matches with how recently the file was
    touched, so an exact recent match beats an old fuzzy one.
    """
    needle = query.lower()
    scored: List[tuple[float, Dict[str, Any]]] = []
    now = time.time()

    for path in paths:
        info = _file_info(path)
        name = path.name.lower()
        stem = path.stem.lower()

        if stem == needle:
            name_score = 1.0
        elif name == needle:
            name_score = 0.98
        elif name.startswith(needle):
            name_score = 0.85
        elif needle in stem:
            name_score = 0.7
        else:
            name_score = 0.5

        # Recency: full marks within a day, decaying over ~90 days.
        age_days = max(0.0, (now - (info.get("modified") or 0)) / 86400.0)
        recency = 1.0 / (1.0 + age_days / 30.0)

        if sort == "recent":
            score = (info.get("modified") or 0.0)
        else:
            score = name_score * 0.65 + recency * 0.35

        scored.append((score, info))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [info for _score, info in scored]


def _dictated_name_siblings(target: Path) -> List[Path]:
    """Every file in ``target.parent`` whose name is ``target.name`` up to separators.

    Dictation emits no hyphens or underscores, so a request for "voice-test.txt"
    can arrive as "voice test.txt". Comparing the words with every separator
    removed makes the two spellings equal without treating two genuinely
    different files as one.
    """
    parent = target.parent
    if not parent.is_dir():
        return []

    def flat(name: str) -> str:
        return re.sub(r"[\s._-]+", "", name).lower()

    wanted = flat(target.name)
    if not wanted:
        return []
    try:
        return [child for child in parent.iterdir() if flat(child.name) == wanted]
    except OSError:
        return []


def _sibling_spelling(target: Path) -> Optional[Path]:
    """The single sibling whose words match ``target.name``, or ``None``.

    Ambiguity is not resolved here: two candidates mean the person's intent is
    unknown, and the caller must say so rather than pick one.
    """
    matches = _dictated_name_siblings(target)
    return matches[0] if len(matches) == 1 else None


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _resolve_dictated_name(target: Path) -> Tuple[str, List[Path]]:
    """Decide whether ``target`` names one real sibling, several, or nothing.

    Returns ``(state, matches)`` where state is:

    * ``"found"`` -- exactly one sibling has the same words with different
      separators. Answering with it is honest: the recogniser lost the
      punctuation, not the name.
    * ``"ambiguous"`` -- several siblings match. The request must be answered by
      asking, never by picking one, because they are genuinely different files.
    * ``"unresolved"`` -- no sibling has quite the same words, but nearby ones
      do. This is the case a mangled dictation produces: "check weather voice -
      test.XT exists" asked about a file that is really ``voice-test.txt``, and
      the words "voice" and "test" both survive in the sentence. Answering "No"
      here would be a false negative about a file that exists, which is the one
      answer this tool may not give. The caller is told the name could not be
      resolved and shown what is nearby.
    * ``"absent"`` -- nothing nearby. The file really is not there.
    """
    matches = _dictated_name_siblings(target)
    if len(matches) == 1:
        return "found", matches
    if len(matches) > 1:
        return "ambiguous", matches

    # How much of the dictated name has to survive to call something "nearby".
    # The stem is what a recogniser most often mangles; requiring at least four
    # characters keeps "a.txt" from matching half the home folder.
    wanted_stem = re.sub(r"\.[A-Za-z0-9]+$", "", target.name).lower()
    tokens = [t for t in re.split(r"[\s._-]+", wanted_stem) if len(t) >= 4]
    if not tokens:
        return "absent", []

    parent = target.parent
    if not parent.is_dir():
        return "absent", []

    def parts(name: str) -> List[str]:
        return [p for p in re.split(r"[\s._-]+", name.lower()) if p]

    # A token must equal a whole part of the candidate's name. Substring
    # matching looked reasonable and was wrong: "no-such-file.txt" matched
    # ".zprofile" because "file" is inside "zprofile", so a file that is
    # genuinely absent was reported as merely unresolvable (measured
    # 2026-11-24). Equal parts keep "test" → "voice-test.txt" and drop that.
    try:
        candidates = [c for c in parent.iterdir()
                      if c.is_file() and set(tokens) & set(parts(c.name))]
    except OSError:
        return "absent", []
    return ("unresolved", sorted(candidates)[:5]) if candidates else ("absent", [])


async def check_path_exists(ctx: ToolContext, path: str = "", directory: str = "") -> Any:
    """Answer "does <file> exist?" about one named path.

    ``search_files`` cannot answer this: it matches a substring across a whole
    tree, so "does voice-test.txt exist" came back with any file whose *name*
    contained the text, and "no match" was indistinguishable from "the folder
    does not exist". This reports the three states separately — found (with
    size and age), the parent folder is there but the file is not, and the
    folder itself is missing — because "it is not there" is only a useful answer
    when we know where we looked.

    ``directory`` lets a name be resolved inside a known folder ("in Downloads")
    without the caller having to know the absolute path.
    """
    name = (path or "").strip()
    if not name:
        return fail("check_path_exists", "Which file should I check?", device=ctx.device_id)

    # A bare name searches the caller-named folder (or the home folder), which is
    # what "in Downloads" means. An explicit path is resolved relative to home.
    if directory:
        base = _resolve(directory)
        target = base / name
    else:
        target = _resolve(name)

    guard = _guard(target)
    if guard:
        return fail("check_path_exists", guard, device=ctx.device_id)

    if not target.exists():
        state, nearby = _resolve_dictated_name(target)
        if state == "found":
            # The recogniser dropped the punctuation, not the name.
            target = nearby[0]
        elif state in ("ambiguous", "unresolved"):
            # Answering "No" here would be a false negative about a file that
            # may well be there. Say the name could not be resolved and show
            # what is nearby, so the person can confirm which one they meant.
            names = [p.name for p in nearby]
            if state == "ambiguous":
                lead = (f"That could be more than one file: {', '.join(names)}. "
                        "Which did you mean?")
            else:
                lead = (f"I could not resolve {target.name!r} to a file. "
                        f"Nearby: {', '.join(names)}. "
                        "Say the exact name and I will check again.")
            return unverified(
                "check_path_exists",
                lead,
                device=ctx.device_id,
                resolved=False,
                resolution=state,
                path=str(target),
                candidates=names,
            )

    if target.exists():
        info = _file_info(target)
        kind = "folder" if target.is_dir() else "file"
        return ok(
            "check_path_exists",
            f"Yes — {target.name} exists in {target.parent} "
            f"({kind}, {info['size_human']}, {info['modified_human']}).",
            device=ctx.device_id,
            exists=True,
            path=str(target),
            kind=kind,
            size=info["size"],
            size_human=info["size_human"],
            modified_human=info["modified_human"],
        )

    parent = target.parent
    if parent.is_dir():
        return ok(
            "check_path_exists",
            f"No — {target.name} is not in {parent}. The folder exists, the file does not.",
            device=ctx.device_id,
            exists=False,
            path=str(target),
            parent_exists=True,
        )

    return ok(
        "check_path_exists",
        f"No — neither {target.name} nor its folder {parent} exists.",
        device=ctx.device_id,
        exists=False,
        path=str(target),
        parent_exists=False,
    )


async def list_directory(ctx: ToolContext, path: str = "~") -> Any:
    """List the immediate contents of a directory."""
    target = _resolve(path)
    if not target.is_dir():
        return fail("list_directory", f"Not a directory: {target}", device=ctx.device_id)

    entries = []
    try:
        for child in sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
            entries.append(
                {
                    "name": child.name,
                    "path": str(child),
                    "type": "dir" if child.is_dir() else "file",
                    "size": child.stat().st_size if child.is_file() else None,
                }
            )
    except PermissionError:
        return fail("list_directory", f"Permission denied reading {target}", device=ctx.device_id)

    return ok(
        "list_directory",
        f"{target} contains {len(entries)} item(s).",
        device=ctx.device_id,
        path=str(target),
        entries=entries[:100],
    )


async def read_file(ctx: ToolContext, path: str = "") -> Any:
    """Read a small text file (size-capped)."""
    target = _resolve(path)
    guard = _guard(target)
    if guard:
        return fail("read_file", guard, device=ctx.device_id)
    if not target.is_file():
        return fail("read_file", f"File not found: {target}", device=ctx.device_id)
    if target.stat().st_size > MAX_READ_BYTES:
        return fail(
            "read_file",
            f"File is too large to read inline ({human_size(target.stat().st_size)}).",
            device=ctx.device_id,
        )
    try:
        content = target.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return fail("read_file", f"Could not read file: {exc}", device=ctx.device_id)

    excerpt = content.strip()
    truncated = False
    if len(excerpt) > MAX_READ_EXCERPT:
        excerpt = excerpt[:MAX_READ_EXCERPT].rstrip()
        truncated = True
    shown = f":\n{excerpt}" + ("\n… (rest withheld; the file is longer than shown)"
                              if truncated else "")
    return ok(
        "read_file",
        f"Read {target.name}{shown}",
        device=ctx.device_id,
        verified=True,
        path=str(target),
        content=content,
    )


# ---------------------------------------------------------------------------
# Mutation
# ---------------------------------------------------------------------------
async def write_file(
    ctx: ToolContext,
    path: str = "",
    content: str = "",
    mode: str = "overwrite",
) -> Any:
    """Create a file or write into one, then read it back to prove the effect.

    Added in Phase 11: the catalogue could copy, move and delete files but had no
    way to create or modify one, so no "real computer" scenario that starts from
    nothing could be executed at all.

    The result is keyed on what the filesystem says *after* the write, not on the
    write call returning. A successful write that cannot be read back is reported
    UNVERIFIED rather than as a success -- the distinction Phase 9 found missing
    everywhere else in this system.
    """
    if not path:
        return fail("write_file", "Which file should I write to?", device=ctx.device_id)
    if mode not in ("overwrite", "append"):
        return fail(
            "write_file",
            f"Unknown mode {mode!r}. Use 'overwrite' or 'append'.",
            device=ctx.device_id,
        )

    target = _resolve(path)
    guard = _guard(target)
    if guard:
        return fail("write_file", guard, device=ctx.device_id)
    if target.is_dir():
        return fail("write_file", f"{target} is a folder, not a file.", device=ctx.device_id)

    existed_before = target.exists()
    try:
        before = target.read_bytes() if (mode == "append" and existed_before) else b""
    except OSError as exc:
        return fail("write_file", f"Could not read {target} to append to it: {exc}",
                    device=ctx.device_id)

    # Capture the bytes this write is about to replace, so the Temporal Undo Map
    # has a real pre-image rather than a claim that one could be made. Read
    # *before* the write (for overwrite, the old contents are what a person would
    # want back). A write that captures its own pre-image is the only file effect
    # the map can restore byte for byte.
    before_sha256 = ""
    if mode == "overwrite" and existed_before:
        try:
            from ..core.undo_map import get_undo_map

            before_sha256 = get_undo_map().store.capture_before(str(target))
        except Exception as exc:  # a missing pre-image must not block the write
            log.info("pre-image not captured",
                     extra_fields={"path": str(target), "error": str(exc)})

    payload = (before + content.encode("utf-8")) if mode == "append" else content.encode("utf-8")

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    except OSError as exc:
        return fail("write_file", f"Write failed: {exc}", device=ctx.device_id)

    # Independent check: ask the filesystem what is there now.
    if not target.exists():
        return fail(
            "write_file",
            f"The write to {target} reported no error but the file is not there.",
            device=ctx.device_id,
        )
    try:
        written = target.read_bytes()
    except OSError as exc:
        return ok(
            "write_file",
            f"I wrote {target} but could not read it back to check it ({exc}).",
            device=ctx.device_id,
            path=str(target),
            verified=False,
            size=len(payload),
        )

    matches = written == payload
    verb = "Appended to" if mode == "append" else ("Updated" if existed_before else "Created")
    if not matches:
        return ok(
            "write_file",
            f"{verb} {target} but the contents on disk do not match what I wrote, "
            "so I cannot report this as done.",
            device=ctx.device_id,
            path=str(target),
            verified=False,
            expected_bytes=len(payload),
            actual_bytes=len(written),
        )

    return ok(
        "write_file",
        f"{verb} {target.name} ({len(written)} bytes), read it back and it matches.",
        device=ctx.device_id,
        path=str(target),
        verified=True,
        created=not existed_before,
        mode=mode,
        size=len(written),
        # What the undo map needs: the hash of the bytes that were replaced (empty
        # when the file was created) and of what is there now.
        before_sha256=before_sha256,
        after_sha256=hashlib.sha256(written).hexdigest(),
    )


async def copy_file(ctx: ToolContext, source: str = "", destination: str = "") -> Any:
    """Copy a file or directory to a new location."""
    src, dst = _resolve(source), _resolve(destination)
    if not src.exists():
        return fail("copy_file", f"Source not found: {src}", device=ctx.device_id)
    # Both ends are guarded. Only the source used to be checked, so a copy whose
    # destination sat in a protected tree (~/.ssh, /etc) was written to anyway
    # (measured 2026-11-25), contradicting this module's rule that protected
    # locations are refused outright.
    guard = _guard(src) or _guard(dst)
    if guard:
        return fail("copy_file", guard, device=ctx.device_id)

    before_sha256 = ""
    if not src.is_dir() and dst.is_file():
        try:
            from ..core.undo_map import get_undo_map

            before_sha256 = get_undo_map().store.capture_before(str(dst))
        except Exception as exc:
            log.info("pre-image not captured",
                     extra_fields={"path": str(dst), "error": str(exc)})

    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
    except OSError as exc:
        return fail("copy_file", f"Copy failed: {exc}", device=ctx.device_id)

    after_sha256 = _sha256(dst) if dst.is_file() else ""
    return ok(
        "copy_file",
        f"Copied {src.name} to {dst}.",
        device=ctx.device_id,
        source=str(src),
        destination=str(dst),
        verified=dst.exists(),
        before_sha256=before_sha256,
        after_sha256=after_sha256,
    )


async def move_file(ctx: ToolContext, source: str = "", destination: str = "") -> Any:
    """Move a file or directory."""
    src, dst = _resolve(source), _resolve(destination)
    if not src.exists():
        return fail("move_file", f"Source not found: {src}", device=ctx.device_id)
    # Both ends are guarded for the same reason as copy_file: a move whose
    # destination is protected would otherwise place the file there.
    guard = _guard(src) or _guard(dst)
    if guard:
        return fail("move_file", guard, device=ctx.device_id)

    before_sha256 = ""
    if not src.is_dir() and dst.is_file():
        try:
            from ..core.undo_map import get_undo_map

            before_sha256 = get_undo_map().store.capture_before(str(dst))
        except Exception as exc:
            log.info("pre-image not captured",
                     extra_fields={"path": str(dst), "error": str(exc)})

    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    except OSError as exc:
        return fail("move_file", f"Move failed: {exc}", device=ctx.device_id)

    after_sha256 = _sha256(dst) if dst.is_file() else ""
    return ok(
        "move_file",
        f"Moved {src.name} to {dst}.",
        device=ctx.device_id,
        source=str(src),
        destination=str(dst),
        verified=(not src.exists() and Path(dst).exists()),
        before_sha256=before_sha256,
        after_sha256=after_sha256,
    )


async def delete_file(ctx: ToolContext, path: str = "", permanent: bool = False) -> Any:
    """Delete a file. Moves to Trash unless ``permanent`` is explicitly set."""
    target = _resolve(path)
    if not target.exists():
        return fail("delete_file", f"Nothing to delete at {target}", device=ctx.device_id)

    guard = _guard(target)
    if guard:
        return fail("delete_file", guard, device=ctx.device_id)

    # Guard against a request that would nuke an entire home/top-level folder.
    if target.is_dir() and target.parent in (Path.home(), Path.home().parent):
        return fail(
            "delete_file",
            f"{target} is a top-level folder. I will not delete it without an explicit, "
            "itemised request.",
            device=ctx.device_id,
        )

    if permanent or not ctx.settings.trash_on_delete:
        # A permanent delete of a single file is the one destructive action an
        # undo can honour -- but only if the bytes are captured first. Capture
        # before unlinking; a directory's tree is not captured (restoring a whole
        # tree byte for byte is not a claim this project will make).
        before_sha256 = ""
        if target.is_file():
            try:
                from ..core.undo_map import get_undo_map

                before_sha256 = get_undo_map().store.capture_before(str(target))
            except Exception as exc:
                log.info("pre-image not captured",
                         extra_fields={"path": str(target), "error": str(exc)})
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        except OSError as exc:
            return fail("delete_file", f"Delete failed: {exc}", device=ctx.device_id)
        return ok(
            "delete_file",
            f"Permanently deleted {target.name}."
            + (" Its contents were captured, so it can be put back." if before_sha256 else ""),
            device=ctx.device_id,
            path=str(target),
            permanent=True,
            verified=not target.exists(),
            before_sha256=before_sha256,
            undo_kind="restore" if before_sha256 else "none",
        )

    # Default: move to Trash so the action stays reversible.
    if ctx.platform == "macos":
        # Prefer a direct move into ~/.Trash: no Automation permission needed,
        # unlike driving Finder over Apple events.
        error = _move_to_trash(target)
        if error is None:
            return ok(
                "delete_file",
                f"Moved {target.name} to Trash.",
                device=ctx.device_id,
                path=str(target),
                permanent=False,
                verified=not target.exists(),
            )
        log.info("trash move failed", extra_fields={"error": error})

        # Fallback: ask Finder (requires Automation permission). Pass target via
        # argv so quotes/backslashes in filenames can never inject AppleScript.
        script = (
            'on run argv\n'
            'tell application "Finder" to delete POSIX file (item 1 of argv)\n'
            'end run'
        )
        code, _out, err = await run_command(["osascript", "-e", script, str(target)], timeout=15.0)
        if code != 0:
            return fail(
                "delete_file",
                f"Could not move to Trash: {error or err}",
                device=ctx.device_id,
            )
        return ok(
            "delete_file",
            f"Moved {target.name} to Trash.",
            device=ctx.device_id,
            path=str(target),
            permanent=False,
            verified=not target.exists(),
        )

    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    except OSError as exc:
        return fail("delete_file", f"Delete failed: {exc}", device=ctx.device_id)
    return ok(
        "delete_file",
        f"Deleted {target.name}.",
        device=ctx.device_id,
        path=str(target),
        permanent=False,
        verified=not target.exists(),
    )


async def compress_path(ctx: ToolContext, path: str = "", destination: str = "") -> Any:
    """Create a .zip archive from a file or folder."""
    src = _resolve(path)
    if not src.exists():
        return fail("compress_path", f"Nothing to compress at {src}", device=ctx.device_id)

    archive = _resolve(destination) if destination else src.with_suffix(src.suffix + ".zip")
    # The source and the archive it writes are guarded alike: without the
    # destination check a zip could be created inside a protected tree.
    guard = _guard(src) or _guard(archive)
    if guard:
        return fail("compress_path", guard, device=ctx.device_id)
    try:
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            if src.is_dir():
                for file in src.rglob("*"):
                    if file.is_file():
                        zf.write(file, file.relative_to(src.parent))
            else:
                zf.write(src, src.name)
    except OSError as exc:
        return fail("compress_path", f"Compression failed: {exc}", device=ctx.device_id)

    return ok(
        "compress_path",
        f"Compressed {src.name} to {archive.name} ({human_size(archive.stat().st_size)}).",
        device=ctx.device_id,
        source=str(src),
        archive=str(archive),
        verified=archive.exists(),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _file_info(path: Path) -> Dict[str, Any]:
    try:
        stat = path.stat()
        size = stat.st_size
        mtime = stat.st_mtime
    except OSError:
        size, mtime = 0, 0.0
    return {
        "name": path.name,
        "path": str(path),
        "size": size,
        "size_human": human_size(size),
        "modified": mtime,
        "modified_human": _human_age(mtime),
        "extension": path.suffix.lower(),
    }


def _human_age(mtime: float) -> str:
    """Render a modification time as a short relative age."""
    if not mtime:
        return "unknown"
    delta = max(0.0, time.time() - mtime)
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} min ago"
    if delta < 86400:
        return f"{int(delta // 3600)} h ago"
    days = int(delta // 86400)
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days} days ago"
    if days < 365:
        return f"{days // 30} months ago"
    return f"{days // 365} years ago"


SPECS = [
    (
        ToolSpec(
            name="search_files",
            description="Find files by name, ranked by relevance and recency.",
            risk=RiskLevel.READ,
            parameters={"query": "string", "directory": "string", "limit": "int",
                        "sort": "string", "extension": "string"},
            required_parameters=[],
            tags=["files", "read"],
        ),
        search_files,
    ),
    (
        ToolSpec(
            name="find_and_open",
            description="Find the best-matching file by name and ask the system to open it.",
            risk=RiskLevel.LOW,
            reversible=True,
            parameters={"query": "string", "directory": "string"},
            required_parameters=["query"],
            tags=["files", "open"],
        ),
        find_and_open,
    ),
    (
        ToolSpec(
            name="check_path_exists",
            description=(
                "Say whether one named file or folder exists, distinguishing "
                "'not there' from 'the folder itself is missing'."
            ),
            risk=RiskLevel.READ,
            parameters={"path": "string", "directory": "string"},
            required_parameters=["path"],
            tags=["files", "read"],
        ),
        check_path_exists,
    ),
    (
        ToolSpec(
            name="list_directory",
            description="List the contents of a directory.",
            risk=RiskLevel.READ,
            # "list the files" is the request people make; the handler's own name
            # is the mechanism. The alias keeps that spelling resolvable for a
            # model-proposed call without a second implementation.
            aliases=("list_files",),
            parameters={"path": "string"},
            required_parameters=["path"],
            tags=["files", "read"],
        ),
        list_directory,
    ),
    (
        ToolSpec(
            name="read_file",
            description="Read a small text file.",
            risk=RiskLevel.READ,
            parameters={"path": "string"},
            required_parameters=["path"],
            tags=["files", "read"],
        ),
        read_file,
    ),
    (
        ToolSpec(
            name="write_file",
            description=(
                "Create a file, or write/append content to one. Reads the file back "
                "afterwards to confirm the contents actually landed."
            ),
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            reversible=True,
            parameters={
                "path": "string",
                "content": "string",
                "mode": "overwrite | append",
            },
            required_parameters=["path", "content"],
            tags=["files", "write"],
        ),
        write_file,
    ),
    (
        ToolSpec(
            name="copy_file",
            description="Copy a file or folder.",
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            reversible=True,
            parameters={"source": "string", "destination": "string"},
            required_parameters=["source", "destination"],
            tags=["files", "write"],
        ),
        copy_file,
    ),
    (
        ToolSpec(
            name="move_file",
            description="Move or rename a file or folder.",
            risk=RiskLevel.EXTERNAL,
            requires_confirmation=True,
            reversible=True,
            parameters={"source": "string", "destination": "string"},
            required_parameters=["source", "destination"],
            tags=["files", "write"],
        ),
        move_file,
    ),
    (
        ToolSpec(
            name="delete_file",
            description="Delete a file or folder. Moves to Trash unless permanent=true.",
            risk=RiskLevel.DESTRUCTIVE,
            requires_confirmation=True,
            reversible=True,
            parameters={"path": "string", "permanent": "bool"},
            required_parameters=["path"],
            tags=["files", "destructive"],
        ),
        delete_file,
    ),
    (
        ToolSpec(
            name="compress_path",
            description="Create a zip archive of a file or folder.",
            risk=RiskLevel.LOW,
            parameters={"path": "string", "destination": "string"},
            required_parameters=["path"],
            tags=["files", "write"],
        ),
        compress_path,
    ),
]
