from hashlib import sha256
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import statistics_research
from app.backtest_center.codec import digest
from app.research_center.paired import REGISTRATION, SCHEMA


URL = "/api/v1/statistics-research/paired-comparisons"
FIRST, LAST = "2025-01-02", "2025-01-03"
CONDITIONS = {"currency": "CNY", "initial_capital": "1000000", "risk_fraction": "0.005", "atr_multiple": "2",
              "direction": "long_only", "commission_multiplier": "1", "slippage_ticks": 1, "interval": "60m",
              "input_manifest_sha256": "f" * 64, "execution_policy": "phase1_paired_physical_next_minute_v1",
              "initial_position": "FLAT", "atr_bars": 20, "warmup_bars": 120, "qualification": "DESCRIPTIVE_HISTORICAL"}


def _original(side):
    selected = side == "strategy"
    inputs = [{"contract": "JM2505", "market_slice": "slice-1", "costs": "cost-1"}]
    snapshot = {"conditions": CONDITIONS, "pair_side": side, "frequency": "60m", "direction": "long_only",
                "execution_policy_version": CONDITIONS["execution_policy"], "stress": 0, "registration": REGISTRATION,
                "strategy_id": "newow_trend" if selected else "donchian_breakout_v1", "decision_policy": "close-v1",
                "formula_version": "fixed-formula", "profile_id": "fixed-profile", "product": "JM", "start": FIRST,
                "end": LAST, "physical_contracts": ["JM2505"], "inputs": inputs,
                "input_sha256": digest([CONDITIONS["input_manifest_sha256"], inputs])}
    first_equity, last_equity = ("1250000", "1125000") if selected else ("1000000", "1000000")
    settlements = [{"trading_day": day, "contract": "JM2505", "previous_equity": previous,
                    "equity": equity, "fees": "2.1" if selected else "0", "at": f"{day}T15:05:00+08:00"}
                   for day, previous, equity in ((FIRST, "1000000", first_equity), (LAST, first_equity, last_equity))]
    fills = [{"trading_day": day, "contract": "JM2505", "side": fill_side, "position_effect": effect,
              "native_trade_id": key, "native_order_id": f"order-{key}", "direction": "LONG", "price": "1080.5",
              "native_fill_at": f"{day}T09:05:00+08:00", "fee": "1.05", "quantity": qty}
             for day, key, qty, fill_side, effect in ((FIRST, "1", 2, "BUY", "OPEN"), (FIRST, "2", 1, "SELL", "CLOSE"),
              (FIRST, "3", 1, "SELL", "CLOSE"), (LAST, "4", 2, "BUY", "OPEN"), (LAST, "5", 1, "SELL", "CLOSE"))] if selected else []
    trades = [{"status": state, "native_entry_id": key} for key, state in (
        ("1", "CLOSED"), ("1", "CLOSED"), ("4", "CLOSED"), ("4", "OPEN"))] if selected else []
    result = {"summary": {"currency": "CNY"}, "trades": trades,
              "report": {"evaluation_initial_equity": "1000000", "initial_position": "FLAT",
                         "evaluation_trading_days": [FIRST, LAST], "native_fills": fills, "native_settlements": settlements}}
    return {"input_manifest_sha256": CONDITIONS["input_manifest_sha256"], "snapshot": snapshot, "result": result}


def _register_run(root, payload):
    report = payload["result"]["report"]
    cfg, result_sha = digest(payload["snapshot"]), digest(payload["result"])
    run_id = digest([cfg, result_sha])
    content = json.dumps({**payload, "run_id": run_id, "configuration_id": cfg, "result_sha256": result_sha}).encode()
    filename = f"{run_id}.json"
    (root / filename).write_bytes(content)
    return {"artifact": filename, "id": run_id, "sha256": sha256(content).hexdigest(),
            "fills_count": len(report["native_fills"]), "settlements_count": len(report["native_settlements"])}


def _archive(root):
    runs = {side: _register_run(root, _original(side)) for side in ("strategy", "baseline")}
    paired = {"id": "jm-year-tier0", "product": "JM", "interval": "60m", "start": FIRST, "end": LAST,
              "cohort": "year", "tier": 0, "status": "COMPLETE", "conditions": CONDITIONS, "runs": runs,
              "metrics": {"days": 2, "sample_size_status": "SMALL_SAMPLE", "mean_daily_return_difference": "0.075", "cumulative_return_difference": "0.125",
                          "max_drawdown_difference": "0.1", "strategy": {"net_cny": "125000", "net_return": "0.125",
                          "max_drawdown": "0.1", "fills": 5, "closed_trades": 1, "fees_cny": "4.2"},
                          "baseline": {"net_cny": "0", "net_return": "0", "max_drawdown": "0", "fills": 0,
                                       "closed_trades": 0, "fees_cny": "0"}}}
    excluded = {**paired, "id": "rb-scope", "product": "RB", "cohort": "scope", "tier": 2, "status": "EVIDENCE_INSUFFICIENT",
                "reason": "POINT_IN_TIME_RANK1_EVIDENCE_MISSING", "day": FIRST, "runs": None, "conditions": None, "metrics": None}
    archive = {"schema_version": SCHEMA, "registration": {"id": REGISTRATION}, "pairs": [paired, excluded]}
    _publish(root, archive)
    return archive


def _publish(root, archive):
    (root / "index.json").write_text(json.dumps(archive))


