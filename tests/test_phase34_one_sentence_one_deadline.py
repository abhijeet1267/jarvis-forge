"""Phase 34: one sentence gets one deadline, not one deadline per pause.

29-B was recorded as "no bounded read timeout on the arXiv path (measured 41,247 ms)".
Measured again here, that understates it. The code does set a timeout:

    jarvis/research/sources.py:45   REQUEST_TIMEOUT = 20.0
    jarvis/research/sources.py:186  urlopen(request, timeout=REQUEST_TIMEOUT)   # twice

but `urlopen`'s timeout is a *socket inactivity* timeout. A server that sends a byte every
few seconds never trips it, so the wait is not 20 s or 40 s -- it has no end. Proven against
a local trickler before anything was written:

    STILL WAITING after 60.0s -- socket timeout is 20.0s per inactivity gap, total unbounded

The same hole is at the two other `urlopen` sites (embeddings: 30 s, vision provider: 60 s).
A stalled network read is not a slow answer; it is the request thread, the dashboard polling
it, and the voice pipeline waiting behind it. The fix is a **total** deadline that covers
every attempt and every chunk read, so the worst case is a number someone can read.

Rules pinned here:

* a trickling server is stopped by the deadline, in roughly the deadline;
* a retry shares the remaining budget rather than being handed a fresh one;
* the expiry is reported as a timeout, with its number in the sentence, and never as an
  empty result -- "arXiv did not answer" and "there are no papers about that" are different
  claims, and Phase 21 spent a phase keeping them apart;
* every `urlopen` in the codebase goes through the deadline helper;
* the sites this phase did not convert are *counted and pinned*, so the known gap cannot
  grow silently: a new silence-only network call makes the suite red.
"""

from __future__ import annotations

import json
import re
import socket
import threading
import time
from pathlib import Path

import pytest

from jarvis.research.sources import ArxivSource

ROOT = Path(__file__).resolve().parents[1]

BODY = (
    '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
    "<entry><id>http://arxiv.org/abs/2401.00001v1</id>"
    "<title>Growing Agents</title><summary>slow servers</summary>"
    "<author><name>A. Owner</name></author><updated>2024-01-01T00:00:00Z</updated>"
    "</entry></feed>"
)


class _Trickler:
    """An HTTP server that answers, then dribbles a byte at a time forever.

    Silence would trip a socket timeout; this server is never silent, which is the point.
    The declared Content-Length is far larger than what it will ever send, so a client that
    trusts the socket timeout keeps waiting for bytes that are technically still arriving.
    """

    ENDLESS = 10 ** 7

    def __init__(self, body: str = BODY, gap: float = 0.01, chunk: int = 1,
                 endless: bool = True):
        self.endless = endless
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.body = body.encode()
        self.gap = gap
        self.chunk = chunk
        self.requests = 0
        self.stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/query"

    def _serve(self) -> None:
        endless = self.endless
        while not self.stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.requests += 1
            with conn:
                try:
                    conn.recv(65536)
                    conn.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n"
                        % (self.ENDLESS if endless else len(self.body))
                    )
                    if endless:
                        while True:
                            conn.sendall(self.body[:self.chunk])
                            time.sleep(self.gap)
                    else:
                        conn.sendall(self.body)
                except OSError:
                    pass

    def close(self) -> None:
        self.stop = True
        try:
            self.sock.close()
        except OSError:
            pass


class _Instant(_Trickler):
    """A well-behaved server, to prove the deadline does not break the fast path: it
    declares the length it actually sends."""

    def __init__(self, body: str = BODY):
        super().__init__(body=body, gap=0.0, chunk=10_000, endless=False)


@pytest.fixture()
def arxiv_trickler():
    server = _Trickler()
    yield server
    server.close()


@pytest.fixture()
def arxiv_instant():
    server = _Instant()
    yield server
    server.close()


# ---------------------------------------------------------------------------
# 1. the wait is bounded, and bounded by the number on the label
# ---------------------------------------------------------------------------


