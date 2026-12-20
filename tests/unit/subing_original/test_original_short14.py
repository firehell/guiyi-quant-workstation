from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_short14 as review
from guiyi_quant.subing_original.holding import HoldingObservation
from scripts.research import subing_original_short14 as study
from tests.unit.subing_original.test_subing_original_short_holding import AT, CONTRACT, TICK, frame, sample_position


def chart_ma(fact, value):
    bar = fact.bar
    return review.ChartMA21(bar.product, bar.contract, bar.frequency, bar.bar_end, bar.confirmed_at, D(value), "chart-source")


@pytest.mark.parametrize("rows,period", [(study.DAY, "1d"), (study.QUARTER, "15m")])
def test_course_lc_closed_above_adjacent_high_without_breaking_chart_average(rows, period):
    result = study._lc_case(rows, period, {"rgb24_frame_sha256": {row[1]: f"fixture:{row[1]}" for row in rows}})
    final = result["trace"][-1]
    assert final["previous_high"] < final["close"] < final["chart_ma21"]
    assert final["plain_macd_golden_cross"] is (period == "15m")
    assert all(item["account_order"] is None and item["scenario_quantity_unchanged"] == 4 for item in result["trace"])
    assert final["review_actions"] == ("REVIEW_REDUCE_OR_CLOSE",)


def test_chart_ma_is_separate_same_bar_known_and_deduplicates_same_observation():
    position = sample_position(anchor=False)
    fact = frame(close="109", previous_high="110", ema="108")
    strict = review.review_short_holding(position, fact, chart_ma21=chart_ma(fact, "109"))
    assert "C004_R01_CLOSE_ABOVE_CHART_MA21" not in strict.observations
    overlap = review.review_short_holding(position, fact, chart_ma21=chart_ma(fact, "108"))
    assert "C004_R01_CLOSE_ABOVE_CHART_MA21" in overlap.observations
    assert overlap.review_actions == ("REVIEW_MOVING_AVERAGE_PROTECTION",)
    for bad in (replace(chart_ma(fact, "108"), contract="JM2609"),
                replace(chart_ma(fact, "108"), known_at=fact.bar.confirmed_at + TICK)):
        with pytest.raises(ValueError, match="CHART_MA_IDENTITY"):
            review.review_short_holding(position, fact, chart_ma21=bad)
    unknown = review.review_short_holding(position, replace(fact, coverage_ok=False), chart_ma21=chart_ma(fact, "108"))
    assert not unknown.review_actions


def test_review_context_never_duplicates_existing_day_high_obligation():
    position = sample_position()
    cutoff = frame(close="111")
    cutoff = replace(cutoff, bottom_divergence=bottom(cutoff))
    first = review.review_short_holding(position, cutoff, chart_ma21=chart_ma(cutoff, "108"))
    assert first.holding.exit.action == "CLEAR" and first.holding.exit.quantity == 4 and not first.review_actions
    late = frame(30, close="115")
    later = review.review_short_holding(first.holding.position, replace(late, bottom_divergence=bottom(late)))
    assert later.holding.exit == first.holding.exit and not later.review_actions


def test_independent_box_and_divergence_stay_as_exit_review_and_do_not_transfer():
    start = sample_position(anchor=False)
    fact = frame()
    box = review.holding.RangeReentry(CONTRACT, "15m", D(105), D(114), AT - timedelta(minutes=30), AT,
                                      D(104), "frozen-box")
    high = HoldingObservation("jm", CONTRACT, "30m", AT + timedelta(minutes=2), AT + timedelta(minutes=2) + TICK, True)
    result = review.review_short_holding(start, replace(fact, range_reentry=box, bottom_divergence=bottom(fact),
                                           higher=high, gross_floating=D(20), mark_at=fact.bar.bar_end))
    assert {"REVIEW_FAILED_BREAKOUT_STOP", "REVIEW_PROFIT_PROTECTION", "REVIEW_HIGHER_PERIOD"} <= set(result.review_actions)
    assert result.holding.exit is None and result.holding.position.decision.period.active_frequency == "15m"
    assert result.holding.position.decision.quantity == 4


def bottom(fact, source="verified-bottom"):
    bar = fact.bar
    return review.holding.BottomDivergence(bar.contract, bar.frequency, bar.bar_end, bar.confirmed_at, source)


def test_bottom_divergence_reviews_only_at_first_known_bar_and_once_per_source():
    initial = sample_position(anchor=False)
    first = frame(previous_high="110", ema="110")
    same = bottom(first)
    old = replace(same, confirmed_bar_end=AT - timedelta(minutes=15), confirmed_at=AT)
    alien = replace(same, contract="JM2609")
    future = replace(same, confirmed_at=first.bar.confirmed_at + TICK)
    for invalid in (old, alien, future):
        assert not review.review_short_holding(initial, replace(first, bottom_divergence=invalid)).review_actions
    accepted = review.review_short_holding(initial, replace(first, bottom_divergence=same))
    assert accepted.review_actions == ("REVIEW_PROFIT_PROTECTION",)
    next_bar = frame(30, previous_high="110", ema="110")
    for duplicate in (same, bottom(next_bar), replace(same, source_identity="never-seen")):
        result = review.review_short_holding(accepted.holding.position, replace(next_bar, bottom_divergence=duplicate))
        assert not result.review_actions
    new = review.review_short_holding(accepted.holding.position, replace(next_bar, bottom_divergence=bottom(next_bar, "new")))
    assert new.review_actions == ("REVIEW_PROFIT_PROTECTION",)
