from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest

from guiyi_quant.subing_original.decision import DecisionState
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.exits import ExitObligation, ExitState
from guiyi_quant.subing_original.holding import HoldingPeriod
from guiyi_quant.subing_original_period_review import PeriodFact, evaluate_period_entry
from scripts.research import subing_original_period_review as witness


AT = datetime.fromisoformat("2026-01-12T14:30:00+08:00")
TICK = timedelta(microseconds=1)
NOW = AT + 2 * TICK
FLAT = DecisionState("jm", "JM2605", AT - TICK)
JM = "JM_15M_LONG_SINGLE_POSITION"
COURSE = "COURSE_5M_15M_RESONANCE"


def fact(frequency, side="LONG", role="INDEPENDENT_ENTRY", *, bar_end=AT, source="audited-or-given"):
    return PeriodFact("jm", "JM2605", frequency, bar_end, bar_end + TICK, source, side, role)


def held_state(*, pending=None):
    opening = AT - timedelta(hours=2)
    handover = AT - timedelta(hours=1)
    period = HoldingPeriod("15m", "30m", handover, "given-confirmed-handover")
    held = ExitState("long-previous", "jm", "JM2605", "LONG", "30m", handover, pending=pending)
    return DecisionState("jm", "JM2605", opening, quantity=3, period=period, exit_state=held)


def test_course_specific_conflict_requires_independent_direction_and_keeps_local_entry_rules():
    entry = fact("15m", "SHORT")
    local = fact("15m", "SHORT", "REVIEWED_DIRECTION")
    opposing = fact("5m", "LONG", "REVIEWED_DIRECTION")
    later = fact("5m", "SHORT", "REVIEWED_DIRECTION", bar_end=AT + timedelta(minutes=5))
    blocked = evaluate_period_entry(FLAT, (entry, local, opposing, later), as_of=NOW, scope=COURSE)
    assert blocked.status == "NO_NEW_ENTRY" and blocked.reasons == ("COURSE_5M_15M_DIRECTIONS_CONFLICT",)
    assert blocked.source_evidence == ("C003_R03",)
    matched = replace(opposing, side="SHORT")
    assert evaluate_period_entry(FLAT, (entry, local, matched), as_of=NOW, scope=COURSE).entry_for_review == entry
    missing = evaluate_period_entry(FLAT, (entry, local, replace(opposing, role="EMA_SIDE")), as_of=NOW, scope=COURSE)
    assert missing.reasons == ("COURSE_5M_15M_DIRECTIONS_UNPROVEN",)
    assert evaluate_period_entry(FLAT, (local, matched), as_of=NOW, scope=COURSE).entry_for_review is None
    past = fact("5m", "SHORT", "REVIEWED_DIRECTION", bar_end=AT - timedelta(days=50))
    delayed = replace(matched, confirmed_at=NOW)
    for missing_at_signal in (past, delayed):
        result = evaluate_period_entry(FLAT, (entry, local, missing_at_signal), as_of=NOW, scope=COURSE)
        assert result.status == "WAIT_EVIDENCE" and result.entry_for_review is None


def test_higher_background_is_strictly_prior_and_does_not_create_entry_or_veto():
    entry = fact("15m")
    same = fact("30m", "SHORT", "EMA_SIDE")
    prior_day = fact("1d", "SHORT", "EMA_SIDE", bar_end=AT - timedelta(days=1))
    delayed = replace(fact("60m", "SHORT", "EMA_SIDE", bar_end=AT - timedelta(hours=1)), confirmed_at=NOW)
    preview = replace(fact("60m", "SHORT"), completed=False)
    future = fact("60m", "SHORT", bar_end=AT + timedelta(hours=1))
    baseline = evaluate_period_entry(FLAT, (entry, same, prior_day), as_of=NOW, scope=JM)
    assert baseline == evaluate_period_entry(FLAT, (entry, same, delayed, preview, future, prior_day), as_of=NOW, scope=JM)
    assert baseline.status == "RECHECK_ENTRY" and baseline.entry_for_review == entry
    assert "HIGHER_PERIOD_DIRECTION_OR_PRICE_SIDE_DIFFERS_NO_UNIFIED_RULE" in baseline.reasons
    assert "SAME_ENDPOINT_HIGHER_PERIOD_NOT_PRIOR_BACKGROUND" in baseline.reasons
    assert evaluate_period_entry(FLAT, (entry, delayed), as_of=NOW, scope=JM).reasons == (
        "SINGLE_INDEPENDENT_ENTRY_EVIDENCE", "HIGHER_PERIOD_BACKGROUND_MISSING_OR_NOT_PRIOR",
    )
    assert evaluate_period_entry(FLAT, (same, prior_day), as_of=NOW, scope=JM).entry_for_review is None
    cold = DecisionState("jm", "JM2605")
    assert evaluate_period_entry(cold, (entry,), as_of=entry.confirmed_at).status == "RECHECK_ENTRY"
    assert evaluate_period_entry(cold, (entry,), as_of=entry.confirmed_at + timedelta(days=50)).entry_for_review is None


