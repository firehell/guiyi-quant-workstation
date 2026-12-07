from types import SimpleNamespace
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


def test_ec2607_uses_official_settlement_and_preserves_native_market_reference():
    friday = Day(FRIDAY, D("3059.1"), D("2039.4"), D("2593.5"), D("2549.3"), D("2618.5"))
    monday = Day(MONDAY, D("3112.0"), D("2074.5"), D("2679.5"), D("2593.5"), D("2671.5"))

    old = ec_transition.project_day("EC2607", friday)
    new = ec_transition.project_day("EC2607", monday)

    assert old.settlement == new.previous_settlement == D("2593.3")
    assert new.intraday_margin_reference == D("2593.5")
    assert (new.limit_down, new.limit_up, new.last_close) == (monday.limit_down, monday.limit_up, monday.last_close)
    assert (ec_transition.identity("EC2606", MONDAY)["official_daily_sha256"]
            == ec_transition.identity("EC2607", MONDAY)["official_daily_sha256"])
    assert ec_transition.identity("EC2606", MONDAY) != ec_transition.identity("EC2607", MONDAY)
    with pytest.raises(ec_transition.TransitionBlocked):
        ec_transition.project_day("EC2606", monday)


def test_native_bindings_can_share_a_proxy_without_crossing_contracts():
    checked = []
    native = SimpleNamespace(get_settle_price=lambda code, _: f"settlement:{code}",
                             get_prev_settlement=lambda code, _: f"previous:{code}")

    def account(code):
        checked.append(code)
        return SimpleNamespace(get_positions=lambda: ())

    env = SimpleNamespace(data_proxy=native, get_account=account)
    fri_2606 = Day(FRIDAY, D("2748.9"), D("1832.6"), D("2355.0"), D("2290.8"), D("2376.0"))
    fri_2607 = Day(FRIDAY, D("3059.1"), D("2039.4"), D("2593.5"), D("2549.3"), D("2618.5"))
    for contract, fact in (("EC2606", fri_2606), ("EC2607", fri_2607)):
        projected = ec_transition.project_day(contract, fact)
        ec_transition.bind_native_transition(env, contract, {FRIDAY: projected})

    assert checked == ["EC2606", "EC2607"]
    assert native.get_settle_price("EC2606", FRIDAY) == 2355.1
    assert native.get_settle_price("EC2607", FRIDAY) == 2593.3
    assert native.get_prev_settlement("EC2607", FRIDAY) == 2549.3
    assert native.get_prev_settlement("EC2608", FRIDAY) == "previous:EC2608"
    assert native.get_settle_price("EC2607", date(2026, 5, 7)) == "settlement:EC2607"


def test_launch_order_uses_verified_day_limits_only_for_the_new_order_policy():
    launch = date(2023, 8, 18)
    facts = Day(launch, D("936"), D("624"), D("895"), D("780"), D("916.3"))
    assert len(ec_transition.LAUNCH_ORDER_DAYS) == 28
    assert ec_transition.limit_price(launch, facts, buy=True, policy=ec_transition.LAUNCH_POLICY) == D("936")
    assert ec_transition.limit_price(launch, facts, buy=False, policy=ec_transition.LAUNCH_POLICY) == D("624")
    for day, policy in ((launch, ec_transition.POLICY), (MONDAY, ec_transition.LAUNCH_POLICY),
                        (date(2023, 8, 21), ec_transition.LAUNCH_POLICY)):
        with pytest.raises(BacktestError, match="PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"):
            ec_transition.limit_price(day, facts, buy=True, policy=policy)


def test_ec2404_holiday_quote_facts_check_exchange_market_and_limit_reference():
    day = date(2023, 9, 27)
    facts = Day(day, D("873.6"), D("714.7"), D("750.7"), D("794.2"), D("753.4"))
    evidence = ec_transition.load_launch_extension("EC2404", (day,))
    assert len(evidence["days"]) == 52
    assert ec_transition.project_day("EC2404", facts, launch_extension=evidence) == facts
    with pytest.raises(ec_transition.TransitionBlocked, match="PLUS_EC2404_DATED_MARKET_FACTS_UNVERIFIED"):
        ec_transition.project_day(
            "EC2404", Day(day, D("873.7"), D("714.7"), D("750.7"), D("794.2"), D("753.4")),
            launch_extension=evidence,
        )
    assert ec_transition.limit_price(day, facts, buy=True, policy=ec_transition.LAUNCH_EXTENSION_POLICY) == D("873.6")
