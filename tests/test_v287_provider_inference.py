"""The inference *pipeline* proven end-to-end against a local compatible endpoint.

Live model inference is blocked on this machine: there is no provider key, and a
test that read the developer's Keychain would be both insecure and
non-reproducible. What *can* be proven without any credential is the wiring --
provider selection -> HTTP request -> response parsing -> a coding proposal ->
a server-owned stored proposal -> a reviewed apply -> the repository's own tests
going green.

This module stands up :mod:`scripts.v287_stub_provider` on loopback and drives
the **real** code paths against it:

* ``OpenAICompatibleProvider`` / ``Chat2APIProvider`` (``jarvis/gateway/providers.py``)
* ``propose_code_fix`` and ``apply_code_fix`` (``jarvis/coding/provider_agent.py``)
* ``jarvis.coding.proposals`` (the server-owned proposal store) + ``changes.apply``
* the HTTP routes ``/propose-fix`` -> ``/decision`` -> ``/apply-fix``

What this proves, and what it does **not**:

* TRUE: the inference pipeline works with a local OpenAI-compatible endpoint --
  the exact wire shape the adapters send is accepted unmodified, the reply is
  parsed, the fix becomes a diff, a proposal row, and an applied change, and the
  repository's failing test passes afterwards.
* NOT CLAIMED: that a real model reasoned about the fix. The stub computes the
  answer from the request deterministically. Real-model inference still needs the
  user's own provider key.

The stub records every request, so the assertions are about the bytes that
actually crossed the socket (model, ``stream``, ``response_format``, auth
header), not about a mock.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.v287_stub_provider import BUGGY, FIXED, StubProviderServer

STUB_MODEL = "vantage-stub-coder"


# ---------------------------------------------------------------------------
# A disposable repository with a genuinely failing test
# ---------------------------------------------------------------------------
def _make_repo(parent: Path) -> Path:
    """``calc.py`` subtracts; ``test_calc.py`` asserts it adds. It really fails."""
    root = parent / "demo"
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(
        "def add(a, b):\n    return a - b\n", encoding="utf-8"
    )
    (root / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    # Anchor pytest's rootdir at the repo so ``from calc import add`` resolves.
    (root / "conftest.py").write_text("", encoding="utf-8")
    return root


def _run_repo_tests(repo: Path) -> subprocess.CompletedProcess:
    """Run the disposable repo's own tests in a subprocess.

    The repo is tiny and independent of ``jarvis``; this is the honest end
    state -- the code the pipeline produced must make *the repository's* test
    pass, not a test we wrote to agree with it.
    """
    return subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.fixture()
def repo(tmp_area: Path) -> Path:
    return _make_repo(tmp_area)


@pytest.fixture()
def stub():
    with StubProviderServer() as server:
        yield server


def _settings_for(base_url: str, *, provider: str = "openai_compatible",
                  model: str = STUB_MODEL, key: str = "dummy-key-not-a-secret"):
    """A real ``Settings`` pointed at the stub, the way a user configures it."""
    from jarvis.config import Settings

    return Settings(
        ai_provider=provider,
        llm_base_url=base_url,
        llm_api_key=key,
        llm_model=model,
    )


async def _open(ctx, repo: Path) -> str:
    from jarvis.tools.coding import open_workspace

    opened = await open_workspace(ctx, path=str(repo))
    assert opened.ok, opened.error
    return opened.output["workspace_id"]


# ---------------------------------------------------------------------------
# 1. The wire contract: what the app actually calls, and that it is accepted
# ---------------------------------------------------------------------------
def test_the_stub_advertises_models_the_discovery_reader_understands(stub) -> None:
    """``GET /v1/models`` in the shape ``discover_models`` parses."""
    from jarvis.gateway.providers import discover_models

    found = discover_models(stub.base_url)
    assert found["ok"], found["error"]
    ids = {m["id"] for m in found["models"]}
    assert STUB_MODEL in ids


def test_openai_compatible_requires_a_key_off_this_machine(stub) -> None:
    """A *remote* ``openai_compatible`` endpoint without a key is not configured.

    This is the honest constraint that forces the dummy key for remote calls. A
    loopback endpoint is the deliberate exception: it authenticates nobody, and
    demanding a credential for it left a running LM Studio unconfigurable on a
    fresh install (measured 2026-12-04 -- the offline planner silently answered
    until a fake key was typed). Both halves are pinned here so neither drifts.
    """
    from jarvis.gateway.providers import OpenAICompatibleProvider

    remote = OpenAICompatibleProvider(_settings_for("https://models.example.com/v1", key=""))
    assert remote.configured() is False, "a remote endpoint must not be called bare"

    keyless_loopback = OpenAICompatibleProvider(_settings_for(stub.base_url, key=""))
    assert keyless_loopback.REQUIRES_KEY is True
    assert keyless_loopback.configured() is True, \
        "a loopback endpoint authenticates nobody; a key is not required to call it"

    keyed = OpenAICompatibleProvider(_settings_for(stub.base_url, key="dummy"))
    assert keyed.configured() is True

def test_a_keyless_loopback_provider_enables_the_router() -> None:
    """The first-run case: selecting a keyless loopback provider must not leave
    every sentence on the deterministic planner."""
    from jarvis.config import Settings
    from jarvis.gateway.providers import OpenAICompatibleProvider

    settings = Settings(ai_provider="openai_compatible",
                        llm_base_url="http://127.0.0.1:1234/v1",
                        llm_api_key="", llm_model="local-model")
    provider = OpenAICompatibleProvider(settings)
    assert provider.configured() is True


async def test_an_openai_compatible_chat_round_trips_through_the_real_adapter(stub) -> None:
    """One real completion: the adapter sends OpenAI's shape and parses the reply."""
    from jarvis.gateway.providers import OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(_settings_for(stub.base_url))
    reply = await provider.chat(
        "You are terse.", "Say hello.", model=STUB_MODEL, json_mode=True
    )

    assert reply.ok, reply.error
    assert reply.provider == "openai_compatible"
    assert reply.model == STUB_MODEL
    assert reply.text  # parsed out of choices[0].message.content

    sent = stub.last_chat()
    assert sent is not None
    body = sent["body"]
    # Exactly what OpenAIProvider._chat_request builds -- not a guess.
    assert body["model"] == STUB_MODEL
    assert body["stream"] is False
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][0] == {"role": "system", "content": "You are terse."}
    assert body["messages"][-1] == {"role": "user", "content": "Say hello."}
    # The dummy key rode in a Bearer header and nothing else leaked it.
    assert sent["headers"].get("Authorization") == "Bearer dummy-key-not-a-secret"


