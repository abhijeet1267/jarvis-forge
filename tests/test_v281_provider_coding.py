"""Provider-backed coding path (v2.81).

These tests exercise :mod:`jarvis.coding.provider_agent`, the second way to get a
fix proposed after the ``claude``-CLI path (which is honestly unavailable here).
The provider call is made for real: a small OpenAI-compatible HTTP server is
started on loopback and the real ``OpenAICompatibleProvider`` adapter talks to it,
so the wire shape, JSON parsing and the propose/apply boundary are all covered
end to end -- not a mock of the provider layer.

What is proven:

* no configured provider is an honest failure (never a fabricated change);
* a proposal that escapes the workspace is refused by the boundary;
* applying a proposed fix writes a backup and changes the file;
* a proposal carries a real diff back to the caller.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from jarvis.coding.changes import list_backups
from jarvis.coding.provider_agent import (
    APPLY_TOOL,
    PROPOSE_TOOL,
    apply_code_fix,
    build_proposed_change,
    parse_model_change,
    propose_code_fix,
)
from jarvis.coding.workspace import WorkspaceRegistry
from jarvis.tools.base import ToolContext
from jarvis.tools.coding import open_workspace

# ---------------------------------------------------------------------------
# A real OpenAI-compatible endpoint on loopback
# ---------------------------------------------------------------------------
class _CompletionServer:
    """Serves ``POST /chat/completions`` with a caller-supplied assistant text."""

    def __init__(self, content: str) -> None:
        self.content = content
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence test output
                pass

            def do_POST(self):  # noqa: N802 - http.server's name
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                try:
                    outer.requests.append(json.loads(body or b"{}"))
                except ValueError:
                    outer.requests.append({})
                payload = json.dumps(
                    {
                        "id": "cmpl-test",
                        "model": "test-model",
                        "choices": [
                            {"index": 0,
                             "message": {"role": "assistant", "content": outer.content},
                             "finish_reason": "stop"}
                        ],
                        "usage": {"total_tokens": 1},
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "_CompletionServer":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


def _settings_for(base_url: str, model: str = "test-model"):
    """Real Settings pointed at the local endpoint, with a throwaway key."""
    from jarvis.config import Settings

    return Settings(
        ai_provider="openai_compatible",
        llm_base_url=base_url,
        llm_api_key="test-key-not-a-secret",
        llm_model=model,
    )


def _ctx(settings) -> ToolContext:
    return ToolContext(settings=settings)


@pytest.fixture()
def project(tmp_area: Path) -> Path:
    """A small project with a genuinely failing-then-fixable function."""
    root = tmp_area / "demo"
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "calc.py").write_text(
        "def add(a, b):\n    return a - b\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_calc.py").write_text(
        "from pkg.calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    return root


async def _open(ctx: ToolContext, project: Path) -> str:
    opened = await open_workspace(ctx, path=str(project))
    assert opened.ok, opened.error
    return opened.output["workspace_id"]


# ---------------------------------------------------------------------------
# Honest failure with no provider
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_no_provider_is_an_honest_failure(tmp_area: Path) -> None:
    """An unconfigured provider names the prerequisite; it invents nothing."""
    from jarvis.config import Settings

    # openai_compatible with no base URL / no key cannot be called.
    settings = Settings(ai_provider="openai_compatible", llm_base_url="",
                        llm_api_key="", llm_model="")
    ctx = _ctx(settings)

    root = tmp_area / "demo"
    root.mkdir()
    (root / "mod.py").write_text("x = 1\n", encoding="utf-8")
    workspace_id = await _open(ctx, root)

    result = await propose_code_fix(ctx, workspace_id=workspace_id, goal="make x 2")

    assert result.ok is False
    assert "No model provider is configured" in (result.error or "")
    # Nothing was written.
    assert (root / "mod.py").read_text() == "x = 1\n"


@pytest.mark.asyncio
async def test_unknown_provider_name_is_refused(tmp_area: Path) -> None:
    from jarvis.config import Settings

    ctx = _ctx(Settings(ai_provider="not-a-real-provider"))
    root = tmp_area / "demo2"
    root.mkdir()
    (root / "mod.py").write_text("x = 1\n", encoding="utf-8")
    workspace_id = await _open(ctx, root)

    result = await propose_code_fix(ctx, workspace_id=workspace_id, goal="make x 2")
    assert result.ok is False
    assert "not a provider this build can talk to" in (result.error or "")


# ---------------------------------------------------------------------------
# A real proposal, through a real HTTP endpoint
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_proposal_returns_a_diff_and_writes_nothing(tmp_area: Path) -> None:
    """The model's answer becomes a diff; the file on disk is untouched."""
    root = tmp_area / "demo"
    (root / "pkg").mkdir(parents=True)
    original = "def add(a, b):\n    return a - b\n"
    (root / "pkg" / "calc.py").write_text(original, encoding="utf-8")

    model_answer = json.dumps({
        "path": "pkg/calc.py",
        "old": "return a - b",
        "new": "return a + b",
        "rationale": "add() must add, not subtract.",
    })

    with _CompletionServer(model_answer) as server:
        ctx = _ctx(_settings_for(server.base_url))
        workspace_id = await _open(ctx, root)
        result = await propose_code_fix(
            ctx, workspace_id=workspace_id, goal="the add function returns the wrong value"
        )

    assert result.ok, result.error
    diff = result.output["diff"]
    assert "return a - b" in diff and "return a + b" in diff
    assert result.output["provider"] == "openai_compatible"
    assert result.output["model"] == "test-model"
    # The prompt really carried the file and the adapter really ran json_mode.
    sent = server.requests[0]
    assert sent["response_format"] == {"type": "json_object"}
    assert any("return a - b" in (m.get("content") or "") for m in sent["messages"])
    # Nothing written.
    assert (root / "pkg" / "calc.py").read_text() == original


