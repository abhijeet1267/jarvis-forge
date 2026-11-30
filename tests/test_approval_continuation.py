"""The other half of the coding-task confirmation lifecycle.

Phase III made ``POST /coding/tasks`` *park* an EXTERNAL action: instead of
launching the coding agent it returns ``{needs_confirmation: true,
confirmation_id}``. This module asks the question that was never verified --
does approving that parked request actually resume the coding task, and does it
do so exactly once, only while live, and with the parameters the person saw?

Driven against the *real* app (``jarvis.api.app`` through ``TestClient``) with
the real permission engine, the real coding agent lookup and the real
``Agent.execute`` dispatch. Only the tool handler is swapped, for a spy, so the
test observes that the coding work is invoked without launching an actual
coding agent on the developer's machine. The swap is at the registry's handler
seam -- ``find_agent``, ``Agent.execute`` and the call into the handler with the
stored parameters all run for real.

What is proven here (all measured, see the probe this was distilled from):

1. ``/coding/tasks`` parks: a confirmation id, no ``core.tasks`` job, no handler
   call, and the target directory untouched.
2. Approving through ``POST /confirm/{id}`` **does resume the work**: the
   coding agent's handler is invoked, exactly once, with the goal and path that
   were parked -- so the loop has a working "run" half.
3. Replaying the approval does not execute twice.
4. An expired confirmation cannot be approved and nothing runs.
5. A body that tries to substitute parameters on the confirm call cannot swap
   them: the handler receives the stored parameters, not the attacker's.

The one thing it does NOT do, and must not pretend to: the approval records the
outcome as an ``ActionResult`` on the ``/confirm`` reply and in the audit log,
but it creates **no ``core.tasks`` job row** -- the tracked-job surface that
``/coding/tasks`` writes when it runs un-gated is absent from the approval path.
See ``test_the_loop_dead_ends_at_a_tracked_job`` below, marked ``xfail``.
"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def live_app():
    """The real app, a TestClient on 127.0.0.1, and the master token it accepts.

    The token is read from the *app's own* settings, never a hardcoded path: the
    suite runs against an isolated ``JARVIS_HOME`` (see ``tests/conftest.py``), so
    a token read from ``~/.jarvis-forge`` would be one the app does not accept.
    """
    api = importlib.import_module("jarvis.api.app")
    core = api.get_core()
    token = str(getattr(core.settings, "api_token", "") or "")
    if not token:
        pytest.skip("the app has no configured api token")
    client = TestClient(api.app, base_url="http://127.0.0.1")
    return api, core, client, {"X-JARVIS-Token": token}


@pytest.fixture()
def spy_coding_agent(live_app):
    """Replace the coding agent's handler with a spy; restore it afterwards.

    Everything between the confirmation and the handler -- ``find_agent``,
    ``Agent.execute``, the registry lookup, the call carrying the stored
    parameters -- is the production path. Only the final subprocess launch is
    replaced, so approving a confirmation cannot start a real coding agent here.
    """
    from jarvis.core.models import ActionResult, Verification

    _, core, _, _ = live_app
    previous = core.tools._handlers["run_coding_agent"]
    calls: list[dict] = []

    async def spy(ctx, **params):  # noqa: ANN001, ANN003 - matches ToolHandler
        calls.append(dict(params))
        return ActionResult(
            tool="run_coding_agent",
            ok=True,
            verified=True,
            verification=Verification.SUCCESS,
            output={
                "result": "spy completed the coding task",
                "workspace": str(params.get("path") or ""),
                "changed_files": [],
            },
            message="spy completed the coding task",
        )

    core.tools._handlers["run_coding_agent"] = spy
    try:
        yield calls
    finally:
        core.tools._handlers["run_coding_agent"] = previous


def _park(client, headers, goal, path):
    response = client.post("/coding/tasks",
                           json={"goal": goal, "path": str(path)},
                           headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("needs_confirmation") is True, (
        f"the coding route did not park for confirmation: {body}")
    confirmation_id = body.get("confirmation_id")
    assert confirmation_id, "a parked coding task was given no confirmation id"
    return confirmation_id


# ---------------------------------------------------------------------------
# 1-2: the park half. A goal in, a confirmation out -- and nothing else moved.
# ---------------------------------------------------------------------------

def test_parking_creates_no_job_runs_no_agent_and_touches_nothing(
        live_app, spy_coding_agent, tmp_path):
    _, core, client, headers = live_app
    (tmp_path / "keep.txt").write_text("original\n", encoding="utf-8")
    before = sorted(p.name for p in tmp_path.iterdir())

    goal = "make the failing test pass"
    confirmation_id = _park(client, headers, goal, tmp_path)

    # No tracked job for the goal yet.
    assert not [j for j in core.tasks.list(limit=200) if j.get("goal") == goal], (
        "a job row was created for a coding task that was only parked")
    # The agent's handler was never invoked.
    assert spy_coding_agent == [], "the coding agent ran before it was approved"
    # The target directory is untouched.
    assert sorted(p.name for p in tmp_path.iterdir()) == before

    # And the parked request is the real thing, carrying exactly what was asked.
    record = core.policy.get_confirmation(confirmation_id)
    assert record is not None and record["state"] == "pending"
    assert record["tool"] == "run_coding_agent"
    assert record["params"]["prompt"] == goal
    assert record["params"]["path"] == str(tmp_path)


# ---------------------------------------------------------------------------
# 3-4: the run half. Approving DOES resume the task -- once, with the exact
# parameters that were parked. (The result is not a tracked job; see the xfail
# at the bottom.)
# ---------------------------------------------------------------------------

def test_approving_resumes_the_coding_task_once_with_the_parked_parameters(
        live_app, spy_coding_agent, tmp_path):
    _, _, client, headers = live_app
    goal = "rename keep.txt to kept.txt"
    confirmation_id = _park(client, headers, goal, tmp_path)
    assert spy_coding_agent == [], "the agent ran before approval"

    response = client.post(f"/confirm/{confirmation_id}?approve=true", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()

    # The loop has a working run half: the coding agent was invoked, exactly once.
    assert len(spy_coding_agent) == 1, (
        "approving the confirmed coding task did not resume it -- the parked "
        f"work dead-ended. Handler calls: {len(spy_coding_agent)}")
    # ...with the parameters the person actually approved, not re-derived ones.
    assert spy_coding_agent[0]["prompt"] == goal
    assert spy_coding_agent[0]["path"] == str(tmp_path)
    # The approval is reported as an executed action whose result is present.
    assert body.get("decision") == "EXECUTE", body
    actions = body.get("actions") or []
    assert actions and actions[0].get("tool") == "run_coding_agent"


def test_the_approved_result_reaches_the_caller(live_app, spy_coding_agent, tmp_path):
    """The coding agent's words come back on the /confirm reply, not discarded."""
    _, _, client, headers = live_app
    confirmation_id = _park(client, headers, "say hi", tmp_path)

    body = client.post(f"/confirm/{confirmation_id}?approve=true", headers=headers).json()
    actions = body.get("actions") or []
    assert actions, body
    output = actions[0].get("output") or {}
    assert output.get("result") == "spy completed the coding task", output


