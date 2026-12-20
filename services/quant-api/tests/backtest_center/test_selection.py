from datetime import date, datetime, time, timedelta, timezone
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import backtest_center as api
from app.backtest_center.codec import digest
from app.backtest_center.contracts import BacktestSelection
from app.backtest_center.native_products import supported_history_window
from app.backtest_center.rank1_replay import Rank1Reconstruction, REPLAY_POLICY
from app.backtest_center.selection import (
    GUIDED_CAPITAL_POLICY, Rank1Publication, SelectionBlocked, _archived_windows, resolve_selection,
)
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


def mappings(second="FU2603"):
    return [(DAY, "FU2603"), (DAY + timedelta(days=1), second)]


def plan_for(selection, rows, *, late=None, conflict=None, session_drift=False, checkpointed=False):
    contracts = dict(rows)

    def publications(day, first_open):
        bound = first_open if day == late else first_open - timedelta(minutes=30)
        archived_open = first_open - timedelta(minutes=30) if session_drift else first_open
        windows = ((archived_open.isoformat(), (first_open + timedelta(hours=5)).isoformat()),)
        return (Rank1Publication(conflict or contracts[day], "a" * 64, bound, windows),)

    return resolve_selection(selection, Market(), rows, publications, checkpointed=checkpointed)


def test_selection_keeps_requested_dates_and_derives_warmup():
    body = BacktestSelection.model_validate(SELECTION)
    plan = plan_for(body, mappings())
    assert plan.config.product == "fu"
    assert plan.config.contract == "FU2603"
    assert plan.config.start.isoformat() == SELECTION["start"]
    assert plan.config.end.isoformat() == SELECTION["end"]
    assert plan.config.warmup_start == DAY - timedelta(days=2)
    assert len(plan.mapping_sha256) == 64


