from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.backtest_center.luyao_veto_path import evaluate_veto_path, summarize_veto_paths


BASE = datetime(2025, 1, 6, tzinfo=timezone.utc)


def prefix(side="LONG", count=14):
    # Engine input is float OHLC, six completed bars on each side.
    bars = [SimpleNamespace(bar_end=BASE + timedelta(minutes=30*i),
                            high=101., low=99., close=100.) for i in range(count)]
    if side == "LONG":
        bars[6].high = 102.
    else:
        bars[6].low = 98.
    return bars


def score(side, prices, *, bars=None, required=D(7), entry=D(100)):
    bars = prefix(side) if bars is None else bars
    sign = 1 if side == "LONG" else -1
    path = [SimpleNamespace(end=bars[-1].bar_end + timedelta(minutes=i + 1),
                            open=D(o), high=D(h), low=D(l), close=D(c), volume=v)
            for i, (o, h, l, c, v) in enumerate(prices)]
    return evaluate_veto_path(side=side, entry=entry, stop=entry - 3*sign,
                              protect=entry + 4*sign, target=entry + 7*sign,
                              pivot=D(100 + 2*sign), required=required, required_actual=D(7), prefix=bars, path=path)


@pytest.mark.parametrize("side,prices,outcome_1r,outcome_2r", [
    ("LONG", [(100, 104, 97, 101, 1)], "SAME_MINUTE_AMBIGUOUS", "STOP_FIRST"),
    ("SHORT", [(100, 103, 93, 100, 1)], "SAME_MINUTE_AMBIGUOUS", "SAME_MINUTE_AMBIGUOUS"),
    ("SHORT", [(93, 105, 92, 101, 1)], "TARGET_FIRST", "TARGET_FIRST"),
    ("LONG", [(97, 107, 97, 104, 1)], "STOP_FIRST", "STOP_FIRST"),
    ("LONG", [(100, 104, 100, 103, 1), (103, 103, 97, 99, 1)], "TARGET_FIRST", "STOP_FIRST"),
    ("SHORT", [(100, 100, 98, 99, 1)], "UNRESOLVED", "UNRESOLVED"),
])
def test_signed_first_touch_distinguishes_open_from_intraminute(side, prices, outcome_1r, outcome_2r):
    result = score(side, prices)
    assert (result["outcome_1r"], result["outcome_2r"]) == (outcome_1r, outcome_2r)


def test_no_trade_minute_cannot_touch_and_wicks_do_not_count_as_close_across():
    result = score("LONG", [(108, 108, 108, 108, 0), (100, 103, 97, 102, 1)])
    assert result["traded_minutes"] == 1 and result["path_minutes"] == 2
    assert result["outcome_2r"] == "STOP_FIRST"
    assert result["pivot_path"] == "TOUCH_ONLY"
    assert result["pivot_touch_vs_stop"] == "SAME_MINUTE_AMBIGUOUS"
    assert result["pivot_vs_stop"] == "STOP_BEFORE_CROSS"


def test_last_confirmed_same_price_resets_breach_history_and_excludes_double_extremum():
    bars = prefix(count=51)
    bars[13].high = bars[13].close = 104.
    # New most-recent source at index 26, confirmed at 32, without a later breach.
    bars[26].high = 102.
    bars[40].high, bars[40].low = 101.5, 98.
    result = score("LONG", [(100, 103, 100, 103, 1), (100, 100, 97, 99, 1)], bars=bars)
    assert (result["pivot_source_index"], result["pivot_confirmed_index"], result["pivot_age_bars"]) == (26, 32, 18)
    assert not result["pivot_prebroken"]
    assert result["pivot_vs_stop"] == "CROSSED_BEFORE_STOP"
    bars[35].high = bars[35].close = 104.
    stale = score("LONG", [(100, 107, 100, 104, 1)], bars=bars)
    assert stale["pivot_prebroken"]
    assert stale["pivot_first_prior_close_beyond"] == bars[35].bar_end.isoformat()
    tally = summarize_veto_paths([stale, result])
    assert tally["stale_vs_outcome_2r"]["PREBROKEN"]["TARGET_FIRST"] == 1
    assert tally["stale_vs_outcome_2r"]["INTACT"]["STOP_FIRST"] == 1


def test_nearest_signal_pivot_must_match_original_evidence():
    bars = prefix(count=30)
    bars[19].high = 101.5
    with pytest.raises(ValueError, match="VETO_SIGNAL_PIVOT_MISMATCH"):
        score("LONG", [(100, 102, 100, 102, 1)], bars=bars)

@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_only_previously_broken_levels_removed_and_missing_never_passes(side):
    sign = 1 if side == "LONG" else -1
    bars = prefix(side, count=31)
    key = "high" if side == "LONG" else "low"
    # A later break at index 13 is deliberately a tie, so no extra pivot is created.
    for i in (13, 14):
        setattr(bars[i], key, 100. + 4*sign)
        bars[i].close = 100. + 4*sign
    prices = [(100, 101, 99, 100, 1)]
    missing = score(side, prices, bars=bars)
    assert missing["intact_verdict"] == "MISSING" and missing["intact_space"] is None

    setattr(bars[22], key, 100. + 7*sign)
    enough = score(side, prices, bars=bars)
    assert enough["intact_verdict"] == "SUFFICIENT" and D(enough["intact_space"]) == 7
    assert D(enough["intact_pivot"]) == 100 + 7*sign
    insufficient = score(side, prices, bars=bars, required=D(8))
    assert insufficient["intact_verdict"] == "INSUFFICIENT"
    tally = summarize_veto_paths([missing, enough, insufficient])
    assert all(c["UNRESOLVED"] == 1 for c in tally["intact_vs_outcome_2r"].values())

    # Same-price reconfirmation supersedes an older breach.
    setattr(bars[22], key, 100. + 2*sign)
    reset = score(side, prices, bars=bars)
    assert not reset["pivot_prebroken"]
    assert D(reset["intact_pivot"]) == 100 + 2*sign

@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_open_cannot_jump_across_frozen_signal_obstacle(side):
    sign = 1 if side == "LONG" else -1
    bars = prefix(side, count=32)
    # An alternate signal line seven points away passes the frozen signal budget.
    key = "high" if side == "LONG" else "low"
    for i in (13, 14):
        setattr(bars[i], key, 100. + 4*sign)
        bars[i].close = 100. + 4*sign
    setattr(bars[22], key, 100. + 7*sign)
    px = 100 + 8*sign
    value = score(side, [(px, px, px, px, 1)], bars=bars, entry=D(px))
    assert value["intact_verdict"] == "SUFFICIENT" and value["intact_open_verdict"] == "INSUFFICIENT"
    assert D(value["intact_open_pivot"]) == 100 + 7*sign and D(value["intact_open_space"]) == -1

def test_adverse_gap_uses_nearer_intact_line_below_signal_reference():
    bars = prefix(count=47)
    # The signal's 102 line is broken, but a later 107 line is still intact.
    for i in (13, 14):
        bars[i].high = bars[i].close = 104.
    bars[22].high = 107.
    # A confirmed high below the signal reference would be broken on the
    # signal bar. The filter uses the completed closes strictly before it.
    for i in range(27, 46):
        bars[i].high, bars[i].low, bars[i].close = 98., 95., 97.
    bars[36].high = 99.
    result = score("LONG", [(98, 98, 98, 98, 1)], bars=bars, entry=D(98))
    assert D(result["intact_pivot"]) == 107 and D(result["intact_open_pivot"]) == 99
    assert result["intact_verdict"] == "SUFFICIENT" and result["intact_open_verdict"] == "INSUFFICIENT"
