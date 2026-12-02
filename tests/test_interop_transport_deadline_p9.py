"""P9: measure ``UrllibTransport``'s total deadline instead of trusting a grep.

The phase-34 ratchet (``test_every_urlopen_in_the_codebase_goes_through_the_deadline``)
is a static check: it proves ``remaining_budget()`` appears near every ``urlopen``.
It cannot prove the deadline *fires*, that an abandoned worker cannot accumulate
without bound, or that an ambiguous outcome is reported as unknown. Every test
here runs real ``UrllibTransport`` / ``ServiceClient`` code against a harmless
raw-socket HTTP server on an ephemeral ``127.0.0.1`` port. Nothing about the
transport is mocked.

Evidence script (gitignored) with larger budgets and allocation measurement:
``build/artifacts/c7-transport/evidence.py``. Measured 2026-12-02, CPython 3.11:

* trickling body / delayed headers / silent accept: returned in ~budget +- 0.01 s,
  ``sent=True``, ``ok=False`` -- the total deadline holds (PASS);
* oversized body: 262144-byte body returned, error "response body exceeded the
  limit", ~0.55 MiB peak allocation for a 1 MB stream (PASS);
* reset mid-body: ``sent=True``, ``ok=False`` (PASS);
* **redirect: FAILS.** ``_exchange_blocking`` calls plain ``urlopen`` and no
  ``_NoRedirect`` opener is installed (unlike ``service_discovery.py`` and
  ``interop_routes.py``), so a 302 is followed; measured: the POST was
  rewritten to ``GET /landing`` and ``Authorization: Bearer ...`` was forwarded
  to the redirect target. Pinned by ``test_redirect_is_not_followed`` below;
* repeated cancellations: 20 calls at 0.5 s each returned in ~10.1 s total and
  left exactly 20 abandoned daemon workers alive while the peer kept trickling
  (they drain as soon as the peer stops). A Python thread cannot be killed --
  that is the honest limitation, measured rather than assumed (PASS);
* consequential timeout / 500: ``DROPPED``, ``outcome_known is False``, the
  sentence says "its outcome is unknown" (PASS);
* **sentence budget: FAILS.** ``_exchange_blocking`` computes
  ``min(budget, remaining_budget())`` *inside the worker thread*, but CPython
  does not copy ``contextvars`` into new threads, so ``remaining_budget()`` is
  always ``inf`` there. A 0.25 s ``request_budget`` does not cap the socket
  wait; only the caller's total deadline does. Pinned by
  ``test_sentence_budget_caps_socket_wait`` below.

C8 (2026-12-02): growth was linear in the call count -- 30 timeouts against a
live trickler left 30 abandoned workers and raised ``threading.active_count()``
from 2 to 62 (measured in ``build/artifacts/c8-transport/evidence.py``). A
process-wide cap of ``MAX_OUTSTANDING_EXCHANGES`` slots is now held by the
worker and released only when it truly finishes. Measured after the fix: the
same 30 calls plateau at 8 live workers and 22 typed "transport saturated"
refusals; a 12-way concurrent burst yields 8 timeouts + 4 refusals; after the
peer stops, slots are released and a healthy peer succeeds. A refused exchange
never opened a socket, so it is provably unsent (``UNREACHABLE``), never a
blind retry of an ambiguous consequential request.
"""

from __future__ import annotations

import socket
import struct
import threading
import time

import pytest

from jarvis.interop._base import (
    MAX_BODY_BYTES,
    MAX_OUTSTANDING_EXCHANGES,
    Status,
    UrllibTransport,
    outstanding_exchanges,
)
from jarvis.interop.ai_studio import AiStudioClient
from jarvis.net import remaining_budget, request_budget

BUDGET = 0.5
#: Generous slack over the budget: the claim is "bounded by the deadline", not
#: "exactly the deadline". A broken total deadline shows up as 5 s / 10 s here.
SLACK = 1.0


# ---------------------------------------------------------------------------
# Raw-socket HTTP fixtures. One accept thread, one thread per connection; a stop
# event makes every handler exit promptly so a test leaves no threads behind.
# ---------------------------------------------------------------------------

