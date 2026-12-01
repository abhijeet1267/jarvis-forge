#!/usr/bin/env python3
"""A local, deterministic OpenAI-compatible endpoint for proving the *pipeline*.

This is **not a model**. It is a stdlib-only HTTP server that speaks the exact
subset of the OpenAI wire format Vantage's provider adapters use, so the real
code path -- provider selection -> HTTP request -> response parsing -> coding
proposal -> stored proposal -> reviewed apply -- can be exercised end-to-end on
a machine with no provider key.

What it implements (read from ``jarvis/gateway/providers.py`` and
``jarvis/coding/provider_agent.py``, not guessed):

* ``GET /v1/models``  -> a small OpenAI-shaped model list. ``discover_models``
  reads it.
* ``POST /v1/chat/completions`` -> one deterministic completion. The request
  body is ``{model, messages, temperature, stream:false[, response_format]}``
  and the reply puts the assistant text in ``choices[0].message.content``,
  which is the only field ``OpenAIProvider.parse`` reads.
* ``GET /health`` -> ``{"ok": true}`` for a manual liveness check.

The completion is computed from the request: it looks in the user message for
the file section that holds the planted bug (``return a - b``) and answers with
the ``{"path", "old", "new", "rationale"}`` JSON the coding tool asks for. That
makes the fix reproducible -- and proves the adapter transmitted the file
contents, because the server can only *echo back* what it was actually sent.

Every request it receives is recorded, so a test can assert on what really went
over the wire (headers, model, ``response_format``) rather than on a mock.

Run it by hand::

    python scripts/v287_stub_provider.py --port 0
    # prints: serving on http://127.0.0.1:<port>/v1

Nothing here is authentication, TLS, or a real inference engine; it exists to
prove wiring while a real key is unavailable.
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

#: The model id a caller should request. Any id is echoed back unchanged (the
#: adapter reports the model it asked for), but these are what ``/v1/models``
#: advertises.
STUB_MODELS: List[str] = ["vantage-stub-coder", "vantage-stub-chat"]

#: The planted bug the stub knows how to "fix", and its correction. The coding
#: tool sends whole files; the stub only answers for text it was actually given.
BUGGY = "return a - b"
FIXED = "return a + b"


def _iter_sections(messages: List[Dict[str, Any]]):
    """Yield ``(path, body)`` for each ``### <path>`` block in the user message.

    ``provider_agent`` formats the file listing as ``### <relative path>`` on
    its own line followed by the (bounded) file text, so this is the shape the
    server parses to decide which file the fix belongs to.
    """
    text = "\n".join(
        str(m.get("content") or "")
        for m in messages
        if isinstance(m, dict) and m.get("role") in ("system", "user")
    )
    path: Optional[str] = None
    body: List[str] = []
    for line in text.splitlines():
        if line.startswith("### "):
            if path is not None:
                yield path, "\n".join(body)
            path = line[4:].strip()
            body = []
        elif path is not None:
            body.append(line)
    if path is not None:
        yield path, "\n".join(body)


def derive_fix(messages: List[Dict[str, Any]]) -> Dict[str, str]:
    """The change this request is asking for, computed from the files it carried.

    Deterministic and grounded in the request: if the buggy line is not present
    in any section, the answer still names the canonical fix so the pipeline can
    be driven, but the honest case -- the adapter really transmitted the file --
    is the one the tests assert on.
    """
    for path, body in _iter_sections(messages):
        if BUGGY in body:
            return {
                "path": path,
                "old": BUGGY,
                "new": FIXED,
                "rationale": "add() must add, not subtract.",
            }
    # No file section matched; answer with the canonical fix the tool expects so
    # a smoke request still returns the right *shape*. A test that cares whether
    # the file was transmitted looks at ``server.requests`` instead.
    return {
        "path": "calc.py",
        "old": BUGGY,
        "new": FIXED,
        "rationale": "add() must add, not subtract.",
    }


def build_completion(body: Dict[str, Any]) -> Dict[str, Any]:
    """An OpenAI-shaped chat-completion body answering ``body``."""
    model = str(body.get("model") or STUB_MODELS[0])
    fix = derive_fix(body.get("messages") or [])
    content = json.dumps(fix)
    return {
        "id": "chatcmpl-v287-stub",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def build_model_list() -> Dict[str, Any]:
    """The ``/v1/models`` body ``discover_models`` reads."""
    return {
        "object": "list",
        "data": [
            {"id": mid, "object": "model", "created": 0, "owned_by": "vantage-stub"}
            for mid in STUB_MODELS
        ],
    }


class _Handler(BaseHTTPRequestHandler):
    """Routes the two endpoints the app calls; records every request."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:  # silence the default stderr spam
        pass

    @property
    def owner(self) -> "StubProviderServer":
        return self.server.owner  # type: ignore[attr-defined]

    # -- helpers ------------------------------------------------------------
    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _record(self, method: str, body: bytes) -> None:
        try:
            parsed = json.loads(body or b"{}")
        except ValueError:
            parsed = {}
        self.owner.requests.append(
            {
                "method": method,
                "path": self.path.split("?", 1)[0],
                "headers": {k: v for k, v in self.headers.items()},
                "body": parsed,
            }
        )

    # -- routes -------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        path = self.path.split("?", 1)[0]
        self._record("GET", b"")
        if path == "/v1/models":
            self._send_json(200, build_model_list())
        elif path in ("/health", "/"):
            self._send_json(200, {"ok": True})
        else:
            self._send_json(404, {"error": {"message": f"no route {path}"}})

    def do_POST(self) -> None:  # noqa: N802 - http.server's naming
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        self._record("POST", raw)
        if path == "/v1/chat/completions":
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                body = {}
            self._send_json(200, build_completion(body))
        else:
            self._send_json(404, {"error": {"message": f"no route {path}"}})


class StubProviderServer:
    """A stub provider on ``127.0.0.1:<free port>``, as a context manager."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.requests: List[Dict[str, Any]] = []
        self._httpd = ThreadingHTTPServer((host, port), _Handler)
        self._httpd.owner = self  # type: ignore[attr-defined]
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def base_url(self) -> str:
        """The ``llm_base_url`` a provider should be pointed at."""
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self) -> "StubProviderServer":
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def __enter__(self) -> "StubProviderServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # -- convenience for assertions ----------------------------------------
    def paths(self) -> List[str]:
        return [r["path"] for r in self.requests]

    def last_chat(self) -> Optional[Dict[str, Any]]:
        chats = [r for r in self.requests if r["path"] == "/v1/chat/completions"]
        return chats[-1] if chats else None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Local OpenAI-compatible stub provider")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0, help="0 picks a free port")
    args = parser.parse_args(argv)

    server = StubProviderServer(host=args.host, port=args.port).start()
    print(f"serving on {server.base_url}", flush=True)
    try:
        if server._thread is not None:
            server._thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())