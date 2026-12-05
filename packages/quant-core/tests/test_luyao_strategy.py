from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.compute import BarSeries, CompletedBar, SeriesIdentity
from guiyi_quant.luyao_strategy import (
    EntryReview, LectureReading, check_lecture_reading, legacy_pdf_location, observe_price, opposing_pivot_space, qualify, replay,
)

START = datetime(2025, 12, 1, tzinfo=UTC)
STEP = timedelta(minutes=30)
SOURCE = SeriesIdentity("ap", "AP2605", "segment-fixture", "30m", "test-revision")


def series():
    prices = [108.] * 20
    for a, b in ((108, 90), (90, 101), (101, 90.2), (90.2, 99)):
        prices.extend(a + (b-a)*i/8 for i in range(8))
    prices.extend((100, 103, 103.2, 101.2, 103, 106))
    bars = []
    for i, price in enumerate(prices):
        end = START + i * STEP
        bars.append(CompletedBar("AP2605", SOURCE.segment_id, end.date(), "test", end, end, end,
                                 price, price+2, price-2, price, 1000-i, "VALID"))
    return BarSeries(SOURCE, tuple(bars))


def test_shared_engine_prefix_and_two_distinct_events():
    data = series()
    signals = replay(data, as_of=data.bars[-1].bar_end)
    w = [s for s in signals if s.kind == "double_bottom"]
    assert [s.trigger for s in w] == ["BREAKOUT", "RETEST"]
    assert w[0].pattern_id == w[1].pattern_id and all(s.side == "LONG" for s in w)
    for i, bar in enumerate(data.bars):
        assert replay(BarSeries(SOURCE, data.bars[:i+1]), as_of=bar.bar_end) == tuple(
            s for s in signals if s.available_at <= bar.bar_end)
    at = w[0].bar_end
    delayed = BarSeries(SOURCE, tuple(replace(b, available_at=at+2*STEP) if b.bar_end == at else b
                                      for b in data.bars))
    assert w[0].pattern_id not in {s.pattern_id for s in replay(delayed, as_of=at+STEP)}
    with pytest.raises(ValueError, match="LUYAO_REQUIRES_30M"):
        replay(BarSeries(replace(SOURCE, frequency="5m"), ()), as_of=at)
    with pytest.raises(ValueError, match="INPUT_QUALITY_INVALID"):
        replay(BarSeries(SOURCE, (replace(data.bars[0], quality_status="INVALID"),)), as_of=at)


def annotated(**changes):
    reading = LectureReading(SOURCE, "contemporaneous-annotation", "LONG", START, START,
                             "ABSOLUTE_REVERSAL", "ABSOLUTE_LOW", False, intraday_price_reversed=True,
                             volume_expanded=True, open_interest_changed=True, market_sentiment_supports=True)
    return replace(reading, **changes)


def entry(**changes):
    review = EntryReview(annotated(), START, "review-facts", D(8000), D(1), D(10), D(6000),
                         100_000, True, True, 2, True, True, None, D(8150))
    return replace(review, **changes)


@pytest.mark.parametrize("changes", [
    {"location": "MIDDLE"}, {"intraday_price_reversed": False},
    {"open_interest_changed": None}, {"volume_expanded": False}, {"new_adverse_extreme": True},
])
def test_absolute_zone_alone_is_insufficient(changes):
    with pytest.raises(ValueError):
        check_lecture_reading(annotated(**changes), decision_at=START+STEP)


def test_anchor_requires_intact_level_and_a_confirming_observation():
    reading = annotated(route="ANCHOR", location="MIDDLE", anchor_type="NECKLINE",
                        anchor_price=D(7990), anchor_intact_and_near=True, consolidation_bars=1)
    check_lecture_reading(reading, decision_at=START+STEP)
    for side, wrong_zone in (("LONG", "ABSOLUTE_HIGH"), ("SHORT", "ABSOLUTE_LOW")):
        with pytest.raises(ValueError, match="DIRECTION_OPPOSES"):
            check_lecture_reading(replace(reading, location=wrong_zone, side=side), decision_at=START+STEP)
    check_lecture_reading(replace(reading, consolidation_bars=4), decision_at=START+STEP)
    for failure in ({"consolidation_bars": 0}, {"anchor_intact_and_near": False}, {"anchor_price": None}):
        with pytest.raises(ValueError):
            check_lecture_reading(replace(reading, **failure), decision_at=START+STEP)
    with pytest.raises(ValueError, match="STRUCTURAL_STOP"):
        qualify(entry(setup=reading), decision_at=START+STEP)


