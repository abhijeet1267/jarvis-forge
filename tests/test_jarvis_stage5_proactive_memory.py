"""Stage 5 verification: 9 typed memory scopes with TTL, OS-telemetry memory
reconciliation, origin="proactive" policy boundary, and /memory/reconcile route.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from jarvis.api.app import app
from jarvis.core.models import (
    DEFAULT_SCOPE_TTL_SECONDS,
    MemoryScope,
    PlannedAction,
    PolicyDecision,
    default_expiry_for_scope,
    utcnow,
)
from jarvis.core.orchestrator import JarvisCore
from jarvis.memory.reconcile import MemoryReconciler
from jarvis.memory.store import (
    MemoryStore,
    SOURCE_OBSERVED_TOOL_RESULT,
    STATUS_SUPERSEDED,
)
from jarvis.security.auth import TOKEN_HEADER, get_token_store


def test_nine_typed_memory_scopes_and_default_ttls():
    scopes = {s.value for s in MemoryScope}
    assert len(scopes) == 9
    assert {
        "temporary", "session", "project", "long_term", "private",
        "episodic", "procedural", "mission", "telemetry",
    } == scopes
    assert set(DEFAULT_SCOPE_TTL_SECONDS.keys()) == set(MemoryScope)
    now = utcnow()
    assert default_expiry_for_scope(MemoryScope.TEMPORARY, now=now) == now + timedelta(seconds=3600)
    assert default_expiry_for_scope(MemoryScope.TELEMETRY, now=now) == now + timedelta(seconds=6 * 3600)
    assert default_expiry_for_scope(MemoryScope.MISSION, now=now) == now + timedelta(days=90)
    assert default_expiry_for_scope(MemoryScope.LONG_TERM, now=now) is None
    assert default_expiry_for_scope(MemoryScope.PROCEDURAL, now=now) is None


def test_memory_store_default_ttl_expiry_filter_and_prune():
    store = MemoryStore()

    telem = store.remember(
        "GPU headroom observed nominal",
        scope=MemoryScope.TELEMETRY,
        apply_default_ttl=True,
        index=False,
    )
    assert telem.expires_at is not None

    past = utcnow() - timedelta(minutes=5)
    expired = store.remember(
        "ephemeral quantumflux scratchpad",
        scope=MemoryScope.TEMPORARY,
        expires_at=past,
        index=False,
    )
    pinned_expired = store.remember(
        "pinned quantumflux anchor",
        scope=MemoryScope.TEMPORARY,
        expires_at=past,
        pinned=True,
        index=False,
    )

    hits = store.search("quantumflux", limit=10)
    hit_ids = {h.id for h in hits}
    assert expired.id not in hit_ids
    assert pinned_expired.id in hit_ids

    pruned = store.prune_expired()
    assert pruned == 1
    assert store.get(expired.id, include_inactive=True) is None
    assert store.get(pinned_expired.id, include_inactive=True) is not None


def test_os_telemetry_memory_reconciler_supersedes_stale_file_and_branch(tmp_path):
    store = MemoryStore()

    existing_file = tmp_path / "still_here.txt"
    existing_file.write_text("ok", encoding="utf-8")
    missing_file = tmp_path / "deleted_report.pdf"

    mem_ok = store.remember(
        f"Mission created {existing_file} for review.",
        scope=MemoryScope.MISSION,
        index=False,
    )
    mem_stale_file = store.remember(
        f"Mission generated {missing_file} for export.",
        scope=MemoryScope.MISSION,
        index=False,
    )
    mem_stale_branch = store.remember(
        "Working on branch feature/old-hud in Vantage.",
        scope=MemoryScope.PROJECT,
        index=False,
    )

    reconciler = MemoryReconciler(
        store=store,
        probe_file=lambda p: Path(p).exists(),
        probe_git_branch=lambda _repo: "main",
    )
    report = reconciler.reconcile(repo_path=str(tmp_path), apply=True, prune_expired=False)

    assert report.checked == 3
    assert len(report.contradictions) == 2
    assert report.superseded_count == 2
    kinds = {c.claim_kind for c in report.contradictions}
    assert kinds == {"file_exists", "git_branch"}

    # Intact file memory stays active
    assert store.get(mem_ok.id) is not None
    # Contradicted memories are superseded, preserving transparency provenance
    assert store.get(mem_stale_file.id) is None
    old_file_row = store.get(mem_stale_file.id, include_inactive=True)
    assert old_file_row is not None and old_file_row.status == STATUS_SUPERSEDED
    prov = store.transparency(mem_stale_file.id)
    assert prov["superseded_by"] is not None
    assert prov["superseded_by"]["source_type"] == SOURCE_OBSERVED_TOOL_RESULT

    assert store.get(mem_stale_branch.id) is None


def test_proactive_policy_boundary_enforces_confirm_and_blocks_destructive(tmp_path):
    core = JarvisCore()

    # 1. READ tool still executes under origin="proactive"
    read_res = core.policy.evaluate(
        PlannedAction(tool="get_time", params={}, device="laptop_main"),
        origin="proactive",
    )
    assert read_res.decision is PolicyDecision.EXECUTE

    # 2. LOW / EXTERNAL reversible tool NEVER auto-executes under proactive,
    #    even when the user previously granted a standing permission!
    core.policy.grant("open_app", device="laptop_main")
    user_res = core.policy.evaluate(
        PlannedAction(tool="open_app", params={"app": "Calculator"}, device="laptop_main"),
        origin="user",
    )
    assert user_res.decision is PolicyDecision.EXECUTE

    proactive_low = core.policy.evaluate(
        PlannedAction(tool="open_app", params={"app": "Calculator"}, device="laptop_main"),
        origin="proactive",
    )
    assert proactive_low.decision is PolicyDecision.CONFIRM
    assert proactive_low.confirmation_id
    assert "proactive" in proactive_low.reason.lower()

    # 3. DESTRUCTIVE tool is hard BLOCKED under origin="proactive"
    target = str(tmp_path / "important.txt")
    proactive_dest = core.policy.evaluate(
        PlannedAction(tool="delete_file", params={"path": target}, device="laptop_main"),
        origin="proactive",
    )
    assert proactive_dest.decision is PolicyDecision.BLOCK
    assert "proactive" in proactive_dest.reason.lower()


def test_memory_reconcile_api_endpoint_dry_run():
    token = get_token_store().token()
    client = TestClient(app, base_url="http://localhost")
    # Foreign origin is blocked by SameOriginProtected
    blocked = client.post(
        "/memory/reconcile",
        json={"apply": False, "limit": 50},
        headers={TOKEN_HEADER: token, "Origin": "https://evil.example"},
    )
    assert blocked.status_code == 403

    # Same-origin authenticated request succeeds
    resp = client.post(
        "/memory/reconcile",
        json={"apply": False, "limit": 50},
        headers={TOKEN_HEADER: token, "Sec-Fetch-Site": "same-origin"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["report"]["applied"] is False
    assert "contradiction_count" in body["report"]