def test_a_trickling_server_is_stopped_by_the_deadline(monkeypatch, arxiv_trickler):
    import jarvis.research.sources as sources

    monkeypatch.setattr(sources, "ARXIV_ENDPOINT", arxiv_trickler.url)
    monkeypatch.setattr(sources, "REQUEST_TIMEOUT", 1.0)
    source = ArxivSource()

    started = time.monotonic()
    with pytest.raises(Exception) as raised:
        source.search("growing agents", limit=2)
    elapsed = time.monotonic() - started

    assert elapsed < 4.0, (
        f"the read ran {elapsed:.1f}s against a server that trickles every 0.05s -- "
        "an inactivity timeout does not bound that")
    assert "1" in str(raised.value) or "second" in str(raised.value).lower(), str(raised.value)


def test_the_fast_path_still_returns_real_results(monkeypatch, arxiv_instant):
    """A deadline that only fires on a stall must not become a deadline that fires on
    ordinary latency, or the fix is just a way to break search."""
    import jarvis.research.sources as sources

    monkeypatch.setattr(sources, "ARXIV_ENDPOINT", arxiv_instant.url)
    monkeypatch.setattr(sources, "REQUEST_TIMEOUT", 5.0)
    hits = ArxivSource().search("growing agents", limit=2)
    assert [h.title for h in hits] == ["Growing Agents"], [h.title for h in hits]


def test_a_retry_shares_the_remaining_budget_not_a_fresh_one(monkeypatch, arxiv_trickler):
    """The path retries once. Two full budgets in series is not a bound a reader can use.

    Measured against a trickler with a 1.2s total: the first attempt consumes nearly all of
    it, so the second must fail immediately rather than restart the wait.
    """
    import jarvis.research.sources as sources

    monkeypatch.setattr(sources, "ARXIV_ENDPOINT", arxiv_trickler.url)
    monkeypatch.setattr(sources, "REQUEST_TIMEOUT", 1.2)
    started = time.monotonic()
    with pytest.raises(Exception):
        ArxivSource().search("growing agents", limit=2)
    elapsed = time.monotonic() - started

    assert elapsed < 4.0, f"two attempts cost {elapsed:.1f}s against a 1.2s budget"
    assert arxiv_trickler.requests <= 2, (
        "the retry loop kept sending requests after the deadline had passed")


def test_the_tool_reports_a_timeout_rather_than_an_empty_shelf(core, monkeypatch,
                                                                arxiv_trickler, tmp_path):
    """"No papers found" and "the source did not answer" are different claims.

    Phase 21 spent a phase on exactly this line (offline-as-empty), and a timeout that
    lands in the same reply as an empty result reopens it: the user is told the literature
    is quiet when the network was not.
    """
    import asyncio
    from jarvis.core.models import CommandRequest
    import jarvis.research.sources as sources

    monkeypatch.setattr(sources, "ARXIV_ENDPOINT", arxiv_trickler.url)
    monkeypatch.setattr(sources, "REQUEST_TIMEOUT", 1.0)

    result = asyncio.run(core.handle(CommandRequest(
        text="search papers about growing agents", source="phase34")))
    reply = result.reply.lower()
    # The timeout has to be in the sentence, and the emptiness it exposes has to be
    # scoped to the source that really was empty. "Nothing exists about that" would be a
    # different claim from "the local shelf is empty and arXiv did not answer".
    assert "did not answer" in reply, reply
    assert "arxiv" in reply, reply
    assert "local" in reply, reply