def _read_request(conn: socket.socket) -> bytes:
    """Read request headers and any Content-Length body. Best effort."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(65536)
        if not chunk:
            return data
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            try:
                length = int(value.strip())
            except ValueError:
                length = 0
    while len(rest) < length:
        chunk = conn.recv(65536)
        if not chunk:
            break
        rest += chunk
    return head + b"\r\n\r\n" + rest


class _Server:
    """A threaded raw-socket HTTP server whose replies a handler decides."""

    def __init__(self, handler) -> None:
        self.handler = handler
        self.hits = 0
        self.requests: list[bytes] = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.stop = threading.Event()
        self._accept = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _accept_loop(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.hits += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            self.handler(self, conn)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self) -> None:
        self.stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self._accept.join(timeout=2.0)


def _wait(server: _Server, seconds: float) -> bool:
    """Sleep in slices; True if the server was asked to stop meanwhile."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if server.stop.wait(0.05):
            return True
    return False


def _trickle(server: _Server, conn: socket.socket) -> None:
    """Headers, then one byte every 0.1 s for a declared 10 MB body."""
    _read_request(conn)
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                 b"Content-Length: 10000000\r\n\r\n")
    while not _wait(server, 0.1):
        try:
            conn.sendall(b"{")
        except OSError:
            return


def _delayed_headers(server: _Server, conn: socket.socket) -> None:
    _read_request(conn)
    if _wait(server, 10.0):
        return
    body = b"{}"
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s"
                 % (len(body), body))


def _silent(server: _Server, conn: socket.socket) -> None:
    """Accept, never reply, hold the socket open."""
    _wait(server, 30.0)


def _oversize(server: _Server, conn: socket.socket) -> None:
    _read_request(conn)
    total = 1024 * 1024
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                 b"Content-Length: %d\r\n\r\n" % total)
    chunk = b"x" * 16384
    sent = 0
    while sent < total and not _wait(server, 0.001):
        try:
            conn.sendall(chunk[: total - sent])
        except OSError:
            return
        sent += len(chunk)


def _reset_mid_body(server: _Server, conn: socket.socket) -> None:
    _read_request(conn)
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n"
                 + b"0123456789abcdef")
    # SO_LINGER(on, 0) makes close() send RST: a hard reset mid-body.
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))


def _redirect(server: _Server, conn: socket.socket) -> None:
    _read_request(conn)
    conn.sendall(b"HTTP/1.1 302 Found\r\nLocation: %s\r\nContent-Length: 0\r\n\r\n"
                 % server.redirect_to.encode())


def _reply(status: int, body: bytes):
    def handler(server: _Server, conn: socket.socket) -> None:
        server.requests.append(_read_request(conn))
        conn.sendall(b"HTTP/1.1 %d X\r\nContent-Type: application/json\r\n"
                     b"Content-Length: %d\r\n\r\n%s"
                     % (status, len(body), body))
    return handler


def _envelope() -> bytes:
    import json
    return json.dumps({
        "vantage_contract": "1.0", "ok": True, "service": "ai_studio",
        "capability": "inference", "result": {"text": "hi"},
    }).encode()


def _exchange(url: str, *, budget: float, method: str = "GET",
              headers: dict[str, str] | None = None, body: bytes | None = None,
              transport: UrllibTransport | None = None):
    started = time.monotonic()
    result = (transport or UrllibTransport()).exchange(
        method=method, url=url, headers=headers or {}, body=body, budget=budget)
    return result, time.monotonic() - started


def _interop_workers() -> list[threading.Thread]:
    """Threads running ``UrllibTransport.exchange``'s inner ``run_it``."""
    found = []
    for thread in threading.enumerate():
        target = getattr(thread, "_target", None)
        if (target is not None
                and getattr(target, "__module__", "") == "jarvis.interop._base"
                and "run_it" in getattr(target, "__qualname__", "")):
            found.append(thread)
    return found


def _saturate(server: _Server) -> None:
    """Abandon one worker per slot against a live trickler (budget > trickle gap)."""
    for _ in range(MAX_OUTSTANDING_EXCHANGES):
        _exchange(server.base + "/vantage/v1/inference", budget=0.2)
    assert outstanding_exchanges() == MAX_OUTSTANDING_EXCHANGES, (
        f"only {outstanding_exchanges()} slots held; the trickler likely "
        "timed a worker out early")


def _drain(server: _Server, baseline: int, seconds: float = 5.0) -> int:
    """Stop the peer, then wait for its handler threads and workers to exit."""
    server.close()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _interop_workers() and threading.active_count() <= baseline:
            break
        time.sleep(0.02)
    return threading.active_count()


# ---------------------------------------------------------------------------
# 1-3: the total deadline fires in roughly ``budget``, not in server-time.
# ---------------------------------------------------------------------------

