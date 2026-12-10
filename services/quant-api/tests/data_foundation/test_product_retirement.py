from __future__ import annotations

from datetime import date
import csv

import pytest

from app.core.env import PROJECT_ROOT
from app.market_data.operational_universe import load_active_products, load_operational_products
from app.market_data.product_retirement import (
    ProductRetiredError,
    assert_not_retired,
    is_retired,
    load_retired_products,
)

REMOVED = frozenset({"b", "bu", "bz", "hc", "l", "pb", "pf", "pg", "pl", "pr", "px", "rm", "sf", "sn", "ss", "y"})

def test_retired_products_file_is_exact_and_disjoint_from_active() -> None:
    retired = load_retired_products()
    assert retired == REMOVED | {"br", "cs", "if", "ih", "lu", "nr", "pd", "pt", "rs", "sp"}
    active = load_active_products()
    assert len(active) == 43
    assert load_operational_products() == active
    assert retired.isdisjoint(active)
    for name in ("product_sectors.csv", "product_window_starts.csv"):
        with (PROJECT_ROOT / "data/universe" / name).open(encoding="utf-8") as source:
            assert retired.isdisjoint(row[0] for row in csv.reader(source))
    retained_neighbors = {"a", "pp", "v", "p", "oi", "sm", "rb"}
    assert retained_neighbors <= set(active)
    for neighbor in retained_neighbors:
        assert_not_retired(f" {neighbor.upper()} ")


def test_assert_not_retired_uses_exact_membership() -> None:
    retired = frozenset({"br", "cs", "ic", "if", "ih", "im", "lu", "nr", "sp"})
    assert_not_retired("jm", retired=retired)
    assert not is_retired("jm", retired=retired)
    with pytest.raises(ProductRetiredError) as exc:
        assert_not_retired("BR", retired=retired)
    assert exc.value.code == "PRODUCT_RETIRED"


@pytest.mark.parametrize("symbol", sorted(REMOVED | {"pd", "pt", "rs"}))
def test_retirement_precedes_catalog_and_strategy_reads(symbol):
    from app.guiyi_cli.data_commands import _active_product
    from app.market_data.domain import ContractTradingDayQuery
    from app.market_data.market_data_service import MarketDataError, MarketDataService
    from app.market_data.newow.market_reference_after_close import latest_formal_reference
    from app.market_data.newow.v2_scope import Scope, validate_formal_scope

    product = f" {symbol.upper()} "
    contract = f"{symbol.upper()}2701"
    day = date(2026, 11, 26)
    market = MarketDataService(None, None)
    with pytest.raises(MarketDataError, match="PRODUCT_RETIRED"):
        market.latest_dominant_segment(product)
    with pytest.raises(MarketDataError, match="PRODUCT_RETIRED"):
        market.query_contract_trading_days(ContractTradingDayQuery(product, contract, "1d", day, day))
    with pytest.raises(ProductRetiredError, match="PRODUCT_RETIRED"):
        _active_product(product)
    with pytest.raises(ProductRetiredError, match="PRODUCT_RETIRED"):
        latest_formal_reference(product, "trend", "1d", session_factory=None)
    with pytest.raises(ValueError, match="V2_SCOPE_PRODUCT_UNSUPPORTED"):
        validate_formal_scope(Scope("retired-product", (product,), ()))


@pytest.mark.parametrize("symbol", sorted(REMOVED))
def test_retirement_precedes_public_market_reads(symbol, monkeypatch):
    from fastapi import FastAPI, WebSocketDisconnect
    from fastapi.testclient import TestClient

    from app.api import market, market_live

    def unexpected(*args, **kwargs):
        pytest.fail("retired market requests must stop before a data read")

    app = FastAPI()
    app.include_router(market.router)
    app.include_router(market_live.router)
    app.dependency_overrides[market.get_db] = unexpected
    monkeypatch.setattr(market_live, "get_async_redis_connection", unexpected)
    params = {"symbol": symbol.upper(), "frequency": "1m", "series_kind": "actual_dominant"}
    with TestClient(app) as client:
        for route in ("bars/page", "contract-directory", "data-system/calendar", "research/product", "state"):
            response = client.get(f"/api/v1/market/{route}", params=params)
            assert response.status_code == 410
            assert "PRODUCT_RETIRED" in response.text
        with pytest.raises(WebSocketDisconnect) as caught:
            with client.websocket_connect("/api/v1/market/ws", params=params):
                pytest.fail("retired product accepted")
        assert (caught.value.code, caught.value.reason) == (1008, "PRODUCT_RETIRED")
