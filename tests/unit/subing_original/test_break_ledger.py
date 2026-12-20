from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant import subing_original_break_ledger as ledger
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, apply_account_protection
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.exits import ExitObligation
from guiyi_quant.subing_original_jm_research_v3 import ConfirmedTopDivergence
from guiyi_quant.subing_original_structure_review import ReviewPoint
from tests.unit.subing_original.test_jm_research import CONTRACT, START, TICK, fill, observation
from tests.unit.subing_original.test_jm_research_v4 import bar as given_bar, held as given_holding


def at(minute):
    return START + timedelta(minutes=minute)


def step(state, fact, **options):
    return ledger.advance_jm_research(state, DecisionFrame(fact.confirmed_at, exit=fact), **options).decision


def opened(quantity=4):
    opening = EntryIntent("replayed-open", "jm", CONTRACT, "LONG", START, "15m", START, START.date())
    return ledger.apply_jm_research_fill(DecisionState("jm", CONTRACT, START, opening),
                                         fill(opening.decision_id, at(1), quantity=quantity))


def held_30m(quantity=4):
    state = opened(quantity)
    for minute in range(15, 91, 15):
        state = step(state, observation(minute, minute - 15)).state
    assert state.period.active_frequency == "30m"
    return state


def b(minute, *, broken=False, ema="104", death=False):
    return observation(minute, minute - 30, frequency="30m", close="105", low="106" if broken else "103",
                       ema=ema, raw_macd_cross=death)


def settle(step, minute, quantity=None):
    order = step.exit
    receipt = fill(order.intent_id, at(minute), order.action, order.remaining if quantity is None else quantity)
    return ledger.apply_jm_research_fill(step.state, receipt)


@pytest.mark.parametrize("bounces", [0, 1, 2])
def test_b2_b3_b10_use_same_scope_and_paid_first_reduction(bounces):
    first = step(held_30m(), b(120, broken=True))
    original_id = first.state.exit_state.position_id
    assert first.exit.action == "REDUCE" and first.exit.quantity == 1
    assert first.state.quantity == 4 and first.state.first_30m_reduction.received == 0
    assert first.state.previous_low_sequence.observed_breaks == 1
    duplicate = step(first.state, replace(b(120, broken=True), confirmed_at=at(120) + 2 * TICK))
    assert duplicate.status == "EXIT_PENDING" and duplicate.exit == first.exit
    assert duplicate.state.previous_low_sequence.observed_breaks == 1
    current = settle(duplicate, 121)
    assert current.first_30m_reduction.settled_at == at(121) and current.quantity == 3
    for minute in range(150, 150 + 30 * bounces, 30):
        current = step(current, b(minute)).state
    minute = 150 + 30 * bounces
    second = step(current, b(minute, broken=True))
    assert second.state.previous_low_sequence.observed_breaks == 2
    assert second.exit.action == "CLEAR" and second.exit.quantity == second.state.quantity == 3
    assert second.state.exit_state.position_id == original_id
    assert any(e.endswith(":B3" if bounces else ":B2") for e in second.exit.evidence_ids)
    assert settle(second, minute + 1).opening_witness is None


def test_unpaid_or_partially_paid_first_reduction_does_not_upgrade_second_break():
    first = step(held_30m(8), b(120, broken=True))
    assert first.exit.quantity == 2
    part = settle(first, 121, 1)
    assert part.quantity == 7 and part.first_30m_reduction.received == 1
    second = step(part, b(150, broken=True))
    assert second.status == "EXIT_PENDING" and second.exit.intent_id == first.exit.intent_id
    assert second.exit.remaining == 1 and second.state.previous_low_sequence.observed_breaks == 2
    assert second.state.first_30m_reduction.second_observed_before_settlement
    paid = settle(second, 151)
    third = step(paid, b(180, broken=True))
    assert paid.quantity == 6 and paid.first_30m_reduction.received == 2
    assert third.exit is None and third.state.previous_low_sequence.observed_breaks == 3
    ema = step(third.state, b(210, ema="107"))
    assert ema.exit.action == "CLEAR" and ema.exit.quantity == 6


@pytest.mark.parametrize("quantity", [1, 2, 3])
def test_zero_lot_records_once_at_15m_second_break_can_close(quantity):
    first = step(opened(quantity), observation(15, 0, close="104", low="105", ema="102"))
    assert first.exit is None and first.state.quantity == quantity
    assert first.state.first_reduction_observation.proposed_quantity == 0
    assert not first.state.exit_state.reduced_once and len(first.state.fill_ids) == 1
    assert first.state.previous_low_sequence.observed_breaks == 1
    second = step(first.state, observation(30, 15, close="104", low="105", ema="102"))
    assert second.exit.action == "CLEAR" and second.exit.quantity == quantity
    assert second.state.previous_low_sequence.observed_breaks == 2
    assert second.state.first_reduction_observation == first.state.first_reduction_observation


