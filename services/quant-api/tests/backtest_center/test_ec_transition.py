from datetime import date
from decimal import Decimal

import pytest

from app.backtest_center import ec_transition
from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_inputs import Day

D = Decimal
FRIDAY = date(2026, 5, 8)
MONDAY = date(2026, 5, 11)


def test_transition_preserves_trade_limits_and_separates_settlement_inputs():
    friday = Day(FRIDAY, D("2748.9"), D("1832.6"), D("2355.0"), D("2290.8"), D("2376.0"))
    monday = Day(MONDAY, D("2826"), D("1884"), D("2444.5"), D("2355.0"), D("2424.5"))
    old = ec_transition.project_day("EC2606", friday)
    new = ec_transition.project_day("EC2606", monday)
    assert old.settlement == new.previous_settlement == D("2355.1")
    assert new.intraday_margin_reference == D("2355.0")
    assert (new.limit_down, new.limit_up) == (monday.limit_down, monday.limit_up)


def test_transition_rejects_unknown_contract_or_conflicting_dated_hdf():
    day = Day(MONDAY, D("2826"), D("1884"), D("2444.5"), D("2355.1"), D("2424.5"))
    for contract in ("EC2606", "EC2608"):
        with pytest.raises(ec_transition.TransitionBlocked, match="PLUS_EC_SETTLEMENT_BRIDGE_UNVERIFIED") as failure:
            ec_transition.project_day(contract, day)
        assert failure.value.trading_day == MONDAY


def test_margin_reference_only_applies_to_carried_lots_before_settlement():
    assert ec_transition.position_margin_value(D("2355"), D("2424.5"), 1, 1, 50) == D("238975")


def test_limit_order_terms_pin_daily_costs_and_explicitly_bound_eligible_days():
    rates = {"long_margin_ratio": "0.22", "short_margin_ratio": "0.22"}
    terms = {
        **rates, "commission_type": "by_money", "open_commission": "0.0006", "close_commission": "0.0006",
        "close_commission_today": "0.0012", "min_order_quantity": "1", "max_order_quantity": "50",
    }
    ec_transition.check_limit_order_terms((MONDAY,), {MONDAY: terms}, {MONDAY: rates}, "5m")
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_COST_CONFLICT"):
        ec_transition.check_limit_order_terms(
            (MONDAY,), {MONDAY: {**terms, "close_commission_today": "0.0006"}}, {MONDAY: rates}, "5m",
        )
    with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
        ec_transition.limit_price(date(2026, 5, 12), None, buy=True)
