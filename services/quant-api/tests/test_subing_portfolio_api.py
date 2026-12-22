import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import subing_portfolio as api
from guiyi_quant.subing_one_lot import (
    EXPANDED_PORTFOLIO_PRODUCTS, LEGACY_EXPANDED_PORTFOLIO_PRODUCTS, PORTFOLIO_PRODUCTS, portfolio_policy,
)


def test_cursor_keeps_equity_and_fills_at_same_observation(tmp_path, monkeypatch):
    first = "2026-11-17T01:01:00+00:00"
    second = "2026-11-17T01:02:00+00:00"
    day = "2026-11-17"
    mark = dict(contract="I2701", quantity=0, pending=None, layers=[], decision={},
                stop=None, target=None)
    timeline = [
        dict(at=at, day=day, accounts={"I2701": mark},
             pending_exit_contracts=[], valuation_unproven=[],
             daily=dict(equity=equity, day_start="1000000", margin="0"))
        for at, equity in ((first, "1000000"), (second, "999999"))
    ]
    result = dict(equity="999999", cash="999999", policy=portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS),
                  accounts={"I2701": {"fills": [{"fill_at": second}], "decisions_with_actions": []}})
    data = json.dumps(dict(result=result, timeline=timeline, charts={}, requested=[day, day], coverage=[])).encode()
    path = tmp_path / "history.json"
    path.write_bytes(data)
    monkeypatch.setattr(api, "read_registration", lambda _: dict(path=str(path), sha256=hashlib.sha256(data).hexdigest()))
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        before = client.get("/api/v1/subing-portfolio/history?index=0").json()
        after = client.get("/api/v1/subing-portfolio/history?index=1").json()
        assert client.get("/api/v1/subing-portfolio/history?index=2").status_code == 404
    assert before["account"]["equity"] == "1000000"
    assert before["products"][-1]["accounts"][0]["fills"] == []
    assert after["day_net"] == "-1"
    assert after["products"][-1]["accounts"][0]["fills"] == [{"fill_at": second}]


@pytest.mark.parametrize(("age", "expected"), [
    (15, "WAITING_MARKET_METADATA"),
    (120, "STALE_OR_STOPPED"),
])
def test_prestart_status_keeps_last_wait_reason(monkeypatch, age, expected):
    seen_at = datetime.now(UTC) - timedelta(seconds=age)
    heartbeat = dict(run_id=None, at=seen_at.isoformat(),
                     status="WAITING_MARKET_METADATA", code="PORTFOLIO_CALENDAR_INCOMPLETE")
    monkeypatch.setattr(api, "read_registration",
                        lambda path: heartbeat if path == api.HEARTBEAT else None)
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        result = client.get("/api/v1/subing-portfolio/status").json()
    assert result["status"] == expected
    assert result["worker_code"] == "PORTFOLIO_CALENDAR_INCOMPLETE"
    assert datetime.fromisoformat(result["worker_at"]) == seen_at
    assert result["run_id"] is None
    assert result["account"] == {}
    assert result["auto_order"] is False


@pytest.mark.parametrize("products", [PORTFOLIO_PRODUCTS, LEGACY_EXPANDED_PORTFOLIO_PRODUCTS])
def test_history_retains_legacy_scope_for_read_only_audit(tmp_path, monkeypatch, products):
    data = json.dumps({"result": {"policy": portfolio_policy(products),
                                  "accounts": {}}, "requested": [], "coverage": []}).encode()
    path = tmp_path / "history.json"
    path.write_bytes(data)
    registration = {"path": str(path), "sha256": hashlib.sha256(data).hexdigest()}
    monkeypatch.setattr(api, "read_registration", lambda _: registration)
    app = FastAPI()
    app.include_router(api.router)
    with TestClient(app) as client:
        response = client.get("/api/v1/subing-portfolio/history")
        assert response.status_code == 200
        assert response.json()["status"] == "HISTORICAL_RESULT"
        assert response.json()["run_id"] == registration["sha256"]
        assert [r["product"] for r in response.json()["products"] if r["enabled"]] == list(products)
        assert response.json()["account"]["policy"] == portfolio_policy(products)
        registration["sha256"] = "0" * 64
        assert client.get("/api/v1/subing-portfolio/history").status_code == 503
    assert path.read_bytes() == data


