from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_break_sequence as holding
from guiyi_quant.subing_original.decision import DecisionFrame, apply_account_protection
from guiyi_quant.subing_original.exits import ExitObligation
from guiyi_quant.subing_original_jm_research_v3 import ConfirmedRangeLower, HANDOVER_60M
from guiyi_quant.subing_original_structure_review import ReviewPoint
from tests.unit.subing_original.test_jm_research import fill, observation, revised_opened
from tests.unit.subing_original.test_jm_research_v4 import at, bar, held, top


def step(state, fact, **options):
    return holding.advance_jm_research(state, DecisionFrame(fact.confirmed_at, exit=fact), **options).decision


def receipt(decision, fact, quantity=None):
    intent = decision.exit
    return holding.apply_jm_research_fill(decision.state, fill(
        intent.intent_id, fact.bar_end + timedelta(minutes=1), intent.action,
        intent.remaining if quantity is None else quantity,
    ))


@pytest.mark.parametrize("gaps", [0, 1, 2, 3])
def test_o3_second_15m_close_after_variable_same_segment_gap(gaps):
    first = observation(15, 0, close="104", low="105", ema="102")
    decision = step(revised_opened(4), first)
    state = receipt(decision, first)
    for i in range(gaps):
        clock = 30 + i * 15
        after = step(state, observation(clock, clock - 15, close="106", low="105", ema="102"))
        assert after.exit is None
        state = after.state
    clock = 30 + gaps * 15
    second = observation(clock, clock - 15, close="107", low="108", ema="102")
    final = step(state, second)
    assert final.state.previous_low_sequence.observed_breaks == 2
    assert final.state.previous_low_sequence.second_at == second.bar_end
    assert final.exit.action == "CLEAR" and final.exit.quantity == final.state.quantity == 3
    repeated = step(final.state, replace(second, confirmed_at=second.confirmed_at + timedelta(microseconds=1)))
    assert repeated.exit == final.exit and repeated.state.previous_low_sequence.observed_breaks == 2
    assert receipt(final, second).quantity == 0


@pytest.mark.parametrize("gaps", [4, 5])
def test_longer_15m_interval_keeps_count_without_promoting_unreviewed_action(gaps):
    first = observation(15, 0, close="104", low="105", ema="102")
    state = receipt(step(revised_opened(4), first), first)
    for i in range(gaps):
        clock = 30 + i * 15
        state = step(state, observation(clock, clock - 15, close="106", low="105", ema="102")).state
    clock = 30 + gaps * 15
    second = observation(clock, clock - 15, close="107", low="108", ema="102")
    unreviewed = step(state, second)
    assert unreviewed.status == "WAIT_EVIDENCE" and unreviewed.exit is None
    assert unreviewed.state.previous_low_sequence.observed_breaks == 2
    hypothetical = step(state, second, extend_15m_interval=True)
    assert hypothetical.exit.action == "CLEAR" and hypothetical.exit.quantity == 3
    assert "RESEARCH_ASSUMPTION_O3_INTERVAL_OVER_THREE" in hypothetical.exit.evidence_ids


def test_15m_unanchored_position_cannot_make_a_proven_second_break():
    initial = revised_opened(4)
    for missing in (replace(initial, exit_state=replace(initial.exit_state, episode_evidence_id=None)),
                    replace(initial, fill_ids=frozenset())):
        first, second = (observation(i, i - 15, close="104", low="105", ema="102") for i in (15, 30))
        observed = step(step(missing, first).state, second)
        assert not observed.state.previous_low_sequence.prefix_proven and observed.exit is None


def test_restored_15m_proven_sequence_requires_the_original_open_fill():
    first = observation(15, 0, close="104", low="105", ema="102")
    before_fill = step(revised_opened(4), first)
    after_fill = receipt(before_fill, first)
    second = observation(30, 15, close="104", low="105", ema="102")
    assert step(after_fill, second).exit.action == "CLEAR"
    for checkpoint in (before_fill.state, after_fill):
        assert checkpoint.previous_low_sequence.prefix_proven
        restored_without_opening = replace(checkpoint, fill_ids=frozenset())
        with pytest.raises(ValueError, match="ORIGINAL_BREAK_SEQUENCE_RESTORE_OPENING_EVIDENCE"):
            step(restored_without_opening, second)
    bad = replace(before_fill, state=replace(before_fill.state, fill_ids=frozenset()))
    with pytest.raises(ValueError, match="ORIGINAL_BREAK_SEQUENCE_RESTORE_OPENING_EVIDENCE"):
        receipt(bad, first)


def test_independent_protection_counts_neither_as_break_nor_as_fill():
    first_frame = observation(15, 0, close="105", low="103", ema="102")
    known = first_frame.previous_bar_end
    box = ConfirmedRangeLower("jm", first_frame.contract, "15m", "prior-range", known, known, D(106))
    independent = step(revised_opened(4), first_frame, range_lower=box, previous_close=D(107))
    assert independent.exit.action == "REDUCE" and independent.state.previous_low_sequence.observed_breaks == 0

    first = observation(30, 15, close="104", low="105", ema="102")
    overlapped = step(independent.state, first)
    assert overlapped.exit == independent.exit and overlapped.state.quantity == 4
    assert overlapped.state.previous_low_sequence.first_at == first.bar_end
    second = observation(45, 30, close="104", low="105", ema="102")
    full = step(overlapped.state, second)
    assert full.exit.action == "CLEAR" and full.exit.quantity == 4
    assert full.state.previous_low_sequence.observed_breaks == 2

    booked = receipt(independent, first_frame)
    first_after_other_fill = step(booked, first)
    after = step(first_after_other_fill.state, second)
    assert after.exit.action == "CLEAR" and after.exit.quantity == 3


