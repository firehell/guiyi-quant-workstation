from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.compute import BarSeries, CompletedBar, SeriesIdentity
from guiyi_quant.luyao_mechanical import AnchorObservation, fixed_levels, observations
from guiyi_quant.luyao_strategy import Setup, replay

SOURCE = SeriesIdentity("JM", "JM2509", "fixture", "30m", "test")
START = datetime(2025, 3, 3, 1, tzinfo=UTC)
STEP = timedelta(minutes=30)


def fixture_series():
    prices = [108.] * 20
    for a, b in ((108, 130), (130, 108), (108, 90), (90, 101), (101, 90.2), (90.2, 99)):
        prices.extend(a + (b-a)*i/8 for i in range(8))
    prices.extend((100, 103, 103.2, 101.2, 103, 106))
    bars = []
    for i, p in enumerate(prices):
        at = START + i*STEP
        bars.append(CompletedBar(SOURCE.physical_contract, SOURCE.segment_id, at.date(), "day",
                                 at, at, at, p, p+2, p-2, p, 1000-i, "VALID"))
    return BarSeries(SOURCE, tuple(bars))


def test_pivots_and_shared_setups_match_visible_prefix_with_delayed_availability():
    series = fixture_series()
    last = series.bars[-1].bar_end
    items = tuple(observations(series, as_of=last))
    assert [i.setup for i in items] == list(replay(series, as_of=last))
    longs = [i for i in items if i.setup.kind == "double_bottom"]
    assert len(longs) == 2 and all(i.obstacle == 132 for i in longs)
    for i in longs:
        bar = series.bars[i.bar_index]
        assert bar.bar_end == i.setup.bar_end
        prefix = BarSeries(SOURCE, series.bars[:i.bar_index+1])
        assert tuple(observations(prefix, as_of=bar.bar_end)) == tuple(
            o for o in items if o.bar_index <= i.bar_index)
    pending = longs[0].bar_index
    delayed = BarSeries(SOURCE, tuple(replace(b, available_at=last+STEP) if j == pending else b
                                      for j, b in enumerate(series.bars)))
    assert all(o.bar_index < pending for o in observations(delayed, as_of=last))


def levels(side="LONG", *, prices=(900, 1240, 1500), entry=1000, oi=100000,
           delivery_ok=True, decision=START+STEP):
    boundary = D(990 if side == "LONG" else 1010)
    setup = Setup(SOURCE, "fixture", "rectangle", "BREAKOUT", side, START, START,
                  D(1000), boundary, START, "digest", "parameters")
    book = tuple(map(D, prices))
    opposing = [p for p in book if p > 1000] if side == "LONG" else [p for p in book if p < 1000]
    obstacle = (min(opposing) if side == "LONG" else max(opposing)) if opposing else None
    obs = AnchorObservation(1, setup, obstacle, book)
    return fixed_levels(obs, entry=D(entry), tick_size=D("0.5"), multiplier=D(20),
                        margin_per_lot=D(20000), open_interest=oi,
                        outside_delivery_and_prior_month=delivery_ok, decision_at=decision)


def test_fixed_levels_exact_two_r_for_long_and_short_accepts_equal_space():
    long = levels()
    assert (long.lots, long.initial_stop, long.profit_review_trigger) == (10, 880, 1240)
    short = levels("SHORT", prices=(760, 1200))
    assert (short.lots, short.initial_stop, short.profit_review_trigger) == (10, 1120, 760)


@pytest.mark.parametrize(("args", "error"), [
    ({"prices": (900, 1000)}, "PIVOT_MISSING"),
    ({"prices": (900, 1239)}, "REWARD_SPACE"),
    ({"entry": 1241}, "STRUCTURAL_STOP|REWARD_SPACE"),
    ({"prices": (998, 1240), "entry": 997}, "REWARD_SPACE"),
    ({"entry": 990}, "STRUCTURAL_STOP"),
    ({"oi": 99999}, "LIQUIDITY"),
    ({"delivery_ok": False}, "EXCLUDED"),
    ({"decision": START}, "NOT_AVAILABLE"),
])
def test_veto_for_missing_space_gap_or_unqualified_context(args, error):
    with pytest.raises(ValueError, match=error):
        levels(**args)
