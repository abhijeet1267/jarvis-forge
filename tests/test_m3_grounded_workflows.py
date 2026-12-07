"""Milestone M3 tests: Grounded Multimodal Screen & Browser Workflows."""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi.testclient import TestClient

from jarvis.api.app import app
from jarvis.desktop.grounded_workflow import (
    GroundedElement,
    GroundedObservation,
    GroundedWorkflowRunner,
    WorkflowStep,
    build_observation,
    ground_target,
)
from jarvis.security.auth import TOKEN_HEADER, get_token_store


def _sample_hybrid_observation(*, submitted: bool = False) -> GroundedObservation:
    ax_tree = [
        {
            "role": "AXWindow",
            "title": "Vantage Approval",
            "window_id": 42,
            "children": [
                {
                    "role": "AXButton",
                    "title": "Approve",
                    "frame": {"x": 400, "y": 160, "w": 80, "h": 40},
                    "enabled": not submitted,
                },
                {
                    "role": "AXButton",
                    "title": "Cancel",
                    "frame": {"x": 500, "y": 160, "w": 80, "h": 40},
                    "enabled": True,
                },
                {
                    "role": "AXStaticText",
                    "title": "Action approved and executed" if submitted else "Pending approval",
                    "frame": {"x": 100, "y": 80, "w": 300, "h": 30},
                },
            ],
        }
    ]
    ocr_boxes = [
        {"text": "Approve", "bbox": [402, 162, 76, 36]},
    ]
    dom_elements = [
        {
            "role": "textbox",
            "aria_label": "Search repositories",
            "selector": "#repo-search",
            "bbox": [120, 40, 260, 32],
        },
        {
            "role": "button",
            "text": "Submit PR",
            "selector": "button.submit-pr",
            "bbox": [400, 300, 110, 36],
        },
    ]
    return build_observation(
        application="Safari",
        window_id=42,
        url="https://github.com/org/repo/pull/9" if submitted else "https://github.com/org/repo/compare",
        title="Pull Request #9" if submitted else "Compare changes",
        ax_tree=ax_tree,
        dom_elements=dom_elements,
        ocr_boxes=ocr_boxes,
    )


def test_ground_target_prefers_semantic_handle_over_ocr_duplicate():
    obs = _sample_hybrid_observation()
    assert obs.surface == "hybrid"
    match = ground_target(obs, "Approve button")
    assert match.status == "grounded"
    assert match.target is not None
    # Accessibility element must win over duplicate OCR box without false ambiguity.
    assert match.target.source == "accessibility"
    assert match.target.window_id == 42
    assert match.target.center == (440.0, 180.0)


def test_ground_target_refuses_ambiguous_ties_and_missing_elements():
    obs = build_observation(
        application="Notes",
        window_id=7,
        ax_tree=[
            {"role": "AXButton", "title": "Delete draft", "frame": {"x": 10, "y": 10, "w": 80, "h": 30}},
            {"role": "AXButton", "title": "Delete draft", "frame": {"x": 10, "y": 60, "w": 80, "h": 30}},
        ],
    )
    amb = ground_target(obs, "Delete draft")
    assert amb.status == "ambiguous"
    assert amb.target is None
    assert len(amb.candidates) == 2

    missing = ground_target(obs, "Launch rocket button")
    assert missing.status == "not_found"
    assert missing.target is None