def test_guided_timeline_can_exceed_730_days_while_each_physical_leg_is_bounded():
    start = date(2023, 1, 3)
    end = start + timedelta(days=790)
    selection = BacktestSelection.model_validate({**SELECTION, "start": start, "end": end})
    rows = [(start + timedelta(days=i), ("FU2306", "FU2406", "FU2506")[i // 280]) for i in range(791)]
    with pytest.raises(SelectionBlocked, match="BACKTEST_WINDOW_TOO_LARGE"):
        plan_for(selection, rows)
    plan = plan_for(selection, rows, checkpointed=True)
    assert plan.config.start == start and plan.config.end == end
    assert len(plan.native_legs) == 3
    assert all(supported_history_window(leg.warmup_start, leg.start, leg.end, leg.signal_frequency)
               for leg in plan.native_legs)


@pytest.mark.parametrize(("product", "old", "new", "expected"), [
    ("sc", "SC2701", "SC2702", 200_000),
    ("au", "AU2702", "AU2704", 150_000),
    ("rb", "RB2701", "RB2705", 100_000),
])
def test_guided_capital_is_frozen_for_each_leg_and_legacy_runs_remain_replayable(product, old, new, expected):
    selection = BacktestSelection.model_validate({**SELECTION, "product": product})
    rows = [(DAY, old), (DAY + timedelta(days=1), new)]
    plan = plan_for(selection, rows)
    assert plan.config.initial_capital == expected
    assert all(leg.initial_capital == expected for leg in plan.rollover_legs)
    legacy = plan.with_capital_policy(None)
    assert legacy.config.initial_capital == 100_000
    assert all(leg.initial_capital == 100_000 for leg in legacy.rollover_legs)
    assert legacy.with_capital_policy(GUIDED_CAPITAL_POLICY) == plan
    with pytest.raises(SelectionBlocked, match="BACKTEST_PREFLIGHT_INPUT_CHANGED"):
        plan.with_capital_policy("unknown")


def test_late_catalog_edit_cannot_prove_historical_rank1():
    with pytest.raises(SelectionBlocked, match="POINT_IN_TIME_RANK1_EVIDENCE_MISSING") as error:
        plan_for(BacktestSelection.model_validate(SELECTION), mappings(), late=DAY + timedelta(days=1))
    assert error.value.trading_day == DAY + timedelta(days=1)


def test_catalog_row_alone_never_admits_and_archive_agreement_is_required():
    selection = BacktestSelection.model_validate(SELECTION)
    with pytest.raises(SelectionBlocked, match="POINT_IN_TIME_RANK1_EVIDENCE_MISSING"):
        resolve_selection(selection, Market(), mappings(), lambda *_: ())
    with pytest.raises(SelectionBlocked, match="MAIN_CONTRACT_MAP_CONFLICT"):
        plan_for(selection, mappings(), conflict="FU2604")


def test_reconstructed_evidence_can_admit_a_cross_contract_selection():
    selection = BacktestSelection.model_validate(SELECTION)
    second = DAY + timedelta(days=1)
    first_open = datetime.combine(second, time(), UTC)
    source_close = datetime.combine(DAY, time(5), UTC)
    source_start = datetime.combine(DAY, time(), UTC)
    source_sessions = digest([[source_start.isoformat(), source_close.isoformat()]])
    reconstructed = Rank1Reconstruction(second, "FU2604", DAY, source_close, first_open, "b" * 64,
                                        source_sessions_sha256=source_sessions)

    def historical(day, opening):
        if day != DAY:
            return ()
        windows = ((opening.isoformat(), (opening + timedelta(hours=5)).isoformat()),)
        return (Rank1Publication("FU2603", "a" * 64, opening - timedelta(minutes=1), windows),)

    def resolve(item):
        return resolve_selection(selection, Market(), mappings("FU2604"), historical, lambda _: item)

    result = resolve(reconstructed)
    assert [x["contract"] for x in result.segments] == ["FU2603", "FU2604"]
    assert result.rank1_proof[-1] == {
        "trading_day": second.isoformat(), "contract": "FU2604", "replay_policy": REPLAY_POLICY,
        "evidence_sha256": "b" * 64, "source_day": DAY.isoformat(),
        "source_sessions_sha256": source_sessions,
        "source_closed_at": source_close.isoformat(), "first_session_open": first_open.isoformat(),
    }
    assert result.mapping_sha256 != resolve(replace(reconstructed, evidence_sha256="c" * 64)).mapping_sha256
    with pytest.raises(SelectionBlocked, match="BACKTEST_RANK1_REPLAY_UNVERIFIED"):
        resolve(replace(reconstructed, source_closed_at=first_open))
    with pytest.raises(SelectionBlocked, match="BACKTEST_RANK1_REPLAY_UNVERIFIED"):
        resolve(replace(reconstructed, source_sessions_sha256="d" * 64))
    with pytest.raises(SelectionBlocked, match="MAIN_CONTRACT_MAP_CONFLICT"):
        resolve(replace(reconstructed, contract="FU2605"))
    wrong_incumbent = Rank1Reconstruction(DAY, "FU2605", DAY - timedelta(days=1),
                                           source_close - timedelta(days=1), source_start, "e" * 64)
    with pytest.raises(SelectionBlocked, match="MAIN_CONTRACT_MAP_CONFLICT") as conflict:
        resolve(replace(reconstructed, predecessor=wrong_incumbent))
    assert conflict.value.trading_day == DAY


def test_later_catalog_open_cannot_make_a_changed_session_eligible():
    with pytest.raises(SelectionBlocked, match="BACKTEST_RANK1_ARCHIVE_SESSION_MISMATCH") as error:
        plan_for(BacktestSelection.model_validate(SELECTION), mappings(), session_drift=True)
    assert error.value.trading_day == DAY


def test_archive_respects_exact_day_session_after_holiday_even_when_fu_is_in_scope():
    snapshot = SimpleNamespace(
        calendars=({"exchange_code": "SHFE", "trade_date": DAY, "is_trading_day": True,
                    "has_night_session": False, "provider": "rqdata", "night_session_products": ("fu",)},),
        sessions=({"exchange_code": "SHFE", "instrument_symbol": "fu", "effective_from": DAY,
                   "effective_to": DAY, "is_active": True, "provider": "rqdata", "session_name": "day",
                   "start_time": time(9), "end_time": time(10, 15), "crosses_midnight": False},),
    )
    started = datetime.combine(DAY, time(0, 30), tzinfo=UTC)
    assert _archived_windows(snapshot, "SHFE", "fu", DAY, started) == (
        ("2026-01-06T01:00:00+00:00", "2026-01-06T02:15:00+00:00"),
    )


def test_cross_contract_builds_physical_legs_with_independent_warmup_and_switch_overlap():
    third = DAY + timedelta(days=2)
    selection = BacktestSelection.model_validate({**SELECTION, "end": third.isoformat()})
    plan = plan_for(selection, [*mappings("FU2604"), (third, "FU2603")])
    assert plan.config.start == DAY and plan.config.end == third
    assert [item["contract"] for item in plan.segments] == ["FU2603", "FU2604", "FU2603"]
    assert [(leg.contract, leg.warmup_start, leg.start, leg.end) for leg in plan.rollover_legs] == [
        ("FU2603", DAY - timedelta(days=2), DAY, DAY + timedelta(days=1)),
        ("FU2604", DAY - timedelta(days=1), DAY + timedelta(days=1), third),
        ("FU2603", DAY, third, third),
    ]
    assert [item["trading_day"] for item in plan.rank1_proof] == [
        DAY.isoformat(), (DAY + timedelta(days=1)).isoformat(), third.isoformat(),
    ]


def test_cross_contract_preview_lists_each_missing_rank1_date_without_admitting():
    second = DAY + timedelta(days=1)
    third = second + timedelta(days=1)
    selection = BacktestSelection.model_validate({**SELECTION, "end": third.isoformat()})

    def publications(day, first_open):
        if day != DAY:
            return ()
        return (Rank1Publication("FU2603", "a" * 64, first_open - timedelta(minutes=1),
                ((first_open.isoformat(), (first_open + timedelta(hours=5)).isoformat()),)),)

    with pytest.raises(SelectionBlocked, match="POINT_IN_TIME_RANK1_EVIDENCE_MISSING") as error:
        resolve_selection(selection, Market(), [*mappings("FU2604"), (third, "FU2604")], publications)
    assert error.value.diagnostic() == {
        "code": "POINT_IN_TIME_RANK1_EVIDENCE_MISSING", "trading_day": second, "contract": "FU2604",
        "missing_rank1": [{"trading_day": second, "contract": "FU2604"},
                          {"trading_day": third, "contract": "FU2604"}],
    }
    assert [item["contract"] for item in error.value.segments] == ["FU2603", "FU2604"]


def test_native_probe_binds_each_leg_input_and_reports_second_leg_date(tmp_path, monkeypatch):
    from app.backtest_center import selection
    from app.backtest_center.codec import digest

    plan = plan_for(BacktestSelection.model_validate(SELECTION), mappings("FU2604"))
    settings = SimpleNamespace(
        python=Path(sys.executable), bundle_path=lambda: tmp_path, costs_for=lambda _contract, _strategy, **_: None,
        bundle_signature=lambda contract, _strategy, **_: "bundle-" + contract,
        rollover_code_sha256=lambda: "a" * 64,
    )
    reply = {"legs": [{"input_sha256": key * 64, "data_revision": "b" * 64} for key in "cd"]}

    def native_probe(_, *, input, **kwargs):
        request = json.loads(input)
        assert request["bundle"] == str(tmp_path)
        assert [leg["config"]["contract"] for leg in request["legs"]] == ["FU2603", "FU2604"]
        assert [list(leg["sessions"]) for leg in request["legs"]] == [
            [(DAY + timedelta(days=i)).isoformat() for i in (-2, -1, 0, 1)],
            [(DAY + timedelta(days=i)).isoformat() for i in (-1, 0, 1)],
        ]
        return SimpleNamespace(stdout=json.dumps(reply))

    monkeypatch.setenv("RQSDK_LICENSE", "test-presence-only")
    monkeypatch.setattr(selection.subprocess, "run", native_probe)
    identity = selection._probe_native(settings, plan)
    assert identity["bundle_signature"] == "bundle-FU2603"
    assert identity["input_sha256"] == digest(identity["rollover"])
    assert [leg["input_sha256"] for leg in identity["rollover"]["legs"]] == ["c" * 64, "d" * 64]
    assert [leg["bundle_signature"] for leg in identity["rollover"]["legs"]] == ["bundle-FU2603", "bundle-FU2604"]

    reply = {"error": "PLUS_COST_PROFILE_COVERAGE_MISSING", "leg_index": 1, "trading_day": SELECTION["end"]}
    with pytest.raises(SelectionBlocked, match="PLUS_COST_PROFILE_COVERAGE_MISSING") as error:
        selection._probe_native(settings, plan)
    assert error.value.trading_day == date.fromisoformat(SELECTION["end"])
    assert error.value.contract == "FU2604"


def test_preview_and_retry_do_not_queue_an_unverified_request(tmp_path, monkeypatch):
    path = tmp_path / "runs.sqlite3"
    app = FastAPI()
    app.include_router(api.router)
    calls = []
    proof = {}
    selection = BacktestSelection.model_validate(SELECTION)
    plan = plan_for(selection, mappings())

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
        rows = [(day, "FU2603") for day in (selection.start, selection.end)]
        plan = holdout_plan(plan_for(selection, rows), holdout_source)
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

    def prepare(body, *, capital_policy, checkpointed):
        assert not checkpointed
        calls.append((body.end, capital_policy))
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
        assert calls == [(date(2026, 1, 8), None)]


def test_complete_cffex_archive_does_not_require_fallback_index(monkeypatch, tmp_path):
    from contextlib import nullcontext

    from app.backtest_center import selection
    from app.db import session

    market = Market()
    market.catalog = SimpleNamespace(canonical_root=tmp_path, exchange_for_symbol=lambda _: "CFFEX")
    market.main_contracts = lambda **_: [SimpleNamespace(trade_date=DAY, contract="IC2601")]
    monkeypatch.setattr(session, "SessionLocal", nullcontext)
    monkeypatch.setattr(selection, "readonly_transaction", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(selection, "build_market_data_service", lambda _: market)
    monkeypatch.setenv("GUIYI_BACKTEST_CFFEX_RANK1_REPLAY_DIR", str(tmp_path / "unavailable"))

    def archive(day, first_open):
        windows = ((first_open.isoformat(), (first_open + timedelta(hours=5)).isoformat()),)
        return (Rank1Publication("IC2601", "a" * 64, first_open - timedelta(minutes=1), windows),)

    body = BacktestSelection.model_validate({**SELECTION, "product": "ic", "end": DAY.isoformat()})
    monkeypatch.setattr(selection, "_rank1_reader", lambda *_: archive)
    plan = selection.load_selection_plan(body)
    assert plan.rank1_proof[0]["archive_sha256"] == "a" * 64
    monkeypatch.setattr(selection, "_rank1_reader", lambda *_: lambda *_: ())
    with pytest.raises(SelectionBlocked) as error:
        selection.load_selection_plan(body)
    assert error.value.code == "BACKTEST_RANK1_REPLAY_UNVERIFIED"
