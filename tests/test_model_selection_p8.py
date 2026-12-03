"""Adaptive local-model selection & failure handling — the SAFE behaviours, proven.

Scope: Worker G-models (P8). This file pins what the code *actually* does on a
local-model failure, without needing a live model to complete:

* a malformed structured reply is **refused** (ok=False, file untouched), never
  guessed into a write;
* a timeout / malformed reply is a **single, bounded attempt** — no infinite
  retry, and the failure is not cached (a later good reply still works);
* a local-only request never silently reaches a cloud provider: a local attempt
  that *fails* does not fall through to the CLI seam, and an *unavailable*
  local coder falls through only to the locally-resolved CLI, blocking honestly
  when that is absent;
* the router retries at most once, only on a model-name refusal, never on a
  timeout; the transport makes exactly one POST (plus one narrow, documented
  ``response_format`` retry);
* model choice is a name-hint heuristic (no capability test), and it only ever
  names models from the server's own list.

The last test touches whatever local provider happens to be listening, but only
to confirm discovery against its real ``/models`` output — it performs no
inference and skips cleanly when nothing is listening. Anything that needs a
real completion is skipped with a stated reason (a multi-minute generation is
not a deterministic unit test).
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import jarvis.tools.local_coder as lc
from jarvis.gateway.route_health import reset_route_health
from jarvis.tools.local_coder import DEFAULT_BASE_URLS, LocalCoder

# ---------------------------------------------------------------------------
# A fake OpenAI-compatible server, installed by replacing http_read.
# No socket is opened by these tests.
# ---------------------------------------------------------------------------


class _FakeServer:
    """Scripted replies for GET /models and POST /chat/completions.

    Counts POSTs so a test can assert a bounded number of attempts, and can be
    told to raise on the POST to stand in for a timeout / transport failure.
    """

    def __init__(self, models=("mist-8b",), reply="", *, post_error=None,
                 models_error=None):
        self.models = list(models)
        self.reply = reply
        self.post_error = post_error
        self.models_error = models_error
        self.posts = 0
        self.gets = 0

    def __call__(self, request, *, total, what="the server", gap=None):
        method = request.get_method()
        url = request.full_url
        if method == "GET" and url.endswith("/models"):
            self.gets += 1
            if self.models_error is not None:
                raise self.models_error
            return json.dumps({"data": [{"id": m} for m in self.models]}).encode()
        if method == "POST" and url.endswith("/chat/completions"):
            self.posts += 1
            if self.post_error is not None:
                raise self.post_error
            return json.dumps(
                {"choices": [{"message": {"role": "assistant",
                                          "content": self.reply}}]}
            ).encode()
        raise AssertionError(f"unexpected request {method} {url}")


@pytest.fixture
def install_fake(monkeypatch):
    def _install(server: _FakeServer) -> _FakeServer:
        monkeypatch.setattr(lc, "http_read", server)
        return server

    return _install


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "m.py").write_text("VALUE = 1\n", encoding="utf-8")
    return root


_GOOD_REPLY = "=== FILE: m.py ===\nVALUE = 2\n=== END FILE ==="


# ---------------------------------------------------------------------------
# 1. Malformed structured output is refused, never guessed into a write.
# ---------------------------------------------------------------------------

def test_malformed_reply_is_refused_and_file_is_untouched(install_fake, repo):
    before = (repo / "m.py").read_bytes()
    install_fake(_FakeServer(reply="Sure! Here is an improved version of m.py ..."))

    result = LocalCoder(base_url="http://127.0.0.1:1234/v1").plan_and_edit(
        "change VALUE in m.py", repo)

    assert result["ok"] is False
    assert result["changed"] == []
    assert "neither" in result["error"].lower()
    assert (repo / "m.py").read_bytes() == before  # nothing written on a parse failure


# ---------------------------------------------------------------------------
# 2. A timeout is ONE bounded attempt — no retry loop — and the failure is not
#    cached: a later good reply still succeeds.
# ---------------------------------------------------------------------------

def test_timeout_is_a_single_attempt_not_a_retry_loop(install_fake, repo):
    server = install_fake(_FakeServer(
        post_error=TimeoutError("model kept the socket open")))

    result = LocalCoder(base_url="http://127.0.0.1:1234/v1").plan_and_edit(
        "change VALUE in m.py", repo, timeout=5.0)

    assert result["ok"] is False
    assert server.posts == 1, "a model failure must not be retried in a loop"
    assert (repo / "m.py").read_text(encoding="utf-8") == "VALUE = 1\n"


def test_failure_is_not_cached_and_a_later_reply_succeeds(install_fake, repo):
    # First call: malformed. Second call (same coder instance): a valid edit.
    server = install_fake(_FakeServer(reply="not a parseable answer"))
    coder = LocalCoder(base_url="http://127.0.0.1:1234/v1")

    first = coder.plan_and_edit("change VALUE in m.py", repo)
    assert first["ok"] is False

    server.reply = _GOOD_REPLY  # the server recovers
    second = coder.plan_and_edit("change VALUE in m.py", repo)

    assert second["ok"] is True, "a past failure must not poison a later attempt"
    assert (repo / "m.py").read_text(encoding="utf-8").strip() == "VALUE = 2"
    assert server.posts == 2


# ---------------------------------------------------------------------------
# 3. Model choice is a name-hint heuristic, and only names served models.
# ---------------------------------------------------------------------------

class _SwappingServer:
    """Lists a resident model but kills the first POST, like an unloaded model.

    Measured 2026-12-03: a shared LM Studio swapped qwen3.5-9b-heretic for
    mist-8b mid-mission and answered ``{"error": "terminated"}`` with HTTP 400,
    then 500. The coder must re-resolve the server's resident model and retry
    once rather than fail every task.
    """

    def __init__(self):
        self.posts = 0
        self.gets = 0

    def __call__(self, request, *, total, what="the server", gap=None):
        method = request.get_method()
        url = request.full_url
        if method == "GET" and url.endswith("/models"):
            self.gets += 1
            return json.dumps({"data": [{"id": "mist-8b"}]}).encode()
        if method == "POST" and url.endswith("/chat/completions"):
            self.posts += 1
            if self.posts == 1:
                raise urllib.error.HTTPError(
                    url, 400, "Bad Request", {},
                    __import__("io").BytesIO(b'{"error":"terminated"}'))
            return json.dumps(
                {"choices": [{"message": {"role": "assistant",
                                          "content": _GOOD_REPLY}}]}
            ).encode()
        raise AssertionError(f"unexpected request {method} {url}")

def test_an_unloaded_model_is_re_resolved_and_retried_once(install_fake, repo):
    server = install_fake(_SwappingServer())
    coder = LocalCoder(base_url="http://127.0.0.1:1234/v1",
                       model="qwen3.5-9b-heretic")
    result = coder.plan_and_edit("change VALUE to 2", repo)
    assert result["ok"] is True, result["error"]
    assert server.posts == 2, "one failed call, one retry with the resident model"
    assert coder._active_model == "mist-8b"
    assert (repo / "m.py").read_text() == "VALUE = 2\n"


def test_a_missing_end_marker_between_blocks_is_recovered():
    """A block that runs into the next opener keeps its complete body.

    Measured 2026-12-03: the model omitted "=== END FILE ===" between two files
    and the whole answer was refused, discarding every complete block. A body
    that ends where the next file starts is exactly a missing-closer slip.
    """
    from jarvis.tools.local_coder import _parse_file_blocks, _OPEN_LINE_RE  # noqa: F401

    reply = ("=== FILE: a.py ===\nX = 1\n"
             "=== FILE: b.py ===\nY = 2\n=== END FILE ===")
    blocks, problem = _parse_file_blocks(reply)
    assert problem == ""
    assert blocks == [("a.py", "X = 1"), ("b.py", "Y = 2")]


def test_a_closer_that_names_another_file_is_still_refused():
    from jarvis.tools.local_coder import _parse_file_blocks

    reply = "=== FILE: a.py ===\nX = 1\n=== END FILE: b.py ==="
    blocks, problem = _parse_file_blocks(reply)
    assert problem, "a mismatched closer must not be silently accepted"


def test_an_out_of_scope_block_is_ignored_not_refused(install_fake, repo):
    """A task scoped to one file keeps that file's fix when the model adds another.

    Measured 2026-12-03: a task scoped to total.py was refused with "the model
    proposed 2 files, over the max_files cap of 1", throwing away the correct
    in-scope fix over a helpful out-of-scope extra. The extra block is ignored
    and the file it names is never written.
    """
    (repo / "other.py").write_text("VALUE = 1\n", encoding="utf-8")
    before_other = (repo / "other.py").read_bytes()
    reply = ("=== FILE: m.py ===\nVALUE = 2\n=== END FILE ===\n"
             "=== FILE: other.py ===\nVALUE = 9\n=== END FILE ===")
    install_fake(_FakeServer(reply=reply))
    coder = LocalCoder(base_url="http://127.0.0.1:1234/v1")
    result = coder.plan_and_edit("change VALUE to 2\n\nEdit ONLY these file(s): "
                                 "m.py. Do not change any other file.", repo,
                                 max_files=1)
    assert result["ok"] is True, result["error"]
    assert result["changed"] == ["m.py"]
    assert (repo / "m.py").read_text() == "VALUE = 2\n"
    assert (repo / "other.py").read_bytes() == before_other


def test_choose_model_prefers_a_code_hint_and_drops_embeddings():
    chosen = LocalCoder._choose_model(["mist-8b", "codestral-7b", "text-embedding-x"])
    assert chosen == "codestral-7b", "a code-hinted model must win over a general one"
    assert LocalCoder._choose_model(["text-embedding-x"]) is None
    # Stable: first-listed wins among equal tiers.
    assert LocalCoder._choose_model(["qwen-a", "mist-b"]) == "qwen-a"


# ---------------------------------------------------------------------------
# 4. A local-only coder never turns to a cloud endpoint.
# ---------------------------------------------------------------------------

def test_local_coder_default_bases_are_loopback_only():
    for base in DEFAULT_BASE_URLS:
        host = base.split("//", 1)[1].split("/", 1)[0].split(":", 1)[0]
        assert host in {"127.0.0.1", "localhost", "0.0.0.0", "::1"}, base


def test_overridden_base_is_the_only_one_probed(install_fake):
    # An explicit base_url collapses the candidate list to that one entry, so a
    # down endpoint is reported unreachable rather than swapped for a default
    # (or any other) endpoint — exactly one probe is made.
    server = install_fake(_FakeServer(models_error=ConnectionRefusedError("down")))
    coder = LocalCoder(base_url="http://127.0.0.1:9999/v1")

    ok, detail = coder.available()

    assert ok is False
    assert "no OpenAI-compatible coding server answered" in detail
    assert "127.0.0.1:9999" in detail
    assert server.posts == 0 and server.gets == 1, "exactly one base was probed"


def test_local_coder_failure_does_not_fall_through_to_cli(monkeypatch, repo):
    """A local attempt that FAILS must not silently escalate to the CLI seam."""
    from jarvis.coding import agent_team

    class _FailingCoder:
        def available(self):
            return True, "127.0.0.1:1234/v1 reachable; selected mist-8b"

        def plan_and_edit(self, prompt, workdir, *, max_files=3, timeout=120.0):
            return {"ok": False, "changed": [], "diff": "",
                    "error": "the model's answer contained neither block nor diff",
                    "model": "mist-8b"}

    monkeypatch.setattr(lc, "LocalCoder", _FailingCoder)
    called = {"cli": False}

    def _boom():
        called["cli"] = True
        return None

    monkeypatch.setattr("jarvis.tools.coding_agent.agent_cli_path", _boom)

    outcome = asyncio.run(agent_team._default_worker({"goal": "x"}, str(repo), 5.0))

    assert outcome["ok"] is False
    assert called["cli"] is False, "a local failure must not become a CLI/cloud fallback"
    assert str(outcome.get("adapter", "")).startswith("local:")


def test_local_coder_unavailable_blocks_honestly_without_a_cloud_call(monkeypatch, repo):
    """When no local coder is available, the fallthrough is the local CLI seam —
    and when that is absent the task is BLOCKED, never sent to a provider."""
    from jarvis.coding import agent_team

    class _AbsentCoder:
        def available(self):
            return False, "no server"

    monkeypatch.setattr(lc, "LocalCoder", _AbsentCoder)
    monkeypatch.setattr("jarvis.tools.coding_agent.agent_cli_path", lambda: None)

    cloud = {"called": False}

    def _no_cloud(*a, **k):
        cloud["called"] = True
        raise AssertionError("no provider adapter may be built on this path")

    monkeypatch.setattr("jarvis.gateway.providers.select_provider", _no_cloud)

    outcome = asyncio.run(agent_team._default_worker({"goal": "x"}, str(repo), 5.0))

    assert outcome.get("blocked") is True
    assert cloud["called"] is False


# ---------------------------------------------------------------------------
# 5. The engineering loop is bounded and stops on a model error.
# ---------------------------------------------------------------------------

def test_engineering_loop_stops_on_model_error_after_one_model_call(tmp_path):
    from jarvis.tools.local_agent_loop import run_engineering_task

    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n")

    class _FailCoder:
        def __init__(self):
            self.calls = 0

        def plan_and_edit(self, task, workdir, *, max_files=3, timeout=120.0):
            self.calls += 1
            return {"ok": False, "changed": [], "diff": "", "error": "model said no"}

    coder = _FailCoder()
    result = run_engineering_task("do a thing", root, max_iterations=5, coder=coder,
                                  runner=lambda argv, wd, t: (0, "passed"))

    assert result["ok"] is False
    assert result["stopped_because"] == "model error"
    assert coder.calls == 1, "a model error stops the loop; it is not retried in place"


def test_engineering_loop_model_turn_is_clamped_to_its_cap(tmp_path):
    from jarvis.tools import local_agent_loop as loop

    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n")
    seen = {}

    class _Coder:
        def plan_and_edit(self, task, workdir, *, max_files=3, timeout=120.0):
            seen["timeout"] = timeout
            return {"ok": True, "changed": [], "diff": "", "error": ""}

    loop.run_engineering_task("t", root, max_iterations=1, max_seconds=10_000,
                              coder=_Coder(), runner=lambda a, w, t: (0, "ok"))

    assert 0 < seen["timeout"] <= loop.MAX_MODEL_SECONDS


# ---------------------------------------------------------------------------
# 6. The router: at most one retry, only on a model-NAME refusal, never timeout.
# ---------------------------------------------------------------------------

def test_router_retries_only_on_a_model_name_refusal():
    from jarvis.gateway.providers import ProviderReply
    from jarvis.gateway.router import ModelChoice, ModelRouter

    router = ModelRouter(settings=SimpleNamespace(llm_model="configured-model"))
    choice = ModelChoice(role="coding", model="role-model", provider="9router", reason="")

    def _reply(category):
        return ProviderReply(False, "9router", "role-model", error="x",
                             notes={"category": category})

    assert router._fallback_model(choice, _reply("timeout")) == ""
    assert router._fallback_model(choice, _reply("rate_limited")) == ""
    assert router._fallback_model(choice, _reply("server_error")) == ""
    assert router._fallback_model(choice, _reply("model_not_found")) == "configured-model"
    # Already on the configured model -> no further retry.
    same = ModelChoice(role="coding", model="configured-model", provider="9router", reason="")
    assert router._fallback_model(same, _reply("model_not_found")) == ""


def test_provider_post_makes_exactly_one_attempt_on_timeout(monkeypatch):
    import jarvis.gateway.providers as pv
    from jarvis.gateway.providers import OpenAICompatibleProvider

    reset_route_health()
    settings = SimpleNamespace(llm_base_url="http://127.0.0.1:1234/v1",
                               llm_api_key="k", llm_model="m")
    provider = OpenAICompatibleProvider(settings)
    calls = {"n": 0}

    def _read(request, *, total, what="", gap=None):
        calls["n"] += 1
        raise pv.DeadlineExceeded(float(total), what)

    monkeypatch.setattr(pv, "http_read", _read)

    reply = provider._post(f"{provider.base_url}/chat/completions",
                           {"model": "m", "messages": []}, timeout=5.0, model="m")

    assert calls["n"] == 1, "a completion must be attempted exactly once on timeout"
    assert reply.ok is False and reply.notes.get("category") == "timeout"
    reset_route_health()


def test_json_mode_retry_happens_only_for_response_format(monkeypatch):
    from jarvis.gateway.providers import OpenAICompatibleProvider, ProviderReply

    settings = SimpleNamespace(llm_base_url="http://127.0.0.1:1234/v1",
                               llm_api_key="k", llm_model="m")
    provider = OpenAICompatibleProvider(settings)
    seen = []

    def _post(url, payload, *, timeout, model, source="chat"):
        seen.append(dict(payload))
        if len(seen) == 1:
            return ProviderReply(False, provider.name, model,
                                 error="provider returned 400: 'response_format.type' "
                                       "must be 'json_schema' or 'text'")
        return ProviderReply(True, provider.name, model, text='{"path": "m.py"}')

    monkeypatch.setattr(provider, "_post", _post)

    reply = asyncio.run(provider.chat("s", "u", model="m", json_mode=True))

    assert reply.ok is True
    assert len(seen) == 2
    assert "response_format" in seen[0]
    assert "response_format" not in seen[1], "the retry drops the rejected parameter only"


# ---------------------------------------------------------------------------
# 7. Error categories the route ledger relies on.
# ---------------------------------------------------------------------------

def test_error_categories_are_stable():
    from jarvis.gateway.providers import _error_category

    assert _error_category(404) == "model_not_found"
    assert _error_category(410) == "upstream_gone"
    assert _error_category(429) == "rate_limited"
    assert _error_category(401) == "auth_failed"
    assert _error_category(500) == "server_error"


# ---------------------------------------------------------------------------
# Live provider: discovery only. Skips cleanly when nothing is listening.
# ---------------------------------------------------------------------------

def _provider_models(timeout=2.0):
    try:
        with urllib.request.urlopen("http://127.0.0.1:1234/v1/models",
                                    timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    rows = data.get("data") if isinstance(data, dict) else None
    return [r.get("id") for r in rows if isinstance(r, dict) and r.get("id")] or None


def test_live_discovery_if_a_provider_is_listening():
    """Discovery against the real server's /models output — no inference."""
    names = _provider_models()
    if not names:
        pytest.skip("no local LM Studio/OpenAI-compatible server on 127.0.0.1:1234")

    coder = LocalCoder(base_url="http://127.0.0.1:1234/v1")
    ok, detail = coder.available()
    assert ok is True
    chosen = LocalCoder._choose_model(names)
    assert chosen and "embed" not in chosen.lower()
    assert chosen == coder._active_model
    assert "discovered" in detail
    assert any(chosen == n for n in names), "only a model the server lists may be chosen"


def test_live_timeout_and_structured_output_behaviour_is_not_measured_here():
    pytest.skip(
        "needs a live model completion and a multi-minute budget; prior observations "
        "(qwen3.8-27b-mlx >120s, qwen3.8-9b-distill engine-startup failure, mist-8b "
        "fast but malformed structured output) are recorded in the P8 audit report, "
        "not asserted by this deterministic suite")