def _client(root, monkeypatch):
    monkeypatch.setattr(statistics_research, "DEVELOP_ARCHIVE_ROOT", root)
    app = FastAPI()
    app.state.develop_readonly = True
    app.include_router(statistics_research.router)
    return TestClient(app)


def test_paired_comparison_and_paginated_originals(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    archive = _archive(tmp_path)
    response = client.get(URL)
    assert response.status_code == 200
    result = response.json()
    pair, = result["comparisons"]
    assert pair["metrics"]["strategy"]["closed_trades"] == 1
    assert pair["metrics"]["mean_daily_return_difference"] == "0.075"
    assert pair["physical_contracts"] == ["JM2505"]
    assert "artifact" not in pair["runs"]["strategy"]
    excluded, = result["excluded"]
    assert (excluded["reason"], excluded["day"], excluded["commission_multiplier"], excluded["slippage_ticks"]) == (
        "POINT_IN_TIME_RANK1_EVIDENCE_MISSING", FIRST, "2", 3)

    params = {"run_id": archive["pairs"][0]["runs"]["strategy"]["id"], "limit": 1, "day": FIRST, "offset": 1}
    fills = client.get(f"{URL}/{pair['id']}/strategy/fills", params=params).json()
    assert fills["items"] == [_original("strategy")["result"]["report"]["native_fills"][1]]
    assert fills["total"] == 3 and fills["next_offset"] == 2
    settlements = client.get(f"{URL}/{pair['id']}/strategy/settlements", params={**params, "offset": 0}).json()
    assert settlements["items"] == [_original("strategy")["result"]["report"]["native_settlements"][0]]
    assert settlements["next_offset"] is None
    stale = client.get(f"{URL}/{pair['id']}/baseline/settlements", params=params)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "PAIRED_RUN_CHANGED"


def test_paired_comparison_excludes_missing_replaced_and_unsafe_originals(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get(URL).json()["status"] == "UNAVAILABLE"
    archive = _archive(tmp_path)
    pair = archive["pairs"][0]
    reference = pair["runs"]["strategy"]
    path = tmp_path / reference["artifact"]
    original = path.read_bytes()
    path.unlink()
    result = client.get(URL).json()
    assert not result["comparisons"] and result["excluded"][0]["reason"] == "PAIRED_RUN_UNAVAILABLE"
    assert client.get(f"{URL}/{pair['id']}/baseline/settlements", params={"run_id": pair["runs"]["baseline"]["id"]}).status_code == 409
    path.write_bytes(original + b"\n")
    assert client.get(URL).json()["excluded"][0]["reason"] == "PAIRED_RUN_DIGEST_MISMATCH"
    path.unlink()
    (tmp_path / "outside.json").write_bytes(original)
    path.symlink_to(tmp_path / "outside.json")
    assert client.get(URL).json()["excluded"][0]["reason"] == "PAIRED_RUN_UNAVAILABLE"
    reference["artifact"] = "../outside.json"
    _publish(tmp_path, archive)
    assert client.get(URL).json()["excluded"][0]["reason"] == "PAIRED_EVIDENCE_INVALID"


def test_paired_comparison_reconciles_summary_conditions_and_registered_endpoint(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    archive = _archive(tmp_path)
    pair = archive["pairs"][0]
    pair["metrics"]["strategy"]["closed_trades"] = 3
    _publish(tmp_path, archive)
    assert client.get(URL).json()["excluded"][0]["reason"] == "PAIRED_SUMMARY_MISMATCH"
    pair["metrics"]["strategy"]["closed_trades"] = 1
    baseline = _original("baseline")
    baseline["snapshot"]["strategy_id"] = "unregistered_baseline"
    pair["runs"]["baseline"] = _register_run(tmp_path, baseline)
    _publish(tmp_path, archive)
    assert client.get(URL).json()["excluded"][0]["reason"] == "PAIRED_CONDITIONS_MISMATCH"
    pair["end"] = "2025-01-06"
    for side in pair["runs"]:
        original = _original(side)
        original["snapshot"]["end"] = pair["end"]
        pair["runs"][side] = _register_run(tmp_path, original)
    _publish(tmp_path, archive)
    assert client.get(URL).json()["excluded"][0]["reason"] == "PAIRED_CALENDAR_MISMATCH"


def test_registered_factors_and_observation_horizon(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    response = client.get("/api/v1/statistics-research/definitions")
    assert response.status_code == 200
    catalog = response.json()
    assert catalog["label_policies"] == [
        {"id": "same_session_price_observation_v1", "label": "同一时段价格观察", "horizon": 2, "executable": False}
    ]
    assert [event["id"] for event in catalog["events"]] == ["breakout"]
    assert {item["id"] for item in catalog["factors"]} == {
        "trend_direction", "atr", "volume_ratio", "obv", "ema10", "ema21", "ema60", "macd", "stddev"
    }
    assert {item["id"]: item["lookback"] for item in catalog["factors"]} == {
        "trend_direction": 24, "atr": 14, "volume_ratio": 5, "obv": 0,
        "ema10": 9, "ema21": 20, "ema60": 59, "macd": 33, "stddev": 19,
    }
    for item in catalog["factors"]:
        assert item["version"] and "60m" in item["frequencies"]
        statistics_research.Market(kind="factor", product="zn", contract="ZN2701", feature=item["id"],
                                   frequency="60m", since=FIRST, through=LAST)
