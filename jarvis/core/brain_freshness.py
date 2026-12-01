"""Is a citation still true after the file behind it changed on disk?

``ProjectBrain`` indexes a set of files once and answers questions by quoting
their own lines with an exact ``path:start-end`` citation. That citation is an
*index-time* claim: it says "line 40 of ``notes/beta.md`` said this". Nothing in
the brain re-reads the disk, so an answer can keep citing a file that has since
been edited or deleted, and there is no signal that the quote is now wrong.

This module adds that signal. It captures the state of every indexed file at
index time (:func:`snapshot`) and later compares that baseline against the files
on disk (:func:`check`). For a single answer, :func:`citations_are_fresh`
re-opens each cited file and confirms the cited lines still exist and the file's
content is byte-for-byte the same as when it was indexed.

The baseline stores a SHA-256 of each file's text, not just its size or mtime: a
one-character edit inside a line keeps the byte count identical and an mtime
check can be fooled by copy tools that preserve timestamps, but the hash of the
text changes and cannot.

End-to-end, the intended use is::

    from pathlib import Path
    from jarvis.core.project_brain import ProjectBrain
    from jarvis.core import brain_freshness

    root = Path(tmp)
    (root / "notes.md").write_text("alpha beta gamma\\n")
    brain = ProjectBrain([str(root)], root=str(root))

    baseline = brain_freshness.snapshot(brain)     # state at index time
    answer = brain.ask("alpha beta")               # cites notes.md:1-1

    (root / "notes.md").write_text("alpha beta gamma\\nand a new line\\n")

    verdict = brain_freshness.check(brain, baseline)
    assert "notes.md" in verdict["stale"]          # the citation is stale now

    ok, problems = brain_freshness.citations_are_fresh(answer, baseline, str(root))
    assert ok is False and problems

Nothing here mutates the brain or the disk; it only reads. A file that was
indexed and has since vanished is reported ``deleted`` rather than silently
counted as fresh, and a citation whose recorded line range now runs past the end
of a shortened file is reported as a problem -- a shrunk file is exactly the
case where the quoted span no longer means what the answer said it did.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..logging_setup import get_logger
from .project_brain import ProjectBrain

log = get_logger("core.brain_freshness")


# -- small helpers ----------------------------------------------------------

def _resolve(root: Optional[str], display_path: str) -> Path:
    """Map an index display path back to a real path on disk.

    The brain stores paths relative to ``root`` when one was given, so a
    citation like ``notes/beta.md:40-52`` must be joined back onto ``root``
    before it can be re-opened. An absolute path is used as-is.
    """
    path = Path(display_path)
    if path.is_absolute():
        return path
    if root is not None:
        return Path(root) / path
    return path


def _root_of(brain: ProjectBrain) -> Optional[str]:
    """The brain's root, if it was built with one (else ``None``)."""
    root = getattr(brain, "_root", None)
    return None if root is None else str(root)


def _file_state(path: Path) -> Optional[Dict[str, Any]]:
    """Read ``path`` once and return its size, mtime, hash, and line count.

    Returns ``None`` if the file is missing or unreadable, which the callers
    translate into "deleted" -- absence is a fact to report, not an error to
    raise. The hash is over the decoded text re-encoded as UTF-8 (identical to
    the raw bytes for a well-formed UTF-8 file, which the brain only indexes).
    """
    try:
        stat = path.stat()
        data = path.read_bytes()
    except OSError:
        return None
    try:
        text = data.decode("utf-8")
        hashed = hashlib.sha256(text.encode("utf-8")).hexdigest()
        line_count = len(text.splitlines())
    except UnicodeDecodeError:
        # The brain would not have indexed a non-UTF-8 file, so this only
        # happens if a file was rewritten to binary after indexing. Hash the
        # raw bytes so the change is still detected.
        hashed = hashlib.sha256(data).hexdigest()
        line_count = -1
    return {
        "size": stat.st_size,
        "mtime": stat.st_mtime,
        "sha256": hashed,
        "line_count": line_count,
    }