def test_no_papers_are_invented_when_the_clock_runs_out(core, monkeypatch, arxiv_trickler):
    import asyncio
    from jarvis.core.models import CommandRequest
    import jarvis.research.sources as sources
    from jarvis.research import papers as papers_module

    monkeypatch.setattr(sources, "ARXIV_ENDPOINT", arxiv_trickler.url)
    monkeypatch.setattr(sources, "REQUEST_TIMEOUT", 1.0)
    # The store is session-wide, so a paper another test filed under "agents"
    # makes the *local* fallback answer and this assertion fail -- measured: it
    # failed in the full run and passed alone, and a seeded paper reproduces it.
    # The property under test is that a source going quiet invents nothing, not
    # that the shelf is empty, so start from an empty shelf rather than from
    # whatever the rest of the session left behind.
    monkeypatch.setattr(papers_module.PaperStore, "search",
                        lambda self, query, limit=10: [])
    monkeypatch.setattr(papers_module.PaperStore, "all", lambda self, limit=500: [])
    result = asyncio.run(core.handle(CommandRequest(
        text="search papers about growing agents", source="phase34")))
    # The honest outcome is a result set with nothing invented in it. A local shelf
    # that really is empty is allowed to answer ok=True; what is not allowed is a
    # plausible-looking paper appearing because a source went quiet.
    for action in result.actions:
        papers = (action.output or {}).get("papers") or (action.output or {}).get("results") or []
        assert papers == [], (action.summary, papers)


# ---------------------------------------------------------------------------
# 2. the other readers of the same class
# ---------------------------------------------------------------------------


def test_the_vision_endpoint_read_is_bounded_too(monkeypatch, arxiv_trickler, tmp_path):
    """The vision provider has the identical shape at timeout=60 -- a dribble never trips
    it either, and the sentence waiting on it is a chat turn, not a background job."""
    import importlib

    providers = importlib.import_module("jarvis.vision.providers")
    monkeypatch.setattr(providers, "REQUEST_TIMEOUT", 1.0)
    image = tmp_path / "p34.png"
    image.write_bytes(_PNG)
    provider = providers.RemoteVisionProvider(
        _settings(base_url=arxiv_trickler.url.rsplit("/api", 1)[0], key="test-key"))

    started = time.monotonic()
    outcome = provider.describe_image(str(image))
    assert time.monotonic() - started < 4.0, "the vision read waited on a dribble"
    assert outcome.get("ok") is False, outcome
    error = str(outcome.get("error", "")).lower()
    # The claim is that a reader can tell a deadline fired and how long it was, not that
    # it uses one particular verb.
    assert "within 1s" in error, outcome


def test_the_embedding_read_is_bounded_too(monkeypatch, arxiv_trickler):
    import jarvis.memory.embeddings as embeddings

    monkeypatch.setattr(embeddings, "REQUEST_TIMEOUT", 1.0)
    embedder = embeddings.RemoteEmbedder(
        _settings(base_url=arxiv_trickler.url.rsplit("/api", 1)[0], key="test-key"))
    started = time.monotonic()
    with pytest.raises(Exception):
        embedder.embed("growing agents")
    assert time.monotonic() - started < 4.0


def _settings(base_url: str, key: str):
    from jarvis.config import get_settings

    settings = get_settings().model_copy(update={"llm_base_url": base_url,
                                                 "llm_api_key": key})
    return settings


#: A 1x1 PNG, so the vision read under test is a real request rather than a stub.
_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)


def test_every_urlopen_in_the_codebase_goes_through_the_deadline():
    """Three call sites, one rule. A fourth added with a bare `timeout=` would pass review
    and silently reintroduce the unbounded wait this phase exists to end.

    **2026-11-26 — one recorded exception.** Provider streaming reads the SSE body
    line by line, so it cannot go through `http_read`, which returns a whole body.
    It is not exempt from the *rule*: it computes
    `min(timeout, remaining_budget())` and refuses to start when the budget is
    spent, which is the same deadline expressed as a socket timeout plus an
    explicit pre-check. It is listed here by name so the exemption is visible and
    a second one cannot slip in unnoticed.
    """
    streaming_reader = ("jarvis/gateway/providers.py", "stream_chat")
    offenders = []
    for path in sorted((ROOT / "jarvis").rglob("*.py")):
        if path.name == "net.py":
            continue  # the one place the rule is allowed to live
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"urlopen\(", text):
            line = text[:match.start()].count("\n") + 1
            window = "\n".join(text.splitlines()[max(0, line - 8):line + 2])
            if "http_read" in window or "def http_read" in window:
                continue
            if "remaining_budget()" in window:
                continue
            if str(path.relative_to(ROOT)) == streaming_reader[0] and "stream_chat" in window:
                continue  # the recorded streaming exception, budget-enforcing
            offenders.append(f"{path.relative_to(ROOT)}:{line}")
    assert offenders == [], f"urlopen without a total deadline at: {offenders}"


