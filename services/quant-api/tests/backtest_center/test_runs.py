from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.api.backtest_center import router
from app.backtest_center.contracts import BacktestError, RunConfig
from app.backtest_center.store import RunStore, read_published_runs, read_published_trades
from app.backtest_center.worker import Settings, Worker
from app.market_data.aggregation import SessionWindow
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.market_data.market_data_service import MarketDataError


CONFIG = {
    "product": "fu",
    "contract": "FU2603",
    "warmup_start": "2025-10-09",
    "start": "2026-01-06",
    "end": "2026-01-08",
    "initial_capital": "100000",
}
SNAPSHOT = {
    "data_revision": "a" * 64, "input_sha256": "b" * 64,
    "engine": {"name": "rqalpha-plus", "version": "test-double"}, "qualification": "TRIAL",
}
VALUATION = "2026-01-06T15:00:00+08:00"
TRADE = {
    "trade_id": "fill_a", "contract": "FU2603", "entry_at": "2026-01-06T09:06:00+08:00",
    "marked_at": "2026-01-06T15:30:00+08:00", "entry_price": "2701", "direction": "LONG", "status": "OPEN",
}
RESULT = {
    "summary": {"metrics": {}}, "report": {"source": "test-double"},
    "trades": [TRADE], "equity": [{"at": VALUATION, "trading_day": "2026-01-06", "equity": "100001"}],
    "bars": [
        {"at": "2026-01-06T09:05:00+08:00", "open": "2700", "high": "2703", "low": "2698", "close": "2700"},
        {"at": "2026-01-06T09:10:00+08:00", "open": "2700", "high": "2703", "low": "2698", "close": "2702"},
        {"at": VALUATION, "open": "2700", "high": "2703", "low": "2698", "close": "2702"},
    ],
    "markers": [{"at": "2026-01-06T09:05:00+08:00", "kind": "BUILD"}],
}


@pytest.fixture
def store(tmp_path):
    return RunStore(tmp_path / "runs.db")


@pytest.fixture
def client(store):
    app = FastAPI()
    app.include_router(router)
    app.state.backtest_store = store
    with TestClient(app) as test_client:
        yield test_client


