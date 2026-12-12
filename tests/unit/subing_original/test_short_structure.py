from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from guiyi_quant import subing_original_short_holding as holding
from guiyi_quant import subing_original_short_structure as short
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original_jm_research_v3 import ConfirmedRangeLower
from scripts.research import subing_original_short_structure as witness


D = Decimal
AT = datetime.fromisoformat("2026-01-06T09:15:00+08:00")
TICK = timedelta(microseconds=1)
DAY = date(2026, 1, 6)
CONTRACT = "JM2605"
LOW = (110, 109, 105, 107, 108, 107, 104, 106, 107, 108)
DIF = (-6, -7, -8, -7, -6, -5, -4, -3, -2, 0)


def bars(*, period="15m"):
    width = timedelta(minutes=int(period.removesuffix("m")))
    return tuple(short.chart.ReviewBar(
        "jm", CONTRACT, period, "given-physical-segment", AT + i * width, AT + i * width + TICK,
        AT + (i - 1) * width if i else None, D(low + 3), D(low), D(low + 1), D(dif), D(-1),
    ) for i, (low, dif) in enumerate(zip(LOW, DIF, strict=True)))


def scan(inputs, start=None):
    state = start or short.initial_state("jm", CONTRACT, inputs[0].frequency, inputs[0].segment_id)
    points = []
    for bar in inputs:
        state, point = short.step(state, bar)
        points.append(point)
    return state, points


def test_bottom_available_only_after_two_right_bars_and_later_cross_is_separate():
    inputs = bars()
    final, points = scan(inputs)
    assert all(point.bottom is None and point.later_golden_cross is None for point in points[:8])
    bottom = points[8].bottom
    assert bottom.recent.bar_end == inputs[6].bar_end and bottom.known_at == inputs[8].confirmed_at
    assert bottom.recent.low < bottom.prior.low and bottom.prior.dif < bottom.recent.dif < 0
    assert points[9].later_golden_cross == bottom and points[9].bottom is None
    for index in (7, 8, 9):
        checkpoint, seen = scan(inputs[:index])
        restored, suffix = scan(inputs[index:], checkpoint)
        assert seen + suffix == points and restored == final
    altered, points_after_change = scan((*inputs[:-1], replace(inputs[-1], dif=D(-2))))
    assert points_after_change[:-1] == points[:-1]
    assert altered.waiting_cross == bottom and points_after_change[-1].later_golden_cross is None


def test_concurrent_new_low_invalidates_prior_candidate_before_golden_cross():
    inputs = bars()
    prior = inputs[8]
    tail = []
    for offset, (low, dif) in enumerate(((100, -5), (106, -3), (107, 0)), start=1):
        at = prior.bar_end + offset * timedelta(minutes=15)
        tail.append(replace(prior, bar_end=at, confirmed_at=at + TICK,
                            previous_bar_end=at - timedelta(minutes=15),
                            low=D(low), high=D(low + 3), close=D(low + 1), dif=D(dif)))
    final, points = scan((*inputs[:9], *tail))
    assert points[8].bottom is not None
    assert points[-1].later_golden_cross is None and points[-1].bottom is None
    assert final.latest_pivot.bar_end == tail[0].bar_end and final.waiting_cross is None


@pytest.mark.parametrize("interruption", [{"dif": None}, {"dea": None}, {"coverage_ok": False}])
def test_short_bottom_does_not_bridge_market_or_indicator_gap(interruption):
    inputs = bars()
    _, points = scan((*inputs[:5], replace(inputs[5], **interruption), *inputs[6:]))
    assert all(point.bottom is None and point.later_golden_cross is None for point in points)
    with pytest.raises(ValueError, match="ORIGINAL_REVIEW_STRUCTURE_GAP"):
        scan((*inputs[:5], replace(inputs[6], previous_bar_end=inputs[5].bar_end)))


def test_box_uses_the_exact_prebreak_revision_and_only_first_strict_return():
    tape = bars(period="30m")
    market = short.initial_state("jm", CONTRACT, "30m", tape[0].segment_id)
    proof = ConfirmedRangeLower("jm", CONTRACT, "30m", "box-001-r1", tape[1].bar_end, tape[1].confirmed_at, D(105))
    old_box = short.chart.RangeCandidate(proof, D(114), "box-001", 1)
    broken, box_id, event, reentry, _ = short._box_step(market, old_box, replace(tape[3], close=D(103)), tape[2])
    assert event is broken and reentry is None
    market = replace(market, broken_box=broken, last_broken_box_id=box_id)
    revision = replace(old_box, revision=2, lower_proof=replace(proof, lower=D(99)), upper=D(104))
    still_broken, _, _, no_return, reason = short._box_step(market, revision, replace(tape[4], close=D(105)), tape[3])
    assert still_broken is broken and no_return is None and reason == "BOX_BOUNDARY_ACTION_UNPROVEN"
    after, _, _, recovered, _ = short._box_step(market, revision, replace(tape[5], close=D(106)), tape[4])
    assert recovered is event and recovered.box == old_box and after is None
    skipped, _, _, recovered, reason = short._box_step(market, revision, replace(tape[5], close=D(115)), tape[4])
    assert skipped is None and recovered is None and reason == "CLOSED_ABOVE_BOX_WITHOUT_PROVED_INTERIOR_CLOSE"
    repeated = replace(market, broken_box=after)
    assert short._box_step(repeated, revision, replace(tape[6], close=D(98)), tape[5])[2] is None
    later_box = replace(revision, box_id="box-002")
    assert short._box_step(repeated, later_box, replace(tape[6], close=D(98)), replace(tape[5], close=D(102)))[2]