def test_trickling_body_is_stopped_by_the_total_deadline():
    """One byte every 0.1 s is never *silent*, so only a total deadline stops it."""
    server = _Server(_trickle)
    baseline = threading.active_count()
    try:
        result, elapsed = _exchange(server.base + "/vantage/v1/inference",
                                    budget=BUDGET)
        assert elapsed <= BUDGET + SLACK, f"trickler held the call {elapsed:.2f}s"
        assert result.sent is True
        assert result.ok is False
        assert "deadline" in (result.error or ""), result.error
    finally:
        _drain(server, baseline)


def test_delayed_headers_are_stopped_by_the_total_deadline():
    server = _Server(_delayed_headers)
    baseline = threading.active_count()
    try:
        result, elapsed = _exchange(server.base + "/vantage/v1/inference",
                                    budget=BUDGET)
        assert elapsed <= BUDGET + SLACK, f"silent peer held the call {elapsed:.2f}s"
        assert result.sent is True
        assert result.ok is False
    finally:
        _drain(server, baseline)


def test_silent_accept_is_stopped_by_the_total_deadline():
    server = _Server(_silent)
    baseline = threading.active_count()
    try:
        result, elapsed = _exchange(server.base + "/vantage/v1/inference",
                                    budget=BUDGET)
        assert elapsed <= BUDGET + SLACK, f"accept-with-no-reply held {elapsed:.2f}s"
        assert result.sent is True
        assert result.ok is False
    finally:
        _drain(server, baseline)


# ---------------------------------------------------------------------------
# 4-5: a hostile body is capped, and a mid-flight reset is never a success.
# ---------------------------------------------------------------------------

def test_oversized_body_is_capped_and_marked_as_an_error():
    server = _Server(_oversize)
    baseline = threading.active_count()
    try:
        result, _ = _exchange(server.base + "/vantage/v1/inference", budget=1.0)
        assert len(result.body) == MAX_BODY_BYTES, (
            f"read {len(result.body)} bytes from a 1 MB stream; "
            f"cap is {MAX_BODY_BYTES}")
        assert result.error == "response body exceeded the limit"
        assert result.status == 200
        assert result.ok is False
    finally:
        _drain(server, baseline)


def test_connection_reset_mid_body_is_ambiguous_and_never_ok():
    server = _Server(_reset_mid_body)
    baseline = threading.active_count()
    try:
        result, _ = _exchange(server.base + "/vantage/v1/inference", budget=1.0)
        assert result.sent is True
        assert result.ok is False
        # The same fixture through the classifier: a consequential request whose
        # connection died mid-flight is DROPPED with an unknown outcome.
        client = AiStudioClient(base_url=server.base, budget=1.0)
        status, _, sentence = client.call(
            "inference", {"prompt": "x"}, consequential=True)
        assert status is Status.DROPPED
        assert status.outcome_known is False
        assert "unknown" in sentence.lower()
    finally:
        _drain(server, baseline)


# ---------------------------------------------------------------------------
# 6: redirects must not be followed.
#
# Fixed 2026-12-02 (C7-R07). UrllibTransport used bare urlopen with no
# _NoRedirect opener, so a loopback service's 302 rewrote the POST to GET and
# forwarded the Authorization header to the redirect target (measured). It now
# installs the same no-redirect opener service_discovery and api/interop_routes
# already had, so a 3xx surfaces as HTTPError and the request never leaves for
# the new host.
# ---------------------------------------------------------------------------

def test_redirect_is_not_followed():
    target = _Server(_reply(200, _envelope()))
    origin = _Server(_redirect)
    origin.redirect_to = target.base + "/landing"
    baseline = threading.active_count()
    try:
        result, _ = _exchange(
            origin.base + "/vantage/v1/inference", budget=1.0, method="POST",
            headers={"Authorization": "Bearer scoped-credential",
                     "Content-Type": "application/json"},
            body=b'{"prompt":"x"}')
        assert target.hits == 0, (
            f"redirect followed to {target.base}; landed request: "
            f"{target.requests[0][:80]!r}")
        assert result.ok is False
    finally:
        _drain(origin, baseline)
        _drain(target, baseline)


# ---------------------------------------------------------------------------
# 7: repeated cancellations stay bounded; abandoned threads are measured.
# ---------------------------------------------------------------------------

