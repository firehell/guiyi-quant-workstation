from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from guiyi_quant import subing_original_holding22 as holding
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from tests.unit.subing_original.test_break_ledger import at, b
from tests.unit.subing_original.test_jm_research import CONTRACT, START, TICK, fill, observation
from tests.unit.subing_original.test_subing_original_short_holding import frame, sample_position


def opened(quantity=4):
    intent = EntryIntent('review-22-long', 'jm', CONTRACT, 'LONG', START, '15m', START, START.date())
    state = DecisionState('jm', CONTRACT, START, intent)
    return holding.apply_jm_research_fill(state, fill(intent.decision_id, at(1), quantity=quantity))


def step(state, fact, *, gain=False, **options):
    return holding.advance_jm_research(state, DecisionFrame(fact.confirmed_at, exit=fact,
        gross_floating=D(150) if gain else None, mark_at=fact.bar_end if gain else None), **options).decision


def settle(decision, minute):
    exit = decision.exit
    return holding.apply_jm_research_fill(decision.state, fill(exit.intent_id, at(minute), exit.action, exit.quantity))


def _after_30m(quantity=4):
    state = opened(quantity)
    for n in range(15, 91, 15):
        state = step(state, observation(n, n - 15)).state
    assert state.period.active_frequency == '30m'
    return state


@pytest.mark.parametrize('frequency', ('15m', '30m'))
@pytest.mark.parametrize('gap', (2, 4, 5))
def test_b14_selects_gap_action_after_the_actual_first_reduction(frequency, gap):
    if frequency == '15m':
        state, start, width = opened(), 15, 15

        def bar(minute, broken=False, below=False):
            return observation(minute, minute - width, close='104',
                               low='105' if broken else '102', ema='106' if below else '101')
    else:
        state, start, width = _after_30m(), 120, 30

        def bar(minute, broken=False, below=False):
            return b(minute, broken=broken, ema='106' if below else '104')

    first = step(state, bar(start, True))
    assert first.exit.quantity == 1 and first.state.quantity == 4
    state = settle(first, start + 1)
    for n in range(gap):
        state = step(state, bar(start + width * (n + 1))).state
    at_second = start + width * (gap + 1)
    second_fact = bar(at_second, True)
    later = step(state, second_fact)
    assert later.state.quantity == 3
    assert later.state.previous_low_sequence.intervening_before_second == gap
    if gap <= 3:
        assert (later.exit.action, later.exit.quantity) == ('CLEAR', 3)
        return
    assert (later.exit.action, later.exit.quantity, later.exit.reasons) == ('REDUCE', 1, (holding.LONG_GAP,))
    duplicate = step(later.state, replace(second_fact, confirmed_at=second_fact.confirmed_at + TICK))
    assert duplicate.exit == later.exit and duplicate.status == 'EXIT_PENDING'
    after = settle(duplicate, at_second + 1)
    assert after.quantity == 2
    third = step(after, bar(at_second + width, True))
    assert third.exit is None
    standalone_ema = step(third.state, bar(at_second + 2 * width, below=True))
    assert (standalone_ema.exit.action, standalone_ema.exit.quantity) == ('CLEAR', 2)


def test_b14_no_paid_first_no_long_gap_reduce_and_stronger_same_bar_ema_kept():
    initial = _after_30m()
    first = step(initial, b(120, broken=True))
    state = first.state
    for minute in range(150, 241, 30):
        state = step(state, b(minute)).state
    unpaid = step(state, b(270, broken=True))
    assert unpaid.exit == first.exit
    paid = settle(first, 121)
    for minute in range(150, 241, 30):
        paid = step(paid, b(minute)).state
    ema = step(paid, b(270, broken=True, ema='106'))
    assert (ema.exit.action, ema.exit.quantity) == ('CLEAR', 3)
    assert 'ACTIVE_BASIS_EMA21' in ema.exit.reasons


def test_b14_missing_management_average_in_prefix_leaves_long_gap_unproved():
    first = step(opened(), observation(15, 0, close='104', low='105'))
    state = settle(first, 16)
    for minute in (30, 45, 60, 75):
        bar = observation(minute, minute - 15, close='106', low='105')
        state = step(state, replace(bar, ema21=None) if minute == 45 else bar).state
    second = step(state, observation(90, 75, close='104', low='105'))
    assert second.exit is None
    assert second.reasons == ('B14_FIRST_REDUCTION_OR_REMAINDER_UNPROVEN',)