def bottom_holding_case(inputs):
    _, points = scan(inputs)
    when_available = inputs[8]
    previous = inputs[7]
    frame = holding.ShortHoldingFrame(ExitObservation(
        "jm", CONTRACT, "15m", when_available.bar_end, when_available.confirmed_at, when_available.close,
        previous.bar_end, previous.low, previous.high, D(109),
    ), DAY, True, previous.confirmed_at)
    given = witness.holding._position("jm", CONTRACT, "15m", previous.confirmed_at + TICK, DAY, identity="given-short")
    return given, frame, points[8]


def test_short_holding_cannot_turn_hypothesis_into_original_obligation():
    inputs = bars()
    given, frame, point = bottom_holding_case(inputs)
    result = short.review_holding(given, frame, point)
    candidate = "C011_R02_CONFIRMED_BOTTOM_DIVERGENCE_PROTECTION_ONLY"
    assert candidate not in result.existing_policy.observations
    conditional = result.if_hypothesis_independently_confirmed
    assert candidate in conditional.observations
    assert conditional.exit is result.existing_policy.exit is None and conditional.position.decision.quantity == 4
    with pytest.raises(ValueError, match="ORIGINAL_SHORT_STRUCTURE_FRAME_MISMATCH"):
        short.review_holding(given, frame, replace(point, bar_end=inputs[7].bar_end))
    for nested in (replace(point.bottom, known_at=inputs[7].confirmed_at + TICK * 2),
                   replace(point.bottom, market_identity=("jm", "JM2701", "15m", point.identity[-1]))):
        with pytest.raises(ValueError, match="ORIGINAL_SHORT_STRUCTURE_BOTTOM_WITNESS"):
            short.review_holding(given, frame, replace(point, bottom=nested))


def test_real_daily_high_clear_precedes_same_bar_bottom_hypothesis():
    inputs = list(bars())
    inputs[8] = replace(inputs[8], close=D(135), high=D(136))
    given, frame, point = bottom_holding_case(inputs)
    previous = inputs[7]
    high = holding.OpeningDayHigh(
        "jm", CONTRACT, given.decision.exit_state.position_id, DAY, previous.bar_end, previous.confirmed_at,
        max(bar.high for bar in inputs[:8]), "given-audited-pre-entry-day-prefix", True,
    )
    assert point.bottom is not None
    result = short.review_holding(replace(given, day_high=high), frame, point)
    assert result.existing_policy.status == "EXIT_INTENT" and result.existing_policy.exit.quantity == 4
    assert result.if_hypothesis_independently_confirmed is None


def test_legal_outer_point_cannot_relabel_nested_box_as_other_leg():
    inputs = bars(period="30m")
    proof = ConfirmedRangeLower("jm", CONTRACT, "30m", "given-box-r1", inputs[1].bar_end, inputs[1].confirmed_at, D(105))
    box = short.chart.RangeCandidate(proof, D(114), "given-box", 1)
    bar, previous = inputs[3], inputs[2]
    identity = ("jm", CONTRACT, "30m", bar.segment_id)
    broken = short.BoxBreak("given-break", identity, box, previous.bar_end, previous.confirmed_at, D(104))
    fact = ExitObservation("jm", CONTRACT, "30m", bar.bar_end, bar.confirmed_at, bar.close,
                           previous.bar_end, previous.low, previous.high, D(109))
    frame = holding.ShortHoldingFrame(fact, DAY, True, previous.confirmed_at)
    given = witness.holding._position("jm", CONTRACT, "30m", broken.known_at + TICK, DAY,
                                     identity="given-short-after-break")
    point = short.ShortStructurePoint(identity, bar.bar_end, bar.confirmed_at, True, bar.close, box_reentry=broken)
    assert short.review_holding(given, frame, point).if_hypothesis_independently_confirmed is not None
    for invalid in (replace(proof, contract="JM2701"), replace(proof, frequency="60m"),
                    replace(proof, confirmed_at=broken.bar_end)):
        foreign = replace(point, box_reentry=replace(broken, box=replace(box, lower_proof=invalid)))
        with pytest.raises(ValueError, match="ORIGINAL_SHORT_STRUCTURE_BOX_WITNESS"):
            short.review_holding(given, frame, foreign)
    other_segment = replace(broken, market_identity=(*identity[:3], "same-leg-different-segment"))
    with pytest.raises(ValueError, match="ORIGINAL_SHORT_STRUCTURE_BOX_WITNESS"):
        short.review_holding(given, frame, replace(point, box_reentry=other_segment))


@pytest.mark.skipif(not (witness.source.inputs.old.BASE / "report.json").exists(),
                    reason="Local opened JM2605 training witness unavailable")
def test_real_open_training_and_original_protection_paths():
    report = witness.replay()
    assert report["since"] == "2025-12-05" and report["through"] == "2026-02-05"
    assert report["simulated_fills"] == 0
    periods = report["periods"]
    assert periods["15m"]["counts"]["bottom"] and not periods["15m"]["box_factor_available"]
    assert sum(periods[frequency]["counts"]["box_reentry"] for frequency in ("30m", "60m")) > 0
    assert periods["15m"]["cases"]["bottom"]["trace"][-1]["if_independently_confirmed"]
    assert all(period["prefix_and_resume"] for period in periods.values())
    assert report["existing_fixed_high_case"]["trace"][-1]["obligation"]["quantity"] == 4
    assert report["course_handover"]["active_basis_after"] == "15m"
