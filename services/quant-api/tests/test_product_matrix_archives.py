"""Local opt-in checks. No worker or third-party API, only actual pinned account results."""

import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api import statistics_research as research

pytestmark = pytest.mark.skipif(
    os.environ.get("GUIYI_MATRIX_ARCHIVES") != "1",
    reason="Requires local sprint43 research outputs",
)
URL = "/api/v1/statistics-research/product-matrix"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.develop_readonly = True
    app.include_router(research.router)
    return TestClient(app)


def test_actual_product_runs(client):
    response = client.get(URL)
    assert response.status_code == 200, response.text[:120]
    items = response.json()["items"]
    assert len(items) == 258
    items = items + [w for r in items for w in r.get("other_windows", [])]
    for strategy in ("htdy", "subing", "donchian"):
        runs = [
            r for r in items if r["strategy"] == strategy and r["status"] == "COMPLETED"
        ]
        assert runs and len(runs) % 2 == 0
        for r in runs:
            detail = client.get(URL + "/" + r["run_id"])
            assert detail.status_code == 200, (r["product"], r["ticks"], r["run_id"])
            body = detail.json()
            assert body["run_id"] == r["run_id"]
            assert len(body["days"]) == r["days"] and len(body["fills"]) == r["fills"]


def test_actual_shared_and_paper(client):
    shared = client.get(URL + "/portfolios")
    assert shared.status_code == 200, shared.text[:120]
    data = shared.json()
    assert len(data["items"]) + len(data["blocked"]) == 32
    assert data["comparison"] and data["overlap"] and data["attribution"]
    paper = client.get(URL + "/paper")
    assert paper.status_code == 200 and paper.json()["days"]