def test_repeated_cancellations_are_bounded_by_the_outstanding_cap():
    """30 timed-out calls against a live trickler never exceed the cap.

    Honest limitation measured here: a Python thread cannot be killed, so each
    timeout leaves one daemon worker holding its socket until its read fails.
    ``MAX_OUTSTANDING_EXCHANGES`` bounds that set: once the cap is reached a new
    exchange is refused (``saturated``) instead of spawning another abandoned
    worker. The assertion is the fixed ceiling and the drain afterwards, not
    "no thread ever exists".
    """
    iterations = 30
    # Twice the trickler's 0.1 s cadence, so every worker is still alive (and
    # holding its slot) while the loop runs.
    budget = 0.2
    server = _Server(_trickle)
    baseline = threading.active_count()
    workers_after_each = []
    saturated_each = []
    timeouts = 0
    try:
        started = time.monotonic()
        for _ in range(iterations):
            result, elapsed = _exchange(server.base + "/vantage/v1/inference",
                                        budget=budget)
            workers_after_each.append(len(_interop_workers()))
            if result.saturated:
                saturated_each.append(elapsed)
            else:
                timeouts += 1
                assert "deadline" in (result.error or ""), result.error
        total = time.monotonic() - started

        assert timeouts == MAX_OUTSTANDING_EXCHANGES, (
            f"expected the first {MAX_OUTSTANDING_EXCHANGES} calls to time out "
            f"and the rest to be refused; got {timeouts} timeouts, "
            f"{len(saturated_each)} saturated")
        assert max(workers_after_each) == MAX_OUTSTANDING_EXCHANGES, (
            f"outstanding workers exceeded the cap: {workers_after_each}")
        assert all(e <= budget + SLACK for e in saturated_each), (
            "a refused exchange waited for a slot instead of returning at once: "
            f"{saturated_each}")
        assert total <= iterations * budget + 3.0, (
            f"{iterations} calls took {total:.2f}s; bounded cost is "
            f"~{iterations * budget:.1f}s")
        active_after = _drain(server, baseline)
        assert _interop_workers() == [], "abandoned workers did not exit"
        assert outstanding_exchanges() == 0, "a slot leaked after the drain"
        assert active_after <= baseline + 1, (
            f"threads after drain: {active_after}, baseline {baseline}")
    finally:
        server.close()


def test_saturated_exchange_refuses_without_opening_a_socket():
    """With every slot held, a new exchange sends nothing and says so honestly."""
    server = _Server(_trickle)
    baseline = threading.active_count()
    try:
        _saturate(server)
        hits_before = server.hits
        result, elapsed = _exchange(server.base + "/vantage/v1/inference",
                                    budget=0.1)
        assert result.saturated is True
        assert result.sent is False, "a refused exchange must not claim it was sent"
        assert result.connect_failed is True
        assert "saturated" in (result.error or ""), result.error
        assert result.status == 0
        assert elapsed <= SLACK, f"refusal waited {elapsed:.2f}s"
        assert server.hits == hits_before, (
            "a refused exchange still opened a connection to the peer")
    finally:
        _drain(server, baseline)


def test_saturated_consequential_call_is_unreachable_not_ambiguous():
    """A refused request provably did not run -- and is never retried blindly.

    Proven at the transport first: the refusal reports ``sent=False``. Then
    through the classifier, a consequential call in that state is
    ``UNREACHABLE`` with ``outcome_known is True`` -- we *know* the side effect
    did not happen. It must not be reported as TIMEOUT/DROPPED (which would say
    the outcome is unknown) and the sentence must not claim success.
    """
    server = _Server(_trickle)
    baseline = threading.active_count()
    try:
        _saturate(server)
        hits_before = server.hits
        client = AiStudioClient(base_url=server.base, budget=0.2)
        status, _, sentence = client.call(
            "inference", {"prompt": "x"}, consequential=True)
        assert status is Status.UNREACHABLE, status
        assert status.outcome_known is True
        assert "not sent" in sentence.lower(), sentence
        assert "succeeded" not in sentence.lower(), sentence
        assert server.hits == hits_before, (
            "the refused consequential request reached the peer")
    finally:
        _drain(server, baseline)


def test_slot_is_released_and_a_healthy_peer_succeeds_after_the_peer_stops():
    """The cap must not permanently poison the transport once workers finish."""
    server = _Server(_trickle)
    healthy = _Server(_reply(200, _envelope()))
    baseline = threading.active_count()
    try:
        _saturate(server)
        _drain(server, baseline)
        assert outstanding_exchanges() == 0, (
            "abandoned workers exited without releasing their slots")
        result, _ = _exchange(healthy.base + "/vantage/v1/inference", budget=1.0)
        assert result.ok is True, result.error
        assert result.saturated is False
    finally:
        server.close()
        _drain(healthy, baseline)


