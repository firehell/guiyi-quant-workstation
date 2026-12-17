"""Existing publications remain intact, but an archived strategy is offline only."""

from contextlib import closing
import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api import backtest_center, backtest_experiments, statistics_research, trade_journal
from app.backtest_center.contracts import BacktestError
from app.backtest_center.experiments import (
    ExperimentRequest, advance_experiments, create_experiment, experiment_id_for_request,
)
from app.backtest_center.store import RunStore
from app.services.strategy_center.catalog import RETIRED_STRATEGIES

BASE = "/api/v1/backtests"
CONFIG = {"product": "fu", "contract": "FU2603", "warmup_start": "2025-12-22",
          "start": "2026-01-06", "end": "2026-01-08"}
RESULT = {
    "report": {}, "summary": {"metrics": {"net_return": {"value": "0.2"}, "trade_count": {"value": 1}}},
    "equity": [{"trading_day": CONFIG["end"]}], "trades": [], "bars": [], "markers": [],
}


@pytest.fixture
def client(tmp_path):
    app = FastAPI()
    for module in (backtest_center, backtest_experiments, statistics_research, trade_journal):
        app.include_router(module.router)
    app.state.backtest_store = RunStore(tmp_path / "mixed.db")
    with TestClient(app) as browser:
        yield browser


def archive(store, run_id, strategy):
    with store.connection(write=True) as db:
        db.execute("UPDATE bt_runs SET config=json_set(config,'$.strategy_id',?) WHERE run_id=?", (strategy, run_id))


def publish(store, key):
    run_id = store.submit(key, CONFIG)["run_id"]
    assert store.claim()["run_id"] == run_id
    assert store.admit(run_id, {"data_revision": "revision", "input_sha256": "hash"})
    assert store.publish(run_id, RESULT, checkpoint={"through": CONFIG["end"]})
    return run_id


def test_filter_precedes_pagination_ranking_and_every_publication_lookup(client):
    store = client.app.state.backtest_store
    older = publish(store, "older")
    latest = publish(store, "latest")
    retired = {}
    for strategy in RETIRED_STRATEGIES:
        run_id = publish(store, strategy)
        archive(store, run_id, strategy)
        retired[strategy] = run_id

    page = client.get(BASE + "/runs", params={"offset": 1, "limit": 1}).json()
    assert page["total"] == page["counts"]["SUCCEEDED"] == 2
    assert page["latest_attempt"]["run_id"] == page["latest_success"]["run_id"] == latest
    assert [item["run_id"] for item in page["items"]] == [older]
    assert store.list(offset=0, limit=5, sort="net_return")["total"] == 2
    assert client.get("/api/v1/statistics-research/backtests").json()["total"] == 2
    journal = {"source": "RQALPHA_BACKTEST", "trading_day": CONFIG["start"], "contract": CONFIG["contract"]}
    response = client.get("/api/v1/trade-journal/evidence", params=journal).json()
    assert set(response["scopes"]) == {older, latest}
    reader = RunStore.open_reader(store.path)
    assert reader.latest_chart_run("fu", "newow_trend", "5m")["run_id"] == latest
    for strategy, run_id in retired.items():
        assert reader.list(strategy_id=strategy, limit=1, offset=0)["total"] == 0
        assert reader.result(run_id) is reader.extension_source(run_id) is None
        assert reader.latest_chart_run("fu", strategy, "5m") is None
        url = BASE + "/runs/" + run_id
        for resource in ("events", "trades", "report", "equity", "settlements/2026-01-08", "replay/t1",
                         "fills?contract=FU2603&after=2026-01-05T00:00:00Z&through=2026-01-09T00:00:00Z"):
            response = client.get(f"{url}/{resource}")
            assert response.status_code == 404 and response.json()["detail"]["code"] == "BACKTEST_RUN_NOT_FOUND"
        assert client.get(f"/api/v1/statistics-research/backtests/{run_id}/archive").status_code == 404
        for action, body in (("cancel", {}), ("extend", {"end": "2026-01-09", "request_key": "extend"}),
                             ("holdout", {"start": "2026-01-09", "end": "2026-01-12", "request_key": "holdout"})):
            assert client.post(url + "/" + action, json=body).status_code == 404
        with pytest.raises(BacktestError, match="BACKTEST_RUN_NOT_FOUND"):
            store.submit("derivation", CONFIG, source_run_id=run_id)
        with pytest.raises(BacktestError, match="BACKTEST_REQUEST_KEY_CONFLICT"):
            store.submit(strategy, CONFIG)
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM bt_run_checkpoints").fetchone()[0] == len(retired) + 2


def test_worker_skips_archived_runs_without_mutating_queue_or_results(client):
    store = client.app.state.backtest_store
    strategy = sorted(RETIRED_STRATEGIES)[0]
    running = store.submit("running", CONFIG)["run_id"]
    store.claim()
    store.admit(running, {"data_revision": "old"})
    queued = store.submit("queued", CONFIG)["run_id"]
    for key in (running, queued):
        archive(store, key, strategy)
    store.recover()
    assert not store.has_active_runs() and store.claim() is None
    assert not store.publish(running, RESULT)
    store.phase(running, "NEW")
    store.finish_stopped(running, "FAILED")
    assert store.submit("active", CONFIG)["run_id"] == store.claim()["run_id"]
    with store.connection() as db:
        assert [tuple(row) for row in db.execute("SELECT status, phase FROM bt_runs ORDER BY seq LIMIT 2")] == [
            ("RUNNING", "EXECUTING_PLUS"), ("QUEUED", "QUEUED")]


def test_mixed_experiment_is_hidden_as_a_whole_and_never_dispatched(client):
    store = client.app.state.backtest_store
    request = ExperimentRequest(request_key="mixed", kind="comparison", axes=["commission"],
                                configs=[CONFIG, dict(CONFIG, commission_multiplier="2")])
    state = create_experiment(store, request)
    key = state["experiment_id"]
    state["members"][1]["research_config"]["strategy_id"] = sorted(RETIRED_STRATEGIES)[0]
    raw = json.dumps(state)
    with closing(sqlite3.connect(str(store.path) + ".experiments.sqlite3")) as db:
        db.execute("UPDATE experiments SET state=? WHERE experiment_id=?", (raw, key))
        db.commit()
        advance_experiments(store)
        assert db.execute("SELECT state FROM experiments WHERE experiment_id=?", (key,)).fetchone()[0] == raw
    assert store.list(limit=1, offset=0)["total"] == 0
    assert experiment_id_for_request(store, "mixed") is None
    for suffix in ("", "/evidence"):
        assert client.get(BASE + "/experiments/" + key + suffix).status_code == 404
    assert client.get(BASE + "/experiments").json() == {"total": 0, "items": []}
    with pytest.raises(BacktestError, match="EXPERIMENT_REQUEST_KEY_CONFLICT"):
        create_experiment(store, request)
    visible = create_experiment(store, request.model_copy(update={"request_key": "visible"}))
    assert client.get(BASE + "/experiments?kind=comparison").json()["items"][0]["experiment_id"] == visible["experiment_id"]