def test_every_opener_open_site_is_deadline_guarded_or_a_loopback_probe():
    """The urlopen() ratchet is blind to `opener.open()`.

    Campaign 7 replaced the interop transport's ``urlopen()`` with a
    ``build_opener(_NoRedirect()).open()`` to refuse redirects. That form does
    not contain the substring ``urlopen(``, so the ratchet above silently
    stopped covering the one *consequential* network call. This test pins every
    ``opener.open(`` site: it must either carry the deadline guard (compute a
    socket timeout from ``remaining_budget()`` / a total-deadline join) in its
    window, or be one of the named loopback/probe readers where silence
    bounding is the accepted risk.

    A new ``opener.open(`` that is neither fails here and names its location.
    """
    #: Loopback discovery/probe readers: a local service that is down refuses
    #: rather than hangs, so silence bounding is the accepted risk (same class
    #: as the httpx silence-only sites pinned above).
    loopback_probes = {
        "jarvis/api/interop_routes.py",     # /interop discovery probe
        "jarvis/interop/service_discovery.py",  # loopback service fingerprint
        "jarvis/integrations/mcp_client.py",    # MCP loopback client
    }
    offenders = []
    for path in sorted((ROOT / "jarvis").rglob("*.py")):
        rel = str(path.relative_to(ROOT))
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"opener\.open\(", text):
            line = text[:match.start()].count("\n") + 1
            window = "\n".join(text.splitlines()[max(0, line - 12):line + 2])
            if "remaining_budget()" in window or "socket_timeout" in window:
                continue
            if rel in loopback_probes:
                continue
            offenders.append(f"{rel}:{line}")
    assert offenders == [], (
        "opener.open() without a deadline guard at (add one or list it as a "
        f"loopback probe if that is genuinely its class): {offenders}")



def test_the_silence_only_sites_are_counted_not_forgotten():
    """A ratchet over what this phase did not convert.

    The httpx and socket readers bound silence, not duration, and were left alone because
    each needs its own reading loop and none of them was measured hanging. Listing them
    with a number keeps the gap real: if the count grows, the suite says so.

    The set is re-recorded when a new site is verified and added deliberately. Current
    set (2026-10-16): the six original sites plus the companion-gateway proxy
    (jarvis/companion/gateway.py, timeout=30.0) — a read of the *local* backend over
    loopback, so silence-bounding is an acceptable risk there until measured otherwise.

    **2026-10-22:** the backend's own pairing-code request
    (jarvis/api/app.py, timeout=10.0) joins the set, for the same reason and on
    the same reasoning as the gateway's proxy: it reads the *local* companion
    gateway over loopback, and a gateway that is not running answers by
    refusing rather than by hanging. It is here so the count is real rather
    than because the gap is acceptable — a read of a remote host would not
    be.
    """
    silence_only = []
    for path in sorted((ROOT / "jarvis").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"httpx\.(?:Async)?Client\(\s*timeout=([\d.]+)", text):
            silence_only.append(f"{path.relative_to(ROOT)}:{match.group(1)}")
    # The exact set of silence-only sites, pinned as a multiset (calendar_provider
    # has four distinct call sites, each 20.0). Re-record only on a deliberate change.
    #
    # 2026-12-02: app.py has two, not one. The second (the companion re-trust
    # proxy to `https://127.0.0.1:<companion_port>/companion/re-trust`) is the
    # same shape as the first: a loopback read of the local companion gateway
    # with TLS verification against the generated cert. A gateway that is down
    # answers by refusing rather than by hanging, so silence-bounding is the
    # acceptable risk there until measured otherwise -- re-recorded, not widened.
    from collections import Counter
    expected = Counter([
        "jarvis/api/app.py:10.0",
        "jarvis/api/app.py:10.0",
        "jarvis/companion/gateway.py:30.0",
        "jarvis/integrations/calendar_provider.py:20.0",
        "jarvis/integrations/calendar_provider.py:20.0",
        "jarvis/integrations/calendar_provider.py:20.0",
        "jarvis/integrations/calendar_provider.py:20.0",
        "jarvis/transport/endpoint.py:15.0",
        "jarvis/voice/stt.py:60.0",
    ])
    assert Counter(silence_only) == expected, (
        "the silence-only set changed — add or remove a site deliberately:\n"
        + "\n".join(sorted(set(silence_only) ^ set(expected))))