def test_uninitialized_default_store_is_explained_without_creating_it(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GUIYI_BACKTEST_STORE", raising=False)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get("/api/v1/backtests/runs")
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "BACKTEST_DEFAULT_STORE_MISSING"
        assert not (tmp_path / ".local").exists()
        assert not hasattr(app.state, "backtest_worker")


def test_open_workbench_reads_only_and_never_creates_a_run_store(tmp_path, monkeypatch):
    path = tmp_path / "runs.db"
    monkeypatch.setenv("GUIYI_BACKTEST_STORE", str(path))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        reply = client.get("/api/v1/backtests/runs")
        assert reply.status_code == 503
        assert reply.json()["detail"]["code"] == "BACKTEST_STORE_UNAVAILABLE"
        assert not path.exists()
        saved = RunStore(path).submit("first", CONFIG)
        result = client.get("/api/v1/backtests/runs/" + saved["run_id"])
        assert result.status_code == 200
        assert result.json()["run_id"] == saved["run_id"]
        assert not hasattr(app.state, "backtest_worker")
        assert not hasattr(app.state, "backtest_store")


def test_retired_products_are_rejected_before_backtest_inputs_and_pp_stays_selectable(monkeypatch):
    from app.api import backtest_center
    from app.api.backtest_experiments import router as experiments_router
    from app.market_data.operational_universe import load_active_products
    from app.market_data.product_retirement import PRODUCT_RETIREMENT_44_DELTA, PRODUCT_RETIREMENT_51_DELTA

    def forbidden(*_args, **_kwargs):
        pytest.fail("Retired product reached the Backtest input resolver")

    store_dependency = backtest_center.get_store
    monkeypatch.setattr(backtest_center, "get_store", forbidden)
    monkeypatch.setattr("app.backtest_center.selection.load_selection_plan", forbidden)
    app = FastAPI()
    app.include_router(router)
    app.include_router(experiments_router)
    app.dependency_overrides[store_dependency] = lambda: forbidden()
    with TestClient(app) as client:
        guided = client.get("/api/v1/backtests/eligibility").json()["guided"]
        assert {choice["product"] for choice in guided} == set(load_active_products())
        assert any(choice["product"] == "pp" for choice in guided)
        for product in sorted(PRODUCT_RETIREMENT_44_DELTA | PRODUCT_RETIREMENT_51_DELTA):
            config = {**CONFIG, "product": product.upper(), "contract": f"{product.upper()}2603"}
            selection = {key: config[key] for key in ("product", "start", "end")}
            selection.update(strategy_id="newow_trend", signal_frequency="15m")
            preflight = client.post("/api/v1/backtests/preflight", json=selection)
            assert preflight.json() == {"status": "BLOCKED", "diagnostic": {"code": "PRODUCT_RETIRED"}, "segments": []}
            for method, path, payload in (
                ("POST", "/runs", {"request_key": "physical", "config": config}),
                ("POST", "/runs", {"request_key": "guided", "selection": selection, "preflight_id": "a" * 64}),
                ("PUT", "/templates/retired", {"name": "retired", "config": config}),
                ("POST", "/experiments", {"kind": "comparison", "request_key": "comparison", "axes": ["slippage"],
                                         "configs": [config, {**config, "slippage_ticks": 1}]}),
            ):
                response = client.request(method, f"/api/v1/backtests{path}", json=payload)
                assert response.status_code == 409, (product, path, response.json())
                assert response.json() == {"detail": {"code": "PRODUCT_RETIRED"}}


@pytest.mark.parametrize("product", ["pl", "hc"])
def test_published_retired_run_stays_readable_by_id_and_cannot_create_derivations(store, client, monkeypatch, product):
    from app.backtest_center import store as store_module

    contract = f"{product.upper()}2603"
    config = {**CONFIG, "product": product, "contract": contract}
    with monkeypatch.context() as archived:
        archived.setattr(store_module, "require_backtest_product", lambda _product: None)
        run_id = store.submit("before-retirement", config)["run_id"]
        store.save_template("before-retirement", "Old", RunConfig.model_validate(config))
    store.claim()
    store.admit(run_id, {**SNAPSHOT, "physical_contract": contract})
    trade = {**TRADE, "contract": contract}
    assert store.publish(run_id, {**RESULT, "trades": [trade]})
    path = f"/api/v1/backtests/runs/{run_id}"
    assert client.get(path).json()["config"]["product"] == product
    assert client.get(f"{path}/report").status_code == 200
    assert client.get(f"{path}/trades").json()["items"] == [trade]
    assert client.get(f"{path}/replay/fill_a").status_code == 200
    assert client.get("/api/v1/backtests/templates").json()["items"] == []
    for suffix, body in (
        ("rerun", {"request_key": "rerun"}),
        ("holdout", {"request_key": "holdout", "start": "2026-01-09", "end": "2026-01-11"}),
        ("extend", {"request_key": "extend", "end": "2026-01-11"}),
    ):
        response = client.post(f"{path}/{suffix}", json=body)
        assert response.status_code == 409, response.json()
        assert response.json() == {"detail": {"code": "PRODUCT_RETIRED"}}
    response = client.post(f"{path}/holdout/preflight", json={"start": "2026-01-09", "end": "2026-01-11"})
    assert response.json()["diagnostic"]["code"] == "PRODUCT_RETIRED"


def test_concurrent_archive_reader_waits_for_another_store_transaction(store):
    reader = RunStore.open_reader(store.path)
    attempting = Event()
    connected = Event()

    def read():
        attempting.set()
        with reader.connection() as db:
            connected.set()
            return db.execute("SELECT COUNT(*) FROM bt_runs").fetchone()[0]

    with ThreadPoolExecutor(1) as pool:
        with store.connection(write=True):
            read_job = pool.submit(read)
            assert attempting.wait(2)
            assert not connected.wait(0.1)
        assert read_job.result(timeout=2) == 0


def test_concurrent_duplicate_and_rerun(store):
    with ThreadPoolExecutor(8) as pool:
        runs = list(pool.map(lambda _: store.submit("same-request", CONFIG), range(16)))
    original = runs[0]["run_id"]
    assert {row["run_id"] for row in runs} == {original}
    with pytest.raises(BacktestError, match="BACKTEST_REQUEST_KEY_CONFLICT"):
        store.submit("same-request", {**CONFIG, "slippage_ticks": 1})
    assert store.claim()["run_id"] == original
    assert store.claim() is None
    assert store.admit(original, SNAPSHOT)
    assert store.publish(original, RESULT)
    after = store.rerun(original, "repeat-run")
    assert after["run_id"] != original and after["source_run_id"] == original
    assert store.rerun(original, "repeat-run")["run_id"] == after["run_id"]


def test_research_publication_uses_read_only_verified_snapshot(store, tmp_path):
    run_id = store.submit("research", CONFIG)["run_id"]
    assert store.claim()["run_id"] == run_id
    assert store.admit(run_id, SNAPSHOT)
    assert store.publish(run_id, RESULT)
    reader = RunStore.open_reader(store.path)
    publication = reader.research_publication(run_id)
    assert publication["snapshot"] == SNAPSHOT
    assert publication["run_id"] == run_id
    assert publication["equity"] == RESULT["equity"]
    with pytest.raises(BacktestError, match="BACKTEST_READ_ONLY"):
        reader.submit("forbidden", CONFIG)
    absent = tmp_path / "absent.db"
    with pytest.raises(FileNotFoundError):
        RunStore.open_reader(absent)
    assert not absent.exists()
    with store.connection(write=True) as database:
        database.execute("UPDATE bt_rows SET payload='{}' WHERE run_id=? AND kind='equity'", (run_id,))
    with pytest.raises(BacktestError, match="BACKTEST_RESULT_DIGEST_MISMATCH"):
        reader.research_publication(run_id)


@pytest.mark.parametrize("legacy", [False, True])
def test_fill_window_binds_run_contract_and_timestamp(store, client, legacy):
    run_id = store.submit("fill-window", CONFIG)["run_id"]
    assert store.claim()["run_id"] == run_id
    assert store.admit(run_id, SNAPSHOT)
    native = [
        {"contract": "FU2603", "native_trade_id": identity, "modeled_fill_at": at, "price": "2701.10"}
        for identity, at in (
            ("before", "2026-01-06T09:06:00+08:00"),
            ("first", "2026-01-06T09:06:00.01+08:00"),
            ("second", "2026-01-06T01:07:00Z"),
            ("later", "2026-01-06T09:07:00.01+08:00"),
        )
    ]
    assert store.publish(run_id, {**RESULT, "report": {"native_fills": native}})
    if legacy:
        with sqlite3.connect(store.path) as db:
            db.execute("DROP TABLE bt_native_fills")
            db.execute("DROP TABLE bt_native_fill_index")
    endpoint = f"/api/v1/backtests/runs/{run_id}/fills"
    window = {"contract": "FU2603", "after": "2026-01-06T01:06:00Z", "through": "2026-01-06T09:07:00+08:00"}
    reply = client.get(endpoint, params={**window, "limit": 1, "offset": 1})
    assert reply.status_code == 200
    result = reply.json()
    assert result["total"] == 2
    assert result["items"] == [native[2]]
    assert result["input_sha256"] == SNAPSHOT["input_sha256"]
    assert result["contract"] == "FU2603" and result["signal_frequency"] == "5m"
    assert client.get(endpoint, params={**window, "contract": "FU2701"}).status_code == 409
    assert client.get(endpoint, params={**window, "through": window["after"]}).status_code == 422
    assert client.get(endpoint, params={**window, "after": "2026-01-06T01:06:00"}).status_code == 422
    if not legacy:
        with sqlite3.connect(store.path) as db:
            db.execute("UPDATE bt_native_fills SET at='2026-02-01T01:06:00.010000+00:00' WHERE fill_id='first'")
        reply = client.get(endpoint, params=window)
        assert reply.status_code == 409
        assert reply.json()["detail"]["code"] == "BACKTEST_NATIVE_FILL_INDEX_INVALID"
        with sqlite3.connect(store.path) as db:
            db.execute("DELETE FROM bt_native_fills WHERE fill_id='first'")
        reply = client.get(endpoint, params=window)
        assert reply.status_code == 409
        assert reply.json()["detail"]["code"] == "BACKTEST_NATIVE_FILL_INDEX_INVALID"


def test_chart_fill_window_projects_native_session_bucket_without_changing_original(store, client, monkeypatch):
    from app.backtest_center import chart_fills

    def sessions(product, days):
        assert product == "fu" and days == {date(2026, 1, 6)}
        return {date(2026, 1, 6): [
            SessionWindow(datetime.fromisoformat("2026-01-05T21:00:00+08:00"),
                          datetime.fromisoformat("2026-01-05T23:00:00+08:00")),
        ]}

    monkeypatch.setattr(chart_fills, "read_chart_sessions", sessions)
    run_id = store.submit("chart-fill-window", {**CONFIG, "signal_frequency": "30m"})["run_id"]
    assert store.claim()["run_id"] == run_id
    assert store.admit(run_id, SNAPSHOT)
    fill = {
        "contract": "FU2603", "native_trade_id": "fill_night",
        "modeled_fill_at": "2026-01-05T21:30:00+08:00",
        "native_fill_at": "2026-01-05T21:31:00+08:00", "trading_day": "2026-01-06",
    }
    assert store.publish(run_id, {**RESULT, "report": {"native_fills": [fill]}})
    endpoint = f"/api/v1/backtests/runs/{run_id}/fills"
    params = {"contract": "FU2603", "after": "2026-01-05T21:00:00+08:00", "through": "2026-01-05T23:00:00+08:00"}
    plain = client.get(endpoint, params=params).json()
    anchored = client.get(endpoint, params={**params, "chart_anchors": True}).json()
    assert plain["items"] == [fill]
    assert anchored["items"] == [{**fill, "chart_bar_end": "2026-01-05T14:00:00+00:00"}]
    assert anchored["result_digest"] == plain["result_digest"]
    monkeypatch.setattr(chart_fills, "read_chart_sessions", lambda product, days: {})
    missing = client.get(endpoint, params={**params, "chart_anchors": True})
    assert missing.status_code == 409
    assert missing.json()["detail"]["code"] == "BACKTEST_FILL_CHART_ANCHOR_UNAVAILABLE"
    assert client.get(endpoint, params=params).json() == plain


def test_latest_chart_run_uses_exact_identity_and_actual_completion(store, client, monkeypatch):
    from app.backtest_center import store as store_module

    def admit(key, **changes):
        run_id = store.submit(key, {**CONFIG, **changes})["run_id"]
        assert store.claim()["run_id"] == run_id
        assert store.admit(run_id, SNAPSHOT)
        return run_id

    first = admit("submitted-first")
    later = admit("submitted-second")
    clock = "2026-01-10T10:00:00+00:00"
    monkeypatch.setattr(store_module, "_now", lambda: clock)
    assert store.publish(later, RESULT)
    clock = "2026-01-10T11:00:00+00:00"
    assert store.publish(first, RESULT)
    clock = "2026-01-10T12:00:00+00:00"
    assert store.publish(admit("different-period", signal_frequency="30m"), RESULT)
    assert store.publish(admit("different-strategy", strategy_id="newow_oscillation"), RESULT)
    assert store.publish(admit("different-product", product="i", contract="I2605"), RESULT)
    malformed = admit("no-completion-event")
    assert store.publish(malformed, RESULT)
    store.submit("still-queued", CONFIG)
    with store.connection(write=True) as db:
        db.execute("UPDATE bt_runs SET updated_at=? WHERE run_id=?", (clock, later))
        db.execute("DELETE FROM bt_events WHERE run_id=? AND status='SUCCEEDED'", (malformed,))

    path = "/api/v1/backtests/chart-runs/latest"
    query = {"product": "FU", "strategy_id": "newow_trend", "signal_frequency": "5m"}
    assert client.get(path, params=query).json() == {"result": {
        "run_id": first, "result_digest": store.get(first)["result_digest"], "product": "fu",
        "strategy_id": "newow_trend", "signal_frequency": "5m", "source": "local",
        "completed_at": "2026-01-10T11:00:00+00:00", "since": CONFIG["start"], "through": CONFIG["end"],
        "contracts": ["FU2603"],
    }}
    assert client.get(path, params={**query, "product": "ma"}).json() == {"result": None}
    with store.connection(write=True) as db:
        db.execute("UPDATE bt_events SET at=? WHERE run_id=? AND status='SUCCEEDED'",
                   ("2026-01-10T11:00:00+00:00", later))
    assert client.get(path, params=query).json()["result"]["run_id"] == max(first, later)


@pytest.mark.parametrize("legacy", [False, True])
def test_chart_fills_keep_source_and_bind_pnl_to_terminal_close(store, client, monkeypatch, legacy):
    from app.api import backtest_center
    from app.backtest_center import chart_fills, store as store_module

    published = RunStore(store.path.with_name("published.db"))
    monkeypatch.setattr(backtest_center, "default_store_path", lambda: published.path)
    client.app.state.develop_readonly = True
    day = date(2026, 1, 6)
    monkeypatch.setattr(chart_fills, "read_chart_sessions", lambda product, days: {
        day: [SessionWindow(datetime.fromisoformat("2026-01-06T09:00:00+08:00"),
                            datetime.fromisoformat("2026-01-06T11:30:00+08:00"))],
    })
    native = []
    for identity, at, effect in (("entry", "09:01", "OPEN"), ("partial", "09:06", "CLOSE"),
                                 ("terminal", "09:12", "CLOSE_TODAY"), ("ambiguous", "09:22", "CLOSE"),
                                 ("ambiguous-peer", "09:22", "CLOSE"), ("unlinked", "09:26", "CLOSE")):
        timestamp = f"{day}T{at}:00+08:00"
        native.append({"contract": "FU2603", "native_trade_id": identity, "modeled_fill_at": timestamp,
                       "native_fill_at": timestamp, "trading_day": day.isoformat(), "position_effect": effect})

    def publish(owner, name, result):
        run_id = owner.submit(name, CONFIG)["run_id"]
        assert owner.claim()["run_id"] == run_id
        assert owner.admit(run_id, SNAPSHOT)
        assert owner.publish(run_id, result)
        return run_id

    monkeypatch.setattr(store_module, "_now", lambda: "2026-01-10T10:00:00+00:00")
    publish(store, "local", RESULT)
    monkeypatch.setattr(store_module, "_now", lambda: "2026-01-10T11:00:00+00:00")
    trade = {**TRADE, "status": "CLOSED", "native_entry_id": "entry", "native_exit_ids": ["partial", "terminal"],
             "exit_at": native[2]["modeled_fill_at"], "net_pnl": "-51.20"}
    run_id = publish(published, "published", {**RESULT, "report": {"native_fills": native}, "trades": [
        trade,
        {**trade, "trade_id": "foreign", "contract": "FU2701", "net_pnl": "999.00"},
        {**trade, "trade_id": "ambiguous", "native_exit_ids": ["ambiguous", "ambiguous-peer"],
         "exit_at": native[3]["modeled_fill_at"], "net_pnl": "10.00"},
    ]})
    if legacy:
        with published.connection(write=True) as db:
            db.execute("DROP TABLE bt_native_fills")
            db.execute("DROP TABLE bt_native_fill_index")
    path = "/api/v1/backtests/chart-runs/latest"
    choice = client.get(path, params={"product": "fu", "strategy_id": "newow_trend", "signal_frequency": "5m"})
    assert choice.json()["result"]["source"] == "published"
    assert choice.json()["result"]["run_id"] == run_id
    endpoint = f"/api/v1/backtests/runs/{run_id}/fills"
    params = {"contract": "FU2603", "after": f"{day}T09:10:00+08:00", "through": f"{day}T09:30:00+08:00",
              "chart_anchors": True, "chart_source": "published", "expected_result_digest": choice.json()["result"]["result_digest"]}
    page = client.get(endpoint, params=params).json()
    assert page["strategy_id"] == "newow_trend"
    assert [(row["native_trade_id"], row.get("closed_trade_net_pnl")) for row in page["items"]] == [
        ("terminal", "-51.20"), ("ambiguous", None), ("ambiguous-peer", None), ("unlinked", None),
    ]
    early = client.get(endpoint, params={**params, "after": f"{day}T09:00:00+08:00", "through": params["after"]})
    assert [row.get("closed_trade_net_pnl") for row in early.json()["items"]] == [None, None]
    assert client.get(endpoint, params={**params, "chart_source": "local"}).status_code == 404
    stale = client.get(endpoint, params={**params, "expected_result_digest": "0" * 64})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "BACKTEST_RESULT_DIGEST_MISMATCH"
    assert client.get(endpoint, params={**params, "chart_anchors": False}).status_code == 422

    with published.connection(write=True) as db:
        db.execute("""
            UPDATE bt_rows SET payload=json_set(payload, '$.net_pnl', '7000.00')
            WHERE run_id=? AND kind='trades' AND identity=?
            """, (run_id, trade["trade_id"]))
    tampered = client.get(endpoint, params=params)
    assert tampered.status_code == 409
    assert tampered.json()["detail"]["code"] == "BACKTEST_RESULT_DIGEST_MISMATCH"
    if not legacy:
        opened = client.get(endpoint, params={**params, "after": f"{day}T09:00:00+08:00", "through": f"{day}T09:05:00+08:00"})
        assert opened.status_code == 200
        assert [row["native_trade_id"] for row in opened.json()["items"]] == ["entry"]


@pytest.mark.parametrize(("frequency", "endpoint_day"), [(BarFrequency.D1, 6), (BarFrequency.W1, 8)])
def test_chart_period_anchor_requires_physical_canonical_endpoint(monkeypatch, frequency, endpoint_day):
    from app.backtest_center import chart_fills

    day = date(2026, 1, 6)
    endpoint = date(2026, 1, endpoint_day)
    close = datetime.fromisoformat(f"{endpoint}T07:00:00+00:00")

    def calendar_week_facts(*, symbol, week_monday):
        assert symbol == "fu" and week_monday == date(2026, 1, 5)
        return tuple((date(2026, 1, index), index <= 8) for index in range(5, 12))

    def query_contract_trading_days(query):
        assert query == ContractTradingDayQuery("fu", "FU2603", frequency, endpoint, endpoint)
        return SimpleNamespace(bars=(SimpleNamespace(trading_day=endpoint, bar_end=close),))

    market = SimpleNamespace(calendar_week_facts=calendar_week_facts, query_contract_trading_days=query_contract_trading_days)
    sessions = {day: [SessionWindow(datetime.fromisoformat(f"{day}T01:00:00+00:00"),
                                   datetime.fromisoformat(f"{day}T07:00:00+00:00"))]}
    monkeypatch.setattr(chart_fills, "read_period_chart_anchors", lambda *args: (
        sessions, chart_fills._period_chart_anchors(market, *args),
    ))
    fill = {"native_fill_at": f"{day}T09:06:00+08:00", "trading_day": day.isoformat()}
    page = {"product": "fu", "contract": "FU2603", "signal_frequency": frequency, "items": [fill]}
    assert chart_fills.anchor_chart_fills(page)["items"] == [{**fill, "chart_bar_end": close.isoformat()}]
    market.query_contract_trading_days = lambda query: SimpleNamespace(bars=())
    assert chart_fills.anchor_chart_fills(page) == page

    def corrupt(query):
        raise MarketDataError("PARTITION_INTEGRITY_INVALID")

    market.query_contract_trading_days = corrupt
    with pytest.raises(BacktestError, match="BACKTEST_FILL_CHART_ANCHOR_UNAVAILABLE"):
        chart_fills.anchor_chart_fills(page)


def test_chart_anchor_keeps_closed_week_when_same_page_has_unpublished_week(monkeypatch):
    from app.backtest_center import chart_fills

    day, pending = date(2026, 1, 6), date(2026, 1, 13)
    closed_week = date(2026, 1, 9)
    end = datetime.fromisoformat(f"{closed_week}T07:00:00+00:00")

    def calendar_week_facts(*, symbol, week_monday):
        return tuple((week_monday + timedelta(days=offset), offset < 5) for offset in range(7))

    def query_contract_trading_days(query):
        if query.since != closed_week or query.through != closed_week:
            raise MarketDataError("QUERY_WINDOW_EMPTY")
        return SimpleNamespace(bars=(SimpleNamespace(trading_day=closed_week, bar_end=end),))

    market = SimpleNamespace(calendar_week_facts=calendar_week_facts, query_contract_trading_days=query_contract_trading_days)
    sessions = {date_: [SessionWindow(datetime.fromisoformat(f"{date_}T01:00:00+00:00"),
                                     datetime.fromisoformat(f"{date_}T07:00:00+00:00"))] for date_ in (day, pending)}
    monkeypatch.setattr(chart_fills, "read_period_chart_anchors", lambda *args: (
        sessions, chart_fills._period_chart_anchors(market, *args),
    ))
    fills = [{"native_trade_id": identity, "native_fill_at": f"{date_}T09:06:00+08:00", "trading_day": date_.isoformat()}
             for identity, date_ in (("complete", day), ("pending", pending))]
    page = {"product": "fu", "contract": "FU2603", "signal_frequency": "1w", "items": fills, "total": 2}
    assert chart_fills.anchor_chart_fills(page) == {**page, "items": [
        {**fills[0], "chart_bar_end": end.isoformat()}, fills[1],
    ]}


def test_cancel_publish_and_restart_readback(store):
    first = store.submit("first", CONFIG)["run_id"]
    second = store.submit("after", CONFIG)["run_id"]
    store.claim()
    store.admit(first, SNAPSHOT)
    first_terminal = store.cancel(first)
    assert first_terminal["status"] == "CANCELING"
    assert not store.publish(first, RESULT)
    assert store.result(first) is None
    assert store.claim()["run_id"] == second
    store.admit(second, SNAPSHOT)
    assert store.publish(second, RESULT)

    reopened = RunStore(store.path)
    reopened.recover()
    assert reopened.get(first)["status"] == "CANCELED"
    assert reopened.get(second)["status"] == "SUCCEEDED"
    assert reopened.result(second)["trades"] == [TRADE]
    assert reopened.cancel(second)["status"] == "SUCCEEDED"
    assert reopened.claim() is None


def test_publication_is_all_or_nothing_and_no_redispatch_after_unknown(store, monkeypatch):
    run_id = store.submit("publish", CONFIG)["run_id"]
    store.claim()
    store.admit(run_id, SNAPSHOT)
    with pytest.raises(sqlite3.IntegrityError):
        store.publish(run_id, {**RESULT, "trades": [TRADE, TRADE]})
    assert store.get(run_id)["status"] == "RUNNING"
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM bt_rows").fetchone()[0] == 0
    real_publish = store.publish

    def commit_then_disconnect(identifier, result):
        assert real_publish(identifier, result)
        raise sqlite3.OperationalError("test unknown outcome")

    monkeypatch.setattr(store, "publish", commit_then_disconnect)
    Worker(Settings(store.path, None, None), store)._publish(run_id, RESULT)
    store.recover()
    assert store.get(run_id)["status"] == "SUCCEEDED"
    assert store.claim() is None


def test_workspace_api_keeps_template_snapshot_and_result_identity(client, store):
    items = client.get("/api/v1/backtests/eligibility").json()["items"]
    from app.services.strategy_center.catalog import CATALOG
    assert {item["strategy_id"] for item in items} == set(CATALOG)
    v5, = (item for item in items if item["strategy_id"] == "subing_v5")
    assert v5["reason"] == "SUBING_V5_RESEARCH_ONLY"
    assert set(v5["links"].values()) == {"/strategies/subing_v5?tab=detail&section=performance"}
    assert "subing_portfolio_16" not in CATALOG
    request = dict(strategy_id="subing_v5", product="jm", signal_frequency="15m", start="2023-01-03", end="2024-03-29")
    check = client.post("/api/v1/backtests/preflight", json=request).json()
    assert check["status"] == "BLOCKED" and check["diagnostic"]["code"] == v5["reason"]
    assert len({item["strategy_id"] for item in items}) == 7
    fusion, = (item for item in items if item["strategy_id"] == "bd_luyao")
    assert (fusion["formula_version"], fusion["signal_frequency"], fusion["status"]) == (
        "bd_luyao_trend_30m_v1", "30m", "TRIAL")
    choices = client.get("/api/v1/backtests/eligibility").json()["guided"]
    assert [(row["product"], row["frequencies"]) for row in choices
            if row["strategy_id"] == "bd_luyao"] == [(p, ["30m"]) for p in ("rb", "ur", "i", "jm")]
    for key in ("bd_dual_tranche", "luyao_price_action", "luyao_mechanical"):
        assert not any(x["strategy_id"] == key for x in choices + items)
        request = {"strategy_id": key, "product": "jm", "signal_frequency": "30m",
                   "start": "2025-03-03", "end": "2025-04-11"}
        preflight = client.post("/api/v1/backtests/preflight", json=request).json()
        assert preflight["status"] == "BLOCKED" and preflight["diagnostic"]["code"] == "STRATEGY_ARCHIVED"
    v5 = dict(request, strategy_id="subing_v5", product="jm", signal_frequency="15m")
    check = client.post("/api/v1/backtests/preflight", json=v5).json()
    assert check["status"] == "BLOCKED" and check["diagnostic"]["code"] == "SUBING_V5_RESEARCH_ONLY"
    assert client.put("/api/v1/backtests/templates/fu", json={"name": "原", "config": CONFIG},
                      headers={"Origin": "http://127.0.0.1:5175"}).status_code == 200
    original = client.post("/api/v1/backtests/runs", json={"config": CONFIG, "request_key": "first"}).json()
    a = original["run_id"]
    assert client.put("/api/v1/backtests/templates/fu", json={
        "name": "新", "config": {**CONFIG, "initial_capital": "200000"}
    }).status_code == 200
    assert client.get(f"/api/v1/backtests/runs/{a}").json()["config"]["initial_capital"] == "100000"
    assert client.post("/api/v1/backtests/runs", json={
        "config": {**CONFIG, "rqdatac_uri": "disabled"}, "request_key": "invalid"
    }).status_code == 422
    assert client.post(f"/api/v1/backtests/runs/{a}/cancel", headers={
        "origin": "https://unrelated.example",
    }).status_code == 403
    store.claim()
    store.admit(a, SNAPSHOT)
    store.publish(a, RESULT)
    b = store.submit("second", CONFIG)["run_id"]
    store.claim()
    store.admit(b, SNAPSHOT)
    store.publish(b, {**RESULT, "trades": []})
    assert client.get("/api/v1/backtests/runs?product=FU&status=SUCCEEDED").json()["latest_success"]["run_id"] == b
    assert client.get(f"/api/v1/backtests/runs/{a}/trades?offset=0&limit=1").json()["items"] == [TRADE]
    assert client.get(f"/api/v1/backtests/runs/{a}/trades?offset=1&limit=1").json()["items"] == []
    replay = client.get(f"/api/v1/backtests/runs/{a}/replay/fill_a").json()
    assert replay["available"] and replay["revision"] == "a" * 64
    assert [marker["kind"] for marker in replay["markers"]] == ["BUILD", "ENTRY"]
    assert replay["markers"][1]["event_at"] == TRADE["entry_at"]
    assert replay["bars"][-1]["in_position"] is True
    assert client.get(f"/api/v1/backtests/runs/{b}/replay/fill_a").status_code == 404


def test_queue_limit_and_superseded_publication(store, monkeypatch):
    monkeypatch.setattr("app.backtest_center.store.QUEUE_LIMIT", 2)
    old = store.submit("old", CONFIG)["run_id"]
    new = store.submit("new", CONFIG)["run_id"]
    with pytest.raises(BacktestError, match="BACKTEST_QUEUE_FULL"):
        store.submit("over-budget", CONFIG)
    store.claim()
    store.claim()
    for run_id in (old, new):
        store.admit(run_id, SNAPSHOT)
    assert store.publish(new, RESULT)
    assert store.publish(old, RESULT)
    assert store.list(offset=0, limit=10)["latest_success"]["run_id"] == new


def test_worker_reports_missing_engine_without_market_or_alternative(store):
    run = store.submit("missing", CONFIG)
    worker = Worker(Settings(store.path, None, None), store)
    assert store.claim()["run_id"] == run["run_id"]
    with pytest.raises(BacktestError, match="PLUS_PYTHON_UNAVAILABLE"):
        worker._execute(run, -1)


def test_isolated_process_admission_is_committed_before_publication(store, monkeypatch, tmp_path):
    entry = tmp_path / "entry.py"
    entry.write_text(f"""
import hashlib, json, pathlib, sys, time
out = pathlib.Path(sys.argv[1])
req = json.loads((out / "request.json").read_text())
identity = req["identity"]
snapshot = {{**{SNAPSHOT!r}, **identity}}
(out / "admission.tmp").write_text(json.dumps(snapshot))
(out / "admission.tmp").rename(out / "admission.json")
while not (out / "admission.ok").exists():
    time.sleep(.01)
serialized = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
(out / "result.json").write_text(json.dumps({{
    "run_id": req["run_id"], "snapshot_sha256": hashlib.sha256(serialized.encode()).hexdigest(),
    "result": {RESULT!r},
}}))
""")
    monkeypatch.setattr("app.backtest_center.worker._ENTRY", entry)
    monkeypatch.setattr(Settings, "code_identity", lambda _, strategy_id: {"code_revision": "c" * 40, "code_sha256": "d" * 64})
    worker = Worker(Settings(store.path, Path(sys.executable), tmp_path), store)
    store.submit("process", CONFIG)
    run = store.claim()
    with (tmp_path / "worker-test.lock").open("wb") as fd:
        worker._execute(run, fd.fileno())
    saved = store.get(run["run_id"])
    assert saved["status"] == "SUCCEEDED"
    assert saved["snapshot"]["input_sha256"] == SNAPSHOT["input_sha256"]


def test_delay_parameter_is_named_and_bounded(client, store):
    from app.backtest_center.contracts import RunConfig, admission_code

    wrong_delay = client.post("/api/v1/backtests/runs", json={
        "request_key": "fractional", "config": {**CONFIG, "parameters": {"execution_delay_minutes": 1.1}},
    })
    assert wrong_delay.status_code == 422
    run = client.post("/api/v1/backtests/runs", json={
        "request_key": "delay", "config": {**CONFIG, "parameters": {"execution_delay_minutes": 2}},
    }).json()
    assert store.get(run["run_id"])["config"]["parameters"] == {"execution_delay_minutes": "2"}
    assert admission_code(RunConfig.model_validate(run["config"])) is None
    unsupported = RunConfig.model_validate({**CONFIG, "parameters": {"unreviewed_formula_parameter": 1}})
    assert admission_code(unsupported) == "STRATEGY_PARAMETERS_UNSUPPORTED"


def test_archive_readable_cannot_create_or_rerun(client, store):
    from app.backtest_center.contracts import admission_code
    for old in ("bd_dual_tranche", "luyao_price_action", "luyao_mechanical"):
        config = dict(CONFIG, strategy_id=old, product="jm", contract="JM2601", signal_frequency="30m")
        archived = RunConfig.model_validate(config)
        assert admission_code(archived) == "STRATEGY_ARCHIVED"
        if old == "bd_dual_tranche":
            assert archived.formula_version == "bd_dual_tranche_30m_v1"
            assert archived.profile_id == "bd_lecture_research_v1"
        response = client.post("/api/v1/backtests/runs", json={"config": config, "request_key": old})
        assert response.status_code == 409 and response.json()["detail"]["code"] == "STRATEGY_ARCHIVED"
        assert client.put("/api/v1/backtests/templates/" + old, json={"name": old, "config": config}).status_code == 409
        store.save_template(old, "old", RunConfig.model_validate(CONFIG))
        with store.connection(write=True) as db:
            db.execute("UPDATE bt_templates SET config=? WHERE template_id=?", (archived.model_dump_json(), old))
        assert client.put("/api/v1/backtests/templates/" + old, json={"name": old, "config": CONFIG}).status_code == 409
        assert next(t for t in store.templates() if t["template_id"] == old)["config"]["strategy_id"] == old
        # Seed a terminal row representing a pre-retirement archive.
        key = store.submit("fixture-" + old, CONFIG)["run_id"]
        store.claim()
        store.finish_stopped(key, "OLD_RUN")
        with store.connection(write=True) as db:
            db.execute("UPDATE bt_runs SET config=? WHERE run_id=?", (archived.model_dump_json(), key))
        assert client.get(f"/api/v1/backtests/runs/{key}").json()["config"]["strategy_id"] == old
        assert client.post(f"/api/v1/backtests/runs/{key}/rerun", json={"request_key": "rerun-" + old}).status_code == 409
    assert not store.has_active_runs()


def test_bd_luyao_admission_requires_exact_scope_and_guided_proof(client):
    from app.backtest_center.contracts import admission_code
    config = dict(CONFIG, strategy_id="bd_luyao", product="i", contract="I2605", signal_frequency="30m",
                  initial_capital="1000000", slippage_ticks=1)
    assert admission_code(RunConfig.model_validate(config)) is None
    response = client.post("/api/v1/backtests/runs", json={"config": config, "request_key": "no-proof"})
    assert response.json()["detail"]["code"] == "PLUS_SIGNAL_SELECTION_REQUIRED"
    assert client.put("/api/v1/backtests/templates/fusion", json={"name": "F", "config": config}).status_code == 409
    for override in ({"signal_frequency": "5m"}, {"product": "fu", "contract": "FU2603"},
                     {"profile_id": "unverified"}, {"parameters": {"execution_delay_minutes": 1}},
                     {"initial_capital": "500000"}, {"slippage_ticks": 0}, {"commission_multiplier": 0}):
        assert admission_code(RunConfig.model_validate({**config, **override})) in (
            "STRATEGY_COMBINATION_UNVERIFIED", "STRATEGY_FORMULA_OR_PROFILE_UNVERIFIED")


def test_bd_rollover_requires_every_open_lot_to_reconcile():
    from app.backtest_center.codec import digest
    from app.backtest_center.contracts import BD_EXECUTION_POLICY
    from app.backtest_center.worker import _interruption

    marked_at = "2026-05-15T15:30:00+08:00"
    entered = "2026-05-14T10:01:00+08:00"
    snapshot = {"execution_policy": BD_EXECUTION_POLICY, "physical_contract": "RB2605",
                "contract_expiry": "2026-05-15", "evaluation_trading_days": ["2026-05-15"], "contract_multiplier": 10}
    lot = {"contract": "RB2605", "direction": "SHORT", "mark_price": "3000", "marked_at": marked_at,
           "status": "OPEN", "entry_at": entered, "sleeve": "core", "quantity": 2, "entry_price": "3001",
           "unrealized_pnl": "20", "native_entry_id": "a"}
    other = {**lot, "native_entry_id": "b", "sleeve": "tactical", "quantity": 1, "entry_price": "3002"}
    evidence = {"status": "ROLLOVER_INTERRUPTED", "contract": "RB2605", "trading_day": "2026-05-15",
                "mark_price": "3000", "marked_at": marked_at, "quantity": 3, "direction": "SHORT", "entry_at": entered,
                "entry_price": "3001.33333333", "unrealized_pnl": "40", "lots": [lot, other]}
    message = {"run_id": "x", "snapshot_sha256": digest(snapshot), "interruption": evidence}
    assert _interruption(message, "x", snapshot) == evidence
    other["native_entry_id"] = "a"
    with pytest.raises(BacktestError, match="BACKTEST_INTERRUPTION_EVIDENCE_INVALID"):
        _interruption(message, "x", snapshot)


def test_performance_filter_orders_exact_positive_returns_with_closed_trades(store):
    for index, (net, count) in enumerate((
        ("0.100000000000000000001", 1), ("0.100000000000000000002", 2),
        ("0.9", 0), ("-0.3", 3), ("0", 1),
    )):
        run_id = store.submit(f"sort-{index}", CONFIG)["run_id"]
        store.claim()
        store.admit(run_id, SNAPSHOT)
        store.publish(run_id, {**RESULT, "summary": {"metrics": {
            "net_return": {"value": net}, "trade_count": {"value": count},
        }}})
    page = store.list(offset=0, limit=10, sort="net_return")
    assert page["total"] == 2 and page["counts"]["SUCCEEDED"] == 5
    assert [row["summary"]["metrics"]["trade_count"]["value"] for row in page["items"]] == [2, 1]


def test_changed_submitted_bundle_is_fenced_before_starting_a_process(tmp_path, monkeypatch):
    settings = Settings(tmp_path / "ledger.db", Path(sys.executable), tmp_path)
    monkeypatch.setattr(Settings, "code_identity", lambda _, strategy_id: {"code_revision": "c" * 40, "code_sha256": "d" * 64})
    store = RunStore(settings.path, settings.submission)
    store.submit("before-updated-bundle", CONFIG)
    (tmp_path / "trading_dates.npy").touch()
    with pytest.raises(BacktestError, match="BACKTEST_SUBMITTED_DATA_CHANGED"):
        Worker(settings, store)._execute(store.claim(), -1)


def test_running_cancel_waits_for_the_isolated_process_to_exit(store, monkeypatch, tmp_path):
    from time import monotonic, sleep

    entry = tmp_path / "blocked_engine.py"
    entry.write_text("""
import pathlib, sys, time
out = pathlib.Path(sys.argv[1])
(out / "engine-started").touch()
while True:
    time.sleep(.05)
""")
    monkeypatch.setattr("app.backtest_center.worker._ENTRY", entry)
    monkeypatch.setattr(Settings, "code_identity", lambda _, strategy_id: {"code_revision": "c" * 40, "code_sha256": "d" * 64})
    worker = Worker(Settings(store.path, Path(sys.executable), tmp_path), store)
    identifier = store.submit("cancel-real-subprocess", CONFIG)["run_id"]
    worker.start()
    try:
        end = monotonic() + 5
        while not list(tmp_path.glob("plus-*/engine-started")) and monotonic() < end:
            sleep(.02)
        assert list(tmp_path.glob("plus-*/engine-started"))
        assert store.cancel(identifier)["status"] == "CANCELING"
        while store.get(identifier)["status"] == "CANCELING" and monotonic() < end:
            sleep(.02)
        assert store.get(identifier)["status"] == "CANCELED"
        assert not list(tmp_path.glob("plus-*/engine-started"))
        assert store.result(identifier) is None
    finally:
        worker.close()


def test_archive_events_follow_atomic_commit_and_recovery(client, store):
    original = store.submit("without-result", CONFIG)["run_id"]
    store.claim()
    store.admit(original, SNAPSHOT)
    store.phase(original, "PUBLISHING")
    store.phase(original, "PUBLISHING")
    with pytest.raises(sqlite3.IntegrityError):
        store.publish(original, {**RESULT, "trades": [TRADE, TRADE]})
    assert client.get(f"/api/v1/backtests/runs/{original}/report").status_code == 409

    reopened = RunStore(store.path)
    reopened.recover()
    events = client.get(f"/api/v1/backtests/runs/{original}/events").json()["items"]
    assert [row["phase"] for row in events] == [
        "QUEUED", "CHECKING_INPUT", "EXECUTING_PLUS", "PUBLISHING", "RECOVERY",
    ]
    assert events[-1]["status"] == "FAILED"
    assert events[-1]["diagnostic"] == "BACKTEST_INTERRUPTED_BEFORE_PUBLICATION"
    assert client.get("/api/v1/backtests/runs/absent/events").status_code == 404

    later = store.rerun(original, "second-attempt")["run_id"]
    store.claim()
    store.admit(later, SNAPSHOT)
    assert store.publish(later, RESULT)
    assert store.cancel(later)["status"] == "SUCCEEDED"
    events = client.get(f"/api/v1/backtests/runs/{later}/events").json()
    assert events["run_id"] == later
    assert [row["status"] for row in events["items"]] == ["QUEUED", "RUNNING", "RUNNING", "SUCCEEDED"]


def test_rollover_interruption_survives_restart_without_publishing_a_result(client, store):
    run_id = store.submit("expired-position", CONFIG)["run_id"]
    store.claim()
    assert store.admit(run_id, {**SNAPSHOT, "physical_contract": "FU2603"})
    evidence = {
        "status": "ROLLOVER_INTERRUPTED", "contract": "FU2603", "trading_day": "2026-01-06",
        "marked_at": VALUATION, "mark_price": "2700", "quantity": 1, "direction": "LONG",
        "entry_at": TRADE["entry_at"], "entry_price": TRADE["entry_price"], "unrealized_pnl": "-10",
    }

    with store.connection(write=True) as db:
        db.execute("""CREATE TRIGGER interrupt_insert_failure
            BEFORE INSERT ON bt_run_interruptions
            BEGIN SELECT raise(ABORT, 'test interruption rollback'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="test interruption rollback"):
        store.finish_stopped(run_id, "ROLLOVER_INTERRUPTED", interruption=evidence)
    assert store.get(run_id)["status"] == "RUNNING"
    assert store.events(run_id)["items"][-1]["phase"] == "EXECUTING_PLUS"
    with store.connection(write=True) as db:
        db.execute("DROP TRIGGER interrupt_insert_failure")
    store.finish_stopped(run_id, "ROLLOVER_INTERRUPTED", interruption=evidence)

    reopened = RunStore(store.path)
    reopened.recover()
    assert reopened.get(run_id)["interruption"] == evidence
    detail = client.get(f"/api/v1/backtests/runs/{run_id}").json()
    assert (detail["status"], detail["diagnostic"], detail["interruption"]) == ("FAILED", evidence["status"], evidence)
    assert detail["summary"] is None
    assert detail["can_extend"] is False
    assert reopened.result(run_id) is None
    assert reopened.extension_source(run_id) is None
    assert client.get(f"/api/v1/backtests/runs/{run_id}/report").json() == {
        "detail": {"code": "BACKTEST_RESULT_UNAVAILABLE"},
    }
    assert reopened.events(run_id)["items"][-1]["diagnostic"] == evidence["status"]


@pytest.mark.parametrize(("snapshot_contract", "canceled", "diagnostic"), [
    ("FU2604", False, "ROLLOVER_INTERRUPTED"),
    (None, False, "ROLLOVER_INTERRUPTED"),
    ("FU2603", False, "PLUS_RUN_FAILED"),
    ("FU2603", True, "ROLLOVER_INTERRUPTED"),
])
def test_rollover_evidence_requires_a_matching_admitted_failed_run(store, snapshot_contract, canceled, diagnostic):
    run_id = store.submit("unbound-rollover", CONFIG)["run_id"]
    store.claim()
    if snapshot_contract:
        store.admit(run_id, {**SNAPSHOT, "physical_contract": snapshot_contract})
    if canceled:
        store.cancel(run_id)

    store.finish_stopped(run_id, diagnostic, interruption={"status": "ROLLOVER_INTERRUPTED", "contract": "FU2603"})

    run = store.get(run_id)
    assert run["status"] == ("CANCELED" if canceled else "FAILED")
    assert run["interruption"] is None
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM bt_run_interruptions").fetchone()[0] == 0


def test_partial_native_legs_and_rollover_stay_on_original_contract(client, store):
    trade = {
        **TRADE, "trade_id": "roll", "status": "ROLLOVER_INTERRUPTED", "quantity": 3,
        "mark_price": "2702", "exit_at": None, "unrealized_pnl": "2",
        "native_entry_ids": ["entry1", "entry2"], "native_exit_ids": ["exit1"],
    }
    legs = [
        ("entry1", "OPEN", 1, "2026-01-06T09:06:00+08:00"),
        ("entry2", "OPEN", 2, "2026-01-06T09:07:00+08:00"),
        ("exit1", "CLOSE_TODAY", 1, "2026-01-06T09:08:00+08:00"),
    ]
    fills = [
        {"native_trade_id": fill_id, "contract": "FU2603", "position_effect": effect, "quantity": quantity,
         "modeled_fill_at": at, "signal_id": f"signal-{fill_id}", "price": "2700"}
        for fill_id, effect, quantity, at in legs
    ]
    foreign = {**fills[2], "contract": "FU2605"}
    matching_bars = [dict(bar, contract="FU2603", input_sha256=SNAPSHOT["input_sha256"]) for bar in RESULT["bars"]]
    other_bar = {**matching_bars[-1], "contract": "FU2605", "close": "4444"}
    markers = [
        {"at": RESULT["bars"][0]["at"], "kind": "BUILD", "contract": "FU2603"},
        {"at": RESULT["bars"][0]["at"], "kind": "BUILD", "contract": "FU2605"},
    ]
    run_id = store.submit("legs", CONFIG)["run_id"]
    store.claim()
    store.admit(run_id, SNAPSHOT)
    store.publish(run_id, {**RESULT, "bars": [other_bar, *matching_bars], "markers": markers, "trades": [trade], "report": {
        "native_fills": [foreign, *fills], "attempts": [{"signal_id": f"signal-{item[0]}"} for item in legs],
    }})
    replay = client.get(f"/api/v1/backtests/runs/{run_id}/replay/roll").json()
    assert replay["available"] and replay["contract"] == "FU2603"
    assert replay["input_sha256"] == SNAPSHOT["input_sha256"]
    assert replay["native_fills"] == fills and len(replay["attempts"]) == 3
    assert all(bar["contract"] == "FU2603" for bar in replay["bars"])
    assert [item["kind"] for item in replay["markers"]] == ["BUILD", "ENTRY", "ENTRY", "EXIT", "VALUATION"]
    assert [item["quantity"] for item in replay["markers"] if item.get("native_trade_id")] == [1, 2, 1]
    assert replay["markers"][-1]["event_at"] == trade["marked_at"]
    assert replay["bars"][-1]["in_position"]


@pytest.mark.parametrize("failure", ["no-bars", "other-contract", "other-input", "bad-result-hash"])
def test_replay_refuses_unbound_chart_and_preserves_the_archived_trade(client, store, failure):
    changes = {
        "no-bars": [],
        "other-contract": [dict(bar, contract="FU2605") for bar in RESULT["bars"]],
        "other-input": [dict(bar, input_sha256="foreign") for bar in RESULT["bars"]],
        "bad-result-hash": RESULT["bars"],
    }
    run_id = store.submit(failure, CONFIG)["run_id"]
    store.claim()
    store.admit(run_id, SNAPSHOT)
    store.publish(run_id, {**RESULT, "bars": changes[failure]})
    if failure == "bad-result-hash":
        with store.connection(write=True) as db:
            db.execute("UPDATE bt_rows SET payload='{}' WHERE run_id=? AND kind='bars' AND seq=0", (run_id,))
    replay = client.get(f"/api/v1/backtests/runs/{run_id}/replay/fill_a").json()
    assert replay["trade"] == TRADE and not replay["available"] and not replay["bars"] and not replay["markers"]
    assert replay["reason"] == ("RUN_CHART_EVIDENCE_MISMATCH" if failure in ("other-input", "bad-result-hash")
                                else "RUN_CHART_WINDOW_UNAVAILABLE")


@pytest.mark.parametrize("primary_contract", ["FU2603", "FU2604"])
def test_worker_acknowledges_rollover_only_with_the_configured_primary_contract(
    store, tmp_path, monkeypatch, primary_contract
):
    from app.backtest_center.rollover_trial import POLICY

    config = RunConfig.model_validate(CONFIG)
    old, new = config.contract, "FU2604"
    segments = [
        {"contract": old, "start": "2026-01-06", "end": "2026-01-06"},
        {"contract": new, "start": "2026-01-07", "end": "2026-01-08"},
    ]
    monkeypatch.setattr(Settings, "bundle_signature", lambda self, contract, strategy_id, **_: contract)
    proof = {
        "data_revision": SNAPSHOT["data_revision"],
        "input_sha256": SNAPSHOT["input_sha256"],
        "rollover": {
            "policy": POLICY, "code_sha256": "c" * 64, "segments": segments,
            "legs": [
                {"config": {"contract": contract, "strategy_id": config.strategy_id}, "bundle_signature": contract}
                for contract in (old, new)
            ],
        },
    }
    snapshot = {
        **SNAPSHOT, "physical_contract": primary_contract, "physical_contracts": [old, new],
        "contract_segments": segments, "rollover_policy": POLICY, "rollover_code_sha256": "c" * 64,
    }
    run_id = store.submit("rollover-admission", CONFIG)["run_id"]
    assert store.claim()["run_id"] == run_id
    (tmp_path / "admission.json").write_text(json.dumps(snapshot))
    ack = tmp_path / "admission.ok"

    class Engine:
        def poll(self):
            return 0 if ack.exists() else None

    worker = Worker(Settings(store.path, None, None), store)
    submitted = {"bundle_signature": old, "selection_proof": proof}
    if primary_contract == old:
        assert worker._monitor(Engine(), tmp_path, run_id, None, submitted, config) == snapshot
        assert ack.is_file()
        assert store.get(run_id)["snapshot"] == snapshot
    else:
        with pytest.raises(BacktestError, match="BACKTEST_PREFLIGHT_INPUT_CHANGED"):
            worker._monitor(Engine(), tmp_path, run_id, None, submitted, config)
        assert not ack.exists()
        assert store.get(run_id)["snapshot"] is None


def test_rollover_publication_is_bound_to_each_physical_contract_and_settlement(store, client):
    from app.backtest_center.rollover_trial import POLICY, settlement_attribution

    old, new = "FU2603", "FU2604"
    first, second = "2026-01-06", "2026-01-07"
    snapshot = {**SNAPSHOT, "physical_contract": old, "rollover_policy": POLICY,
                "physical_contracts": [old, new], "contract_segments": [
                    {"contract": old, "start": first, "end": first},
                    {"contract": new, "start": second, "end": second},
                ]}

    def fill(contract, identity, day, clock, price, effect, side):
        return {"contract": contract, "native_trade_id": identity, "trading_day": day,
                "modeled_fill_at": f"{day}T{clock}:00+08:00", "quantity": 1,
                "position_effect": effect, "price": price, "side": side, "fee": "1"}

    def bar(contract, day, clock, price):
        return {"contract": contract, "trading_day": day, "at": f"{day}T{clock}:00+08:00",
                **dict.fromkeys(("open", "high", "low", "close"), price)}

    def settlement(day, contract, equity, marks, fills, previous_positions, positions):
        settlement_attribution(marks, fills, previous_positions)
        return {"trading_day": day, "at": f"{day}T15:00:00+08:00", "contract": contract,
                "settlement_price": next(mark["settlement"] for mark in marks if mark["contract"] == contract),
                "marks": marks, "positions": positions,
                "after": {"native_equity": {"repr": equity}, "native_position": positions}}

    old_entry = fill(old, "old-build", first, "09:06", "100", "OPEN", "BUY")
    old_close = fill(old, "old-close", second, "09:06", "104", "CLOSE", "SELL")
    new_entry = fill(new, "new-build", second, "09:11", "200", "OPEN", "BUY")
    old_close.update(role="ROLL_CLOSE_OLD", native_fill_at=f"{second}T09:07:00+08:00",
                     positions_before={old: 1}, positions_after={})
    new_entry.update(role="ROLL_OPEN_NEW", native_fill_at=f"{second}T09:12:00+08:00",
                     signal_available_at=f"{second}T09:10:02+08:00", positions_before={}, positions_after={new: 1})
    switches = [{"old_contract": old, "new_contract": new, "trading_day": second,
                 "old_close": old_close, "new_entry": new_entry, "switch_at": f"{second}T09:00:00+08:00",
                 "old_flat_at": old_close["native_fill_at"], "outcome": "REOPENED"}]
    marks = [{"contract": old, "settlement": "105", "previous_settlement": "102", "quantity": 0},
             {"contract": new, "settlement": "203", "previous_settlement": "199", "quantity": 1}]
    report = {"native_fills": [old_entry, old_close, new_entry], "rollovers": switches,
              "native_analysis_source": "rqalpha-plus/sys_analyser", "evaluation_initial_equity": "100000",
              "native_settlements": [
                  settlement(first, old, "100019", [{"contract": old, "settlement": "102",
                             "previous_settlement": "98", "quantity": 1}], [old_entry], {}, {old: 1}),
                  settlement(second, new, "100067", marks, [old_close, new_entry], {old: 1}, {new: 1}),
              ]}
    old_trade = {"trade_id": "old-trade", "contract": old, "status": "CLOSED", "native_entry_id": "old-build",
                 "native_exit_id": "old-close", "entry_at": old_entry["modeled_fill_at"],
                 "exit_at": old_close["modeled_fill_at"]}
    new_trade = {"trade_id": "new-trade", "contract": new, "status": "OPEN", "native_entry_id": "new-build",
                 "entry_at": new_entry["modeled_fill_at"], "marked_at": f"{second}T15:00:00+08:00"}
    result = {"summary": {"rollovers": switches}, "report": report, "trades": [old_trade, new_trade], "markers": [],
              "equity": [{"trading_day": day, "at": f"{day}T15:00:00+08:00", "equity": equity, "drawdown": "0"}
                         for day, equity in ((first, "100019"), (second, "100067"))],
              "bars": [bar(old, first, "09:10", "101"), bar(old, second, "09:10", "104"),
                       bar(new, second, "09:15", "201"), bar(new, second, "15:00", "203")]}
    run_id = store.submit("rollover-publication", CONFIG)["run_id"]
    assert store.claim()["run_id"] == run_id
    assert store.admit(run_id, snapshot)
    with pytest.raises(BacktestError, match="BACKTEST_ROLLOVER_PUBLICATION_INVALID"):
        store.publish(run_id, {**result, "trades": [{**old_trade, "native_exit_id": "new-build"}, new_trade]})
    too_early = {**new_entry, "signal_available_at": old_close["native_fill_at"]}
    with pytest.raises(BacktestError, match="BACKTEST_ROLLOVER_PUBLICATION_INVALID"):
        store.publish(run_id, {**result, "report": {**report, "native_fills": [old_entry, old_close, too_early],
                                                  "rollovers": [{**switches[0], "new_entry": too_early}]}})
    assert store.get(run_id)["status"] == "RUNNING"
    assert store.publish(run_id, result)
    endpoint = f"/api/v1/backtests/runs/{run_id}"

    for trade in (old_trade, new_trade):
        replay = client.get(f"{endpoint}/replay/{trade['trade_id']}").json()
        assert replay["available"] and replay["contract"] == trade["contract"]
        assert {row["contract"] for row in replay["bars"] + replay["native_fills"]} == {trade["contract"]}

    reply = client.get(f"{endpoint}/settlements/{second}")
    assert reply.status_code == 200
    day = reply.json()
    assert day["change"] == "48" and day["fees"] == "2" and day["contract"] == new
    assert [mark["net"] for mark in day["settlement"]["marks"]] == ["19.00000000", "29.00000000"]
    assert day["trade_links"] == {"old-close": old_trade, "new-build": new_trade}
    assert day["bars_by_contract"] == {old: [result["bars"][1]], new: result["bars"][2:]}

    window = {"after": f"{second}T09:00:00+08:00", "through": f"{second}T10:00:00+08:00"}
    assert client.get(f"{endpoint}/fills", params={**window, "contract": new}).json()["items"] == [new_entry]
    assert client.get(f"{endpoint}/fills", params={**window, "contract": "FU2605"}).status_code == 409
    assert read_published_runs(store.path, date.fromisoformat(second), new) == [(run_id, "newow_trend")]
    assert read_published_runs(store.path, date.fromisoformat(first), new) == []
    assert read_published_trades(store.path, run_id, date.fromisoformat(second), None, contract=new) == [new_trade]
    assert read_published_trades(store.path, run_id, date.fromisoformat(second), None, contract=old) == []


def test_single_physical_run_rejects_a_self_consistent_foreign_trade_and_chart(client, store):
    run_id = store.submit("foreign-trade", CONFIG)["run_id"]
    store.claim()
    store.admit(run_id, {**SNAPSHOT, "physical_contract": "FU2603"})
    trade = {**TRADE, "contract": "FU2605"}
    store.publish(run_id, {**RESULT, "trades": [trade], "bars": [dict(bar, contract="FU2605") for bar in RESULT["bars"]]})
    replay = client.get(f"/api/v1/backtests/runs/{run_id}/replay/fill_a").json()
    assert replay["trade"] == trade and not replay["available"]
    assert replay["reason"] == "RUN_CHART_EVIDENCE_MISMATCH"


def test_extend_route_freezes_source_scope_and_keeps_checkpoint_private(client, store):
    source = store.submit("extend-base", {**CONFIG, "end": "2026-01-06"})
    source_id = source["run_id"]
    path = f"/api/v1/backtests/runs/{source_id}"
    request = {"end": "2026-01-08", "request_key": "extend-once"}
    checkpoint = {"through": "2026-01-06", "native_state": "private-opaque-state"}

    assert client.post(f"{path}/extend", json=request).json()["detail"]["code"] == "BACKTEST_EXTENSION_SOURCE_UNAVAILABLE"
    assert store.claim()["run_id"] == source_id
    assert store.admit(source_id, SNAPSHOT)
    assert store.publish(source_id, RESULT, checkpoint=checkpoint)
    assert store.extension_source(source_id) == {
        "run": store.get(source_id), "checkpoint": checkpoint, "result": RESULT,
    }
    published = client.get(path).json()
    assert published["can_extend"] and "private-opaque-state" not in client.get(path).text
    assert "private-opaque-state" not in client.get(f"{path}/report").text

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(f"{path}/extend", json=request), range(2)))
    first, repeat = (response.json() for response in responses)
    assert all(response.status_code == 202 for response in responses)
    assert first == repeat and first["run_id"] != source_id
    assert first["source_run_id"] == source_id
    assert first["incremental"] == {"source_run_id": source_id, "through": "2026-01-06"}
    assert first["config"] == {**published["config"], "end": "2026-01-08"}
    assert not first["can_extend"] and published == client.get(path).json()
    conflict = client.post(f"{path}/extend", json={**request, "end": "2026-01-09"})
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "BACKTEST_REQUEST_KEY_CONFLICT"
    assert client.post(f"{path}/extend", json={**request, "end": "2026-01-06"}).status_code == 422
    assert client.post(f"{path}/extend", json={**request, "initial_capital": "1000"}).status_code == 422
    for invalid_end in (1767830400, "1767830400", "2026-01-08T00:00:00"):
        assert client.post(f"{path}/extend", json={**request, "end": invalid_end}).status_code == 422
    assert client.post(f"{path}/extend", json=request, headers={"origin": "https://unrelated.example"}).status_code == 403
    assert store.claim()["incremental"] == first["incremental"]
    assert store.claim() is None


def test_extension_publication_keeps_original_prefix_and_supports_chaining(store):
    from datetime import date

    base = store.submit("base-chain", {**CONFIG, "end": "2026-01-06"})["run_id"]
    store.claim()
    store.admit(base, SNAPSHOT)
    store.publish(base, RESULT, checkpoint={"through": "2026-01-06"})
    child = store.extend(base, date(2026, 1, 7), "first-extension")["run_id"]
    store.claim()
    store.admit(child, SNAPSHOT)
    equity = [*RESULT["equity"], {"at": "2026-01-07T15:30:00+08:00", "trading_day": "2026-01-07", "equity": "100002"}]
    metadata = {"source_run_id": base, "through": "2026-01-06", "appended_trading_days": ["2026-01-07"],
                "executed_minutes": 345}
    extended = {**RESULT, "equity": equity, "report": {"incremental": metadata}}
    with pytest.raises(BacktestError, match="BACKTEST_EXTENSION_RESULT_INVALID"):
        store.publish(child, {**extended, "equity": [{**equity[0], "equity": "100003"}, equity[1]]})
    with pytest.raises(BacktestError, match="BACKTEST_EXTENSION_CHECKPOINT_INVALID"):
        store.publish(child, extended, checkpoint={"through": "2026-01-06"})
    assert store.result(child) is None and store.get(child)["status"] == "RUNNING"
    assert not store.get(child)["can_extend"]
    assert store.publish(child, extended, checkpoint={"through": "2026-01-07"})
    assert store.result(base)["equity"] == RESULT["equity"]
    assert store.extension_source(child)["result"] == extended
    assert store.get(child)["incremental"] == metadata
    with pytest.raises(BacktestError, match="BACKTEST_INCREMENTAL_RERUN_UNAVAILABLE"):
        store.rerun(child, "exact-child-rerun")
    next_run = store.extend(child, date(2026, 1, 8), "second-extension")
    assert next_run["incremental"] == {"source_run_id": child, "through": "2026-01-07"}


def test_checkpoint_is_atomic_and_detects_result_or_checkpoint_drift(store):
    run_id = store.submit("checkpoint-integrity", CONFIG)["run_id"]
    store.claim()
    store.admit(run_id, SNAPSHOT)
    checkpoint = {"through": "2026-01-06", "state": "original"}
    with pytest.raises(sqlite3.IntegrityError):
        store.publish(run_id, {**RESULT, "trades": [TRADE, TRADE]}, checkpoint=checkpoint)
    reopened = RunStore(store.path)
    assert reopened.get(run_id)["status"] == "RUNNING"
    assert reopened.extension_source(run_id) is None
    with reopened.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM bt_run_checkpoints").fetchone()[0] == 0
    assert reopened.publish(run_id, RESULT, checkpoint=checkpoint)
    assert reopened.extension_source(run_id)["checkpoint"] == checkpoint
    with reopened.connection(write=True) as db:
        db.execute("UPDATE bt_rows SET payload=? WHERE run_id=? AND kind='bars' AND seq=0",
                   ('{"at":"mutated"}', run_id))
    assert reopened.extension_source(run_id) is None
    with reopened.connection(write=True) as db:
        db.execute("UPDATE bt_run_checkpoints SET checkpoint=? WHERE run_id=?",
                   ('{"through":"2026-01-06","state":"foreign"}', run_id))
    assert reopened.extension_source(run_id) is None
    assert not reopened.get(run_id)["can_extend"]


def test_non_historical_and_legacy_runs_cannot_supply_extension_sources(store):
    from datetime import date

    training = store.submit("training", {**CONFIG, "sample_type": "train"})["run_id"]
    store.claim()
    store.admit(training, SNAPSHOT)
    with pytest.raises(BacktestError, match="BACKTEST_EXTENSION_CHECKPOINT_INVALID"):
        store.publish(training, RESULT, checkpoint={"through": "2026-01-06"})
    assert store.publish(training, RESULT)
    historical = store.submit("legacy", CONFIG)["run_id"]
    store.claim()
    store.admit(historical, SNAPSHOT)
    assert store.publish(historical, RESULT)
    for run_id in (training, historical):
        assert not store.get(run_id)["can_extend"] and store.extension_source(run_id) is None
        with pytest.raises(BacktestError, match="BACKTEST_EXTENSION_SOURCE_UNAVAILABLE"):
            store.extend(run_id, date(2026, 1, 9), "requires-checkpoint")


def test_rollover_publication_matches_dated_minimum_to_native_fill():
    from app.backtest_center.plus_costs import MINIMUM_SIZE_EXECUTION_POLICY
    from app.backtest_center.store import _validate_rollover_publication

    first, second = '2026-03-19', '2026-03-20'
    old, new = 'PL2605', 'PL2607'
    config = {"product": "pl", "contract": old, "contract_selection": "physical", "start": first, "end": second}
    snapshot = {
        "physical_contract": old, "physical_contracts": [old, new], "rollover_policy": "czce_native_flat_then_fresh_build_v1",
        "contract_segments": [
            {"contract": old, "start": first, "end": first},
            {"contract": new, "start": second, "end": second},
        ],
        "order_size_policy": MINIMUM_SIZE_EXECUTION_POLICY,
    }
    new_entry = {
        "contract": new, "native_trade_id": "open", "trading_day": second,
        "role": "ROLL_OPEN_NEW", "side": "BUY", "direction": "LONG", "position_effect": "OPEN", "quantity": 4,
        "modeled_fill_at": f"{second}T09:11:00+08:00", "native_fill_at": f"{second}T09:12:00+08:00",
        "signal_available_at": f"{second}T09:10:02+08:00", "positions_before": {}, "positions_after": {new: 4},
    }
    switch = {
        "old_contract": old, "new_contract": new, "trading_day": second,
        "switch_at": f"{second}T09:00:00+08:00", "old_flat_at": f"{second}T09:00:00+08:00",
        "old_close": None, "new_entry": new_entry, "outcome": "REOPENED",
    }
    result = {"report": {"native_fills": [new_entry], "rollovers": [switch]},
              "bars": [], "markers": [], "trades": []}
    _validate_rollover_publication(config, snapshot, result, {})
    new_entry["positions_after"] = {new: 1}
    with pytest.raises(BacktestError, match="BACKTEST_ROLLOVER_PUBLICATION_INVALID"):
        _validate_rollover_publication(config, snapshot, result, {})
