"""An artifact knows which mission produced it.

`DesignAssetStore` already wrote real files, guarded their paths and listed by
project. What it could not answer was "what did that mission produce": an
artifact carried no link back to the work that made it, so a mission's own
outputs were only findable by guessing from a title.

`mission_id` closes that. It is additive and defaults to empty, because an
artifact made outside a mission is a normal state -- not every piece of work is
one.
"""

from __future__ import annotations

import sqlite3

import pytest

from jarvis.design.assets import DesignAssetStore

@pytest.fixture()
def store():
    return DesignAssetStore()

def test_a_saved_artifact_records_its_mission(store):
    asset = store.save("Weekly summary", "documentation", "# body",
                       format="markdown", mission_id="MIS-1", project_id="WS-1")

    assert asset.mission_id == "MIS-1"
    assert store.get(asset.asset_id).mission_id == "MIS-1"

def test_an_artifact_without_a_mission_is_normal(store):
    asset = store.save("Ad hoc note", "documentation", "x", format="markdown")

    assert asset.mission_id == ""
    assert store.get(asset.asset_id).mission_id == ""

def test_artifacts_can_be_found_by_the_mission_that_made_them(store):
    mine = store.save("Mine", "documentation", "a", format="markdown",
                      mission_id="MIS-mine")
    store.save("Theirs", "documentation", "b", format="markdown",
               mission_id="MIS-theirs")
    store.save("Unrelated", "documentation", "c", format="markdown")

    found = store.for_mission("MIS-mine")

    assert [a.asset_id for a in found] == [mine.asset_id]

def test_for_mission_with_no_id_returns_nothing(store):
    """An empty id must not match every artifact that has no mission either."""
    store.save("Unrelated", "documentation", "c", format="markdown")

    assert store.for_mission("") == []

def test_the_artifact_file_actually_exists(store):
    asset = store.save("Real", "documentation", "# real", format="markdown")

    path = store.path_of(asset)

    assert path is not None and path.exists()
    assert path.read_text() == "# real"

def test_project_listing_still_works_and_includes_the_mission(store):
    store.save("P", "documentation", "x", format="markdown",
               project_id="WS-9", mission_id="MIS-9")

    listed = store.all(project_id="WS-9")

    assert len(listed) == 1
    assert listed[0].mission_id == "MIS-9"

def test_an_older_database_without_the_column_still_opens(tmp_path, monkeypatch):
    """The additive migration must reach a database created before the column.

    Exercised the way a user meets it: a profile whose `design_assets` predates
    the column, opened by the real `Database`, which runs the same migration the
    app runs at startup.
    """
    import sqlite3

    db_path = tmp_path / "old.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE design_assets (asset_id TEXT PRIMARY KEY, title TEXT NOT NULL,"
        " kind TEXT NOT NULL, format TEXT NOT NULL, filename TEXT NOT NULL,"
        " created_by TEXT DEFAULT 'local', project_id TEXT,"
        " summary TEXT DEFAULT '', added_at TEXT NOT NULL DEFAULT (datetime('now')))")
    conn.execute("INSERT INTO design_assets (asset_id, title, kind, format, filename)"
                 " VALUES ('OLD-1', 'old', 'documentation', 'markdown', 'o.md')")
    conn.commit()
    conn.close()

    from jarvis.db.database import Database

    database = Database(str(db_path))

    columns = {row["name"] for row in
               database.query("PRAGMA table_info(design_assets)")}
    assert "mission_id" in columns

    stored = database.query(
        "SELECT mission_id FROM design_assets WHERE asset_id = 'OLD-1'")
    assert dict(stored[0])["mission_id"] == ""

def test_the_route_can_filter_by_mission():
    """"What did that mission produce" is not "what is in this project".

    A project accumulates artifacts from many missions; a mission's own outputs
    are the evidence its receipt should name. The store already knew this
    (`for_mission`); the route only exposed `project_id`, so the native Mission
    Control panel had no way to ask.
    """
    import inspect

    from jarvis.api.app import app as fastapi_app

    route = next(r for r in fastapi_app.routes
                 if getattr(r, "path", "") == "/design/assets"
                 and "GET" in getattr(r, "methods", set()))
    source = inspect.getsource(route.endpoint)

    assert "mission_id" in inspect.signature(route.endpoint).parameters
    assert "for_mission" in source, (
        "the route must use the store's own mission query rather than filtering "
        "in the handler")