def test_grounded_workflow_runner_verifies_state_change_and_detects_no_op():
    state = {"submitted": False, "actions": []}

    def observer() -> GroundedObservation:
        return _sample_hybrid_observation(submitted=state["submitted"])

    def actor(action: str, target: GroundedElement, text: str) -> Dict[str, Any]:
        state["actions"].append((action, target.source, target.label, target.window_id, text))
        if action == "click" and target.label == "Approve":
            state["submitted"] = True
        return {"ok": True}

    runner = GroundedWorkflowRunner(observer=observer, actor=actor)

    # 1. Dry-run never mutates state.
    dry = runner.run(
        [
            WorkflowStep(action="observe"),
            WorkflowStep(action="click", target="Approve button", expect_text="Action approved"),
        ],
        dry_run=True,
    )
    assert dry["ok"] is True
    assert state["submitted"] is False
    assert state["actions"] == []
    assert dry["receipts"][1]["status"] == "dry_run"

    # 2. Live execution verifies post-condition text + URL + state_hash delta.
    res = runner.run(
        [
            WorkflowStep(action="observe"),
            WorkflowStep(
                action="click",
                target="Approve button",
                expect_text="Action approved",
                expect_url_contains="/pull/9",
            ),
        ],
        dry_run=False,
    )
    assert res["ok"] is True
    assert state["submitted"] is True
    step_rcpt = res["receipts"][1]
    assert step_rcpt["status"] == "verified"
    assert step_rcpt["verified"] is True
    assert step_rcpt["before_hash"] != step_rcpt["after_hash"]

    # 3. No-op action (screen does not change) MUST be reported unverified, never verified.
    noop_runner = GroundedWorkflowRunner(
        observer=lambda: _sample_hybrid_observation(submitted=False),
        actor=lambda a, t, txt: {"ok": True},
    )
    noop = noop_runner.run([WorkflowStep(action="click", target="Cancel button", expect_state_changed=True)])
    assert noop["ok"] is False
    assert noop["receipts"][0]["status"] == "unverified"
    assert noop["receipts"][0]["verified"] is False


def test_grounded_workflow_respects_control_tower_and_policy_gates():
    called: List[str] = []

    def blocked_admit(_action: str) -> None:
        raise RuntimeError("Human takeover active")

    runner = GroundedWorkflowRunner(
        observer=lambda: _sample_hybrid_observation(submitted=False),
        actor=lambda a, t, txt: (called.append(a) or {"ok": True}),
        admit_fn=blocked_admit,
    )
    res = runner.run([WorkflowStep(action="click", target="Approve button")])
    assert res["ok"] is False
    assert res["receipts"][0]["status"] == "blocked"
    assert "Human takeover" in res["receipts"][0]["detail"]
    assert called == []

    # Policy refusal also prevents execution.
    policy_runner = GroundedWorkflowRunner(
        observer=lambda: _sample_hybrid_observation(submitted=False),
        actor=lambda a, t, txt: (called.append(a) or {"ok": True}),
        policy_fn=lambda step, target: (False, "Requires owner confirmation"),
    )
    res2 = policy_runner.run([WorkflowStep(action="click", target="Approve button")])
    assert res2["ok"] is False
    assert res2["receipts"][0]["status"] == "blocked"
    assert "confirmation" in res2["receipts"][0]["detail"]
    assert called == []


def test_desktop_grounded_api_routes():
    token = get_token_store().token()
    headers = {TOKEN_HEADER: token}
    client = TestClient(app, base_url="http://localhost")

    obs_payload = {
        "application": "Safari",
        "window_id": 42,
        "url": "https://example.com/checkout",
        "dom_elements": [
            {"role": "button", "text": "Place Order", "selector": "#place-order", "bbox": [300, 400, 120, 40]},
            {"role": "textbox", "aria_label": "Promo code", "selector": "#promo", "bbox": [300, 340, 160, 32]},
        ],
    }

    r_obs = client.post("/desktop/grounded/observe", json=obs_payload, headers=headers)
    assert r_obs.status_code == 200
    obs_data = r_obs.json()
    assert obs_data["element_count"] == 2
    assert len(obs_data["state_hash"]) == 24

    r_res = client.post(
        "/desktop/grounded/resolve",
        json={**obs_payload, "query": "Place Order button"},
        headers=headers,
    )
    assert r_res.status_code == 200
    res_data = r_res.json()
    assert res_data["status"] == "grounded"
    assert res_data["target"]["selector"] == "#place-order"

    r_wf = client.post(
        "/desktop/grounded/workflow",
        json={
            **obs_payload,
            "dry_run": True,
            "steps": [
                {"action": "observe"},
                {"action": "click", "target": "Place Order button"},
            ],
        },
        headers=headers,
    )
    assert r_wf.status_code == 200
    wf_data = r_wf.json()
    assert wf_data["ok"] is True
    assert wf_data["dry_run"] is True
    assert wf_data["receipts"][1]["status"] == "dry_run"
    assert wf_data.get("workflow_hash")


