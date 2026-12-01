"""Crash recovery for the design asset store.

``save_bytes`` is atomic for the rename, but a process can still die at three
distinct points and leave residue:

* after writing the temp, before ``os.replace``   → orphaned ``.*.tmp-*`` file
* after ``os.replace``, before ``_record``        → published file, no DB row
* after a row exists but the file is gone/moved   → row with a missing file

``DesignAssetStore.reconcile()`` handles all three without deleting anything it
cannot prove is its own. Only temp-named files are removed; published-but-
unrecorded files and missing-file rows are reported, never destroyed or
fabricated.
"""
from __future__ import annotations

import pytest

from jarvis.design.assets import DesignAssetStore


@pytest.fixture()
def store(tmp_path):
    # Real store against an isolated settings home. The DB is the process-wide
    # singleton, so assertions are on the DELTA / what this test created, never
    # an absolute table count.
    from types import SimpleNamespace

    home = tmp_path / "home"
    home.mkdir()
    s = DesignAssetStore(settings=SimpleNamespace(home=home))
    s._baseline = {a.asset_id for a in s.all()}
    return s


def _names(store):
    return {p.name for p in store.directory.iterdir() if p.is_file()}


def _new_rows(store):
    return [a for a in store.all() if a.asset_id not in store._baseline]


def _ok_writer(payload=b"PK\x03\x04real-bytes"):
    def writer(tmp):
        tmp.write_bytes(payload)
    return writer


def test_orphan_temp_is_removed(store):
    """A temp left by a crash before os.replace is recognised and removed."""
    (store.directory / ".ghost.xlsx.tmp-TMPdeadbeef.xlsx").write_bytes(b"half written")
    assert any(".tmp-" in n for n in _names(store))

    result = store.reconcile()

    assert ".ghost.xlsx.tmp-TMPdeadbeef.xlsx" in result["removed_temps"]
    assert not any(".tmp-" in n for n in _names(store))
    assert not (store.directory / ".ghost.xlsx.tmp-TMPdeadbeef.xlsx").exists()


def test_published_file_without_row_is_reported_not_deleted(store):
    """A file that reached its final name but has no DB row is user-safe residue.

    It could equally be a file the user dropped here, so reconcile must report
    it and leave it on disk.
    """
    orphan = store.directory / "handmade-diagram.svg"
    orphan.write_text("<svg/>", encoding="utf-8")

    result = store.reconcile()

    assert "handmade-diagram.svg" in result["unrecorded_files"]
    assert orphan.is_file(), "reconcile must never delete a non-temp file"
    assert orphan.name in _names(store)


def test_row_with_missing_file_is_reported_not_fabricated(store):
    """A row whose file vanished is reported; reconcile does not invent a file."""
    def writer(tmp):
        tmp.write_bytes(b"PK\x03\x04real-bytes")

    asset = store.save_bytes("Sheet", "spreadsheet", writer, format="xlsx")
    (store.directory / asset.filename).unlink()

    result = store.reconcile()

    missing = {m["asset_id"]: m for m in result["missing_files"]}
    assert asset.asset_id in missing
    assert missing[asset.asset_id]["filename"] == asset.filename
    # Still not fabricated on disk.
    assert not (store.directory / asset.filename).exists()


def test_reconcile_is_idempotent(store):
    """A second pass removes nothing new and reports the same set."""
    (store.directory / ".a.xlsx.tmp-TMPaaaaaaaa.xlsx").write_bytes(b"x")
    (store.directory / "unrecorded.svg").write_text("<svg/>", encoding="utf-8")

    first = store.reconcile()
    second = store.reconcile()

    assert first["removed_temps"] == [".a.xlsx.tmp-TMPaaaaaaaa.xlsx"]
    assert second["removed_temps"] == []
    assert second["unrecorded_files"] == first["unrecorded_files"]
    assert second["missing_files"] == first["missing_files"]


def test_normal_save_then_reconcile_leaves_ready_recorded_present(store):
    """The happy path: a recorded, present artifact is not flagged and survives."""
    asset = store.save_bytes("Sheet", "spreadsheet", _ok_writer(), format="xlsx")

    result = store.reconcile()

    created = {a.asset_id for a in _new_rows(store)}
    assert asset.asset_id in created
    final = store.directory / asset.filename
    assert final.is_file() and final.read_bytes().startswith(b"PK")
    # Nothing about this healthy asset shows up as residue.
    assert asset.filename not in result["unrecorded_files"]
    assert asset.asset_id not in {m["asset_id"] for m in result["missing_files"]}
    assert not any(".tmp-" in n for n in _names(store))


def test_reconcile_only_touches_design_directory(store, tmp_path):
    """A temp-pattern file OUTSIDE the design dir is never removed."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    sibling = outside / ".x.xlsx.tmp-TMPzzzzzzzz.xlsx"
    sibling.write_bytes(b"not ours to delete")

    store.reconcile()

    assert sibling.is_file(), "reconcile must stay inside the design directory"
