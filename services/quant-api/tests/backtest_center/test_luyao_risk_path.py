from datetime import datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.backtest_center.luyao_risk_path import reference_path, _observe
from app.market_data.domain import CanonicalBar

START = datetime.fromisoformat("2025-03-07T15:00:00+08:00")


def bar(i, o, h, l, c, volume=1):
    at = START + timedelta(minutes=i)
    return CanonicalBar(
        at, START.date(), D(o), D(h), D(l), D(c), D(volume), None, D(100001)
    )


@pytest.mark.parametrize(
    "side,path",
    [
        ("LONG", [bar(1, 100, 101, 97, 98), bar(2, 98, 104, 98, 103)]),
        ("SHORT", [bar(1, 100, 103, 99, 102), bar(2, 102, 102, 96, 97)]),
    ],
)
def test_nested_and_adverse_crossings_are_observations(side, path):
    sign = 1 if side == "LONG" else -1
    _, order = _observe(
        path, side, {"initial_stop": D(100 - sign * 2), "target": D(100 + sign * 3)}
    )
    assert order == {"target": "STOP_FIRST"}


def test_tie_uses_reconciled_minutes_and_preserves_unresolved_minute_order():
    combined = bar(30, 100, 113, 93, 105, 2)
    prefix = dict(
        current="100",
        tick="1",
        risk_distance={"LONG": "6"},
        reward_distance={"LONG": "12"},
    )
    for minutes, order in (
        ([bar(1, 100, 100, 93, 94), bar(30, 94, 113, 94, 105)], "STOP_FIRST"),
        ([bar(1, 100, 113, 93, 105), bar(30, 105, 105, 105, 105)], "ORDER_UNKNOWN"),
    ):
        market = SimpleNamespace(
            query_contract_trading_days=lambda query: SimpleNamespace(bars=minutes)
        )
        value = reference_path(market, "c", "C2505", START, [combined], prefix, "LONG")
        assert (
            value["frequency"] == "1m"
            and value["initial_stop_vs_threshold"]["review_2r"] == order
        )
        assert value["levels"]["review_44000"] == "111"
    market = SimpleNamespace(
        query_contract_trading_days=lambda query: SimpleNamespace(bars=[])
    )
    value = reference_path(market, "c", "C2505", START, [combined], prefix, "LONG")
    assert (
        value["frequency"] == "30m"
        and value["diagnostic"] == "MINUTE_AGGREGATION_MISMATCH"
    )
    assert value["initial_stop_vs_threshold"]["review_44000"] == "ORDER_UNKNOWN"