def test_slot_is_released_on_normal_completion():
    """A successful exchange must not leak its slot (the worker's ``finally``)."""
    server = _Server(_reply(200, _envelope()))
    baseline = threading.active_count()
    try:
        before = outstanding_exchanges()
        result, _ = _exchange(server.base + "/vantage/v1/inference", budget=1.0)
        assert result.ok is True, result.error
        assert outstanding_exchanges() == before, (
            f"slot leaked after success: {before} -> {outstanding_exchanges()}")
    finally:
        _drain(server, baseline)


def test_slot_is_released_when_the_worker_raises():
    """An exception inside the worker still releases the slot (``finally``)."""
    class _Exploding(UrllibTransport):
        def _exchange_blocking(self, request, socket_timeout, started):
            raise RuntimeError("boom")

    before = outstanding_exchanges()
    with pytest.raises(RuntimeError, match="boom"):
        UrllibTransport.exchange(
            _Exploding(), method="GET", url="http://127.0.0.1:1/x",
            headers={}, body=None, budget=0.5)
    assert outstanding_exchanges() == before, (
        f"slot leaked after a worker exception: "
        f"{before} -> {outstanding_exchanges()}")


def test_concurrent_timeouts_respect_the_cap():
    """A burst of 2x the cap yields exactly ``cap`` workers and ``cap`` refusals."""
    parallel = MAX_OUTSTANDING_EXCHANGES + 4
    budget = 0.2
    server = _Server(_trickle)
    baseline = threading.active_count()
    results: list = []
    lock = threading.Lock()
    barrier = threading.Barrier(parallel)

    def _one() -> None:
        barrier.wait()
        result, elapsed = _exchange(server.base + "/vantage/v1/inference",
                                    budget=budget)
        with lock:
            results.append((result, elapsed))

    try:
        threads = [threading.Thread(target=_one) for _ in range(parallel)]
        started = time.monotonic()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=budget + 5.0)
        elapsed = time.monotonic() - started

        assert len(results) == parallel, f"only {len(results)} calls returned"
        timed_out = [r for r, _ in results if not r.saturated]
        saturated = [r for r, _ in results if r.saturated]
        assert len(timed_out) == MAX_OUTSTANDING_EXCHANGES, (
            f"{len(timed_out)} calls held a slot; cap is "
            f"{MAX_OUTSTANDING_EXCHANGES}")
        assert len(saturated) == parallel - MAX_OUTSTANDING_EXCHANGES
        assert len(_interop_workers()) == MAX_OUTSTANDING_EXCHANGES, (
            f"workers above the cap: {len(_interop_workers())}")
        assert elapsed <= budget + 3.0, f"burst took {elapsed:.2f}s"
        assert all(r.sent is False for r in saturated)

        _drain(server, baseline)
        assert _interop_workers() == [], "abandoned workers did not exit"
        assert outstanding_exchanges() == 0, "a slot leaked after the drain"
    finally:
        server.close()


# ---------------------------------------------------------------------------
# 8: a late success from an abandoned worker is discarded.
#
# ``exchange`` joins for ``budget`` and, when the worker is still alive, returns
# an ambiguous timeout without ever reading ``box["result"]`` again. The worker
# may still complete successfully afterwards -- that result belongs to a caller
# that already gave up and must never be surfaced as the request's outcome.
# ---------------------------------------------------------------------------

class _RecordingTransport(UrllibTransport):
    """Records what the (possibly abandoned) worker actually produced."""

    def __init__(self) -> None:
        self.completions: list = []
        self.lock = threading.Lock()

    def _exchange_blocking(self, request, socket_timeout, started):
        result = super()._exchange_blocking(request, socket_timeout, started)
        with self.lock:
            self.completions.append(result)
        return result


def _late_success(server: _Server, conn: socket.socket) -> None:
    """Trickle one byte per 50 ms, then complete a valid 200 long after the join."""
    _read_request(conn)
    body = _envelope()
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                 b"Content-Length: %d\r\n\r\n" % len(body))
    for _ in range(10):
        if _wait(server, 0.05):
            return
        try:
            conn.sendall(body[:1])
        except OSError:
            return
    try:
        conn.sendall(body[1:])
    except OSError:
        pass