def test_two_observed_lows_after_a_zero_lot_first_trigger_are_not_two_fills():
    first = observation(15, 0, close="103", low="104", ema="102")
    observed = step(revised_opened(2), first)
    assert observed.exit is None and observed.state.quantity == 2
    assert observed.state.previous_low_sequence.observed_breaks == 1
    second = observation(30, 15, close="103", low="104", ema="102")
    close = step(observed.state, second)
    assert close.exit.action == "CLEAR" and close.exit.quantity == 2 and close.state.quantity == 2


def test_gap_in_low_evidence_keeps_full_sequence_unknown():
    first = observation(15, 0, close="104", low="105", ema="102")
    initial = receipt(step(revised_opened(4), first), first)
    unknown = replace(observation(30, 15, close="106", low="104", ema="102"), previous_low=None)
    paused = step(initial, unknown)
    second = observation(45, 30, close="104", low="105", ema="102")
    unresolved = step(paused.state, second)
    assert unresolved.state.previous_low_sequence.observed_breaks == 2
    assert not unresolved.state.previous_low_sequence.prefix_proven and unresolved.exit is None
    with pytest.raises(ValueError, match="ACTIVE_SEQUENCE_UNPROVEN"):
        step(initial, second)


def test_30m_preserves_b2_b3_b11_without_turning_unfilled_breaks_into_actions():
    first_fact = bar(30, close="105", low="106")
    first = step(held(), first_fact)
    unfilled = step(first.state, bar(60, close="105", low="106"))
    assert unfilled.exit == first.exit and unfilled.state.quantity == 4
    assert unfilled.state.previous_low_sequence.observed_breaks == 2
    assert unfilled.state.first_previous_low_reduction is None

    active = receipt(first, first_fact)
    for two_held in (False, True):
        current = active
        if two_held:
            current = step(step(current, bar(60)).state, bar(90)).state
        second = step(current, bar(120 if two_held else 60, low="106"))
        assert second.exit.action == "CLEAR" and second.exit.quantity == 3
        assert second.state.previous_low_sequence.observed_breaks == 2

    current = step(active, bar(60))
    death = bar(90, death=True)
    protection = step(current.state, death, structure_point=ReviewPoint(death.bar_end, later_death_top=top(), cross="DEATH"))
    assert protection.exit.action == "REDUCE" and protection.state.previous_low_sequence.observed_breaks == 1
    remaining = receipt(protection, death)
    close = step(remaining, bar(120, low="106"))
    assert close.exit.action == "CLEAR" and close.exit.quantity == 2
    assert close.state.previous_low_sequence.observed_breaks == 2


def test_t1_and_switching_management_period_restart_separate_state():
    first = observation(15, 0, close="103", low="104", ema="102")
    state = receipt(step(revised_opened(4), first), first)
    for n in range(2, 8):
        decision = step(state, observation(15 * n, 15 * (n - 1), close="106", low="104", ema="102"))
        state = decision.state
        if n < 7:
            assert decision.status == "HOLD" and state.previous_low_sequence.observed_breaks == 1
    assert decision.status == "HANDOVER" and state.period.active_frequency == "30m"
    assert state.previous_low_sequence.observed_breaks == 0 and state.previous_low_sequence.first_at is None

    managed = held()
    period = replace(managed.period, active_frequency="60m", handover_evidence_id=HANDOVER_60M)
    state60 = replace(managed, period=period, exit_state=replace(managed.exit_state, basis_frequency="60m"))
    fifty_nine = bar(60, low="106")
    hour = replace(fifty_nine, frequency="60m", previous_bar_end=at(0))
    decision = step(state60, hour)
    assert decision.exit is None and decision.state.previous_low_sequence is None
    clear = step(decision.state, replace(bar(120, low="102", ema="106"), frequency="60m", previous_bar_end=at(60)))
    assert clear.exit.action == "CLEAR" and clear.state.previous_low_sequence is None


def test_account_protection_keeps_actual_obligation_and_unfilled_quantity():
    first = observation(15, 0, close="104", low="105", ema="102")
    after = step(revised_opened(4), first).state
    position = after.exit_state
    pending = ExitObligation("day-clear", position.position_id, position.contract, "CLEAR", 4, 4,
                             first.bar_end + timedelta(minutes=1), ("RESEARCH_DAY_LOSS_LIMIT",), ("research",))
    protected = apply_account_protection(after, pending)
    decision = step(protected, observation(30, 15, close="104", low="105", ema="102"))
    assert decision.exit == pending and decision.state.quantity == 4
    assert decision.state.previous_low_sequence.observed_breaks == 2
