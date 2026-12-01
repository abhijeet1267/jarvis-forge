"""E10 — "needs attention" gathers real problems, and invents none."""

from __future__ import annotations

import pytest


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from jarvis.api.app import app
    from tests.conftest import AUTH_HEADERS
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers.update(AUTH_HEADERS)
    return c


@pytest.fixture(autouse=True)
def _clean():
    """Clear every source /attention reads, before and after each test.

    /attention gathers from five places, each owned by its own table: failed
    scheduled jobs (``scheduled_jobs``, with its run ledger in
    ``schedule_runs``), failed workflow jobs (``tasks`` status ``failed``),
    workflow jobs stuck paused or awaiting approval (also ``tasks``), overdue
    planner tasks (``vantage_tasks`` status ``open``), and post drafts whose
    scheduled time has passed (``post_drafts`` status ``scheduled``).

    The 2026-11-20 order-dependent failure was measured, not guessed: with the
    old two-table fixture (``vantage_tasks`` + ``post_drafts`` only), running
    ``test_phase26_recovery_trust.py`` then ``test_phase27_job_retry.py`` then
    this module left 15 items in the "nothing to report" response -- 11
    ``workflow_failed`` and 4 ``workflow_awaiting_approval``, every one read
    from ``tasks``. The other three sources contributed zero, so ``tasks`` was
    the leaking source and is the table this module must clear.

    Cleaning runs on both sides: before each test so its own scope starts empty
    however the session is ordered, and after each test for the two tables this
    module's own requests write (an overdue planner task, a scheduled draft), so
    they cannot become the next module's contamination -- the same failure this
    fixture exists to prevent. The teardown does not touch ``tasks`` or the
    schedule tables, because no test here writes them.
    """
    from jarvis.db.database import get_db

    def _clear_every_source() -> None:
        db = get_db()
        db.execute("DELETE FROM vantage_tasks")
        db.execute("DELETE FROM post_drafts")
        db.execute("DELETE FROM scheduled_jobs")
        db.execute("DELETE FROM schedule_runs")
        db.execute("DELETE FROM tasks")

    def _clear_what_this_module_wrote() -> None:
        db = get_db()
        db.execute("DELETE FROM vantage_tasks")
        db.execute("DELETE FROM post_drafts")

    _clear_every_source()
    yield
    _clear_what_this_module_wrote()


def test_nothing_to_report_is_an_empty_list(client):
    data = client.get("/attention").json()
    assert data["count"] == 0 and data["items"] == []


def test_an_overdue_task_is_reported_with_where_to_fix_it(client):
    client.post("/planner/tasks", json={
        "title": "Late thing", "due_at": "2020-01-01T09:00:00"})
    data = client.get("/attention").json()
    assert data["count"] >= 1
    item = next(i for i in data["items"] if i["kind"] == "task_overdue")
    assert "Late thing" in item["title"]
    assert item["surface"] == "planner"


def test_a_due_post_schedule_is_a_reminder_not_a_publication(client):
    client.post("/posts", json={"body": "Due post", "scheduled_for": "2020-01-01T09:00:00"})
    data = client.get("/attention").json()
    item = next(i for i in data["items"] if i["kind"] == "post_reminder")
    assert item["surface"] == "operator"
    # Reminder only — the draft is still not published.
    assert client.get("/posts").json()["drafts"][0]["status"] == "scheduled"


def test_every_item_names_a_surface_that_can_resolve_it(client):
    client.post("/planner/tasks", json={"title": "x", "due_at": "2020-01-01T09:00:00"})
    for item in client.get("/attention").json()["items"]:
        assert item["surface"] in ("planner", "work", "operator"), item
        assert item["title"], item