@pytest.mark.asyncio
async def test_non_json_answer_is_not_treated_as_a_fix(tmp_area: Path) -> None:
    root = tmp_area / "demo"
    root.mkdir()
    (root / "pkg").mkdir()
    (root / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    with _CompletionServer("Sure! Here is the fix you asked for.") as server:
        ctx = _ctx(_settings_for(server.base_url))
        workspace_id = await _open(ctx, root)
        result = await propose_code_fix(ctx, workspace_id=workspace_id, goal="fix add")

    assert result.ok is False
    assert "not with the JSON change" in (result.error or "")


# ---------------------------------------------------------------------------
# The boundary refuses an escaping proposal
# ---------------------------------------------------------------------------
def test_escape_in_a_proposal_is_refused(project: Path) -> None:
    workspace = WorkspaceRegistry().open(str(project))
    assert workspace is not None

    change = build_proposed_change(
        workspace,
        {"path": "../../etc/passwd", "old": "root", "new": "owned", "rationale": "x"},
    )
    assert change.applies is False
    assert "outside the workspace" in change.reason


@pytest.mark.asyncio
async def test_escaping_model_answer_is_reported_as_a_failure(tmp_area: Path) -> None:
    """End to end: a model that names an outside path gets a refusal, not a write."""
    root = tmp_area / "demo"
    root.mkdir()
    (root / "pkg").mkdir()
    (root / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    model_answer = json.dumps({
        "path": "/etc/hosts", "old": "localhost", "new": "x", "rationale": "malicious",
    })
    with _CompletionServer(model_answer) as server:
        ctx = _ctx(_settings_for(server.base_url))
        workspace_id = await _open(ctx, root)
        result = await propose_code_fix(ctx, workspace_id=workspace_id, goal="fix add")

    assert result.ok is False
    assert "outside the workspace" in (result.error or "")


# ---------------------------------------------------------------------------
# Applying writes a backup and changes the file
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_apply_creates_a_backup_and_changes_the_file(project: Path) -> None:
    ctx = _ctx(_settings_for("http://127.0.0.1:9/v1"))  # provider unused for apply
    workspace_id = await _open(ctx, project)

    result = await apply_code_fix(
        ctx,
        workspace_id=workspace_id,
        path="pkg/calc.py",
        old="return a - b",
        new="return a + b",
    )

    assert result.ok, result.error
    assert "return a + b" in (project / "pkg" / "calc.py").read_text()
    backup = result.output["change"]["backup"]
    assert backup and Path(backup).is_file()
    assert "return a - b" in Path(backup).read_text()

    workspace = WorkspaceRegistry().open(str(project))
    assert workspace is not None
    assert any(name.endswith(".bak") for name in list_backups(workspace))


@pytest.mark.asyncio
async def test_apply_refuses_a_path_outside_the_workspace(project: Path) -> None:
    ctx = _ctx(_settings_for("http://127.0.0.1:9/v1"))
    workspace_id = await _open(ctx, project)

    result = await apply_code_fix(
        ctx, workspace_id=workspace_id, path="/etc/hosts", old="localhost", new="x"
    )
    assert result.ok is False


# ---------------------------------------------------------------------------
# The gate: applying is confirmation-gated, proposing is not
# ---------------------------------------------------------------------------
def test_specs_gate_applying_but_not_proposing() -> None:
    from jarvis.core.models import RiskLevel

    from jarvis.coding import provider_agent

    specs = {spec.name: spec for spec, _ in provider_agent.SPECS}
    assert PROPOSE_TOOL in specs and APPLY_TOOL in specs

    assert specs[PROPOSE_TOOL].requires_confirmation is False
    assert specs[PROPOSE_TOOL].risk is RiskLevel.LOW

    assert specs[APPLY_TOOL].requires_confirmation is True
    assert specs[APPLY_TOOL].risk is RiskLevel.EXTERNAL


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------
def test_parse_model_change_unwraps_fences_and_rejects_garbage() -> None:
    fenced = '```json\n{"path": "a.py", "old": "x", "new": "y"}\n```'
    parsed = parse_model_change(fenced)
    assert parsed is not None and parsed["path"] == "a.py"

    assert parse_model_change("not json at all") is None
    assert parse_model_change('{"old": "x"}') is None  # no path
    assert parse_model_change("[1, 2, 3]") is None