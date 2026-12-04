from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from guiyi_quant.compute import REGISTRY, BarSeries, CompletedBar, FeatureRequest, PatternEngine, SeriesIdentity
from guiyi_quant.compute.patterns import PatternPoint
from guiyi_quant.compute.patterns.geometry import reversal, structures


START = datetime(2026, 10, 12, tzinfo=UTC)
STEP = timedelta(minutes=30)
SOURCE = SeriesIdentity("rb", "RB2701", "contract:RB2701", "30m", "frozen")


def bar(index, price, *, lag=0):
    end = START + STEP * index
    return CompletedBar(
        SOURCE.physical_contract, SOURCE.segment_id, end.date(), "chart-test", end, end, end + STEP * lag,
        price, price + 2, price - 2, price, 1000 - index, "VALID",
    )


def point(index, price, side):
    row = bar(index, price)
    return PatternPoint(index, row.bar_end, row.trading_day.isoformat(), price, side, row.volume,
                        row.bar_end, row.confirmed_at, row.available_at)


@pytest.mark.parametrize(("prices", "name", "direction"), [
    ((90, 100, 90.1), "double_bottom", "up"),
    ((110, 100, 109.9), "double_top", "down"),
    ((94, 100, 88, 101, 94), "inverse_head_shoulders", "up"),
    ((106, 100, 112, 99, 106), "head_shoulders", "down"),
])
def test_reversal_geometry(prices, name, direction):
    first = "low" if direction == "up" else "high"
    second = "high" if first == "low" else "low"
    points = tuple(point(i*3, price, (first, second)[i % 2]) for i, price in enumerate(prices))
    result = reversal(points, width=2, atr=3)
    assert result.kind == name
    assert result.boundaries[0].side == direction
    assert result.boundaries[0].price_at(points[1].index) == prices[1]
    if len(points) == 3:
        assert not reversal((*points[:-1], replace(points[-1], volume=points[0].volume)), 2, 3)
    else:
        assert result.boundaries[0].price_at(points[3].index) == prices[3]
        assert not reversal((*points[:2], replace(points[2], price=prices[0]), *points[3:]), 2, 3)


@pytest.mark.parametrize(("highs", "lows", "expected"), [
    ((120, 120, 120), (100, 104, 108), "ascending_triangle"),
    ((120, 116, 112), (100, 100, 100), "descending_triangle"),
    ((120, 116, 112), (100, 103, 106), "symmetric_triangle"),
    ((120, 120, 120), (100, 100, 100), "rectangle"),
    ((120, 123, 126), (100, 103, 106), "rising_channel"),
    ((120, 117, 114), (100, 97, 94), "falling_channel"),
    ((120, 116, 112), (100, 101, 104), "falling_trendline"),
    ((120, 119, 118), (100, 103, 106), "rising_trendline"),
])
def test_two_sided_geometry(highs, lows, expected):
    points = tuple(sorted(
        (*(point(2*i, price, "high") for i, price in enumerate(highs)),
         *(point(2*i+1, price, "low") for i, price in enumerate(lows))), key=lambda item: item.index,
    ))
    if expected == "falling_trendline":
        points = points[:-1]
    assert expected in {result.kind for result in structures(points, 1, len(points))}
    assert not structures(points[:2], 1, len(points[:2]))


@pytest.fixture
def bars():
    # A W with six strictly higher neighbors on each side of its two lows.
    legs = ((108, 90), (90, 101), (101, 90.2), (90.2, 99))
    values = [108.] * 20
    for start, end in legs:
        values.extend(start + (end-start)*i/8 for i in range(8))
    values.extend((100, 103, 103.2, 101.2, 103, 106))
    return tuple(bar(index, price) for index, price in enumerate(values))


def test_lifecycle_and_factor_replay(bars):
    end = bars[-1].bar_end
    series = BarSeries(SOURCE, bars)
    full = PatternEngine.replay(series, as_of=end)
    engine = PatternEngine(SOURCE)
    assert tuple(engine.advance(row) for row in bars) == full
    assert not engine.advance(bars[-1]).events
    assert engine.prefix_digest == series.prefix_digest(len(bars))
    for index, row in enumerate(bars):
        assert PatternEngine.replay(series, as_of=row.bar_end) == full[:index+1]
    (result,) = REGISTRY.calculate(series, (FeatureRequest("classic_patterns"),), as_of=end, use="research")
    assert result.points == tuple(frame.point for frame in full)
    events = [event for frame in full for event in frame.events if event.geometry.kind == "double_bottom"]
    confirmed = next(event for event in events if event.state == "CONFIRMED")
    lifecycle = [event for event in events if event.pattern_id == confirmed.pattern_id]
    assert {event.state for event in lifecycle} >= {"FORMING", "CANDIDATE", "CONFIRMED", "BREAKOUT", "RETEST"}
    last_pivot = confirmed.geometry.points[-1]
    assert last_pivot.confirmation_bar_end - last_pivot.bar_end == 6*STEP
    breakout = next(event for event in lifecycle if event.state == "BREAKOUT")
    retest = next(event for event in lifecycle if event.state == "RETEST")
    assert confirmed.bar_end < breakout.bar_end < retest.bar_end


def test_delayed_interruption_owner_and_revision(bars):
    delayed = tuple(replace(row, available_at=row.bar_end + 3*STEP) if i == 50 else row
                    for i, row in enumerate(bars))
    series = BarSeries(SOURCE, delayed)
    assert len(PatternEngine.replay(series, as_of=bars[52].bar_end)) == 50
    full = PatternEngine.replay(series, as_of=bars[-1].bar_end)
    assert full[50].point.available_at == full[52].point.available_at == bars[53].bar_end
    broken = delayed[:50] + (replace(delayed[50], quality_status="MISSING"),) + delayed[51:]
    frames = PatternEngine.replay(BarSeries(SOURCE, broken), as_of=bars[-1].bar_end)
    assert frames[51].point.diagnostic == "INPUT_PREFIX_INTERRUPTED"
    assert not any(frame.point.values for frame in frames[50:])
    engine = PatternEngine(SOURCE)
    engine.advance(bars[0])
    with pytest.raises(ValueError, match="STATE_SOURCE_CHANGED"):
        engine.advance(replace(bars[1], segment_id="another"))
    with pytest.raises(ValueError, match="STATE_INPUT_OUT_OF_ORDER_OR_REVISED"):
        engine.advance(replace(bars[0], volume=0))
