from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from guiyi_quant import subing_original_holding27 as rule
from guiyi_quant.subing_original.holding import HoldingObservation
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_holding27 as study
from tests.unit.subing_original.test_holding22 import _gold
from tests.unit.subing_original.test_subing_original_short_holding import AT, CONTRACT, DAY, TICK, frame, sample_position


def _open(frequency, offset=0):
    position = sample_position()
    decision = position.decision
    at = AT + timedelta(minutes=offset) + TICK
    held = replace(decision.exit_state, basis_frequency=frequency, basis_since=at)
    period = replace(decision.period, entry_frequency=frequency, active_frequency=frequency, active_since=at)
    decision = replace(decision, as_of=at, period=period, exit_state=held, fill_ids=frozenset({'opening'}))
    receipt = SimpleNamespace(action='OPEN', side='SHORT', fill_at=at, contract=CONTRACT, quantity=4,
                              decision_id=held.position_id, fill_id='opening')
    return rule.start_short(replace(position, decision=decision, opened_at=at), receipt)


def _frame(frequency, at, previous, *, close='105', high='109', ema='110'):
    observed = frame(at, close=close, previous_high=high, ema=ema)
    previous_end = AT + timedelta(minutes=previous)
    return replace(observed, bar=replace(observed.bar, frequency=frequency, previous_bar_end=previous_end),
                   previous_confirmed_at=previous_end + TICK)


def _paid(step, quantity=None, *, minute=1):
    exit = step.exit
    at = exit.confirmed_at - TICK + timedelta(minutes=minute)
    qty = exit.quantity if quantity is None else quantity
    receipt = SimpleNamespace(action=exit.action, side='SHORT', fill_at=at, bar_end=at, contract=CONTRACT,
                              quantity=qty, decision_id=exit.intent_id, fill_id=f'{exit.intent_id}:{minute}:{qty}')
    return rule.apply_short_fill(step.state, receipt)


@pytest.mark.parametrize('frequency', ('30m', '60m'))
def test_s3_applies_only_to_scope_with_paid_first_and_consecutive_above(frequency):
    width = int(frequency[:-1])
    first = rule.advance_short(_open(frequency), _frame(frequency, width, 0, close='105', high='104'))
    assert first.exit.quantity == 1
    second = _frame(frequency, width * 2, width, close='107', high='106')
    pending = rule.advance_short(first.state, second)
    assert pending.exit == first.exit and pending.state.position.decision.quantity == 4
    result = rule.advance_short(_paid(first), second)
    if frequency == '30m':
        assert result.exit is None and result.state.unresolved_high_protection
        return
    assert result.exit.reasons == (rule.S3,) and result.exit.quantity == 1
    assert result.state.position.decision.quantity == 3
    left = _paid(result)
    assert left.position.decision.quantity == 2 and not left.unresolved_high_protection
    outside = rule.advance_short(left, _frame(frequency, width * 3, width * 2, close='108', high='107'))
    assert outside.exit is None and outside.state.unresolved_high_protection


def test_s4_requires_rebound_and_actual_second_fill_and_keeps_ema_priority():
    first = rule.advance_short(_open('30m'), _frame('30m', 30, 0, close='105', high='104'))
    pull = rule.advance_short(_paid(first), _frame('30m', 60, 30, close='103', high='106'))
    second = rule.advance_short(pull.state, _frame('30m', 90, 60, close='107', high='106'))
    assert second.exit.quantity == 2
    third = _frame('30m', 120, 90, close='108', high='107')
    partial = _paid(second, 1)
    waiting = rule.advance_short(partial, third)
    assert waiting.exit.remaining == 1 and waiting.exit.action == 'REDUCE'
    assert waiting.state.third_observed and waiting.state.position.decision.quantity == 2
    paid_late = _paid(waiting, 1, minute=31)
    later = rule.advance_short(paid_late, _frame('30m', 150, 120, close='108', high='107'))
    assert later.exit is None and later.state.position.decision.quantity == 1
    known = _paid(second)
    final = rule.advance_short(known, third)
    assert final.exit.reasons == (rule.S4,) and final.exit.quantity == 1
    assert _paid(final).position.decision.quantity == 0
    ema = rule.advance_short(known, replace(third, bar=replace(third.bar, ema21=D(107))))
    assert ema.exit.reasons == (rule.old.SHORT_EMA,) and ema.exit.quantity == 1


