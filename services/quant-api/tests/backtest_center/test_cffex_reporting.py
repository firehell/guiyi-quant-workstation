from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.backtest_center.cffex_reporting import ReportingFees, reporting_fee
from app.backtest_center.errors import BacktestError
from app.backtest_center.rollover_trial import settlement_attribution


@pytest.mark.parametrize(('day', 'messages', 'filled_orders', 'expected'), [
    (date(2026, 5, 29), 2, 0, 2),
    (date(2026, 6, 1), 2000, 0, 0),
    (date(2026, 6, 1), 2001, 667, 0),
    (date(2026, 6, 1), 2001, 666, 2),
    (date(2026, 6, 1), 8001, 0, 28008),
    (date(2026, 6, 1), 8001, 2667, 16006),
])
def test_exchange_rule_by_contract_day(day, messages, filled_orders, expected):
    assert reporting_fee(day, messages, filled_orders) == Decimal(expected)


def test_native_submission_and_cancel_are_chargeable_without_a_trade():
    state = ReportingFees({'IC2302', 'IC2303'})
    day = date(2023, 1, 5)
    state.submit(day, 'IC2302', '1')
    state.cancel(day, 'IC2302', '1')
    state.submit(day, 'IC2303', '2')
    state.trade(day, 'IC2303', '2')
    state.trade(day, 'IC2303', '2')
    expected = {'IC2302': Decimal(2), 'IC2303': Decimal(1)}
    amounts, details = state.prepare(day)
    assert amounts == expected
    assert details['IC2302']['orders_with_fills'] == 0
    assert details['IC2303']['orders_with_fills'] == 1
    account = SimpleNamespace(management_fees=0)
    assert state.native_daily_charge(account, 1.0) == 3.0
    account.management_fees = 3.0
    state.confirm(account)
    with pytest.raises(BacktestError, match='CFFEX_REPORTING_SETTLEMENT_UNVERIFIED'):
        state.native_daily_charge(account, 1.0)
    with pytest.raises(BacktestError, match='CFFEX_REPORTING_EVENT_UNVERIFIED'):
        state.cancel(day, 'IC2302', '1')


def test_attribution_includes_fee_from_an_order_with_no_fill():
    marks = [{'contract': 'IC2302', 'settlement': '6000', 'previous_settlement': '6000', 'quantity': 0}]
    assert settlement_attribution(marks, [], {}, multiplier=200, reporting_fees={'IC2302': Decimal(2)}) == -2
    assert Decimal(marks[0]['fees']) == Decimal(2)
    assert Decimal(marks[0]['order_reporting_fees']) == Decimal(2)