def _citations_of(question_result_or_answer: Any) -> Optional[List[str]]:
    """Pull the citation list out of an ``Answer`` or a result dict.

    Accepts both shapes the project produces: ``ProjectBrain.ask`` returns an
    ``Answer`` with a ``citations`` attribute, and ``brain_answer.answer``
    returns a dict with a ``"citations"`` key. Returns ``None`` when the object
    is neither, so the caller can tell "no citations" from "not an answer".
    """
    citations = getattr(question_result_or_answer, "citations", None)
    if citations is not None:
        return [str(c) for c in citations]
    if isinstance(question_result_or_answer, Mapping):
        raw = question_result_or_answer.get("citations")
        if raw is not None:
            return [str(c) for c in raw]
    return None


def _parse_citation(citation: str) -> Optional[Tuple[str, int, int]]:
    """Split ``path:start-end`` into ``(path, start, end)`` or ``None``."""
    path_text, sep, span = citation.rpartition(":")
    if not sep or not path_text:
        return None
    start_text, dash, end_text = span.partition("-")
    if not dash:
        return None
    try:
        start, end = int(start_text), int(end_text)
    except ValueError:
        return None
    if start < 1 or end < start:
        return None
    return path_text, start, end


# -- snapshot ---------------------------------------------------------------

def snapshot(brain: ProjectBrain) -> Dict[str, Any]:
    """Capture the state of every file ``brain`` has indexed.

    Call this immediately after indexing (right after constructing the brain) so
    the baseline reflects the bytes the index was built from. The result is a
    plain dict that survives a JSON round-trip::

        {"root": <str|None>,
         "files": {display_path: {"path", "size", "mtime", "sha256", "line_count"}}}

    It reads each file once; files that cannot be read are omitted rather than
    recorded with a bogus hash, so :func:`check` will report them as deleted if
    they remain unreadable and as fresh/deleted by what it finds later.
    """
    root = _root_of(brain)
    files: Dict[str, Dict[str, Any]] = {}
    for source in brain.sources().files:
        state = _file_state(_resolve(root, source.path))
        if state is None:
            continue
        files[source.path] = {"path": source.path, **state}
    log.debug("freshness snapshot captured %d files", len(files))
    return {"root": root, "files": files}


# -- check ------------------------------------------------------------------

def _classify_with_hashes(
    baseline: Mapping[str, Mapping[str, Any]],
    root: Optional[str],
) -> Dict[str, List[str]]:
    """Compare each baseline entry's stored hash to the file on disk now."""
    stale: List[str] = []
    deleted: List[str] = []
    fresh: List[str] = []
    for display_path, recorded in baseline.items():
        now = _file_state(_resolve(root, display_path))
        if now is None:
            deleted.append(display_path)
        elif now["sha256"] != recorded.get("sha256"):
            stale.append(display_path)
        else:
            fresh.append(display_path)
    return {"stale": stale, "deleted": deleted, "fresh": fresh}


def _classify_with_index_metadata(
    brain: ProjectBrain,
    only: Optional[Sequence[str]],
) -> Dict[str, List[str]]:
    """Fallback: compare the brain's index-time size/line count to disk now.

    Weaker than the hash comparison -- an edit that keeps the byte size and the
    line count is invisible here -- but it needs no baseline object because the
    brain already stored those numbers when it indexed. Used when ``check`` is
    handed an answer with no accompanying snapshot.
    """
    root = _root_of(brain)
    wanted = None if only is None else set(only)
    stale: List[str] = []
    deleted: List[str] = []
    fresh: List[str] = []
    for source in brain.sources().files:
        if wanted is not None and source.path not in wanted:
            continue
        path = _resolve(root, source.path)
        if not path.exists():
            deleted.append(source.path)
            continue
        try:
            data = path.read_bytes()
            line_count = len(data.decode("utf-8").splitlines())
        except (OSError, UnicodeDecodeError):
            stale.append(source.path)
            continue
        if len(data) != source.size or line_count != source.line_count:
            stale.append(source.path)
        else:
            fresh.append(source.path)
    return {"stale": stale, "deleted": deleted, "fresh": fresh}


