from datetime import date, datetime
from decimal import Decimal

import pytest

from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import Session


def sessions(*days):
    return tuple(Session(day, datetime.fromisoformat(f"{day}T09:00:00+08:00"),
                         datetime.fromisoformat(f"{day}T10:15:00+08:00")) for day in days)


def test_ao2502_keeps_minimum_one_until_delivery_and_uses_fifteen_afterward():
    before, outgoing = date(2025, 1, 27), date(2025, 2, 5)
    terms = DatedCosts.load(None, "AO2502", (before, outgoing), signal_frequency="30m",
                           minimum_order_size=True, verified_sessions=sessions(before, outgoing))
    assert terms.minimum_market_bounds == {before: (1, 1, 500), outgoing: (15, 15, 500)}
    assert terms.settlement_long_margin(before) == Decimal(".15")
    assert terms.settlement_long_margin(outgoing) == Decimal(".15")


def test_ao_dated_order_kinds_follow_july_2026_exchange_cutover():
    before, after = date(2026, 7, 3), date(2026, 7, 6)
    terms = DatedCosts.load(None, "AO2609", (before, after), signal_frequency="60m",
                           minimum_order_size=True, verified_sessions=sessions(before, after))
    assert terms.minimum_market_bounds == {before: (1, 1, 500), after: (1, 1, 60)}
    assert terms.snapshot()["limit_order_trading_days"] == [before.isoformat()]
    assert terms.snapshot()["market_order_trading_days"] == [after.isoformat()]


def test_ao_full_order_window_checks_exact_dated_session_coverage():
    day = date(2023, 10, 10)
    with pytest.raises(BacktestError, match="BACKTEST_SESSION_UNVERIFIED"):
        DatedCosts.load(None, "AO2311", (day,), signal_frequency="30m", minimum_order_size=True)
    with pytest.raises(BacktestError, match="PLUS_COST_PROFILE_COVERAGE_MISSING"):
        DatedCosts.load(None, "AO2502", (day,), signal_frequency="30m", minimum_order_size=True,
                       verified_sessions=sessions(day))
