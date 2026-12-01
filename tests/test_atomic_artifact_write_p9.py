"""Binary artifacts are written atomically — a crash never leaves a placeholder.

The spreadsheet tool once wrote a TEXT placeholder via store.save() then
overwrote it with binary xlsx. A crash in between would present a text file as a
valid spreadsheet. save_bytes() writes to a temp file, validates, atomically
renames, and records only on success; a failure removes the temp and records
nothing.
"""
from __future__ import annotations

import pytest

from jarvis.design.assets import DesignAssetStore


@pytest.fixture()
def store(tmp_path, monkeypatch):
    # Use the real store against an isolated settings home (conftest pins
    # JARVIS_HOME to a private temp dir, so this never touches production).
    from types import SimpleNamespace
    from jarvis.design.assets import DesignAssetStore

    fake_settings = SimpleNamespace(home=tmp_path / "home")
    (tmp_path / "home").mkdir()
    s = DesignAssetStore(settings=fake_settings)
    # The store uses the shared get_db() singleton, so other tests may have
    # left asset rows. Assert on the DELTA (rows created by THIS write), which
    # is isolation-independent, rather than the absolute count.
    s._baseline = [a.asset_id for a in s.all()]
    return s


def _files(store):
    return sorted(p.name for p in store.directory.iterdir()) if store.directory.is_dir() else []


def test_writer_failure_leaves_no_file_and_no_record(store):
    def boom(tmp):
        tmp.write_bytes(b"partial garbage")
        raise RuntimeError("writer exploded")

    with pytest.raises(RuntimeError):
        store.save_bytes("Sheet", "spreadsheet", boom, format="xlsx")
    # No final file, no leftover temp, and no recorded asset.
    names = _files(store)
    assert not any(n.endswith(".xlsx") for n in names), f"placeholder left: {names}"
    assert not any(".tmp-" in n for n in names), f"temp left: {names}"
    assert [a.asset_id for a in store.all()] == store._baseline, "a failed write must not record an asset"


def test_validation_rejection_leaves_no_file_and_no_record(store):
    def garbage(tmp):
        tmp.write_bytes(b"not a real workbook")

    def validate(tmp):
        if not tmp.read_bytes().startswith(b"PK"):
            raise ValueError("not a zip/xlsx")

    with pytest.raises(ValueError):
        store.save_bytes("Sheet", "spreadsheet", garbage, format="xlsx", validate=validate)
    assert not any(n.endswith(".xlsx") for n in _files(store))
    assert [a.asset_id for a in store.all()] == store._baseline


def test_successful_write_is_atomic_and_recorded(store):
    def ok(tmp):
        tmp.write_bytes(b"PK\x03\x04real-xlsx-bytes")

    asset = store.save_bytes("Sheet", "spreadsheet", ok, format="xlsx")
    final = store.directory / asset.filename
    assert final.is_file() and final.read_bytes().startswith(b"PK")
    assert not any(".tmp-" in n for n in _files(store)), "temp not cleaned up"
    assert len([a for a in store.all() if a.asset_id not in store._baseline]) == 1