def test_t5_skips_straddling_larger_bar_and_only_consumes_scheduled_whole_upper():
    state = _open('15m', 15)
    for end in range(30, 106, 15):
        current = _frame('15m', end, end - 15)
        state = rule.advance_short(state, current).state
    upper_end = AT + timedelta(minutes=90)
    target = HoldingObservation('jm', CONTRACT, '30m', upper_end, upper_end + TICK, True)
    sixth = current.bar
    session = SessionProof(DAY, AT, AT + timedelta(minutes=180), AT - TICK, 'session-proof')
    assert state.safe_handover_run == 6
    transferred, approval, result = rule.record_short_handover(
        state, at=sixth.confirmed_at, target=target, gross_floating=D(100), mark_at=sixth.bar_end, sessions=(session,))
    assert approval.evidence_id == result.period.handover_evidence_id
    assert transferred.basis[2] == '30m' and transferred.safe_handover_run == 0
    crossing = rule.advance_short(transferred, _frame('30m', 120, 90, close='111', high='109'))
    assert crossing.status == 'OBSERVE' and crossing.state.first_upper is not None
    with pytest.raises(ValueError, match='HOLDING27_FIRST_FULL_UPPER_UNPROVEN'):
        rule.advance_short(crossing.state, _frame('30m', 180, 150))
    with pytest.raises(ValueError, match='HOLDING27_FIRST_FULL_UPPER_UNPROVEN'):
        rule.advance_short(crossing.state, _frame('30m', 150, 90))
    eligible = rule.advance_short(crossing.state, _frame('30m', 150, 120))
    assert eligible.exit is None and eligible.state.first_upper is None and eligible.state.safe_handover_run == 1


def test_confirmed_a20_and_stronger_ema_use_single_same_close_obligation():
    active = _open('30m')
    observed = _frame('30m', 30, 0, close='105', high='109')
    cross = _gold(observed)
    reduced = rule.advance_short(active, observed, adverse_macd=cross)
    assert reduced.exit.reasons == (rule.A20,) and reduced.exit.quantity == 1
    ema = rule.advance_short(active, replace(observed, bar=replace(observed.bar, ema21=D(104))), adverse_macd=cross)
    assert ema.exit.reasons == (rule.old.SHORT_EMA,) and ema.exit.quantity == 4
    above = replace(observed, bar=replace(observed.bar, previous_high=D(104)))
    combined = rule.advance_short(active, above, adverse_macd=cross)
    assert combined.reasons == (rule.old.SHORT_FIRST, 'A20_KEEP_EXISTING_EXIT')
    assert combined.exit.reasons == (rule.old.SHORT_FIRST,) and combined.exit.quantity == 1


def test_real_opened_short_s3_s4_t5_and_preserved_jan15_unresolved_branch():
    report = study.replay()
    assert report['autonomous_entries'] == 0 and report['independent_score'] is None
    assert len(report['cases']) == 8
    assert all(case['given_short'] for case in report['cases'])
    lanes = [case['p9_s3_s4_t5_a20'] for case in report['cases']]
    assert all(lane['status'] == 'FLAT_AFTER_EXECUTION' and lane['restart_checks']['opening_pending'] for lane in lanes)
    s3, s4 = (
        next(lane for lane in lanes if any(rule.S3 in row['reasons'] for row in lane['management'])),
        next(lane for lane in lanes if any(rule.S4 in row['reasons'] for row in lane['management'])),
    )
    assert [(f['action'], f['quantity']) for f in s3['fills']] == [('OPEN', 4), ('REDUCE', 1), ('REDUCE', 1),
                                                                  ('REDUCE', 1), ('CLEAR', 1)]
    assert [(f['action'], f['quantity']) for f in s4['fills']] == [('OPEN', 4), ('REDUCE', 1), ('REDUCE', 2), ('CLEAR', 1)]
    assert sum(case['post_hoc_origin'] for case in report['cases']) == 1
    transfers = [transfer for lane in lanes for transfer in lane['transfers']]
    assert {transfer['frequency'] for transfer in transfers} == {'30m', '60m'}
    assert all(transfer['observed'] == transfer['expected']['end'] for transfer in transfers)
    jan15 = next(case['p9_s3_s4_t5_a20'] for case in report['cases']
                 if datetime.fromisoformat(case['entry_at']) == datetime.fromisoformat('2026-01-15T11:30:00+08:00'))
    assert any('S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED' in row['reasons']
               for row in jan15['management'])
    assert [f['quantity'] for f in jan15['fills']] == [4, 1, 3]
