"""A local runtime's state has three parts, and they mean different things.

`ollama` was declared in the provider enum with the comment "Not implemented
yet", and LM Studio appeared only inside a description string. So "we support
local AI" had no way to distinguish:

* **installed** -- the command is on PATH (elsewhere the advice is "install it");
* **reachable** -- the port answers (elsewhere the advice is "start it");
* **has a model** -- the runtime lists one (elsewhere the advice is "load one").

Collapsing these is how a configured endpoint gets presented as a working one.
`usable` is deliberately *not* proof that inference works -- that needs a real
completion, which the detector never performs.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from jarvis.gateway.local_runtimes import LOCAL_RUNTIMES, detect_all, detect_runtime

class _Stub(BaseHTTPRequestHandler):
    """Serves whatever model list the test asked for."""

    models = [{"name": "llama3:8b"}]

    def do_GET(self):
        payload = json.dumps({"models": self.models}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass

@pytest.fixture()
def stub():
    server = HTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()

def test_a_running_runtime_with_models_is_usable(stub):
    _Stub.models = [{"name": "llama3:8b"}, {"name": "qwen2.5:7b"}]

    status = detect_runtime("ollama", base_url=stub)

    assert status.reachable is True
    assert status.has_model is True
    assert status.usable is True
    assert status.models == ["llama3:8b", "qwen2.5:7b"]

def test_a_running_runtime_with_no_model_is_not_usable(stub):
    """The distinction that matters: up is not the same as able to serve."""
    _Stub.models = []

    status = detect_runtime("ollama", base_url=stub)

    assert status.reachable is True, "the port answered"
    assert status.has_model is False
    assert status.usable is False
    assert "no model" in status.detail.lower()

def test_an_absent_runtime_says_install_or_start():
    """Nothing is listening on a port no test opened."""
    status = detect_runtime("ollama", base_url="http://127.0.0.1:1/v1", timeout=0.3)

    assert status.reachable is False
    assert status.usable is False
    assert "not running" in status.detail

def test_detect_all_covers_every_known_runtime():
    found = {r["runtime_id"] for r in detect_all(timeout=0.3)}

    assert found == set(LOCAL_RUNTIMES)
    assert "ollama" in found and "lmstudio" in found

def test_detection_never_claims_inference_works(stub):
    """`usable` is about naming a model, not about a working completion."""
    _Stub.models = [{"name": "llama3:8b"}]

    status = detect_runtime("ollama", base_url=stub)

    assert "unverified" in status.detail.lower() or "not proof" in status.detail.lower()

def test_an_unknown_runtime_is_reported_not_crashed():
    status = detect_runtime("not-a-runtime")

    assert status.usable is False
    assert "not a runtime" in status.detail