def test_handover_resets_zero_lot_record_and_30m_does_not_invent_first_fill():
    first15 = step(opened(3), observation(15, 0, close="104", low="105", ema="102"))
    state = first15.state
    for minute in range(30, 106, 15):
        state = step(state, observation(minute, minute - 15)).state
    assert state.period.active_frequency == "30m" and state.first_reduction_observation is None
    first = step(state, b(120, broken=True))
    assert first.state.first_reduction_observation.bar_end == at(120)
    assert first.state.first_30m_reduction is None and first.exit is None and first.state.quantity == 3
    second = step(first.state, b(150, broken=True))
    assert second.exit is None and second.state.previous_low_sequence.observed_breaks == 2
    assert second.state.first_reduction_observation == first.state.first_reduction_observation
    assert step(second.state, b(180, ema="107")).exit.quantity == 3


def test_b11_settled_b1_then_independent_divergence_leaves_two():
    first = step(held_30m(), b(120, broken=True))
    state = settle(first, 121)
    confirmed = ConfirmedTopDivergence("jm", CONTRACT, "30m", "top-after-b1", at(150), at(150) + TICK,
                                       at(60), at(120), D(112), D(114), D(7), D(6))
    state = step(state, b(150), structure_point=ReviewPoint(at(150), newly_confirmed_top=confirmed)).state
    death_point = ReviewPoint(at(180), later_death_top=confirmed, cross="DEATH")
    reduction = step(state, b(180, death=True), structure_point=death_point)
    assert reduction.exit.action == "REDUCE" and reduction.exit.quantity == 1
    assert reduction.state.previous_low_sequence.observed_breaks == 1
    assert reduction.state.quantity == 3 and reduction.state.first_30m_reduction.received == 1
    duplicate = step(reduction.state, replace(b(180, death=True), confirmed_at=at(180) + 2 * TICK),
                     structure_point=death_point)
    assert duplicate.status == "EXIT_PENDING" and duplicate.exit == reduction.exit
    remaining = settle(duplicate, 181)
    assert remaining.quantity == 2 and remaining.first_30m_reduction == state.first_30m_reduction
    reused = step(remaining, b(210, death=True), structure_point=replace(death_point, bar_end=at(210)))
    assert reused.exit is None and reused.state.previous_low_sequence.observed_breaks == 1
    for ema in ("104", "106"):
        final = step(reused.state, b(240, broken=True, ema=ema))
        assert final.exit.action == "CLEAR" and final.exit.quantity == final.state.quantity == 2
        assert final.state.previous_low_sequence.observed_breaks == 2


def test_given_position_and_forged_flags_are_not_account_opening_or_filled_b1():
    initial = given_holding(3)
    fabricated = replace(initial, exit_state=replace(initial.exit_state, reduced_once=True, first_break_at=initial.as_of))
    first = step(fabricated, given_bar(30, low="106"))
    assert first.exit is None and not first.state.previous_low_sequence.prefix_proven
    assert first.state.first_30m_reduction is None
    assert step(first.state, given_bar(60, ema="106")).exit.quantity == 3
    first_real = step(held_30m(), b(120, broken=True))
    paid = settle(first_real, 121)
    unsupported = step(replace(paid, first_30m_reduction=None), b(150, broken=True))
    assert unsupported.exit is None
    different_prefix = replace(paid.previous_low_sequence, contract="JM2609")
    unsupported = step(replace(paid, previous_low_sequence=different_prefix), b(150, broken=True))
    assert unsupported.exit is None and not unsupported.state.previous_low_sequence.prefix_proven
    old = paid.first_30m_reduction
    early_receipt = replace(old.receipts[0], filled_at=old.ordered_at)
    for invalid in (replace(paid, fill_ids=frozenset({paid.opening_witness.fill_id})),
                    replace(paid, opening_witness=None),
                    replace(paid, first_30m_reduction=replace(old, receipts=(early_receipt,)))):
        with pytest.raises(ValueError, match="ORIGINAL_BREAK_LEDGER_REDUCTION_WITNESS"):
            step(invalid, b(150, broken=True))


def test_prior_low_or_ema_gap_cannot_create_a_second_under_restored_history():
    first = step(held_30m(), b(120, broken=True))
    paid = settle(first, 121)
    bounce = b(150)
    for missing in (replace(bounce, previous_low=None), replace(bounce, ema21=None)):
        incomplete = step(paid, missing)
        assert incomplete.exit is None
        second = step(incomplete.state, b(180, broken=True))
        assert second.exit is None and second.state.previous_low_sequence.observed_breaks == 2
        assert step(second.state, b(210, ema="107")).exit.quantity == 3


def test_independent_pending_clear_supersedes_b1_after_partial_without_faking_receipt():
    first = step(held_30m(8), b(120, broken=True))
    part = settle(first, 121, 1)
    protected = apply_account_protection(part, ExitObligation(
        "day-clear", part.exit_state.position_id, CONTRACT, "CLEAR", 7, 7, at(122), ("DAY_LIMIT",), ("given",),
    ))
    result = step(protected, b(150, broken=True))
    assert result.exit.intent_id == "day-clear" and result.state.quantity == 7
    assert result.state.first_30m_reduction.received == 1 and result.state.first_30m_reduction.settled_at is None
    assert settle(result, 151).quantity == 0