def check(
    brain: ProjectBrain,
    question_result_or_answer: Any = None,
    *,
    snapshot: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Report which indexed files changed, vanished, or are unchanged on disk.

    ``question_result_or_answer`` may be:

    * the dict returned by :func:`snapshot` -- the strong, hash-based comparison
      over every file in that baseline;
    * an ``Answer`` from ``ProjectBrain.ask`` or a result dict from
      ``brain_answer.answer`` -- only the cited files are classified;
    * ``None`` -- every indexed file is classified.

    When a hash baseline is available (passed as the second argument, or via the
    ``snapshot=`` keyword), staleness is decided by content hash. Otherwise it
    falls back to the brain's index-time size and line count, and the returned
    ``note`` says so -- a weaker check must not be presented as a byte-exact one.

    Returns ``{"stale", "deleted", "fresh", "note"}`` where each list holds the
    display paths in that category.
    """
    baseline: Optional[Mapping[str, Any]] = None

    if isinstance(question_result_or_answer, Mapping) and "files" in question_result_or_answer:
        # The second argument is itself a snapshot: compare everything in it.
        baseline = question_result_or_answer
        only = None
    else:
        # An answer (or None): scope to the display paths it cites. Citations
        # are ``path:start-end``; reduce them to the paths a snapshot is keyed
        # by so both the hash and the metadata branches scope identically.
        cited = _citations_of(question_result_or_answer)
        if cited is None:
            only = None
        else:
            parsed_paths = (_parse_citation(c) for c in cited)
            only = [p[0] for p in parsed_paths if p is not None]
        if snapshot is not None:
            baseline = snapshot

    if baseline is not None:
        files = baseline.get("files") or {}
        if only is not None:
            wanted = set(only)
            files = {p: rec for p, rec in files.items() if p in wanted}
        root = _root_of(brain)
        if root is None:
            root = baseline.get("root")
        result = _classify_with_hashes(files, root)
        method = "content hash"
    else:
        result = _classify_with_index_metadata(brain, only)
        method = "index metadata (size and line count)"

    note = (
        f"Compared {method}. "
        f"{len(result['fresh'])} fresh, {len(result['stale'])} stale, "
        f"{len(result['deleted'])} deleted."
    )
    return {
        "stale": sorted(result["stale"]),
        "deleted": sorted(result["deleted"]),
        "fresh": sorted(result["fresh"]),
        "note": note,
    }


# -- per-answer verdict -----------------------------------------------------

def citations_are_fresh(
    answer: Any,
    snapshot: Mapping[str, Any],
    root: str,
) -> Tuple[bool, List[str]]:
    """Are every citation in ``answer`` still accurate on disk?

    Re-opens each cited file and checks two things:

    1. the cited line range still exists in the file (a file that shrank no
       longer has the lines the answer quoted), and
    2. the file's content hash matches the one recorded in ``snapshot``.

    ``root`` resolves relative citation paths to real files (pass the same root
    the brain was built with). Returns ``(ok, problems)``: ``ok`` is true only
    when ``problems`` is empty. An answer with no citations has nothing to
    invalidate and is reported fresh.
    """
    citations = _citations_of(answer)
    if not citations:
        return True, []

    files = snapshot.get("files") or {}
    problems: List[str] = []
    for citation in citations:
        parsed = _parse_citation(citation)
        if parsed is None:
            problems.append(f"{citation}: unparseable citation")
            continue
        display_path, start, end = parsed

        path = _resolve(root, display_path)
        if not path.is_file():
            problems.append(f"{citation}: file is gone")
            continue

        try:
            lines = path.read_bytes().decode("utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            problems.append(f"{citation}: file is unreadable")
            continue

        if end > len(lines):
            problems.append(
                f"{citation}: cited range {start}-{end} exceeds the file's "
                f"{len(lines)} line(s) -- the file shrank"
            )
            continue

        recorded = files.get(display_path)
        if recorded is None:
            problems.append(f"{citation}: file was not present in the snapshot")
            continue

        now = _file_state(path)
        if now is None:
            problems.append(f"{citation}: file became unreadable")
            continue
        if now["sha256"] != recorded.get("sha256"):
            problems.append(f"{citation}: file changed since it was indexed")

    return (not problems), problems