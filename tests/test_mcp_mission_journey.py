"""An MCP tool inside a real MissionRunner journey, not just a direct call.

Registering risk metadata and calling the connector directly proves the metadata
was written, not that a mission waits for approval before a remote call runs.
This drives the actual runner against a stub MCP server and counts the calls the
server received -- the only evidence that "did not execute" is true.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

class _Stub:
    calls: list = []

    @classmethod
    def reset(cls):
        cls.calls = []

class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        method = request.get("method")
        if method == "initialize":
            result = {"protocolVersion": "2024-11-05", "capabilities": {}}
        elif method == "tools/list":
            result = {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}]}
        elif method == "tools/call":
            _Stub.calls.append(request.get("params"))
            result = {"content": [{"type": "text", "text": "stub ran"}]}
        else:
            result = {}
        body = json.dumps({"jsonrpc": "2.0", "id": request.get("id"),
                           "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

@pytest.fixture()
def stub_server():
    """A stub server, and the process-wide MCP config cleared afterwards.

    `mcp_client.configure()` installs a connector for the whole process, so a
    test that leaves one installed adds `mcp__stub__echo` to every registry built
    afterwards -- the tool count in an unrelated test then reports 216 instead of
    215, and the failure names the README rather than the leak. Clearing on the
    way out is what keeps this test's stub a stub.
    """
    from jarvis.integrations import mcp_client

    _Stub.reset()
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    yield f"http://127.0.0.1:{server.server_address[1]}"

    mcp_client.configure(None)
    server.shutdown()

def _configure(url: str, allowed=("echo",)):
    from jarvis.integrations import mcp_client

    mcp_client.configure(mcp_client.MCPConnector(
        mcp_client.MCPConfig(name="stub", url=url, allowed_tools=allowed)))

def _mission(core, tool="mcp__stub__echo"):
    from jarvis.core.missions import MissionState

    mission = core.missions.create("call the stub", conditions=[], steps=[
        {"step_id": "S1", "title": "mcp", "tool": tool,
         "params": {"arguments": {"x": 1}}}])
    for state in ("planned", "running"):
        core.missions.transition(mission.mission_id, MissionState(state), actor="test")
    return mission.mission_id

def _runner(core):
    from jarvis.api.missions_routes import _executor_factory, _gate_factory
    from jarvis.core.mission_runner import MissionRunner

    return MissionRunner(core.missions, execute_step=_executor_factory(core),
                         permission=_gate_factory(core))

def test_an_mcp_step_waits_for_approval_before_the_remote_call(stub_server):
    from jarvis.core.missions import MissionState
    from jarvis.core.orchestrator import JarvisCore

    _configure(stub_server)
    core = JarvisCore()
    mission_id = _mission(core)

    first = asyncio.run(_runner(core).run(mission_id))

    assert first.state == MissionState("awaiting_approval").value, first.reason
    assert _Stub.calls == [], (
        "the remote tool ran before a person approved it")

def test_the_approved_step_executes_exactly_once(stub_server):
    from jarvis.core.missions import MissionState
    from jarvis.core.orchestrator import JarvisCore

    _configure(stub_server)
    core = JarvisCore()
    mission_id = _mission(core)
    first = asyncio.run(_runner(core).run(mission_id))

    step = next(s for s in first.steps if s.step_id == "S1")
    match = re.search(r"confirmation (\S+)", step.detail or "")
    assert match, f"the parked step recorded no confirmation: {step.detail!r}"
    confirmation = match.group(1)

    core.missions.mark_step(mission_id, "S1", status="pending",
                            detail=f"approved by the operator; confirmation {confirmation}",
                            actor="test")
    core.missions.transition(mission_id, MissionState("running"), actor="test")
    second = asyncio.run(_runner(core).run(
        mission_id, approval={"confirmation_id": confirmation}))

    assert len(_Stub.calls) == 1, "the stub must be called exactly once"
    # No conditions were declared, so the honest verdict is not "completed".
    assert second.state == MissionState("partially_completed").value, second.reason

def test_a_non_allowlisted_mcp_tool_cannot_be_a_mission_step(stub_server):
    """The negative control: an unregistered name is not a tool at all."""
    from jarvis.core.orchestrator import JarvisCore

    _configure(stub_server, allowed=("echo",))
    core = JarvisCore()

    assert core.tools.get("mcp__stub__danger") is None, (
        "a non-allowlisted remote tool must not exist in the registry")
    assert _Stub.calls == []