def test_desktop_grounded_workflow_live_approval_gate(monkeypatch):
    """Live grounded workflow requires single-use approval bound to exact workflow_hash."""
    from jarvis.desktop import executor

    token = get_token_store().token()
    headers = {TOKEN_HEADER: token}
    client = TestClient(app, base_url="http://localhost")

    clicks: List[tuple] = []
    monkeypatch.setattr(
        executor,
        "click",
        lambda x, y, **kw: (clicks.append((x, y, kw)) or {"ok": True, "status": "verified"}),
    )

    obs_payload = {
        "application": "Safari",
        "window_id": 42,
        "url": "https://example.com/checkout",
        "dom_elements": [
            {"role": "button", "text": "Place Order", "selector": "#place-order", "bbox": [300, 400, 120, 40]},
        ],
    }
    steps = [{"action": "click", "target": "Place Order button", "expect_state_changed": False}]

    # 1. Live request without confirmation_id returns needs_confirmation and posts ZERO clicks.
    r1 = client.post(
        "/desktop/grounded/workflow",
        json={**obs_payload, "dry_run": False, "steps": steps},
        headers=headers,
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["ok"] is False
    assert d1["needs_confirmation"] is True
    cid = d1["confirmation_id"]
    assert cid.startswith("GW-")
    assert clicks == []

    # 2. Providing confirmation_id without approve=True is refused (403).
    r2 = client.post(
        "/desktop/grounded/workflow",
        json={**obs_payload, "dry_run": False, "steps": steps, "confirmation_id": cid},
        headers=headers,
    )
    assert r2.status_code == 403
    assert clicks == []

    # 3. Tampering with steps after approval request is refused (409).
    tampered = [{"action": "click", "target": "Different button", "expect_state_changed": False}]
    r3 = client.post(
        "/desktop/grounded/workflow",
        json={**obs_payload, "dry_run": False, "steps": tampered, "confirmation_id": cid, "approve": True},
        headers=headers,
    )
    assert r3.status_code == 409
    assert clicks == []

    # 4. Valid confirmation_id + approve=True executes live once.
    r4 = client.post(
        "/desktop/grounded/workflow",
        json={**obs_payload, "dry_run": False, "steps": steps, "confirmation_id": cid, "approve": True},
        headers=headers,
    )
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["ok"] is True
    assert d4["dry_run"] is False
    assert len(clicks) == 1

    # 5. Replaying the spent confirmation_id is refused (410) and posts ZERO extra clicks.
    r5 = client.post(
        "/desktop/grounded/workflow",
        json={**obs_payload, "dry_run": False, "steps": steps, "confirmation_id": cid, "approve": True},
        headers=headers,
    )
    assert r5.status_code == 410
    assert len(clicks) == 1

    # 6. Explicit approve=False cancels cleanly and consumes the confirmation.
    r6_req = client.post(
        "/desktop/grounded/workflow",
        json={**obs_payload, "dry_run": False, "steps": steps},
        headers=headers,
    )
    cid2 = r6_req.json()["confirmation_id"]
    r6_cancel = client.post(
        "/desktop/grounded/workflow",
        json={**obs_payload, "dry_run": False, "steps": steps, "confirmation_id": cid2, "approve": False},
        headers=headers,
    )
    assert r6_cancel.status_code == 200
    assert r6_cancel.json()["status"] == "cancelled"
    assert len(clicks) == 1
    r6_replay = client.post(
        "/desktop/grounded/workflow",
        json={**obs_payload, "dry_run": False, "steps": steps, "confirmation_id": cid2, "approve": True},
        headers=headers,
    )
    assert r6_replay.status_code == 410
