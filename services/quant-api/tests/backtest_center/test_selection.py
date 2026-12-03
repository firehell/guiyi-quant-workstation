from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import backtest_center as api
from app.backtest_center.contracts import BacktestSelection
from app.backtest_center.selection import SelectionBlocked, resolve_selection
from app.backtest_center.store import RunStore
import pytest


DAY = date(2026, 1, 6)
SELECTION = {
    "product": "FU", "strategy_id": "newow_trend", "signal_frequency": "5m",
    "start": DAY.isoformat(), "end": (DAY + timedelta(days=1)).isoformat(),
}
UTC = timezone.utc


class Market:
    def calendar_day_facts(self, *, symbol, since, through):
        return tuple((since + timedelta(days=i), True) for i in range((through - since).days + 1))

    def session_windows(self, *, symbol, trading_day):
        at = datetime.combine(trading_day, datetime.min.time(), tzinfo=UTC)
        return (SimpleNamespace(start=at, end=at + timedelta(hours=5)),)

    def previous_trading_day(self, symbol, day):
        return day - timedelta(days=1)


def mappings(second="FU2603", *, changed=False):
    before = datetime(2026, 1, 4, tzinfo=UTC)
    return [(DAY, "FU2603", before, before),
            (DAY + timedelta(days=1), second, before,
             datetime(2026, 1, 7, tzinfo=UTC) if changed else before)]


def test_selection_keeps_requested_dates_and_derives_warmup():
    body = BacktestSelection.model_validate(SELECTION)
    plan = resolve_selection(body, Market(), mappings())
    assert plan.config.product == "fu"
    assert plan.config.contract == "FU2603"
    assert plan.config.start.isoformat() == SELECTION["start"]
    assert plan.config.end.isoformat() == SELECTION["end"]
    assert plan.config.warmup_start == DAY - timedelta(days=2)
    assert len(plan.mapping_sha256) == 64


def test_late_catalog_edit_cannot_prove_historical_rank1():
    with pytest.raises(SelectionBlocked, match="POINT_IN_TIME_RANK1_EVIDENCE_MISSING") as error:
        resolve_selection(BacktestSelection.model_validate(SELECTION), Market(), mappings(changed=True))
    assert error.value.trading_day == DAY + timedelta(days=1)


def test_cross_contract_is_visible_but_stays_blocked_without_native_rollover():
    with pytest.raises(SelectionBlocked, match="BACKTEST_ROLLOVER_NOT_VERIFIED") as error:
        resolve_selection(BacktestSelection.model_validate(SELECTION), Market(), mappings("FU2604"))
    assert error.value.trading_day == DAY + timedelta(days=1)
    assert [item["contract"] for item in error.value.segments] == ["FU2603", "FU2604"]


def test_preview_and_retry_do_not_queue_an_unverified_request(tmp_path, monkeypatch):
    path = tmp_path / "runs.sqlite3"
    app = FastAPI()
    app.include_router(api.router)
    calls = []
    proof = {}
    selection = BacktestSelection.model_validate(SELECTION)
    plan = resolve_selection(selection, Market(), mappings())

    def prepare(body):
        assert body == selection
        calls.append(body)
        if proof.get("blocked"):
            raise SelectionBlocked("POINT_IN_TIME_RANK1_EVIDENCE_MISSING", DAY)
        return plan, {"preflight_id": "a" * 64, "code_sha256": "b" * 64, "bundle_signature": "c" * 64,
                      "input_sha256": "d" * 64, "data_revision": "e" * 64}

    monkeypatch.setattr(api, "prepare_selection", prepare)
    with TestClient(app) as client:
        preview = client.post("/api/v1/backtests/preflight", json=SELECTION)
        assert preview.status_code == 200 and preview.json()["status"] == "READY"
        assert not path.exists() and not hasattr(app.state, "backtest_worker")
        app.state.backtest_store = RunStore(path)
        body = {"request_key": "demo-selection", "selection": SELECTION, "preflight_id": "f" * 64}
        assert client.post("/api/v1/backtests/runs", json=body).status_code == 409
        proof["blocked"] = True
        preview = client.post("/api/v1/backtests/preflight", json=SELECTION)
        assert preview.json()["diagnostic"]["trading_day"] == DAY.isoformat()
        assert app.state.backtest_store.list(offset=0, limit=10)["total"] == 0
        proof["blocked"] = False
        body["preflight_id"] = "a" * 64
        accepted = client.post("/api/v1/backtests/runs", json=body)
        assert accepted.status_code == 202
        assert accepted.json()["config"]["contract"] == "FU2603"
        proof["blocked"] = True
        before = len(calls)
        retry = client.post("/api/v1/backtests/runs", json=body)
        assert retry.status_code == 202 and retry.json()["run_id"] == accepted.json()["run_id"]
        assert len(calls) == before


