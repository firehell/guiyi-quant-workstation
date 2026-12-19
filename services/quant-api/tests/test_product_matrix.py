from fastapi import FastAPI
from fastapi.testclient import TestClient
import json
import pytest

from app.api import statistics_research as research
from app.backtest_center.codec import digest
from app.research_center.product_matrix import DAYS, products


def test_api_rejects_incomplete_stale_or_unbound(tmp_path, monkeypatch):
    url = "/api/v1/statistics-research/product-matrix"
    monkeypatch.setattr(research, "artifact_root", lambda: tmp_path)
    api = FastAPI()
    api.include_router(research.router)
    client = TestClient(api)
    assert client.get(url).status_code == 422
    path = tmp_path / "sprint43" / "matrix.json"
    path.parent.mkdir()
    rows = [
        dict(
            product=p,
            strategy=s,
            ticks=t,
            status="BLOCKED",
            assessment="缺证",
            reason="missing",
        )
        for p in products()
        for s in DAYS
        for t in (1, 2)
    ]

    def save():
        path.write_text(
            json.dumps(
                dict(items=rows, sha256=digest(rows), version="native_matrix_v1")
            )
        )

    save()
    assert len(client.get(url).json()["items"]) == 258
    assert client.get(url + "/bad").status_code == 422
    assert client.get(url + "/portfolios").status_code == 422
    path.write_bytes(path.read_bytes().replace(b"missing", b"altered"))
    assert client.get(url).status_code == 422
    rows[0]["net_pnl"] = "0"
    save()
    assert client.get(url).status_code == 422
    rows[0] = rows[1]
    save()
    assert client.get(url).status_code == 422
    path.unlink()
    path.symlink_to("no-result")
    assert client.get(url).status_code == 422


def test_avoided_and_missed_cannot_be_inflated_together():
    from app.research_center.product_matrix import check_effects

    keys = dict(
        capital="200000", tick="1", target="risk", baseline="both", target_run_id="test"
    )
    summary = dict(
        keys,
        scope="ALL",
        delta="3",
        avoided="3",
        missed="0",
        avoided_n="1",
        missed_n="0",
        new_n="0",
        new_net="0",
        changed="0",
        matched_delta="0",
    )
    event = dict(
        keys,
        contract="JM2601",
        direction="LONG",
        signal_available_at="t",
        kind="absent",
        base_entry="1",
        target_entry="",
        base_net="-3",
        target_net="",
        delta="3",
    )
    check_effects([event], [summary])
    with pytest.raises(ValueError):
        check_effects([event], [dict(summary, avoided="8", missed="5")])
    with pytest.raises(ValueError):
        check_effects([event, event], [summary])
