from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.exits import (
    JM_15M_LONG_EXIT_V2, ExitObservation, ExitState, change_basis, evaluate_exit, record_exit_fill,
)

START = datetime(2026, 2, 4, 1, tzinfo=UTC)


def position(frequency="15m", evidence="conditional-C01-episode"):
    return ExitState("long", "jm", "JM2605", "LONG", frequency, START, evidence)


def observe(n, close="99", *, frequency="15m", **fields):
    minutes = 5 if frequency == "5m" else 15
    end = START + timedelta(minutes=minutes * n)
    return ExitObservation("jm", "JM2605", frequency, end, end, D(close),
                           end - timedelta(minutes=minutes), D(100), **fields)


@pytest.mark.parametrize("intervening", [0, 3])
def test_o3_two_breaches_return_a_single_clear_of_remaining_qty(intervening):
    first = evaluate_exit(position(), observe(1, case_reduce_evidence_id="C01-context"), quantity=4)
    assert first.intent.action == "REDUCE" and first.intent.quantity == 1
    state = record_exit_fill(first.state, first.intent.intent_id, 1, observe(2).bar_end)
    for n in range(2, 2 + intervening):
        state = evaluate_exit(state, observe(n, "101"), quantity=3).state
    second = evaluate_exit(state, observe(2 + intervening, divergence=True), quantity=3)
    assert second.intent.action == "CLEAR" and second.intent.quantity == 3
    assert second.intent.reasons == ("O3_SECOND_PREVIOUS_LOW",)
    assert evaluate_exit(second.state, observe(2 + intervening), quantity=3).status == "IGNORED"


def test_o3_outranks_unfilled_first_reduce_and_only_fills_debit_remaining():
    first = evaluate_exit(position(), observe(1, case_reduce_evidence_id="C01-context"), quantity=4)
    clear = evaluate_exit(first.state, observe(2), quantity=4)
    assert clear.intent.quantity == 4
    with pytest.raises(ValueError, match="FILL_MISMATCH"):
        record_exit_fill(clear.state, first.intent.intent_id, 1, observe(3).bar_end)
    with pytest.raises(ValueError, match="FILL_MISMATCH"):
        record_exit_fill(clear.state, clear.intent.intent_id, 1, clear.intent.confirmed_at)
    partial = record_exit_fill(clear.state, clear.intent.intent_id, 2, observe(3).bar_end)
    assert partial.pending.remaining == 2
    late = evaluate_exit(partial, observe(1), quantity=2)
    assert late.reasons == ("LATE_OBSERVATION",) and late.state == partial
    final = record_exit_fill(partial, clear.intent.intent_id, 2, observe(4).bar_end)
    assert final.pending is None


def test_unconfirmed_basis_context_and_missing_bar_do_not_turn_into_clear():
    first = evaluate_exit(position(evidence=None), observe(1), quantity=4)
    assert first.status == "WAIT_EVIDENCE"
    assert evaluate_exit(first.state, observe(2), quantity=4).intent is None
    first = evaluate_exit(position(), observe(1), quantity=4)
    assert "SHORT_COUNT_OR_SEQUENCE_UNPROVEN" in evaluate_exit(first.state, observe(3), quantity=4).reasons
    changed = change_basis(first.state, "60m", observe(3).bar_end)
    assert changed.episode_evidence_id is None
    pending = evaluate_exit(changed, observe(4, frequency="60m", divergence=True, range_broken=True), quantity=4)
    assert pending.intent is None and pending.status == "WAIT_EVIDENCE"


def test_explicit_daily_ema_full_exit_and_no_automatic_mirror():
    observed = observe(1, frequency="1d", ema21=D(100))
    assert evaluate_exit(position("1d"), observed, quantity=1).intent.action == "CLEAR"
    short = ExitState("short", "jm", "JM2605", "SHORT", "1d", START)
    assert evaluate_exit(short, observed, quantity=1).status == "WAIT_EVIDENCE"


def test_o6_first_confirmed_reduction_can_clear_last_lot_without_reversal():
    first = evaluate_exit(position(), observe(1, case_reduce_evidence_id="C01-context"), quantity=1)
    assert first.intent.quantity == 1
    assert evaluate_exit(first.state, observe(1), quantity=1).status == "IGNORED"


@pytest.mark.parametrize("intervening", [0, 3])
@pytest.mark.parametrize("first_filled", [False, True])
def test_jm_15m_v2_preserves_established_o3_after_first_low_reduction(intervening, first_filled):
    state = replace(position(), rule_version=JM_15M_LONG_EXIT_V2)
    first = evaluate_exit(state, observe(1, ema21=D(98)), quantity=4)
    assert first.intent.action == "REDUCE" and first.intent.quantity == 1
    state = first.state
    quantity = 4
    if first_filled:
        state = record_exit_fill(state, first.intent.intent_id, 1, observe(1).bar_end+timedelta(minutes=1))
        quantity = 3
    for n in range(2, 2 + intervening):
        state = evaluate_exit(state, observe(n, "101", ema21=D(98)), quantity=quantity).state
    second = evaluate_exit(state, observe(2 + intervening, ema21=D(98)), quantity=quantity)
    assert second.intent.action == "CLEAR" and second.intent.quantity == quantity
    assert second.intent.reasons == ("O3_SECOND_PREVIOUS_LOW",)
    assert JM_15M_LONG_EXIT_V2 in second.intent.evidence_ids


def test_jm_15m_v2_does_not_assume_unknown_episode_lot_history_or_gap():
    v2 = replace(position(), rule_version=JM_15M_LONG_EXIT_V2)
    for state, quantity, observed in (
        (replace(v2, episode_evidence_id=None), 4, observe(1, ema21=D(98))),
        (v2, 3, observe(1, "101", ema21=D(102))),
        (replace(v2, reduced_once=True), 2, observe(1, "101", ema21=D(102))),
        (v2, 4, observe(2, ema21=D(98))),
        (v2, 4, observe(1, ema21=D(99))),
        (v2, 4, observe(1, "101", ema21=D(102))),
    ):
        result = evaluate_exit(state, observed, quantity=quantity)
        assert result.status == "WAIT_EVIDENCE"
        assert result.intent is None and result.state.first_break_at is None


def test_jm_15m_v2_keeps_unconfirmed_second_break_and_strict_completed_close():
    v2 = replace(position(), rule_version=JM_15M_LONG_EXIT_V2)
    equal = evaluate_exit(v2, observe(1, "100", ema21=D(100)), quantity=4)
    assert equal.status == "NO_ACTION" and equal.intent is None
    first = evaluate_exit(v2, observe(1, ema21=D(98)), quantity=4)
    reduced = record_exit_fill(first.state, first.intent.intent_id, 1, observe(2).bar_end)
    next_state = evaluate_exit(reduced, observe(2, "101", ema21=D(98)), quantity=3).state
    too_soon = evaluate_exit(next_state, observe(3, ema21=D(98)), quantity=3)
    assert too_soon.reasons == ("JM_15M_SUBSEQUENT_PREVIOUS_LOW_UNCONFIRMED",)
    assert too_soon.intent is None