def test_fixed_holdout_binds_native_settlement_and_preserves_request_ack(tmp_path, monkeypatch):
    from test_experiments import BASE, publish
    from app.backtest_center.selection import holdout_plan

    store = RunStore(tmp_path / "runs.sqlite3")
    parent = store.submit("source", {**BASE, "parameters": {"execution_delay_minutes": "2"}})
    source_engine = {"name": "rqalpha-plus", "version": "pinned"}
    publish(store, "103", engine=source_engine)
    body = {"start": "2026-02-04", "end": "2026-02-05", "request_key": "fixed-oos", "previously_reviewed": True}
    # An earlier submission covers the same window even with a different research delay.
    store.submit("already-seen", {**BASE, "start": body["start"], "end": body["end"]})

    opening = None

    def prepare(selection, *, holdout_source):
        prior = datetime(2026, 1, 1, tzinfo=UTC)
        rows = [(day, "FU2603", prior, prior) for day in (selection.start, selection.end)]
        plan = holdout_plan(resolve_selection(selection, Market(), rows), holdout_source)
        if opening:
            plan.sessions[selection.start.isoformat()][0][0] = opening
        return plan, {"preflight_id": "a" * 64, "code_sha256": "test-code-sha", "bundle_signature": "c" * 64,
                      "input_sha256": "d" * 64, "data_revision": "e" * 64}

    monkeypatch.setattr(api, "prepare_selection", prepare)
    app = FastAPI()
    app.include_router(api.router)
    app.state.backtest_store = store
    with TestClient(app) as client:
        endpoint = f"/api/v1/backtests/runs/{parent['run_id']}/holdout"
        response = client.post(endpoint, json={**body, "start": BASE["end"]})
        assert response.json()["detail"]["code"] == "BACKTEST_HOLDOUT_WINDOW_OVERLAP"
        opening = "2026-02-03T08:59:00+00:00"
        assert client.post(endpoint, json=body).json()["detail"]["code"] == "BACKTEST_HOLDOUT_WINDOW_OVERLAP"
        assert store.list(offset=0, limit=10)["total"] == 2
        opening = None
        accepted = client.post(endpoint, json=body)
        assert accepted.status_code == 202
        run = accepted.json()
        assert run["source_run_id"] == parent["run_id"]
        assert run["config"]["sample_type"] == "oos"
        assert run["config"]["parameters"]["execution_delay_minutes"] == "2"
        holdout = run["submission_identity"]["selection_proof"]["holdout"]
        assert holdout["prior_run_overlap"] is True and holdout["previously_reviewed"] is True
        assert holdout["source_engine"] == source_engine
        assert holdout["source_valuation_at"] == "2026-02-03T15:00:00+08:00"
        assert holdout["first_test_session_open"] == "2026-02-04T00:00:00+00:00"
        monkeypatch.setattr(api, "prepare_selection", lambda *a, **k: pytest.fail("reprobed an acknowledged Run"))
        assert client.post(endpoint, json=body).json()["run_id"] == run["run_id"]
        conflict = client.post(endpoint, json={**body, "previously_reviewed": False})
        assert conflict.json()["detail"]["code"] == "BACKTEST_REQUEST_KEY_CONFLICT"


def test_holdout_requires_native_source_settlement_before_preflight(tmp_path, monkeypatch):
    from test_experiments import BASE, publish

    store = RunStore(tmp_path / "runs.sqlite3")
    parent = store.submit("source", BASE)
    publish(store, "103", engine={"name": "rqalpha-plus", "version": "pinned"}, snapshot_days=False)
    monkeypatch.setattr(api, "prepare_selection", lambda *a, **k: pytest.fail("preflight ran without source settlements"))
    app = FastAPI()
    app.include_router(api.router)
    app.state.backtest_store = store
    with TestClient(app) as client:
        result = client.post(f"/api/v1/backtests/runs/{parent['run_id']}/holdout",
                             json={"start": "2026-02-04", "end": "2026-02-05", "request_key": "fixed-oos"})
        assert result.json()["detail"]["code"] == "BACKTEST_HOLDOUT_SETTLEMENT_UNVERIFIED"
        assert store.list(offset=0, limit=10)["total"] == 1


def test_selected_extension_reads_ack_before_rechecking_new_evidence(tmp_path, monkeypatch):
    from test_runs import CONFIG, RESULT, SNAPSHOT
    from app.backtest_center.contracts import RunConfig
    from app.backtest_center.selection import SelectionPlan

    original = RunConfig.model_validate({**CONFIG, "end": "2026-01-06"})
    selection = {key: original.model_dump(mode="json")[key] for key in SELECTION}
    identity = {"preflight_id": "a" * 64, "code_sha256": "b" * 64, "bundle_signature": "c" * 64,
                "input_sha256": "d" * 64, "data_revision": "e" * 64}
    proof = {**identity, "selection": selection, "segments": []}
    store = RunStore(tmp_path / "runs.sqlite3")
    source_id = store.submit_selection("origin-selection", original, proof)["run_id"]
    assert store.claim()["run_id"] == source_id
    assert store.admit(source_id, SNAPSHOT)
    assert store.publish(source_id, RESULT, checkpoint={"through": "2026-01-06"})
    calls = []

    def prepare(body):
        calls.append(body.end)
        return SelectionPlan(original.model_copy(update={"end": body.end}), (), "", {}), identity

    monkeypatch.setattr(api, "prepare_selection", prepare)
    app = FastAPI()
    app.include_router(api.router)
    app.state.backtest_store = store
    with TestClient(app) as client:
        endpoint = f"/api/v1/backtests/runs/{source_id}/extend"
        body = {"request_key": "first-extension", "end": "2026-01-08"}
        response = client.post(endpoint, json=body)
        assert response.status_code == 202
        run_id = response.json()["run_id"]
        assert client.post(endpoint, json=body).json()["run_id"] == run_id
        conflict = client.post(endpoint, json={**body, "end": "2026-01-09"})
        assert conflict.json()["detail"]["code"] == "BACKTEST_REQUEST_KEY_CONFLICT"
        assert calls == [date(2026, 1, 8)]