def test_b14_sixty_handover_starts_new_counter_but_keeps_ema_exit():
    state = _after_30m()
    for minute in range(120, 271, 30):
        state = step(state, b(minute), active_bar_started_at=at(minute - 30) + TICK).state
    transfer = step(state, b(300), gain=True, active_bar_started_at=at(270))
    assert transfer.status == 'HANDOVER'
    assert transfer.state.period.active_frequency == '60m'
    assert transfer.state.sixty_sequence.observed_breaks == 0
    first = step(transfer.state, observation(360, 300, frequency='60m', close='105', low='106', ema='103'))
    assert first.state.sixty_sequence.observed_breaks == 1 and first.exit is None
    clear = step(first.state, observation(420, 360, frequency='60m', close='105', low='104', ema='106'))
    assert clear.exit.quantity == 4


def short_open():
    position = sample_position()
    state = replace(position.decision, fill_ids=frozenset({'archive-opening'}))
    opening = SimpleNamespace(action='OPEN', side='SHORT', contract=state.contract, quantity=state.quantity,
                              fill_at=position.opened_at, decision_id=state.exit_state.position_id,
                              fill_id='archive-opening')
    return holding.start_short(replace(position, decision=state), opening)


def short_fill(step, quantity=None, *, minute=None):
    exit = step.exit
    at = frame(minute).bar.bar_end if minute else exit.confirmed_at + timedelta(minutes=1)
    receipt = SimpleNamespace(action=exit.action, side='SHORT', contract=exit.contract, decision_id=exit.intent_id,
                              quantity=exit.quantity if quantity is None else quantity, fill_id=exit.intent_id + ':fill',
                              fill_at=at, bar_end=at)
    return holding.apply_short_fill(step.state, receipt)


def test_s1_second_after_pullback_reduces_two_only_after_first_fills():
    first = holding.advance_short(short_open(), frame(close='109', previous_high='108', ema='109.5'))
    assert first.exit.reasons == (holding.SHORT_FIRST,) and first.exit.quantity == 1
    assert first.state.position.decision.quantity == 4
    current = short_fill(first)
    assert current.position.decision.quantity == 3
    pull = holding.advance_short(current, frame(30, close='105', previous_high='109', ema='109.5'))
    again = holding.advance_short(pull.state, frame(45, close='109', previous_high='107', ema='109.5'))
    assert again.status == 'EXIT_INTENT' and again.exit.quantity == 2
    assert again.reasons == (holding.SHORT_SECOND,)
    still = holding.advance_short(again.state, frame(60, close='108', previous_high='108', ema='109.5'))
    assert still.exit == again.exit and still.state.position.decision.quantity == 3
    residual = short_fill(again)
    assert residual.position.decision.quantity == 1
    ema = holding.advance_short(residual, frame(60, close='109', previous_high='110', ema='108'))
    assert (ema.exit.action, ema.exit.quantity, ema.exit.reasons) == ('CLEAR', 1, (holding.SHORT_EMA,))
    assert short_fill(ema).position.decision.quantity == 0


def test_s1_unconfirmed_consecutive_break_blocks_handover_until_known_clear():
    first = holding.advance_short(short_open(), frame(close='109', previous_high='108', ema='109.5'))
    state = short_fill(first)
    again = holding.advance_short(state, frame(30, close='109.5', previous_high='109', ema='110'))
    assert again.reasons == ('S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED',) and again.exit is None
    quiet = holding.advance_short(again.state, frame(45, close='104', previous_high='110', ema='108'))
    assert quiet.status == 'WAIT_EVIDENCE' and quiet.state.safe_handover_run == 0
    assert quiet.reasons == ('S1_EARLIER_PREVIOUS_HIGH_ACTION_UNRESOLVED',)
    ema = holding.advance_short(quiet.state, frame(60, close='109', previous_high='110', ema='108'))
    assert (ema.exit.action, ema.exit.quantity, ema.exit.reasons) == ('CLEAR', 3, (holding.SHORT_EMA,))


def test_s1_partially_filled_second_reduction_is_replaced_at_actual_remaining_quantity():
    first = holding.advance_short(short_open(), frame(close='109', previous_high='108', ema='109.5'))
    pull = holding.advance_short(short_fill(first), frame(30, close='105', previous_high='109', ema='110'))
    second = holding.advance_short(pull.state, frame(45, close='109', previous_high='108', ema='110'))
    partial = short_fill(second, 1)
    assert partial.position.decision.quantity == 2
    ema = holding.advance_short(partial, frame(60, close='109', previous_high='110', ema='108'))
    assert (ema.exit.action, ema.exit.quantity) == ('CLEAR', 2)


def test_s1_stronger_same_bar_clear_supersedes_unfilled_reduce_once():
    first = holding.advance_short(short_open(), frame(close='109', previous_high='108', ema='109.5'))
    still_first = holding.advance_short(first.state, frame(30, close='109', previous_high='108', ema='109.5'))
    assert still_first.status == 'EXIT_PENDING' and still_first.exit == first.exit
    ema = holding.advance_short(still_first.state, frame(45, close='109.5', previous_high='108', ema='108'))
    assert (ema.exit.action, ema.exit.quantity) == ('CLEAR', 4)
    same_pending = holding.advance_short(ema.state, frame(60, close='111'))
    assert same_pending.exit == ema.exit
    assert same_pending.status == 'EXIT_PENDING'