async def test_chat2api_is_keyless_and_completes_unmodified(stub) -> None:
    """A loopback connector (``REQUIRES_KEY = False``) needs no key at all.

    This is the credential-free path a real local gateway uses, so it proves the
    pipeline can run with *no secret anywhere*.
    """
    from jarvis.gateway.providers import Chat2APIProvider

    provider = Chat2APIProvider(_settings_for(stub.base_url, provider="chat2api", key=""))
    assert provider.configured() is True

    reply = await provider.chat("", "Reply with exactly: VANTAGE", model=STUB_MODEL)
    assert reply.ok, reply.error

    sent = stub.last_chat()
    assert sent is not None
    # A keyless connector must not send a blank ``Bearer `` -- that is a
    # malformed credential, and headers() omits it entirely.
    assert "Authorization" not in sent["headers"]


# ---------------------------------------------------------------------------
# 2. Selection -> adapter, the way a user configures a provider
# ---------------------------------------------------------------------------
def test_saved_selection_points_the_adapter_at_the_local_endpoint(stub, tmp_path, monkeypatch) -> None:
    """``save_selection`` then the startup overlay -> the adapter calls the stub.

    This drives the same persistence + overlay path a person's AI Settings save
    goes through, rather than injecting settings directly.
    """
    from jarvis.config import Settings, _overlay_ai_selection
    from jarvis.gateway.providers import select_provider
    from jarvis.gateway.selection import save_selection

    # Settings() reads these straight from the environment, which a prior test in
    # a full run (or a developer's real llm.env) can have populated. This test is
    # about the *saved selection carrying no key*, so the ambient key must be gone
    # or the assertion below tests the environment instead of the save path.
    for var in ("JARVIS_LLM_API_KEY", "JARVIS_AI_PROVIDER", "JARVIS_LLM_MODEL",
                "JARVIS_LLM_BASE_URL"):
        monkeypatch.delenv(var, raising=False)

    home = tmp_path / "saved-home"
    save_selection(home, provider="openai_compatible", model=STUB_MODEL,
                   base_url=stub.base_url)

    settings = Settings(home=home)
    _overlay_ai_selection(settings)  # what get_settings() does at startup

    assert settings.ai_provider == "openai_compatible"
    assert settings.llm_base_url == stub.base_url
    assert settings.llm_model == STUB_MODEL

    provider = select_provider(settings)
    assert provider.base_url == stub.base_url
    # The selection carried a base URL but no key. The endpoint is loopback, so the
    # adapter is still usable -- a local server authenticates nobody, and demanding
    # a credential there made a working LM Studio read as unconfigured.
    assert provider.configured() is True


