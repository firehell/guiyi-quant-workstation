"""The chart observes all crosses independently of strategy admission or inventory."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.market_data.chart_indicators import ChartStudyBlock, OwnedChartBar, calculation_blocks
from app.market_data.chart_subing_factors import PERIODS, Frame, build_display, frames
from app.market_data.domain import CanonicalBar, canonical_bar_source_sha256


START = datetime(2026, 12, 1, 1, tzinfo=UTC)


def row(i, price=100, volume=10, *, owner="contract:JM2701", contract="JM2701"):
    end = START + timedelta(minutes=5 * i)
    p = Decimal(price)
    bar = CanonicalBar(end, end.date(), p, p, p, p, Decimal(volume), None, None)
    return OwnedChartBar(bar, contract, owner)


def sample(price=105, *, previous=10, volume=10):
    # DIF and DEA coincide after a flat warm-up. The next move crosses from equality.
    return (*[row(i) for i in range(33)], row(33, volume=previous), row(34, price, volume))


def project(rows, *, frequency="60m", ema=100, peers=None):
    current = frames(frequency, calculation_blocks(rows))
    return build_display(
        frequency, current, {f.end: ema for f in current}, peers or {}, first=rows[0].bar.bar_end,
    )


@pytest.mark.parametrize("frequency", ["5m", "15m", "30m", "60m", "1d", "1w"])
def test_supported_periods_use_the_registered_warmup_and_raw_cross(frequency):
    rows = sample()
    assert project(rows[:33], frequency=frequency).status == "WARMING"
    assert not project(rows[:34], frequency=frequency).events
    display = project(rows, frequency=frequency)
    assert display.status == "READY"
    event, = display.events
    assert event.bar_end == rows[-1].bar.bar_end
    assert event.source_bar_sha256 == canonical_bar_source_sha256(rows[-1].bar)
    assert event.dif > event.dea and event.cross == "GOLDEN"
    assert event.same_count == int(frequency in PERIODS)
    assert [p.frequency for p in event.periods] == list(PERIODS)


@pytest.mark.parametrize("price,ema,cross,action", [
    (105, 104, "GOLDEN", "LONG"), (95, 96, "DEATH", "SHORT"),
    (95, 94, "DEATH", "REDUCE_LONG"), (105, 106, "GOLDEN", "REDUCE_SHORT"),
    (105, 105, "GOLDEN", "NEUTRAL"), (95, None, "DEATH", "NEUTRAL"),
])
def test_action_uses_the_supplied_chart_ema_even_if_it_differs_from_the_internal_line(price, ema, cross, action):
    event, = project(sample(price), ema=ema).events
    assert (event.cross, event.action, event.ema21) == (cross, action, ema)


def test_a_cross_suppressed_by_the_original_price_filter_is_retained():
    # After one large jump the MACD turns down while price still exceeds the EMA.
    rows = (*sample(160), *[row(i, 110) for i in range(35, 45)])
    first, second = project(rows, ema=108).events
    assert first.action == "LONG"
    assert second.cross == "DEATH" and second.action == "REDUCE_LONG"


@pytest.mark.parametrize("previous,volume,ratio,tier", [
    (10, 0, 0, 0), (10, 9, 0.9, 0), (10, 10, 1, 1), (10, "19.99", 1.999, 1),
    (10, 20, 2, 2), (10, "29.99", 2.999, 2), (10, 30, 3, 3), (10, 42, 4.2, 3),
    (0, 20, None, None),
])
def test_volume_is_descriptive_only_and_uses_exact_boundaries(previous, volume, ratio, tier):
    event, = project(sample(previous=previous, volume=volume)).events
    assert event.action == "LONG"
    assert (event.previous_volume, event.volume_ratio, event.volume_tier) == (previous, ratio, tier)


@pytest.mark.parametrize("price,sign,ema", [(105, 1, 106), (95, -1, 94)])
def test_reductions_count_only_the_last_strictly_earlier_peer_and_count_self_once(price, sign, ema):
    peers = {
        "15m": (Frame(row(30), -sign, 0), Frame(row(33), sign, 0)),
        "30m": (Frame(row(31), sign, 0), Frame(row(34), -sign, 0), Frame(row(36), -sign, 0)),
        "60m": (Frame(row(33), -sign, 0),),
        "1d": (Frame(row(0), sign, 0),),
    }
    event, = project(sample(price), ema=ema, peers=peers).events
    assert event.action.startswith("REDUCE_") and event.same_count == 4
    assert [p.bar_end for p in event.periods] == [row(i).bar.bar_end for i in (33, 31, 34, 0)]
    base, = project(sample(price), ema=ema, peers={**peers, "30m": peers["30m"][:1]}).events
    assert event == base


def test_do_not_carry_a_peer_across_a_bad_row_new_owner_or_contract():
    peers = {
        "15m": (Frame(row(30), 1, 0), Frame(row(33), None, None)),
        "30m": (Frame(row(33, contract="JM2705"), 1, 0),),
        "60m": (Frame(row(33, owner="JM2701:2026-12-01"), 1, 0),),
        "1d": (Frame(row(0), 0, 0),),
    }
    event, = project(sample(), frequency="5m", peers=peers).events
    assert event.same_count == 0
    assert [p.direction for p in event.periods] == ["UNKNOWN", "UNKNOWN", "UNKNOWN", "FLAT"]
    assert [p.bar_end for p in event.periods] == [row(33).bar.bar_end, None, None, START]


def test_resets_and_physical_warmup_cannot_supply_a_preownership_cross_or_volume():
    rows = sample()
    invalid = row(33, 0, 0)
    assert project((*rows[:33], invalid)).status == "UNKNOWN"
    assert not project((*rows[:33], invalid, rows[-1])).events
    assert not project((*rows[:-1], row(34, 105, contract="JM2705", owner="contract:JM2705"))).events
    owner = "JM2701:2026-12-02"
    warm = tuple(replace(r, owner_segment=owner) for r in rows[:-1])
    owned = row(34, 105, owner=owner)
    owned = replace(owned, bar=replace(owned.bar, trading_day=date(2026, 12, 2)))
    first, = frames("60m", (ChartStudyBlock((*warm, owned), len(warm)),))
    assert first.dif > first.dea and first.cross is None and first.previous_volume is None


def test_overlapping_month_prefix_and_incremental_view_have_one_copy_of_each_cross():
    rows = sample()
    full = frames("60m", calculation_blocks(rows))
    blocks = (ChartStudyBlock(rows[:-1], 0), ChartStudyBlock(rows, 34))
    assert frames("60m", blocks) == full
    assert frames("60m", blocks[1:]) == full[-1:]
    assert not build_display("60m", full, {}, {}, first=row(35).bar.bar_end).events
    direction_only = frames("60m", blocks, crosses=False)
    assert direction_only[-1].cross is None and direction_only[-1].dif == full[-1].dif


def test_hidden_physical_prefix_cannot_replace_the_previous_visible_owner():
    rows = tuple(replace(r, owner_segment="JM2701:2026-12-01") for r in sample())
    block = ChartStudyBlock(rows, 34)
    standalone, = frames("60m", (block,))
    assert standalone.cross == "GOLDEN"
    earlier = ChartStudyBlock((row(33, owner="JM2701:2026-11-01"),), 0)
    _, switched = frames("60m", (earlier, block))
    assert switched.dif == standalone.dif
    assert switched.cross is None and switched.previous_volume is None


def test_cancellation_propagates_during_warmup():
    def cancelled():
        raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        frames("60m", (ChartStudyBlock(sample(), 34),), check_cancelled=cancelled)