# ---------------------------------------------------------------------------
# 3. the budget belongs to the sentence, not to each read inside it
# ---------------------------------------------------------------------------


def test_a_later_read_in_one_sentence_gets_what_the_first_left(monkeypatch, arxiv_trickler):
    """Bounded reads do not add up to a bounded sentence.

    The premise this test was written on -- "remember that ..." performs two embedding
    reads, so a person waited 60s against two separate 30s budgets -- no longer holds:
    the duplicate read was a session echo, and ``_MEMORY_TOOLS`` now suppresses it.
    Measured with a remote embedder configured, that sentence performs exactly one read.
    Asserting two reads would now assert that a fixed bug had come back.

    The property the phase exists for is still true and still needs a guard: a read that
    starts after the sentence has already spent time gets what is *left* of the budget,
    not a fresh one. ``http_read`` enforces it as ``min(total, remaining_budget())``.
    This drives that through the real helper -- a first read burns time against a
    trickling server, then a second read in the same ``request_budget`` must start with
    the remainder and must not be handed another 4s.
    """
    import asyncio
    import urllib.request

    import jarvis.net as net

    seen: list[float] = []
    waits: list[float] = []

    def read(url: str, what: str) -> None:
        seen.append(net.remaining_budget())
        started = time.monotonic()
        try:
            net.http_read(urllib.request.Request(url, headers={"Accept": "*/*"}),
                          total=4.0, what=what)
        except net.DeadlineExceeded:
            pass  # the trickler is meant to be cut off; that is the point
        waits.append(time.monotonic() - started)

    started_all = time.monotonic()
    with net.request_budget(4.0):
        read(arxiv_trickler.url, "the first read")
        read(arxiv_trickler.url, "the second read")
    elapsed = time.monotonic() - started_all

    assert len(seen) == 2, "the probe did not observe both reads"
    assert seen[0] == 4.0, f"the first read did not start on the full budget ({seen[0]})"
    assert seen[1] < seen[0] - 0.5, (
        f"the second read started with {seen[1]:.2f}s after the first consumed {waits[0]:.2f}s "
        f"of a 4.0s budget -- reads are still being handed fresh budgets")
    # The second read gets the remainder, so the pair together cannot spend 8s on a 4s
    # label. Slack covers thread start-up, not a second full wait.
    assert elapsed < 6.0, f"two reads took {elapsed:.1f}s under a 4.0s sentence budget"


def test_the_budget_is_returned_after_a_sentence(monkeypatch, arxiv_instant):
    """A per-request budget that leaked between requests would, in time, refuse every
    network call the process makes."""
    import asyncio

    import jarvis.net as net
    from jarvis.core.models import CommandRequest

    core = _core_with_embedder_pointed_at(monkeypatch, arxiv_instant)
    asyncio.run(core.handle(CommandRequest(text="remember that the coil arrived",
                                           source="phase34")))
    assert net.remaining_budget() > 0.0, "the budget was never released back"


def _core_with_embedder_pointed_at(monkeypatch, server):
    """A core whose remote embedder talks to the test server, so the reads under test
    are real reads of a real socket rather than a stubbed function."""
    from jarvis.config import get_settings
    import jarvis.memory.embeddings as embeddings

    settings = get_settings()
    monkeypatch.setattr(settings, "llm_base_url", server.url.rsplit("/api", 1)[0])
    monkeypatch.setattr(settings, "llm_api_key", "trickler")
    embeddings._embedder = None
    from jarvis.api.app import get_core
    return get_core()
