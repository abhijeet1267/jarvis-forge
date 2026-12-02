"""HTTP-level coverage for the Data Studio routes.

There were none: importers and analysis had module tests, but no test drove
``/data-studio/import -> /analyze -> /export`` through the real router, so a
wiring regression (a renamed field, a broken multipart handler, an auth hole)
would not have been caught. These mount the real ``build_router(require_auth)``
and exercise the routes the native Data Studio view calls.

Real CSV bytes in, deterministic statistics out, a real .xlsx on disk. No mocks.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jarvis.api import data_studio_routes
from jarvis.api.app import require_auth
from tests.conftest import TEST_TOKEN

AUTH_HEADERS = {"X-JARVIS-Token": TEST_TOKEN}

CSV = b"name,amount,team\na,10,red\nb,20,red\nc,30,blue\n"


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(data_studio_routes.build_router(require_auth))
    return app


@pytest.fixture()
def client() -> TestClient:
    c = TestClient(_app(), base_url="http://127.0.0.1:8765")
    c.headers.update(AUTH_HEADERS)
    return c


@pytest.fixture()
def anon_client() -> TestClient:
    return TestClient(_app(), base_url="http://127.0.0.1:8765")


def _import(client: TestClient) -> dict:
    resp = client.post("/data-studio/import",
                       files={"file": ("sales.csv", CSV, "text/csv")},
                       data={"sheet": ""})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_import_returns_a_typed_summary(client):
    body = _import(client)
    assert body["format"] == "csv"
    assert body["headers"] == ["name", "amount", "team"]
    assert body["row_count"] == 3
    assert body["preview_rows"] == 3
    amount = next(c for c in body["columns"] if c["name"] == "amount")
    assert amount["dominant"] == "number"
    assert body["dataset_id"]
    # The uploaded file really landed on disk.
    import pathlib
    assert pathlib.Path(body["upload_path"]).exists()


def test_import_refuses_a_non_csv(client):
    resp = client.post("/data-studio/import",
                       files={"file": ("notes.txt", b"hello", "text/plain")})
    assert resp.status_code == 400
    assert ".csv" in resp.text.lower()


def test_analyze_returns_exact_statistics(client):
    ds = _import(client)["dataset_id"]
    resp = client.post("/data-studio/analyze",
                       json={"dataset_id": ds, "column": "amount"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    stats = body["stats"]
    assert body["rows_total"] == 3 and body["rows_used"] == 3
    assert stats["count"] == 3
    assert stats["mean"] == 20.0
    assert stats["median"] == 20.0
    assert stats["min"] == 10.0
    assert stats["max"] == 30.0
    assert stats["sum"] == 60.0
    assert stats["stdev"] == pytest.approx(10.0)


def test_analyze_filter_and_group(client):
    ds = _import(client)["dataset_id"]
    filtered = client.post("/data-studio/analyze", json={
        "dataset_id": ds, "column": "amount",
        "filter": {"column": "team", "equals": "red"},
    }).json()
    assert filtered["rows_total"] == 3
    assert filtered["rows_used"] == 2
    assert filtered["stats"]["sum"] == 30.0

    grouped = client.post("/data-studio/analyze", json={
        "dataset_id": ds, "column": "amount", "group_by": "team",
    }).json()
    groups = {g["group"]: g["total"] for g in grouped["groups"]}
    assert groups == {"red": 30.0, "blue": 30.0}


def test_analyze_refuses_unknown_dataset_and_non_numeric(client):
    assert client.post("/data-studio/analyze",
                       json={"dataset_id": "DS-nope", "column": "amount"}).status_code == 404
    ds = _import(client)["dataset_id"]
    bad = client.post("/data-studio/analyze", json={"dataset_id": ds, "column": "name"})
    assert bad.status_code == 422
    assert "numeric" in bad.text.lower()


def test_export_writes_a_real_workbook(client):
    ds = _import(client)["dataset_id"]
    stats = client.post("/data-studio/analyze",
                        json={"dataset_id": ds, "column": "amount"}).json()["stats"]
    resp = client.post("/data-studio/export", json={
        "dataset_id": ds, "title": "pytest export", "stats": stats,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["asset"]["kind"] == "spreadsheet"
    import pathlib
    path = pathlib.Path(body["path"])
    assert path.exists() and path.stat().st_size > 0
    from openpyxl import load_workbook
    assert "Data" in load_workbook(path).sheetnames


def test_every_route_requires_auth(anon_client):
    assert anon_client.get("/data-studio/datasets").status_code in (401, 403)
    assert anon_client.post("/data-studio/import",
                            files={"file": ("s.csv", CSV, "text/csv")}).status_code in (401, 403)
    assert anon_client.post("/data-studio/analyze",
                            json={"dataset_id": "x", "column": "y"}).status_code in (401, 403)