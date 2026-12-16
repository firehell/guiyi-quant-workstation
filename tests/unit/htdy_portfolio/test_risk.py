from datetime import datetime, timedelta
from decimal import Decimal as D
import json
import pytest
from scripts.research.htdy_portfolio import configurations
from scripts.research.htdy_portfolio_risk import physical_atr, Pause, opening_filter


def test_policy_config_constrains_external_inputs_and_normalizes_decimal():
    req = configurations(["--risk-policy", "sector", "--max-margin", "0.2000"])[0][1]
    assert req["risk_policy"] == "sector" and req["max_margin"] == "0.2"
    assert configurations(["--config", json.dumps(req)]) == [("U", req)]
    for k, v in (
        ("risk_policy", "unverified"),
        ("max_margin", 0.9),
        ("commission", "1.00001"),
        ("delay", True),
        ("max_positions", 1.5),
        ("max_lots", -1),
    ):
        with pytest.raises(ValueError):
            configurations(["--config", json.dumps(req | {k: v})])


def test_atr20_uses_signal_bar_and_only_prior_bars_from_the_same_segment():
    first = datetime.fromisoformat("2025-01-02T09:05:00+08:00")
    bars = [
        ((first + timedelta(minutes=i * 5)).isoformat(), 100, 101, 99, 100)
        for i in range(21)
    ]
    bars[-1] = (bars[-1][0], 110, 112, 110, 111)
    end = datetime.fromisoformat(bars[-1][0])
    assert physical_atr(bars[:-1], 2) == {}
    expected = (D(2) * 19 + 12) / 20
    assert physical_atr(bars, 2) == {end: expected}
    bars.append(((end + timedelta(minutes=5)).isoformat(), 1000, 1001, 999, 1000))
    assert physical_atr(bars, 2)[end] == expected


def test_atr_budget_distinguishes_fixed_from_prior_equity_and_records_trigger():
    def evaluate(policy, atr, amount):
        evidence = {}
        action = opening_filter(
            policy, "ta", set(), atr, 8, 5, D(amount), None, evidence
        )
        return action, evidence

    assert evaluate("atr_fixed", D("12.5"), 100000)[0] is None
    assert evaluate("atr_fixed", D("12.6"), 300000)[0] == "MINIMUM_OVER_ATR_BUDGET"
    action, evidence = evaluate("atr_equity", D("12.5"), 100000)
    assert action == "MINIMUM_OVER_ATR_BUDGET"
    assert D(evidence["estimated_risk"]) == 1000 and D(evidence["risk_limit"]) == 500
    assert evaluate("atr_equity", D("12.5"), 200000)[0] is None
    assert evaluate("atr_equity", D(0), 200000)[0] == "ATR_UNAVAILABLE"
    assert evaluate("atr_equity", None, 200000)[0] == "ATR_UNAVAILABLE"


def test_sector_checks_same_timestamp_reservations():
    assert (
        opening_filter("sector", "zn", {"ta", "al"}, None, 1, 5, 200000, None, {})
        == "SECTOR_ALREADY_RESERVED"
    )
    assert (
        opening_filter("sector", "zn", {"ta", "oi"}, None, 1, 5, 200000, None, {})
        is None
    )


def test_drawdown_only_pauses_on_crossing_then_rearms_after_recovery():
    pause = Pause(D(200000))
    assert pause.settle(D(180000), []) == ["DAILY_DRAWDOWN_10_PERCENT"]
    for day in range(5):
        assert (
            opening_filter("pause", "ta", set(), None, 8, 5, 200000, pause, {})
            == "PAUSED_NEW_ENTRIES"
        )
        assert pause.remaining == 5 - day
        assert not pause.settle(D(179000), [])
    assert opening_filter("pause", "ta", set(), None, 8, 5, 200000, pause, {}) is None
    assert not pause.settle(D(195000), [])
    assert pause.settle(D(180000), []) == ["DAILY_DRAWDOWN_10_PERCENT"]


def test_consecutive_losses_reset_at_flat():
    pause = Pause(D(200000))
    assert not pause.settle(D(199998), [-1, -1])
    assert not pause.settle(D(199994), [-1, -1, 0, -1, -1])
    assert pause.settle(D(199991), [-1, -1, -1]) == ["FIVE_CONSECUTIVE_LOSSES"]
    assert pause.streak == 0 and pause.remaining == 5
