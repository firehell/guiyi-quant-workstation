from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from scripts.research.subing_candidate_opposite102 import Level, Order, Quote, simulate

NOW = datetime(2025, 1, 6, 1, 0, tzinfo=UTC)
AGE = timedelta(milliseconds=500)
ORDER = Order("JM2505", "morning", "BUY", 4, NOW, NOW + timedelta(seconds=2),
              Decimal("0.5"), Decimal("90"), Decimal("110"))


def quote(sequence, when, *, received=None, bid="99.5", ask="100", lots=4, liquidity="ask1"):
    return Quote(
        sequence, NOW + timedelta(milliseconds=when),
        NOW + timedelta(milliseconds=when if received is None else received),
        ORDER.contract, ORDER.session, Level(Decimal(bid), lots, liquidity),
        Level(Decimal(ask), lots, liquidity),
    )


def test_buy_uses_submission_ask_and_never_pays_more_after_the_quote_moves():
    rows = (
        quote(0, -1),
        quote(1, 50, ask="100.5", liquidity="gone"),
        quote(2, 100, ask="100", lots=2, liquidity="available"),
        quote(3, 200, ask="100", lots=2, liquidity="available"),
        quote(4, 300, bid="99", ask="99.5", lots=2, liquidity="independent"),
    )
    result = simulate(ORDER, rows, max_quote_age=AGE)
    assert result.status == "SIMULATED_FULL"
    assert result.limit_price == Decimal("100")
    assert [(f.quote_sequence, f.price, f.lots) for f in result.fills] == [
        (2, Decimal("100"), 2), (4, Decimal("99.5"), 2),
    ]
    assert simulate(ORDER, rows[:4], max_quote_age=AGE).fills == result.fills[:1]


def test_sell_uses_bid_and_only_models_later_prices_at_or_above_it():
    sell = replace(ORDER, side="SELL")
    rows = (
        quote(0, -1),
        quote(1, 50, bid="99"),
        quote(2, 100, bid="100", ask="100.5"),
    )
    result = simulate(sell, rows, max_quote_age=AGE)
    assert result.status == "SIMULATED_FULL"
    assert result.limit_price == Decimal("99.5")
    assert [(f.quote_sequence, f.price, f.lots) for f in result.fills] == [(2, Decimal("100"), 4)]


def test_submission_quote_is_only_a_limit_and_same_exchange_time_cannot_fill():
    rows = (quote(0, -40), quote(1, -10, received=20), quote(2, 0, received=30))
    result = simulate(ORDER, rows, max_quote_age=AGE, covered_until=ORDER.cancel_at)
    assert result.status == "PASSIVE_REMAINDER_UNKNOWN"
    assert result.limit_price == Decimal("100")
    assert result.fills == () and result.remaining == 4


@pytest.mark.parametrize(("rows", "expected"), [
    ((), "SUBMISSION_QUOTE_MISSING"),
    ((quote(0, -600),), "SUBMISSION_QUOTE_STALE"),
    ((quote(0, 0),), "SUBMISSION_QUOTE_INVALID"),
    ((quote(0, -1, received=1),), "SUBMISSION_QUOTE_INVALID"),
    ((quote(0, -1, lots=0),), "SUBMISSION_OPPOSITE_EMPTY"),
    ((quote(0, -20), quote(1, -10)), "SUBMISSION_QUOTE_NOT_LATEST"),
    ((quote(0, -20), quote(1, -10, received=0)), "SUBMISSION_SEQUENCE_AMBIGUOUS"),
    ((quote(0, -1), quote(2, 50)), "EXECUTION_SEQUENCE_UNPROVEN"),
    ((quote(0, -1), quote(1, 50, received=800)), "EXECUTION_QUOTE_STALE"),
    ((quote(0, -1), quote(1, 50, bid="100.5")), "EXECUTION_QUOTE_INVALID"),
    ((quote(0, -1), quote(1, 50, ask="111")), "EXECUTION_QUOTE_INVALID"),
    ((quote(0, -1), quote(1, 50, ask="99.75")), "EXECUTION_QUOTE_INVALID"),
    ((quote(0, -1), replace(quote(1, 50), contract="JM2509")), "EXECUTION_QUOTE_INVALID"),
    ((quote(0, -1), replace(quote(1, 50), session="night")), "EXECUTION_QUOTE_INVALID"),
    ((quote(0, -1), quote(0, 50)), "EXECUTION_SEQUENCE_UNPROVEN"),
    ((quote(0, -1), quote(1, 100, lots=0), quote(2, 50)), "EXECUTION_SEQUENCE_UNPROVEN"),
])
def test_bad_or_unproven_evidence_cannot_create_a_fill(rows, expected):
    result = simulate(ORDER, rows, max_quote_age=AGE)
    assert result.status == expected
    assert result.fills == () and result.remaining == 4


def test_repeated_size_without_independent_liquidity_cannot_complete_a_partial():
    rows = (
        quote(0, -1), quote(1, 50, lots=2, liquidity=None), quote(2, 100, lots=4, liquidity="new"),
    )
    result = simulate(ORDER, rows, max_quote_age=AGE)
    assert result.status == "ADDITIONAL_LIQUIDITY_UNPROVEN"
    assert [f.lots for f in result.fills] == [2]
    assert result.remaining == 2


def test_late_or_missing_updates_leave_remainder_unknown_and_preserve_prefix():
    rows = (quote(0, -1), quote(1, 50, lots=1), quote(2, 2000, liquidity="second"))
    result = simulate(ORDER, rows, max_quote_age=AGE)
    complete = simulate(ORDER, rows, max_quote_age=AGE, covered_until=ORDER.cancel_at)
    assert result.status == "EXECUTION_COVERAGE_UNKNOWN"
    assert complete.status == "PASSIVE_REMAINDER_UNKNOWN"
    assert result.fills == complete.fills
    assert result.remaining == complete.remaining == 3
    gap = simulate(ORDER, (rows[0], rows[1], quote(4, 100)), max_quote_age=AGE)
    assert gap.status == "EXECUTION_SEQUENCE_UNPROVEN"
    assert gap.fills == result.fills


def test_claimed_coverage_bounds_the_submission_quote_and_execution_prefix():
    rows = (quote(0, -10), quote(1, 50, lots=1), quote(2, 100, received=120, liquidity="extra"))
    before_submission = simulate(ORDER, rows, max_quote_age=AGE, covered_until=rows[0].known_at)
    assert before_submission.status == "SUBMISSION_COVERAGE_UNPROVEN"
    assert before_submission.fills == () and before_submission.remaining == 4
    limited = simulate(ORDER, rows, max_quote_age=AGE, covered_until=rows[2].observed_at)
    assert limited == simulate(ORDER, rows[:2], max_quote_age=AGE, covered_until=rows[2].observed_at)
    assert limited.remaining == 3
    assert simulate(ORDER, rows, max_quote_age=AGE, covered_until=rows[2].known_at).remaining == 0


def test_reused_liquidity_identity_cannot_change_price():
    rows = (quote(0, -1), quote(1, 50, lots=2), quote(2, 100, bid="99", ask="99.5"))
    result = simulate(ORDER, rows, max_quote_age=AGE)
    assert result.status == "LIQUIDITY_ID_CONFLICT"
    assert result.remaining == 2


def test_invalid_terms_are_rejected_before_reading_quotes():
    with pytest.raises(ValueError, match="INVALID_ORDER_TERMS"):
        simulate(replace(ORDER, tick_size=Decimal("0")), (), max_quote_age=AGE)
