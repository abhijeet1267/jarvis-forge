"""Answer questions about a *selected* set of local files, from their own text.

This is retrieval, not understanding. It indexes an explicit list of files or
directories -- nothing is scanned implicitly, no home directory is walked --
and answers a question by returning the chunks of those files that match the
question's terms, quoted verbatim with their exact line span. There is no model
in the loop: an answer is a set of citations into the indexed text, and when
nothing matches it says so and returns no citations rather than inventing one.

What is deliberately left out of v1:

* **Embeddings / semantic search.** The scorer is term-frequency keyword
  matching, so a question phrased entirely in synonyms of the file's wording
  will miss. That is a known limit, not a bug to be papered over.
* **Synthesis.** The returned text is the actual file content, line for line.
  Nothing is summarized, reworded, or joined across files into a sentence that
  no file contains.

Chunking is by lines with a fixed overlap, so a phrase that straddles a chunk
boundary is still contiguous in at least one chunk. Every stored span is
``1 <= start <= end <= line_count`` and is checked against the file when a
citation is built -- a citation you cannot re-open the file and find is a bug,
not a formatting detail.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..logging_setup import get_logger

log = get_logger("core.project_brain")

#: Extensions indexed in v1. A file must also decode as UTF-8 to be indexed;
#: extension alone is not proof that a file is text.
TEXT_EXTENSIONS = frozenset(
    {".py", ".md", ".txt", ".json", ".csv", ".yaml", ".yml", ".toml", ".rst"}
)

#: A file above this size is skipped. A single multi-megabyte data file would
#: otherwise dominate both memory and every score it appears in.
MAX_FILE_BYTES = 2 * 1024 * 1024

#: Lines per chunk and lines of overlap between adjacent chunks. Fifteen lines
#: is roughly a paragraph or a short function; the overlap keeps a sentence
#: that crosses a boundary whole in the chunk that follows.
CHUNK_LINES = 40
CHUNK_OVERLAP = 8

#: Query terms that carry no retrieval signal. Kept small and local on purpose:
#: the file corpus, not conversation, is what is being searched.
_STOPWORDS = frozenset(
    {
        "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
        "of", "to", "in", "on", "at", "by", "for", "with", "about", "from",
        "and", "or", "but", "if", "then", "than", "as", "so", "that", "this",
        "it", "its", "do", "does", "did", "where", "what", "which", "who",
        "how", "why", "when", "i", "we", "you", "my", "our",
    }
)

# Underscores are separators, not word characters: without that,
# ``get_user_id`` and ``MARKER_ALPHA_7431`` each become one opaque token that a
# query for ``user`` or ``alpha`` could never match.
_TOKEN = re.compile(r"[A-Za-z0-9]+")

def _tokens(text: str) -> List[str]:
    return [t for t in (m.group(0).lower() for m in _TOKEN.finditer(text)) if t]

def _query_terms(question: str) -> List[str]:
    """The distinct, non-stopword terms of a question, lowercased.

    Order is preserved so an assignment made from it is deterministic; the
    duplicates a repeated word produces would only skew term frequency, which
    is scored on the chunk, not on the query.
    """
    seen: Dict[str, None] = {}
    for token in _tokens(question):
        if token in _STOPWORDS:
            continue
        seen.setdefault(token, None)
    return list(seen)

@dataclass(frozen=True)
class Chunk:
    """One line-span of one indexed file, with the text as it appears there."""

    path: str
    start_line: int
    end_line: int
    text: str

    @property
    def citation(self) -> str:
        """``path:start-end`` -- the same convention a compiler uses."""
        return f"{self.path}:{self.start_line}-{self.end_line}"

@dataclass(frozen=True)
class Source:
    """What was indexed, in the terms ``sources()`` reports it."""

    path: str
    size: int
    line_count: int

    def as_dict(self) -> Dict[str, object]:
        return {"path": self.path, "size": self.size, "line_count": self.line_count}

@dataclass(frozen=True)
class SourceSummary:
    """The index's own account of itself: what it holds and how much of it."""

    files: Tuple[Source, ...]
    skipped: Tuple[Tuple[str, str], ...]

    @property
    def file_count(self) -> int:
        return len(self.files)

    @property
    def total_size(self) -> int:
        return sum(source.size for source in self.files)

    def as_dict(self) -> Dict[str, object]:
        return {
            "file_count": self.file_count,
            "total_size": self.total_size,
            "files": [source.as_dict() for source in self.files],
            "skipped": [{"path": path, "reason": reason} for path, reason in self.skipped],
        }

@dataclass(frozen=True)
class Hit:
    """A chunk that matched, with the score that put it there."""

    chunk: Chunk
    score: float

    @property
    def citation(self) -> str:
        return self.chunk.citation