@pytest.mark.parametrize("side,zone,obstacle,stop,protect,profit", [
    ("LONG", "ABSOLUTE_LOW", 8150, 7928, 8073, 8146),
    ("SHORT", "ABSOLUTE_HIGH", 7850, 8072, 7927, 7854),
])
def test_fixed_margin_cash_risk_rounding_and_ordered_protection(side, zone, obstacle, stop, protect, profit):
    review = entry(setup=annotated(side=side, location=zone), first_obstacle=D(obstacle))
    levels = qualify(review, decision_at=START+STEP)
    assert (levels.lots, levels.initial_stop, levels.breakeven_trigger, levels.profit_review_trigger) == (
        33, stop, protect, profit)
    protected = observe_price(levels, price=D(protect), observed_at=START+2*STEP)
    assert protected.status == "BREAKEVEN_PROTECTED" and protected.active_stop == levels.entry
    reviewed = observe_price(levels, price=D(profit), observed_at=START+3*STEP, previous=protected)
    assert reviewed.status == "PROFIT_REVIEW"
    pullback = observe_price(levels, price=D(protect), observed_at=START+4*STEP, previous=reviewed)
    assert pullback.status == "PROFIT_REVIEW" and pullback.active_stop == levels.entry
    stopped = observe_price(levels, price=D(stop), observed_at=START+5*STEP, previous=pullback)
    assert stopped.status == "STOP_CROSSED" and stopped.active_stop == levels.entry
    with pytest.raises(ValueError):
        observe_price(levels, price=D(stop), observed_at=START+5*STEP, previous=stopped)


@pytest.mark.parametrize("changes,reason", [
    ({"available_at": START+STEP}, "NOT_AVAILABLE"), ({"open_interest": 99_999}, "LIQUIDITY"),
    ({"correlated_positions_after_entry": 3}, "GROUP_LIMIT"), ({"product_is_flat": False}, "EXCLUDED"), ({"direction_allowed": None}, "EXCLUDED"),
    ({"outside_delivery_and_prior_month": False}, "EXCLUDED"), ({"is_rank_one_commodity": False}, "EXCLUDED"),
    ({"margin_per_lot": D(300000)}, "BUDGET_INSUFFICIENT"), ({"invalidation": D(7900)}, "STRUCTURAL_STOP"),
    ({"first_obstacle": D(8145)}, "REWARD_SPACE"), ({"entry": D("8000.2")}, "OFF_TICK"),
])
def test_entry_rejections(changes, reason):
    with pytest.raises(ValueError, match=reason):
        qualify(entry(**changes), decision_at=START+STEP)


@pytest.mark.parametrize("high,low,current,trend,expected", [
    (120, 100, 119, "UP", "MIDDLE_USE_STRUCTURE"),  # Exactly 20%.
    (130, 100, 120, "UP", "MIDDLE_USE_STRUCTURE"),  # Exactly one third.
    (130, 100, 121, "UP", "HIGH_SHORT_ONLY"),
    (125, 100, 101, "DOWN", "MIDDLE_USE_STRUCTURE"),  # Measured from high.
    (130, 100, 109, "DOWN", "LOW_LONG_ONLY"),
    (130, 100, 105, "RANGE", "MIDDLE_USE_STRUCTURE"),
])
def test_legacy_pdf_half_year_bounds(high, low, current, trend, expected):
    assert legacy_pdf_location(six_month_high=D(high), six_month_low=D(low),
                               current=D(current), trend=trend) == expected


def test_falling_resistance_rejects_then_changes_role_only_on_retest():
    from guiyi_quant.compute import PatternEngine

    turns = (110, 130, 95, 126, 93, 122, 91, 119, 100, 125)
    prices = [110.] * 18
    for start, end in zip(turns, turns[1:]):
        prices.extend(start+(end-start)*j/8 for j in range(8))
    prices.extend((115.2, 118.))
    bars = []
    for i, price in enumerate(prices):
        stamp = START+i*STEP
        bars.append(CompletedBar("AP2605", SOURCE.segment_id, stamp.date(), "test", stamp, stamp, stamp,
                                 price, price+1, price-1, price, 1000-i, "VALID"))
    data = BarSeries(SOURCE, tuple(bars))
    end = bars[-1].bar_end
    assert any(e.geometry.kind == "falling_trendline" and e.state == "BREAKOUT"
               for frame in PatternEngine.replay(data, as_of=end) for e in frame.events)
    assert [(s.trigger, s.side) for s in replay(data, as_of=end) if s.kind == "falling_trendline"] == [
        ("TOUCH", "SHORT"), ("TOUCH", "SHORT"), ("RETEST", "LONG"),
    ]

def test_research_veto_uses_nearest_confirmed_opposing_price_and_strict_2r_boundary():
    highs = list(map(D, ("98", "100", "102", "109")))
    assert opposing_pivot_space("LONG", D(100), D(3), highs) == (D(102), True)
    assert opposing_pivot_space("LONG", D(100), D(2), highs) == (D(102), False)
    assert opposing_pivot_space("SHORT", D(100), D(3), [D(105), D(93), D(98)]) == (D(98), True)
    assert opposing_pivot_space("SHORT", D(100), None, [D(98)]) == (D(98), None)
    assert opposing_pivot_space("SHORT", D(100), D(2), [D(101)]) == (None, None)