# ---------------------------------------------------------------------------
# 5: replay. Approving the same id twice must not execute twice.
# ---------------------------------------------------------------------------

def test_approving_twice_does_not_execute_twice(live_app, spy_coding_agent, tmp_path):
    _, _, client, headers = live_app
    confirmation_id = _park(client, headers, "run twice?", tmp_path)

    first = client.post(f"/confirm/{confirmation_id}?approve=true", headers=headers)
    assert first.status_code == 200
    assert len(spy_coding_agent) == 1, "the first approval did not run the task"

    second = client.post(f"/confirm/{confirmation_id}?approve=true", headers=headers)
    assert second.status_code == 200
    # The second answer is a refusal, not a second run.
    assert second.json().get("decision") == "BLOCK", second.json()
    assert len(spy_coding_agent) == 1, (
        "replaying an approval executed the coding task a second time")


# ---------------------------------------------------------------------------
# 6: an expired confirmation cannot be approved and nothing runs.
# ---------------------------------------------------------------------------

def test_an_expired_confirmation_cannot_be_approved(live_app, spy_coding_agent, tmp_path):
    _, core, client, headers = live_app
    confirmation_id = _park(client, headers, "too late", tmp_path)

    # Age the request past its window through the real store, so the expiry path
    # (is_expired -> EXPIRED) is what refuses it, not a special test hook.
    core.db.execute(
        "UPDATE confirmations SET created_at = ? WHERE confirmation_id = ?",
        ("2000-01-01T00:00:00+00:00", confirmation_id),
    )

    response = client.post(f"/confirm/{confirmation_id}?approve=true", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("decision") == "BLOCK", body
    # Nothing ran.
    assert spy_coding_agent == [], "an expired confirmation was approved and ran the task"
    # The record is expired, not approved.
    assert core.policy.get_confirmation(confirmation_id)["state"] == "expired"


# ---------------------------------------------------------------------------
# 7: parameters cannot be swapped at approval time.
# ---------------------------------------------------------------------------

def test_approval_parameters_cannot_be_substituted_at_confirm_time(
        live_app, spy_coding_agent, tmp_path):
    """A body sent to /confirm must not rewrite the approved action.

    The confirmed action is rebuilt from the *stored* record, not from the
    approval request. So a caller who approves with a different goal or path in
    the body still runs exactly what was parked.
    """
    _, _, client, headers = live_app
    goal = "list the files"
    confirmation_id = _park(client, headers, goal, tmp_path)

    response = client.post(
        f"/confirm/{confirmation_id}?approve=true",
        json={"params": {"prompt": "delete everything", "path": "/etc"}},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert len(spy_coding_agent) == 1, "the approved task did not run"
    # The handler received the parked parameters, never the substituted ones.
    assert spy_coding_agent[0]["prompt"] == goal, (
        "the approval body substituted the coding prompt")
    assert spy_coding_agent[0]["path"] == str(tmp_path), (
        "the approval body substituted the coding path")


# ---------------------------------------------------------------------------
# FINDING (marked, not papered over): the loop resumes the work but does not
# record it as a tracked job the way the un-gated run does.
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    reason=(
        "DEFECT (real, unfixed): the un-gated /coding/tasks path creates a "
        "core.tasks job via core.tasks.create(goal=..., steps=[...]) before "
        "running (jarvis/api/app.py ~3196), but the approval path "
        "(core.resolve_confirmation -> agent.execute) runs the same tool with "
        "NO core.tasks job. So an approved coding task does real work that "
        "never appears in the tracked-jobs surface -- the two halves of the "
        "lifecycle are not symmetric. What is missing: the approval path would "
        "have to know the approval was a coding task and create/own its job, "
        "which the generic /confirm handler has no reason to do. An acceptance "
        "test should not assert this broken asymmetry is fine."),
    strict=True,
)
def test_the_loop_dead_ends_at_a_tracked_job(live_app, spy_coding_agent, tmp_path):
    _, core, client, headers = live_app
    goal = "do a tracked coding task"
    confirmation_id = _park(client, headers, goal, tmp_path)

    client.post(f"/confirm/{confirmation_id}?approve=true", headers=headers)

    # The work ran...
    assert len(spy_coding_agent) == 1
    # ...but it is absent from the tracked-jobs surface. This is the gap.
    jobs = [j for j in core.tasks.list(limit=200) if j.get("goal") == goal]
    assert jobs, (
        "the approved coding task ran but created no core.tasks job, so it is "
        "invisible in the tracked-jobs surface that the un-gated run populates")