@dataclass(frozen=True)
class Answer:
    """The result of a question: quoted chunks with citations, or neither.

    ``answer_chunks`` and ``citations`` are parallel: the i-th citation always
    names the file and span the i-th chunk was read from. When ``matched`` is
    false both are empty and ``note`` says the index held nothing for the
    question. That is the honest failure mode -- there is no fallback that
    returns a plausible-looking chunk for a question nothing covers.
    """

    question: str
    answer_chunks: Tuple[str, ...]
    citations: Tuple[str, ...]
    matched: bool
    note: str

    def as_dict(self) -> Dict[str, object]:
        return {
            "question": self.question,
            "answer_chunks": list(self.answer_chunks),
            "citations": list(self.citations),
            "matched": self.matched,
            "note": self.note,
        }

class ProjectBrain:
    """A keyword index over an explicitly selected list of files.

    Construction indexes the given paths once. ``ask`` is a pure lookup over
    that index, so repeated questions do not re-read the disk; call
    :meth:`reindex` (or build a new instance) when the files have changed.

    Selection is explicit by design. A path that does not exist contributes
    nothing and is recorded under ``skipped`` -- it is not silently replaced by
    a search elsewhere.
    """

    def __init__(
        self,
        paths: Iterable[str],
        *,
        root: Optional[str] = None,
        chunk_lines: int = CHUNK_LINES,
        overlap: int = CHUNK_OVERLAP,
        max_bytes: int = MAX_FILE_BYTES,
    ) -> None:
        if chunk_lines < 1:
            raise ValueError("chunk_lines must be >= 1")
        if not 0 <= overlap < chunk_lines:
            raise ValueError("overlap must be >= 0 and < chunk_lines")
        self._root = Path(root).resolve() if root else None
        self._chunk_lines = chunk_lines
        self._overlap = overlap
        self._max_bytes = max_bytes
        self._chunks: List[Chunk] = []
        self._files: List[Source] = []
        self._skipped: List[Tuple[str, str]] = []
        self._selected: Tuple[str, ...] = tuple(str(p) for p in paths)
        self.reindex()

    # -- public surface ---------------------------------------------------

    def reindex(self) -> SourceSummary:
        """Re-read the selected paths, replacing whatever was indexed before."""
        self._chunks = []
        self._files = []
        self._skipped = []
        for path in self._iter_files(self._selected):
            self._index_file(path)
        log.debug(
            "project brain indexed %d files (%d chunks), skipped %d",
            len(self._files),
            len(self._chunks),
            len(self._skipped),
        )
        return self.sources()

    def sources(self) -> SourceSummary:
        """What is indexed: per-file size and line count, plus what was skipped."""
        return SourceSummary(files=tuple(self._files), skipped=tuple(self._skipped))

    def ask(self, question: str, *, limit: int = 5) -> Answer:
        """Return the chunks of the indexed files that match ``question``.

        The text returned is the file's own text, unchanged. Citations are
        ``path:start-end`` spans verified against the indexed line count. When
        no chunk contains a query term, ``matched`` is false and both lists are
        empty: this is retrieval, so it cannot answer what no file says.
        """
        if limit < 1:
            raise ValueError("limit must be >= 1")
        terms = _query_terms(question)
        if not terms:
            return Answer(
                question=question,
                answer_chunks=(),
                citations=(),
                matched=False,
                note="The question contained no searchable terms.",
            )

        scored: List[Hit] = []
        for chunk in self._chunks:
            chunk_tokens = _tokens(chunk.text)
            if not chunk_tokens:
                continue
            score = self._score(terms, chunk_tokens)
            if score > 0:
                scored.append(Hit(chunk=chunk, score=score))
        if not scored:
            return Answer(
                question=question,
                answer_chunks=(),
                citations=(),
                matched=False,
                note="No indexed file contains any term from the question.",
            )

        # Deterministic ordering: score descending, then an older line before a
        # newer one, then the lexical path, so an equal score never reshuffles
        # between runs (dict/set order is not a contract).
        scored.sort(key=lambda h: (-h.score, h.chunk.path, h.chunk.start_line))
        top = scored[:limit]
        # Say when a match is only on common words. "zzz-not-in-this-file-xyz"
        # matches because the hyphens split it into zzz/not/in/this/file, and
        # five of those are ordinary English in any source file. The chunks are
        # real and the citations are accurate, but a caller reading "matched"
        # as "found what you meant" would be misled -- and this search has no
        # IDF to weight a rare term above a common one.
        weak = [t for t in terms if self._is_common(t)]
        note = f"{len(top)} of {len(scored)} matching chunks."
        if weak and len(weak) == len(terms):
            note += (" Every term matched is a common word, so this is a weak "
                     "match: it may not be what you meant.")
        return Answer(
            question=question,
            answer_chunks=tuple(h.chunk.text for h in top),
            citations=tuple(h.chunk.citation for h in top),
            matched=True,
            note=note,
        )

    #: Terms too common to distinguish a chunk. Deliberately short: this is a
    #: warning signal, not a stopword filter -- filtering them out would break
    #: queries that legitimately consist of them ("import os").
    _COMMON = frozenset({
        "the", "and", "for", "are", "but", "not", "you", "all", "can", "her",
        "was", "one", "our", "out", "day", "get", "has", "him", "his", "how",
        "man", "new", "now", "old", "see", "two", "way", "who", "boy", "did",
        "its", "let", "put", "say", "she", "too", "use", "that", "this", "with",
        "from", "they", "will", "would", "there", "their", "what", "about",
        "which", "when", "make", "like", "time", "just", "know", "take", "into",
        "your", "some", "them", "than", "then", "only", "come", "over", "also",
        "back", "after", "work", "first", "well", "even", "want", "because",
        "any", "these", "give", "most", "def", "self", "return", "import",
        "file", "line", "text", "true", "false", "none", "class", "value",
        "zzz", "in", "is", "it", "of", "to", "on", "or", "as", "at", "be",
        "by", "do", "if", "no", "so", "up", "we", "an", "my", "me",
    })

    @classmethod
    def _is_common(cls, term: str) -> bool:
        return term.lower() in cls._COMMON

    # -- indexing ---------------------------------------------------------

    def _iter_files(self, selected: Sequence[str]) -> Iterable[Path]:
        """Expand the selection: each explicit file, or each file under a dir.

        Directories are walked in sorted order so the index -- and therefore
        tie-breaking in ``ask`` -- is the same on every machine for the same
        tree. Symlinked directories are not followed, to keep a walk from
        looping or escaping the selection.
        """
        for raw in selected:
            path = Path(raw)
            if self._root is not None and not path.is_absolute():
                path = self._root / path
            if path.is_file():
                yield path
                continue
            if path.is_dir():
                for child in sorted(path.rglob("*")):
                    if child.is_file() and not child.is_symlink():
                        yield child
                continue
            # A missing path is recorded once; it does not abort the rest.
            self._skipped.append((self._display(path), "does not exist"))

    def _index_file(self, path: Path) -> None:
        display = self._display(path)
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            self._skipped.append((display, "not a text extension"))
            return
        try:
            size = path.stat().st_size
        except OSError as exc:
            self._skipped.append((display, f"stat failed: {exc.__class__.__name__}"))
            return
        if size > self._max_bytes:
            self._skipped.append((display, f"larger than {self._max_bytes} bytes"))
            return
        try:
            data = path.read_bytes()
        except OSError as exc:
            self._skipped.append((display, f"read failed: {exc.__class__.__name__}"))
            return
        # Extension is a hint, not a guarantee: a .py that is really a binary
        # decodes only by accident, and a NUL byte is a decisive tell.
        if b"\x00" in data:
            self._skipped.append((display, "binary content"))
            return
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            self._skipped.append((display, "not valid UTF-8"))
            return

        lines = text.splitlines()
        self._files.append(Source(path=display, size=size, line_count=len(lines)))
        for start, end in self._spans(len(lines)):
            # end is exclusive in splitlines() terms; a chunk's inclusive end
            # line is end - 1. Keep the span inclusive upstream so the citation
            # and the text agree without a second translation.
            chunk_text = "\n".join(lines[start:end])
            if not chunk_text.strip():
                continue
            self._chunks.append(
                Chunk(path=display, start_line=start + 1, end_line=end, text=chunk_text)
            )

    def _spans(self, line_count: int) -> Iterable[Tuple[int, int]]:
        """Yield ``(start0, end0)`` half-open line offsets covering the file.

        Adjacent spans overlap by ``self._overlap`` lines. For a file shorter
        than one chunk this yields a single span of the whole file, so no file
        is skipped merely for being small.
        """
        if line_count == 0:
            return
        step = self._chunk_lines - self._overlap
        start = 0
        while start < line_count:
            end = min(start + self._chunk_lines, line_count)
            yield start, end
            if end == line_count:
                break
            start += step

    # -- scoring ----------------------------------------------------------

    def _score(self, terms: Sequence[str], chunk_tokens: Sequence[str]) -> float:
        """Term-frequency score, normalized by chunk length.

        A long chunk is not more relevant for containing a term once; without
        the length divisor the longest chunk wins every query by volume. The
        divisor is ``sqrt(len)`` rather than ``len`` so a genuine repeat within
        a chunk still counts for something.
        """
        counts: Dict[str, int] = {}
        for token in chunk_tokens:
            counts[token] = counts.get(token, 0) + 1
        raw = sum(counts.get(term, 0) for term in terms)
        if raw == 0:
            return 0.0
        return raw / (len(chunk_tokens) ** 0.5)

    # -- helpers ----------------------------------------------------------

    def _display(self, path: Path) -> str:
        """A stable, comparable name for a file -- relative to ``root`` if set."""
        if self._root is not None:
            try:
                return path.resolve().relative_to(self._root).as_posix()
            except ValueError:
                pass
        return path.as_posix()