def _gold(frame):
    bar = frame.bar
    return holding.GoldenCross(bar.contract, bar.frequency, bar.bar_end, bar.confirmed_at, bar.previous_bar_end,
                               -3.0, -2.0, -1.0, -2.0, 'archive-golden')


def test_s2_unreturned_box_observes_and_does_not_cancel_ema_clear():
    initial = short_open()
    opening = initial.position.opened_at
    box = holding.short.RangeReentry(CONTRACT, '15m', D(101), D(107), opening - timedelta(hours=2),
                                     opening - timedelta(hours=1), D(100), 'given-original-box')
    only_box = holding.advance_short(initial, replace(frame(close='100', previous_high='109', ema='110'),
                                                      range_reentry=box))
    assert only_box.status == 'OBSERVE' and only_box.reasons == (holding.SHORT_BOX_OBSERVE,)
    assert only_box.exit is None
    with_ema = holding.advance_short(only_box.state, replace(frame(30, close='100', previous_high='109', ema='99'),
                                                           range_reentry=box))
    assert with_ema.exit.reasons == (holding.SHORT_EMA,) and with_ema.exit.quantity == 4


def test_s2_three_inside_then_top_or_bottom_gold_have_independent_actions():
    initial = short_open()
    opening = initial.position.opened_at
    box = holding.short.RangeReentry(CONTRACT, '15m', D(101), D(107), opening - timedelta(hours=2),
                                     opening - timedelta(hours=1), D(100), 'given-original-box')
    state = initial
    for n in (15, 30, 45):
        observation = frame(n, close='104', previous_high='109', ema='110')
        current = observation.bar
        bottom = (holding.short.BottomDivergence(CONTRACT, '15m', current.bar_end, current.confirmed_at, 'reviewed-bottom')
                  if n == 45 else None)
        result = holding.advance_short(state, replace(observation, range_reentry=box, bottom_divergence=bottom),
                                       golden=_gold(observation) if n == 45 else None)
        if n < 45:
            assert result.exit is None
        state = result.state
    assert result.exit.reasons == (holding.SHORT_BOX_INSIDE,)
    assert result.exit.quantity == 1 and result.state.position.decision.quantity == 4
    assert state.box_returned_at == frame(15).bar.bar_end and state.box_inside_run == 3
    assert state.candidate_bottom is not None
    state = short_fill(result)
    inside = replace(frame(60, close='104', previous_high='109', ema='110'), range_reentry=box)
    assert holding.advance_short(state, inside).exit is None  # fourth close is not another order
    standalone_bottom = holding.advance_short(state, inside, golden=_gold(inside))
    assert standalone_bottom.exit.reasons == (holding.SHORT_BOTTOM,)
    assert (standalone_bottom.exit.action, standalone_bottom.exit.quantity) == ('REDUCE', 1)
    assert holding.advance_short(state, replace(inside, range_reentry=None), golden=_gold(inside)).exit is None
    top = replace(frame(60, close='108', previous_high='109', ema='110'), range_reentry=box)
    standalone_top = holding.advance_short(state, top)
    assert standalone_top.exit.reasons == (holding.SHORT_BOX_TOP,)
    assert (standalone_top.exit.action, standalone_top.exit.quantity) == ('CLEAR', 3)
    decision = holding.advance_short(state, top, golden=_gold(top))
    assert decision.exit.reasons == (holding.SHORT_BOX_TOP, holding.SHORT_BOTTOM)
    assert (decision.exit.action, decision.exit.quantity) == ('CLEAR', 3)
    assert decision.state.candidate_bottom is None
    assert decision.state.used_bottom_sources == {'reviewed-bottom'}
    with pytest.raises(ValueError, match='GOLDEN_CROSS_SOURCE'):
        holding.advance_short(state, top, golden=replace(_gold(top), contract='JM2609'))