# ---------------------------------------------------------------------------
# 3. The real coding tool against a real failing repository
# ---------------------------------------------------------------------------
async def test_propose_code_fix_returns_the_stub_fix_as_a_diff(repo, stub) -> None:
    """``propose_code_fix`` sends the file, parses the JSON reply, returns a diff.

    The stub can only answer correctly because the adapter transmitted the file
    -- ``derive_fix`` reads the ``### calc.py`` section out of the request.
    """
    from jarvis.coding.provider_agent import propose_code_fix
    from jarvis.tools.base import ToolContext

    baseline = _run_repo_tests(repo)
    assert baseline.returncode != 0, "the planted bug must actually fail the repo's test"

    ctx = ToolContext(settings=_settings_for(stub.base_url))
    workspace_id = await _open(ctx, repo)

    result = await propose_code_fix(
        ctx, workspace_id=workspace_id, goal="fix the failing test", paths="calc.py"
    )

    assert result.ok, result.error
    assert result.output["diff"]
    change = result.output["change"]
    assert change["path"] == "calc.py"
    assert change["old"] == BUGGY
    assert change["new"] == FIXED
    assert FIXED in result.output["diff"]

    # The tool writes nothing.
    assert (repo / "calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a - b\n"
    # And it really did ask the stub, in JSON mode, with the file in the prompt.
    sent = stub.last_chat()
    assert sent is not None
    assert sent["body"]["response_format"] == {"type": "json_object"}
    assert any("return a - b" in (m.get("content") or "") for m in sent["body"]["messages"])


def test_an_answer_that_is_not_the_requested_json_is_a_refusal() -> None:
    """A model reply that is not the requested JSON never becomes a change.

    The pipeline's last line of defence against a chatty model: ``parse_model_change``
    returns ``None`` (never a guessed change) and the tool turns that into an honest
    failure. This is the unit the tool relies on, tested directly.
    """
    from jarvis.coding.provider_agent import parse_model_change

    assert parse_model_change("Sure! Here is the fix.") is None
    assert parse_model_change("") is None
    assert parse_model_change('{"old": "x", "new": "y"}') is None  # missing path
    # The fenced shape a model sometimes still emits despite the rules is unwrapped.
    assert parse_model_change('```json\n{"path": "a.py", "old": "x", "new": "y"}\n```')


# ---------------------------------------------------------------------------
# 4a. The full secure lifecycle via the store + changes.apply
# ---------------------------------------------------------------------------
async def test_full_lifecycle_store_review_apply_and_the_repo_turns_green(
    repo, stub, monkeypatch
) -> None:
    """proposal -> approve -> apply, with the real file hash, ending in a green test."""
    from jarvis.coding import proposals as store
    from jarvis.coding.changes import apply as apply_change, propose as propose_change
    from jarvis.coding.provider_agent import propose_code_fix
    from jarvis.coding.workspace import get_workspace_registry
    from jarvis.db import database as db_module
    from jarvis.tools.base import ToolContext

    # An isolated proposal database, so this test's rows never leak into another.
    db = db_module.Database(repo.parent / "proposals.db")
    monkeypatch.setattr(db_module, "_DB", db)
    monkeypatch.setattr(db_module, "get_db", lambda: db)
    monkeypatch.setattr(store, "get_db", lambda: db)

    ctx = ToolContext(settings=_settings_for(stub.base_url))
    workspace_id = await _open(ctx, repo)

    proposed = await propose_code_fix(
        ctx, workspace_id=workspace_id, goal="fix the failing test", paths="calc.py"
    )
    assert proposed.ok, proposed.error
    change = proposed.output["change"]

    # The owner of the workspace knows the file hash; the store is told it so
    # apply can refuse if the file moves under review.
    target_text = (repo / "calc.py").read_text(encoding="utf-8")
    proposal = store.create(
        workspace_id=workspace_id,
        target_path=change["path"],
        old=change["old"],
        new=change["new"],
        diff=proposed.output["diff"],
        expected_source_hash=store.source_hash(target_text),
    )
    assert proposal.status == store.CREATED
    assert proposal.expected_source_hash == store.source_hash(target_text)

    # A fresh proposal is not applicable; approval names the digest it approved.
    approved = store.decide(proposal.proposal_id, approve=True, decided_by="reviewer")
    assert approved.status == store.APPROVED
    assert approved.approved_digest == proposal.proposal_digest

    # Apply the stored content (what the route does), then settle the row.
    workspace = get_workspace_registry().resolve(workspace_id)
    applied_change = propose_change(workspace, proposal.target_path,
                                    proposal.old_text, proposal.new_text)
    assert applied_change.applies, applied_change.reason
    outcome = apply_change(workspace, applied_change)
    assert outcome["ok"], outcome
    assert outcome["backup"]
    store.mark_applied(proposal.proposal_id,
                       result_hash=store.source_hash(
                           (repo / "calc.py").read_text(encoding="utf-8")),
                       backup=str(outcome["backup"]))

    assert store.get(proposal.proposal_id).status == store.APPLIED
    assert FIXED in (repo / "calc.py").read_text(encoding="utf-8")

    # The repository's own test now passes.
    after = _run_repo_tests(repo)
    assert after.returncode == 0, after.stdout + after.stderr


# ---------------------------------------------------------------------------
# 4b. The full secure lifecycle over the real HTTP routes
# ---------------------------------------------------------------------------
def _route_client():
    from fastapi.testclient import TestClient

    from jarvis.api.app import app
    from tests.conftest import TEST_TOKEN

    client = TestClient(app, base_url="http://127.0.0.1:8765")
    client.headers.update({"X-JARVIS-Token": TEST_TOKEN,
                           "Origin": "http://127.0.0.1:8765"})
    return client


def test_routes_propose_decide_apply_end_to_end(repo, stub, monkeypatch) -> None:
    """``/propose-fix`` -> ``/decision`` -> ``/apply-fix`` over HTTP, repo goes green."""
    import sys

    api = sys.modules["jarvis.api.app"]

    # Point the app's settings singleton at the keyless local connector, exactly
    # as a user would select it. chat2api needs no key, so no secret is invented.
    settings = api.get_settings()
    monkeypatch.setattr(settings, "ai_provider", "chat2api")
    monkeypatch.setattr(settings, "llm_base_url", stub.base_url)
    monkeypatch.setattr(settings, "llm_model", STUB_MODEL)

    # Open the workspace in this process -- the registry is process-wide, which
    # is the same registry the route resolves against.
    import asyncio

    from jarvis.tools.base import ToolContext
    from jarvis.tools.coding import open_workspace

    opened = asyncio.run(open_workspace(ToolContext(settings=settings), path=str(repo)))
    assert opened.ok, opened.error
    workspace_id = opened.output["workspace_id"]

    before = _run_repo_tests(repo)
    assert before.returncode != 0

    client = _route_client()

    # 1. Ask the model for a fix. The route persists the proposal server-side.
    proposed = client.post(
        f"/workspaces/{workspace_id}/propose-fix",
        json={"goal": "fix the failing test", "paths": "calc.py"},
    )
    assert proposed.status_code == 200, proposed.text
    payload = proposed.json()
    proposal_id = payload["proposal_id"]
    assert payload["proposal"]["old"] == BUGGY
    assert payload["proposal"]["new"] == FIXED
    assert payload["proposal"]["status"] == "awaiting_review"

    # 2. A reviewer approves on the server.
    decision = client.post(
        f"/workspaces/{workspace_id}/proposals/{proposal_id}/decision",
        json={"decision": "approve", "reviewer": "lead"},
    )
    assert decision.status_code == 200, decision.text
    assert decision.json()["proposal"]["status"] == "approved"

    # 3. Apply by proposal id only -- the patch comes from the stored row.
    applied = client.post(
        f"/workspaces/{workspace_id}/apply-fix",
        json={"proposal_id": proposal_id},
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["ok"] is True
    assert FIXED in (repo / "calc.py").read_text(encoding="utf-8")

    # The apply route now reports what it verified, instead of only where it
    # wrote. Before this, an applied fix was never checked against the tests it
    # was proposed to fix, so "applied" described the write and not the result.
    #
    # It must report truthfully even when it cannot check. This environment has
    # no runner on the command allowlist, so the honest answer is
    # `not_allowlisted` with that reason -- and inventing `passed` here would be
    # the exact failure this field exists to prevent.
    verification = applied.json().get("verification")
    assert verification is not None, "apply returned no verification at all"
    assert verification["outcome"] in ("passed", "failed", "not_allowlisted",
                                       "not_run"), verification
    if verification["outcome"] != "passed":
        assert verification["detail"], (
            "a verification that did not pass must say why, or it is "
            f"indistinguishable from one that did: {verification}")

    after = _run_repo_tests(repo)
    assert after.returncode == 0, after.stdout + after.stderr


def test_routes_refuse_apply_without_a_review(repo, stub, monkeypatch) -> None:
    """The authority model: a proposal nobody approved cannot be applied."""
    import asyncio
    import sys

    api = sys.modules["jarvis.api.app"]

    settings = api.get_settings()
    monkeypatch.setattr(settings, "ai_provider", "chat2api")
    monkeypatch.setattr(settings, "llm_base_url", stub.base_url)
    monkeypatch.setattr(settings, "llm_model", STUB_MODEL)

    from jarvis.tools.base import ToolContext
    from jarvis.tools.coding import open_workspace

    opened = asyncio.run(open_workspace(ToolContext(settings=settings), path=str(repo)))
    assert opened.ok, opened.error
    workspace_id = opened.output["workspace_id"]

    client = _route_client()
    proposed = client.post(
        f"/workspaces/{workspace_id}/propose-fix",
        json={"goal": "fix the failing test", "paths": "calc.py"},
    )
    assert proposed.status_code == 200, proposed.text
    proposal_id = proposed.json()["proposal_id"]

    # No decision was recorded: apply must refuse, and the file is untouched.
    applied = client.post(
        f"/workspaces/{workspace_id}/apply-fix", json={"proposal_id": proposal_id}
    )
    assert applied.status_code == 409, applied.text
    assert (repo / "calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a - b\n"