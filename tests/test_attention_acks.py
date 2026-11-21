"""Attention acknowledgements: seen-once flags that never rewrite history.

``GET /attention`` recomputes from live state, so a failure that is long past
keeps asking for a person. The ack layer must fix that without touching the
rows behind the items -- a failed job's record is audit evidence. These tests
pin both halves: the flag appears and disappears, and the source state is
untouched while it does.
"""

from __future__ import annotations

import json

import pytest

@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """Point the acknowledgement file at a scratch home, never the real profile.

    ``jarvis.core.attention_acks`` resolves ``JARVIS_HOME`` through
    ``jarvis.config.data_home`` on every construction, so setting it here is
    enough even though the process-wide ``Settings`` singleton was built at
    import time.
    """
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    from jarvis.db.database import get_db

    def _clear_sources() -> None:
        db = get_db()
        db.execute("DELETE FROM vantage_tasks")
        db.execute("DELETE FROM post_drafts")
        db.execute("DELETE FROM scheduled_jobs")
        db.execute("DELETE FROM schedule_runs")
        db.execute("DELETE FROM tasks")

    _clear_sources()
    yield
    _clear_sources()

@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from jarvis.api.app import app
    from tests.conftest import AUTH_HEADERS

    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.headers.update(AUTH_HEADERS)
    return c

def _overdue_item(client) -> dict:
    client.post("/planner/tasks", json={
        "title": "Late thing", "due_at": "2020-01-01T09:00:00"})
    data = client.get("/attention").json()
    return next(i for i in data["items"] if i["kind"] == "task_overdue")

def _acks_file(tmp_path):
    return tmp_path / "attention_acks.json"

def test_ack_flags_the_item_and_leaves_it_in_the_list(client, tmp_path):
    item = _overdue_item(client)
    assert item["acknowledged"] is False
    key = item["ack_key"]
    assert key == f"task_overdue:{item['ref']}"

    reply = client.post("/attention/ack", json={"key": key, "note": "seen it"})
    assert reply.status_code == 200
    body = reply.json()
    assert body["acknowledged"] is True and body["key"] == key and body["at"]

    data = client.get("/attention").json()
    again = next(i for i in data["items"] if i["kind"] == "task_overdue")
    assert again["acknowledged"] is True
    # Still shown, still counted -- acknowledgement is a flag, not a deletion.
    assert data["count"] >= 1 and data["acknowledged_count"] == 1
    # And the source row is untouched: the task is still there, still overdue.
    tasks = client.get("/planner/tasks").json()
    assert tasks[0]["status"] == "open" and tasks[0]["overdue"] is True

def test_unack_restores_the_item_to_unacknowledged(client):
    item = _overdue_item(client)
    client.post("/attention/ack", json={"key": item["ack_key"]})
    assert client.get("/attention").json()["acknowledged_count"] == 1

    reply = client.post("/attention/unack", json={"key": item["ack_key"]})
    assert reply.status_code == 200
    assert reply.json() == {"acknowledged": False, "key": item["ack_key"],
                            "removed": True}

    data = client.get("/attention").json()
    assert data["acknowledged_count"] == 0
    assert all(i["acknowledged"] is False for i in data["items"])

def test_ack_is_idempotent_and_keeps_one_entry(client, tmp_path):
    item = _overdue_item(client)
    first = client.post("/attention/ack", json={"key": item["ack_key"]})
    second = client.post("/attention/ack", json={"key": item["ack_key"]})
    assert first.status_code == second.status_code == 200
    # The original timestamp is kept: the first time a person saw it is the fact.
    assert first.json()["at"] == second.json()["at"]

    stored = json.loads(_acks_file(tmp_path).read_text(encoding="utf-8"))
    assert len(stored) == 1 and item["ack_key"] in stored

def test_a_malformed_key_is_refused(client):
    for bad in ("no-colon", ":empty-kind", "Upper:ref", "x:"):
        reply = client.post("/attention/ack", json={"key": bad})
        assert reply.status_code == 422, bad
        assert "kind:ref" in reply.json()["detail"]

def test_a_corrupt_store_reads_as_empty_and_never_breaks_the_list(client, tmp_path):
    _overdue_item(client)
    _acks_file(tmp_path).write_text("{not json at all", encoding="utf-8")

    reply = client.get("/attention")
    assert reply.status_code == 200
    data = reply.json()
    assert data["count"] >= 1
    assert data["acknowledged_count"] == 0
    assert all(i["acknowledged"] is False for i in data["items"])

def test_acknowledged_count_matches_the_items(client):
    item = _overdue_item(client)
    client.post("/posts", json={"body": "Due post",
                                "scheduled_for": "2020-01-01T09:00:00"})
    data = client.get("/attention").json()
    assert data["count"] == 2 and data["acknowledged_count"] == 0

    client.post("/attention/ack", json={"key": item["ack_key"]})
    data = client.get("/attention").json()
    assert data["count"] == 2
    assert data["acknowledged_count"] == 1
    assert data["acknowledged_count"] == sum(
        1 for i in data["items"] if i["acknowledged"])
    # include_acknowledged adds the note and timestamp; it filters nothing out.
    detailed = client.get("/attention", params={"include_acknowledged": True}).json()
    noted = next(i for i in detailed["items"] if i["acknowledged"])
    assert noted["ack_note"] == "" and noted["ack_at"]