def test_s2_two_same_bar_reductions_coalesce_and_pending_keeps_the_same_intent():
    state = short_open()
    opening = state.position.opened_at
    box = holding.short.RangeReentry(CONTRACT, '15m', D(101), D(107), opening - timedelta(hours=2),
                                     opening - timedelta(hours=1), D(100), 'given-original-box')
    for n in (15, 30, 45):
        tick = replace(frame(n, close='104', previous_high='109', ema='110'), range_reentry=box)
        if n == 30:
            bar = tick.bar
            tick = replace(tick, bottom_divergence=holding.short.BottomDivergence(
                CONTRACT, '15m', bar.bar_end, bar.confirmed_at, 'given-bottom'))
        reviewed = holding.advance_short(state, tick, golden=_gold(tick) if n == 45 else None)
        state = reviewed.state
    assert reviewed.exit.reasons == (holding.SHORT_BOX_INSIDE, holding.SHORT_BOTTOM)
    assert reviewed.exit.quantity == 1
    waiting = holding.advance_short(state, replace(frame(60, close='105', previous_high='109', ema='110'),
                                                   range_reentry=box))
    assert waiting.status == 'EXIT_PENDING' and waiting.exit == reviewed.exit
    top = holding.advance_short(waiting.state, replace(frame(75, close='108', previous_high='109', ema='110'),
                                                     range_reentry=box))
    assert top.exit.reasons == (holding.SHORT_BOX_TOP,) and top.exit.quantity == 4


def test_s2_earlier_unfilled_exit_keeps_new_trigger_for_reconciliation():
    state = short_open()
    opening = state.position.opened_at
    box = holding.short.RangeReentry(CONTRACT, '15m', D(101), D(107), opening - timedelta(hours=2),
                                     opening - timedelta(hours=1), D(100), 'given-original-box')
    first = holding.advance_short(state, replace(frame(close='104', previous_high='103', ema='110'), range_reentry=box))
    assert first.exit.reasons == (holding.SHORT_FIRST,)
    second = holding.advance_short(first.state, replace(frame(30, close='104', previous_high='105', ema='110'),
                                                         range_reentry=box))
    third = holding.advance_short(second.state, replace(frame(45, close='104', previous_high='105', ema='110'),
                                                         range_reentry=box))
    assert third.status == 'EXIT_PENDING' and third.exit == first.exit
    review, = third.state.unresolved_structure
    assert review.reasons == (holding.SHORT_BOX_INSIDE,) and review.bar_end == frame(45).bar.bar_end
    paid = short_fill(third, minute=46)
    later = holding.advance_short(paid, replace(frame(60, close='104', previous_high='105', ema='110'),
                                                range_reentry=box))
    assert later.status == 'WAIT_EVIDENCE' and later.exit is None
    assert later.state.unresolved_structure == (review,)
    assert later.state.position.decision.quantity == 3


def test_s2_new_bottom_does_not_displace_prior_bottom_that_matches_current_gold():
    initial = short_open()
    opening = initial.position.opened_at
    box = holding.short.RangeReentry(CONTRACT, '15m', D(101), D(107), opening - timedelta(hours=2),
                                     opening - timedelta(hours=1), D(100), 'given-original-box')
    state = initial
    for n, identity in ((15, 'older-confirmed-bottom'), (30, 'newer-confirmed-bottom')):
        tick = replace(frame(n, close='104', previous_high='109', ema='110'), range_reentry=box)
        bar = tick.bar
        tick = replace(tick, bottom_divergence=holding.short.BottomDivergence(CONTRACT, '15m', bar.bar_end,
                                                                              bar.confirmed_at, identity))
        reviewed = holding.advance_short(state, tick, golden=_gold(tick) if n == 30 else None)
        state = reviewed.state
    assert reviewed.exit.reasons == (holding.SHORT_BOTTOM,)
    assert 'older-confirmed-bottom' in reviewed.exit.evidence_ids
    assert 'newer-confirmed-bottom' not in reviewed.exit.evidence_ids
    assert state.candidate_bottom.source_identity == 'newer-confirmed-bottom'
    assert state.used_bottom_sources == {'older-confirmed-bottom'}


def test_short_six_scoped_closes_do_not_transfer_without_independent_approval():
    state = short_open()
    for i in (15, 30, 45, 60, 75, 90):
        result = holding.advance_short(state, frame(i, close='105', previous_high='108', ema='110'))
        assert result.exit is None
        state = result.state
    assert state.safe_handover_run == 6
    assert state.position.decision.period.active_frequency == '15m'
    at = state.position.decision.as_of
    prior = at - timedelta(minutes=30)
    upper = HoldingObservation('jm', CONTRACT, '30m', prior, prior + TICK, True)
    with pytest.raises(ValueError, match='SHORT_HANDOVER_EVIDENCE'):
        holding.record_short_handover(state, at=at, target=upper, gross_floating=D(100), mark_at=at, approval=None)
    approved = HandoverApproval('given-owner-handover', state.basis[0], 'jm', CONTRACT, '15m', '30m', prior, at)
    changed, result = holding.record_short_handover(
        state, at=at, target=upper, gross_floating=D(100), mark_at=at, approval=approved)
    assert result.status == 'HANDOVER' and changed.basis[2] == '30m'
    assert changed.safe_handover_run == 0 and changed.first_high_intent is None
    assert changed.position.decision.quantity == 4
