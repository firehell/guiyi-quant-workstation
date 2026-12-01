from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from guiyi_quant.bd_strategy import BDAccount, BDDecision, BDStrategy, _Frame

FLAT = BDAccount(D(100000), D(100000), 0, 0, 0, D(0), D(0), None, D(3000), D(4000))
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def held(side=1, tactical=0, profit=100):
    return replace(FLAT, side=side, core_qty=3, tactical_qty=tactical, core_net_profit=D(profit),
                   trade_net_profit=D(profit), trade_start_equity=D(100000))


def frame(close, *, top=102, bottom=98, upper=110, lower=90, marker=0, flip=0, high=None, low=None):
    return _Frame(D(high if high is not None else close + 1), D(low if low is not None else close - 1),
                  D(close), D(top), D(bottom), D(upper), D(lower), marker, flip)


def step(s, f, a):
    s._observe_account(a)
    result = s._decide(f, a)
    s._history.append(f)
    return result


@pytest.mark.parametrize("side", [1, -1])
def test_core_then_profitable_flip_and_band_exit(side):
    s = BDStrategy()
    s._history.extend([frame(95 if side == 1 else 105)] * 6)
    first = step(s, frame(100, flip=side), FLAT)
    assert first.core_target == (3 if side == 1 else 2)
    assert first.side == side and first.tactical_target == 0
    assert step(s, frame(100, flip=side), held(side, profit=-5)) is None
    assert step(s, frame(100), held(side)) is None
    assert step(s, frame(100, flip=side), held(side)) == BDDecision(side, 3, 1, "BD_FLIP")
    assert step(s, frame(100, flip=side), held(side, tactical=1)) is None
    close_out = step(s, frame(97 if side == 1 else 103), held(side, tactical=1))
    assert close_out == BDDecision(0, 0, 0, "BAND_EXIT")
    assert step(s, frame(100), held(side)) == close_out


def test_trim_recovers_only_after_actual_reduction_and_later_break():
    s = BDStrategy()
    a = held(tactical=1)
    trim = step(s, frame(105, high=108, marker=1), a)
    assert trim == BDDecision(1, 3, 0, "RSI_TRIM")
    assert step(s, frame(109), a) is None  # reduction failed
    step(s, frame(103, high=105, marker=1), a)
    assert step(s, frame(105), held()) is None
    assert step(s, frame(106), held(profit=-1)) is None
    assert step(s, frame(106), held()) == BDDecision(1, 3, 1, "REFILL")


def test_floor_latched_and_trade_loss_forces_exit_even_in_warmup_gap():
    s = BDStrategy()
    a = replace(held(), equity=D(80000))
    result = s.on_bar(START, D(100), D(101), D(99), D(100), a)
    assert result == BDDecision(0, 0, 0, "ACCOUNT_FLOOR")
    s._history.extend([frame(95)] * 6)
    assert step(s, frame(100), FLAT) is None
    s = BDStrategy()
    assert step(s, frame(100), replace(held(), trade_net_profit=D(-15000))).reason == "TRADE_LOSS_LIMIT"


def test_range_needs_new_close_outside_prior_range_and_band():
    s = BDStrategy()
    s._history.extend([frame(value) for value in [100, 101, 98, 101, 100, 97]])
    assert step(s, frame(99), FLAT) is None
    assert step(s, frame(104, low=98), FLAT).reason == "RANGE_BREAK"


def test_bollinger_exception_suppresses_cross_then_trims_divergence():
    s = BDStrategy()
    s._history.extend([frame(105)] * 6)
    a = held(tactical=1)
    assert step(s, frame(116, upper=114, lower=85, high=118, marker=1), a) is None
    assert step(s, frame(112, upper=115, lower=84, high=119, marker=1), a).reason == "BOLL_DIVERGENCE"
    assert step(s, frame(101), held()).reason == "SPECIAL_BAND_EXIT"


def test_gap_uses_completed_bar_and_only_after_fill_tightens_protection():
    s = BDStrategy()
    s._history.extend([frame(96)] * 6)
    assert step(s, frame(105, low=104), FLAT).reason == "GAP_UP"
    assert step(s, frame(101), held()).reason == "SPECIAL_BAND_EXIT"
    # A canceled gap entry leaves the following ordinary position with its regular line.
    s = BDStrategy()
    s._history.extend([frame(96)] * 6)
    step(s, frame(105, low=104), FLAT)
    step(s, frame(97), FLAT)
    assert step(s, frame(100), FLAT).reason == "CROSS_LOWER"
    assert step(s, frame(100), held()) is None


def test_real_formula_prefix_and_clock():
    prices = [D(100 + (i % 17 if (i // 17) % 2 else 16 - i % 17)) for i in range(130)]

    def replay(n):
        s = BDStrategy()
        return [s.on_bar(START + timedelta(minutes=30 * i), p, p+1, p-1, p, FLAT if i >= 34 else None)
                for i, p in enumerate(prices[:n])]
    all_decisions = replay(len(prices))
    assert all_decisions[:87] == replay(87)
    assert any(all_decisions)
    s = BDStrategy()
    s.on_bar(START, D(1), D(1), D(1), D(1))
    with pytest.raises(ValueError, match="CLOCK"):
        s.on_bar(START, D(1), D(1), D(1), D(1))
    with pytest.raises(ValueError, match="PRICE"):
        s.on_bar(START + timedelta(minutes=30), D(2), D(1), D(1), D(1))
    with pytest.raises(ValueError, match="MARGIN"):
        replace(FLAT, long_margin_per_lot=D(0))


def test_down_gap_uses_normal_short_entry_and_white_exit():
    s = BDStrategy()
    s._history.extend([frame(105)] * 6)
    assert step(s, frame(96, high=97), FLAT).reason == "CROSS_UPPER"
    assert step(s, frame(100), held(-1)) is None
    assert step(s, frame(103), held(-1)).reason == "BAND_EXIT"


def test_bd_flat_zero_retains_previous_nonzero_sign():
    s = BDStrategy()
    for i, close in enumerate([D(100)] * 26 + [D(99), D(101), D(100), D(99)]):
        s.on_bar(START + i * timedelta(minutes=30), close, close + 1, close - 1, close)
        if i == 28:
            assert s._last_sign == 1 and s._history[-1].flip == 0
    assert s._last_sign == -1 and s._history[-1].flip == -1
