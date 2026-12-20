from datetime import date

from app.backtest_center.plus_costs import DatedCosts, reviewed_cost_path


def test_jm_pinned_order_and_gross_opening_limits_follow_physical_day():
    contract = "JM2509"
    before, after = date(2025, 7, 28), date(2025, 7, 29)
    costs = DatedCosts.load(reviewed_cost_path(contract), contract, (before, after), signal_frequency="30m")
    assert costs.order_quantity_admitted(before, 1000, opening=True, opened_today=1000)
    assert not costs.order_quantity_admitted(before, 1001, opening=False, opened_today=0)
    assert costs.order_quantity_admitted(after, 10, opening=True, opened_today=490)
    assert not costs.order_quantity_admitted(after, 11, opening=True, opened_today=490)
    assert costs.order_quantity_admitted(after, 11, opening=False, opened_today=500)
    assert not costs.order_quantity_admitted(date(2025, 7, 30), 1, opening=True, opened_today=0)