def test_late_success_after_the_deadline_is_discarded():
    transport = _RecordingTransport()
    budget = 0.2
    server = _Server(_late_success)
    baseline = threading.active_count()
    try:
        result, elapsed = _exchange(server.base + "/vantage/v1/inference",
                                    budget=budget, transport=transport)
        assert elapsed <= budget + SLACK, f"late response held the call {elapsed:.2f}s"
        assert result.ok is False
        assert result.sent is True
        assert "deadline" in (result.error or ""), result.error

        # Wait for the abandoned worker to actually read the late 200.
        deadline = time.monotonic() + 5.0
        while _interop_workers() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not _interop_workers(), "the abandoned worker never exited"
        assert transport.completions, "the worker never completed the exchange"
        late = transport.completions[0]
        assert late.ok is True, (
            "fixture did not deliver a late success; the discard is not proven")
        # The caller's answer is the timeout it returned; the late success is
        # not, and cannot be, what the caller saw.
        assert result is not late
    finally:
        _drain(server, baseline)


def test_late_success_cannot_turn_a_consequential_timeout_into_success():
    """The classifier sees the timeout before the late 200 exists; it stays unknown."""
    budget = 0.2
    server = _Server(_late_success)
    baseline = threading.active_count()
    try:
        client = AiStudioClient(base_url=server.base, budget=budget)
        status, envelope, sentence = client.call(
            "inference", {"prompt": "x"}, consequential=True)
        assert status in (Status.TIMEOUT, Status.DROPPED), status
        assert status.outcome_known is False
        assert envelope.result == {}
        assert "unknown" in sentence.lower(), sentence

        deadline = time.monotonic() + 5.0
        while _interop_workers() and time.monotonic() < deadline:
            time.sleep(0.02)
        # Even now that the response has physically arrived, the reported
        # outcome stays TIMEOUT/DROPPED: it cannot be rewritten to success.
        assert status is not Status.SUCCEEDED
        assert status.outcome_known is False
    finally:
        _drain(server, baseline)


# ---------------------------------------------------------------------------
# 8: a consequential ambiguous outcome is unknown, never success.
# ---------------------------------------------------------------------------

def test_consequential_timeout_is_reported_as_unknown():
    server = _Server(_trickle)
    baseline = threading.active_count()
    try:
        client = AiStudioClient(base_url=server.base, budget=0.4)
        status, _, sentence = client.call(
            "inference", {"prompt": "x"}, consequential=True)
        assert status in (Status.TIMEOUT, Status.DROPPED)
        assert status.outcome_known is False
        assert "unknown" in sentence.lower(), sentence
        assert "succeeded" not in sentence.lower(), sentence
    finally:
        _drain(server, baseline)


def test_consequential_http_500_is_dropped_not_rejected():
    """A 5xx after a consequential write is ambiguous: the server may have acted."""
    server = _Server(_reply(500, b"boom"))
    baseline = threading.active_count()
    try:
        client = AiStudioClient(base_url=server.base, budget=1.0)
        status, _, sentence = client.call(
            "inference", {"prompt": "x"}, consequential=True)
        assert status is Status.DROPPED
        assert status.outcome_known is False
        assert "unknown" in sentence.lower(), sentence
    finally:
        _drain(server, baseline)


# ---------------------------------------------------------------------------
# 9: the sentence-level budget caps the socket wait.
#
# Fixed 2026-12-02 (C7-R08). The budget used to be read inside the worker
# thread, where CPython has not copied the caller's contextvars -- so
# remaining_budget() was always inf and a 0.25 s sentence budget did not cap a
# 1.0 s exchange. ``exchange`` now resolves the min(budget, remaining_budget())
# in the *calling* thread and passes the number down. The test asserts the
# behaviour (the wait is capped), not the contextvar-inheritance primitive:
# threads still do not inherit contextvars, which is the correct, documented
# CPython behaviour and not something this transport should change globally.
# ---------------------------------------------------------------------------

def test_sentence_budget_caps_socket_wait():
    server = _Server(_delayed_headers)
    baseline = threading.active_count()
    try:
        started = time.monotonic()
        with request_budget(0.25):
            UrllibTransport().exchange(
                method="GET", url=server.base + "/x", headers={}, body=None,
                budget=1.0)
        elapsed = time.monotonic() - started
        assert elapsed <= 0.6, (
            f"a 0.25 s sentence budget did not cap the wait: {elapsed:.2f}s")
    finally:
        _drain(server, baseline)
