from contextlib import nullcontext
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api import market_newow
from app.db import readonly
from app.market_data.newow import status_observation


def test_readonly_status_route_rejects_future_and_duplicate_parameters(monkeypatch):
    app = FastAPI()
    app.include_router(getattr(market_newow, "indicator_router", market_newow.router))
    app.dependency_overrides[market_newow.get_db] = lambda: SimpleNamespace(get_bind=lambda: None)
    monkeypatch.setattr(readonly, "readonly_transaction", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(market_newow, "build_market_data_service", lambda db: None)
    monkeypatch.setattr(status_observation, "status_observation", lambda db, service, **kw: kw)
    monkeypatch.delenv("GUIYI_NEWOW_REFERENCE_MODE", raising=False)
    query = dict(symbol="jm", trading_day="2025-07-03", status_at="2025-07-03T07:00:00Z",
                 status_period="60m", status_kind="trend", status_contract="JM2509")
    client = TestClient(app)
    url = "/api/v1/market/newow/status-observation"
    result = client.get(url, params=query).json()
    assert result["trend"] and not result["allow_live"] and result["contract"] == "JM2509"
    assert client.get(url, params=dict(query, status_source="latest_completed")).json()["allow_live"]
    assert client.get(url, params=dict(query, status_at="2099-01-01T00:00:00Z")).status_code == 422
    assert client.get(url, params=[*query.items(), ("symbol", "ag")]).status_code == 422