def test_exact_event_duplicates_are_idempotent_and_distinct_entries_keep_priority_unknown():
    entry = fact("15m")
    duplicate = replace(entry, source_identity="second-source", confirmed_at=NOW)
    assert evaluate_period_entry(FLAT, (entry, duplicate), as_of=NOW, scope=JM) == evaluate_period_entry(
        FLAT, (entry,), as_of=NOW, scope=JM,
    )
    fresh_snapshot = replace(FLAT, as_of=entry.confirmed_at)
    assert evaluate_period_entry(fresh_snapshot, (entry, duplicate), as_of=NOW, scope=JM).entry_for_review is None
    later = fact("15m", bar_end=AT + timedelta(minutes=15))
    for other in (fact("60m"), later):
        same_side = evaluate_period_entry(FLAT, (entry, other), as_of=max(NOW, other.confirmed_at))
        assert same_side.reasons == ("SAME_SIDE_DISTINCT_ENTRIES_MERGE_OR_PRIORITY_UNCONFIRMED",)
    opposite = evaluate_period_entry(FLAT, (entry, fact("30m", "SHORT")), as_of=NOW)
    assert opposite.reasons == ("COMPETING_OPPOSITE_ENTRIES_PRIORITY_UNCONFIRMED",)
    with pytest.raises(ValueError, match="ORIGINAL_PERIOD_REVIEW_FACT_CONFLICT"):
        evaluate_period_entry(FLAT, (entry, replace(entry, side="SHORT")), as_of=NOW)


def test_owned_pending_exit_has_priority_and_keeps_remaining_and_basis():
    remainder = ExitObligation("existing-clear", "long-previous", "JM2605", "CLEAR", 4, 3, AT, ("EMA21",), ("B12",))
    state = held_state(pending=remainder)
    result = evaluate_period_entry(state, (fact("15m"), fact("60m", "SHORT")), as_of=NOW, scope=JM)
    assert result.status == "EXIT_FIRST" and result.exit_obligation == remainder
    assert result.exit_obligation.remaining == state.quantity == 3
    assert state.period.active_frequency == "30m" and result.entry_for_review is None
    with pytest.raises(ValueError, match="ORIGINAL_PERIOD_REVIEW_EXIT_IDENTITY"):
        evaluate_period_entry(held_state(pending=replace(remainder, contract="JM2609")), (), as_of=NOW)


def test_pending_or_owned_jm_position_does_not_take_duplicate_entry_or_reverse():
    outstanding = EntryIntent("existing-long", "jm", "JM2605", "LONG", AT, "15m", AT, date(2026, 1, 12))
    working = evaluate_period_entry(replace(FLAT, pending_entry=outstanding), (fact("15m"),), as_of=NOW, scope=JM)
    assert working.status == "ENTRY_PENDING" and working.entry_for_review is None
    state = held_state()
    for signal in (fact("15m"), fact("30m", "SHORT")):
        held_review = evaluate_period_entry(state, (signal,), as_of=NOW, scope=JM)
        assert held_review.status == "NO_NEW_ENTRY" and held_review.source_evidence == ("O6-24", "O6-25")
    assert evaluate_period_entry(state, (fact("15m"),), as_of=NOW).status == "WAIT_EVIDENCE"
    assert evaluate_period_entry(state, (fact("15m", "SHORT"),), as_of=NOW).status == "WAIT_EVIDENCE"


def test_protection_fact_alone_cannot_reverse_and_other_legs_cannot_supply_direction():
    protective = fact("30m", "SHORT", "EXIT_ONLY")
    decision = evaluate_period_entry(FLAT, (protective,), as_of=NOW)
    assert decision.reasons == ("PROTECTION_IS_NOT_AN_INDEPENDENT_REVERSAL_ENTRY",)
    assert evaluate_period_entry(FLAT, (protective, fact("15m", "SHORT")), as_of=NOW).status == "RECHECK_ENTRY"
    with pytest.raises(ValueError, match="ORIGINAL_PERIOD_REVIEW_FACT_IDENTITY"):
        evaluate_period_entry(FLAT, (replace(protective, contract="JM2609"),), as_of=NOW)


@pytest.mark.skipif(not (witness.ROOT / "report.json").exists(), reason="Local opened training witness unavailable")
def test_actual_completed_cross_period_comparisons_and_preserved_30m_obligation():
    result = witness.replay()
    daily = result["earlier_daily_price_below_ema"]
    higher = result["earlier_30m_and_60m_prices_below_ema"]
    assert daily["judgment"]["status"] == higher["judgment"]["status"] == "RECHECK_ENTRY"
    assert next(row["side"] for row in daily["facts"] if row["frequency"] == "1d") == "SHORT"
    assert [row["side"] for row in higher["facts"] if row["frequency"] in ("30m", "60m")] == ["SHORT", "SHORT"]
    clear = result["existing_30m_clear"]
    assert clear["active_frequency"] == "30m"
    comparison = clear["if_independent_long_entry_also_present_given_for_comparison_only"]
    assert clear["judgment"] == comparison["judgment"]
    assert comparison["assumed_entry"]["confirmed_at"] > clear["judgment"]["exit_obligation"]["confirmed_at"]
    assert clear["judgment"]["exit_obligation"]["remaining"] == 3 and clear["judgment"]["status"] == "EXIT_FIRST"
