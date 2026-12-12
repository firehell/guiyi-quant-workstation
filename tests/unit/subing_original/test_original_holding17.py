from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_holding17 as review
from guiyi_quant.subing_original.holding import HoldingObservation
from tests.unit.subing_original.test_subing_original_short_holding import AT, CONTRACT, TICK, frame, sample_position


def point(observation, **evidence):
    bar = observation.bar
    return review.structure.ShortStructurePoint(
        (bar.product, bar.contract, bar.frequency, "opened-training"),
        bar.bar_end, bar.confirmed_at, observation.coverage_ok, bar.close, **evidence,
    )


def assess(position, observation, **options):
    return review.assess(review.start(position), observation, point(observation), **options)


def test_first_unresolved_action_cannot_be_replaced_by_a_later_known_clear():
    first = assess(sample_position(), frame())
    assert first.holding.status == "WAIT_RECONCILIATION"
    assert first.unresolved.reasons == ("PREVIOUS_HIGH_PROTECT_WITH_SIZE_UNCONFIRMED",)
    assert first.holding.position.unresolved == first.unresolved
    second = assess(first.holding.position, frame(30, close="111"))
    assert second.holding.status == "WAIT_RECONCILIATION"
    assert second.withheld_known_clear == ("C017_R05_COMPLETED_CLOSE_ABOVE_FIXED_PRE_ENTRY_DAY_HIGH",)
    assert second.holding.exit is None and second.holding.position.decision.exit_state.pending is None
    assert second.holding.position.decision.quantity == 4 and second.unresolved == first.unresolved
    with pytest.raises(ValueError, match="REVIEW_SCOPE"):
        replace(first.holding.position, unresolved=replace(first.unresolved, contract="JM2609"))
    with pytest.raises(ValueError, match="REVIEW_CLOCK"):
        replace(first.holding.position, unresolved=replace(first.unresolved, known_at=frame(30).bar.confirmed_at))


def test_advanced_legacy_position_cannot_bypass_cursor_or_accept_empty_review():
    result = assess(sample_position(), frame())
    progressed = result.holding.position
    old_shape = replace(sample_position(), decision=progressed.decision, last_trading_day=progressed.last_trading_day)
    next_frame = frame(30, close="111")
    with pytest.raises(ValueError, match="POSITION_CURSOR"):
        review.assess(old_shape, next_frame, point(next_frame))
    with pytest.raises(ValueError, match="OPENING_CURSOR"):
        review.start(old_shape)
    for reasons in ((), ("assumed",), result.unresolved.reasons * 2):
        with pytest.raises(ValueError, match="REVIEW_REASONS"):
            replace(result.unresolved, reasons=reasons)


def test_stronger_same_bar_protection_keeps_one_actual_exit_until_fill():
    first = assess(sample_position(), frame(close="111"), chart_sma21=D(105))
    assert first.holding.status == "EXIT_INTENT" and first.holding.exit.quantity == 4
    assert first.unresolved is None and not first.course_actions
    second = assess(first.holding.position, frame(30, close="112"))
    assert second.holding.status == "EXIT_PENDING" and second.holding.exit == first.holding.exit
    assert second.holding.position.decision.quantity == 4


def test_independent_bottom_box_and_classroom_average_are_separate():
    observation = frame(close="106", previous_high="110", ema="107")
    bottom = review.reviewed.holding.BottomDivergence(
        CONTRACT, "15m", observation.bar.bar_end, observation.bar.confirmed_at, "opened-confirmed-bottom",
    )
    box = review.reviewed.holding.RangeReentry(
        CONTRACT, "15m", D(104), D(109), AT - timedelta(hours=2), AT - timedelta(hours=1), D(103), "known-box",
    )
    given = assess(sample_position(), replace(observation, range_reentry=box, bottom_divergence=bottom), chart_sma21=D(105))
    assert given.unresolved.reasons == ("BOTTOM_DIVERGENCE_REDUCE_WITH_SIZE_UNCONFIRMED",
                                       "FAILED_BREAKOUT_STOP_WITH_SIZE_UNCONFIRMED")
    assert given.holding.position.decision.quantity == 4 and given.holding.exit is None
    later = assess(given.holding.position, frame(30, close="111"))
    assert later.holding.exit is None and later.unresolved == given.unresolved
    assert len(later.holding.position.reviewed_bottom_sources) == 1
    only_average = assess(sample_position(), observation, chart_sma21=D(105))
    assert only_average.unresolved is None and only_average.holding.exit is None
    assert only_average.course_actions == ("CLASSROOM_SS2401_JM2405_SHORT_MA21_FLATTEN_IF_RULE_IN_SCOPE",)
    prior = assess(sample_position(), replace(observation, bottom_divergence=replace(
        bottom, confirmed_bar_end=AT, confirmed_at=AT,
    )))
    assert prior.unresolved is None


def test_engineered_structure_does_not_turn_into_confirmed_protection():
    observation = frame(close="104", previous_high="110", ema="107")
    outline = point(observation)
    candidate = review.structure.BottomCandidate(
        "mechanical-shape", outline.identity, review.structure.LowPivot(AT - timedelta(minutes=30), D(103), D(-3)),
        review.structure.LowPivot(AT, D(100), D(-2)), outline.bar_end, outline.confirmed_at,
    )
    start = review.start(sample_position())
    result = review.assess(start, observation, replace(outline, bottom=candidate))
    assert result.conditional_structure == ("CANDIDATE_BOTTOM_REDUCE_IF_INDEPENDENTLY_CONFIRMED",)
    assert result.unresolved is None and result.holding.exit is None
    with pytest.raises(ValueError, match="STRUCTURE_FRAME"):
        review.assess(start, observation, replace(outline, close=D(105)))


def test_strictly_earlier_profitable_context_does_not_move_period_or_override_a_pending_review():
    initial = sample_position()
    quiet = assess(initial, frame(close="104", previous_high="110")).holding.position
    end = frame(30).bar.bar_end
    higher = HoldingObservation("jm", CONTRACT, "30m", end - timedelta(minutes=1), end - timedelta(minutes=1) + TICK, True)
    with_context = replace(frame(30, close="105", previous_high="110"), higher=higher, gross_floating=D(100), mark_at=end)
    result = assess(quiet, with_context)
    assert result.hypothetical_handover and result.holding.position.decision.period.active_frequency == "15m"
    tied = replace(higher, bar_end=end, confirmed_at=with_context.bar.confirmed_at)
    assert not assess(quiet, replace(with_context, higher=tied)).hypothetical_handover
    earlier_action = assess(initial, frame())
    blocked = assess(earlier_action.holding.position, with_context)
    assert review.HANDOVER in blocked.holding.observations and not blocked.hypothetical_handover