def test_old_active_binding_only_exposes_audit_snapshot(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from app.subing_model.store import ModelStore, metadata

    store = object.__new__(ModelStore)
    store.engine = create_engine(f"sqlite:///{tmp_path / 'journal.db'}")
    metadata.create_all(store.engine)
    products = LEGACY_EXPANDED_PORTFOLIO_PRODUCTS
    policy = portfolio_policy(products)
    store.create("legacy-run", {"kind": api.KIND, "policy": policy}, {
        "kind": api.KIND, "sequence": 0, "result": {"policy": policy, "accounts": {}},
    })
    binding = {"run_id": "legacy-run"}
    heartbeat = {**binding, "at": datetime.now(UTC).isoformat(), "status": "RUNNING"}
    monkeypatch.setattr(api, "ModelStore", lambda _: store)
    monkeypatch.setattr(api, "read_private_settings_content", lambda _: b"private")
    monkeypatch.setattr(api, "read_registration",
                        lambda path: binding if path == api.ACTIVE_PORTFOLIO else heartbeat)
    data = api.read_status()
    assert data["status"] == "SCOPE_HANDOFF_PENDING"
    assert data["worker_code"] == "PORTFOLIO_SCOPE_HANDOFF_PENDING"
    assert data["worker_status"] == "RUNNING"
    assert not any(row["enabled"] for row in data["products"])
    assert data["account"]["policy"] == policy
    assert [row["product"] for row in data["products"]] == list(products)


def test_historical_commit_requires_contiguous_anchored_journal(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy import create_engine
    from app.subing_model.store import ModelStore, metadata, events

    store = object.__new__(ModelStore)
    store.engine = create_engine(f"sqlite:///{tmp_path / 'journal.db'}")
    metadata.create_all(store.engine)
    policy = portfolio_policy(EXPANDED_PORTFOLIO_PRODUCTS)
    store.create("sample", {"kind": api.KIND, "policy": policy}, {})
    for sequence in range(3):
        store.append("sample", {"event_id": str(sequence), "day": "2026-11-17",
                                "observed_at": "2026-11-17T09:30:00+08:00"}, {}, sequence)
    monkeypatch.setattr(api, "ModelStore", lambda _: store)
    monkeypatch.setattr(api, "read_private_settings_content", lambda _: b"test")
    assert api.portfolio_commit("sample", 2)["event_id"] == "1"
    with store.engine.begin() as connection:
        connection.execute(events.delete().where(events.c.sequence == 1))
    with pytest.raises(HTTPException) as error:
        api.portfolio_commit("sample", 2)
    assert error.value.status_code == 503
    assert error.value.detail["code"] == "PORTFOLIO_COMMIT_UNVERIFIED"


def test_simulation_projection_preserves_execution_and_withholds_unproven_valuations():
    day = "2026-11-30"
    previous = "2026-11-27"
    fill = dict(contract="JM2701", fill_id="paper:fill:1", trading_day=day, gross_realized="22.11",
                decision_at="2026-11-27T21:00:00+08:00", decision_id="original", reasons=["ENTRY"],
                fee="0.15", fill_at="2026-11-27T21:01:00+08:00")
    result = dict(equity="101.15", cash="100", valuation_unproven=["JM2701"],
                  daily={previous: {"equity": "99"}, day: {"equity": "101.15"}},
                  accounts={"JM2701": {
                    "fills": [fill, dict(fill, fill_id="paper:fill:2", trading_day=previous,
                                        fill_at="2026-11-27T14:00:00+08:00")],
                    "open_layers": [{"side": "LONG", "price": "100.9", "trading_day": previous},
                                    {"side": "LONG", "price": "101.2", "trading_day": day}],
                    "valuation_price": "105", "unrealized": "1.15",
                    "pending": {"kind": "ADD", "side": "LONG", "cancel_requested": True},
                  }})
    projection = api.simulation_projection(result, 5, day)
    assert projection["positions"][0] == dict(contract="JM2701", direction="LONG", quantity=2,
                                              average="101.05", today=1, yesterday=1, mark=None,
                                              floating=None, valuation_at=None)
    assert projection["intents"][0]["cancel_requested"] is True
    assert projection["realized"] == "21.96"
    assert [fill["fill_id"] for fill in projection["fills"]] == ["paper:fill:1", "paper:fill:2"]
    assert [row["trading_day"] for row in projection["fills"]] == [day, previous]
    for key in ("decision_id", "decision_at", "reasons"):
        assert projection["fills"][0][key] == fill[key]
    assert projection["floating"] is None
    assert [row["equity"] for row in projection["daily_equity"]] == [None, None]
    result["daily"][day]["day_start"] = "100"
    response = api.project(result, products=(), status="READY", trading_day=day, simulation=projection)
    assert response["account"]["equity"] is None and response["day_net"] is None
    assert response["products"] == [] and "daily" not in response["account"]
    result["valuation_unproven"] = []
    proven = api.simulation_projection(result, 20, day)
    assert proven["floating"] == "1.15"
    assert [row["equity"] for row in proven["daily_equity"]] == [None, "101.15"]


def test_simulation_projection_checks_entire_run_before_truncating_fills():
    day = "2026-11-30"
    first = dict(contract="RB2701", fill_id="duplicate", trading_day=day, fill_at="2026-11-30T09:00:00+08:00")
    fills = [first] + [dict(first, fill_id=f"later-{i}", fill_at="2026-11-30T09:10:00+08:00") for i in range(100)]
    second = dict(first, contract="RB2705")
    result = dict(daily={day: {}}, accounts={"RB2701": {"fills": fills}, "RB2705": {"fills": [second]}})
    with pytest.raises(ValueError, match="PORTFOLIO_FILL_IDENTITY_INVALID"):
        api.simulation_projection(result, 5, day)
    second["fill_id"] = "unique"
    assert len(api.simulation_projection(result, 5, day)["fills"]) == 100
    second["contract"] = "RB2701"
    with pytest.raises(ValueError, match="PORTFOLIO_FILL_CONTRACT_MISMATCH"):
        api.simulation_projection(result, 5, day)
    second.update(contract="RB2705", trading_day="2026-12-01")
    with pytest.raises(ValueError, match="PORTFOLIO_FILL_IDENTITY_INVALID"):
        api.simulation_projection(result, 5, day)


def test_simulation_projection_retains_empty_and_unidentified_rows_for_display_only():
    result = {"accounts": {"RB2701": {}}}
    assert api.simulation_projection(result, 5, None)["fills"] == []
    result["accounts"]["RB2701"]["fills"] = [{"fill_at": "2026-11-30T09:00:00+08:00"}]
    row, = api.simulation_projection(result, 5, None)["fills"]
    assert row["fill_id"] is None and row["trading_day"] is None
    result["accounts"]["RB2701"]["run_id"] = "unrelated:RB2701"
    with pytest.raises(ValueError, match="PORTFOLIO_ACCOUNT_MISMATCH"):
        api.simulation_projection(result, 5, None, run_id="paper-run")
