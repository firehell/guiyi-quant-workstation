from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.account import Fill
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_adaptive_exit49 as candidate


AT = datetime.fromisoformat
START = AT('2024-01-02T01:00:00+00:00')
TICK = timedelta(microseconds=1)
MINUTE = timedelta(minutes=1)
CONTRACT = 'JM2405'


def _receipt(order, at, *, action, quantity):
    return Fill('filled:'+at.isoformat(), order, CONTRACT, 'SHORT', action, quantity, D(104), D(0),
                'open' if action == 'OPEN' else 'close_today', D(0), at, at, at.date(),
                'physical-minute', 'execution-facts', 'fee-schedule')


def _open(freq):
    session = SessionProof(START.date(), START, START+360*MINUTE, START-TICK, 'session')
    manager = candidate.ManagementReplay('jm', CONTRACT, (session,))
    elapsed = int(freq[:-1])*MINUTE
    at = START+elapsed
    manager.queue(EntryIntent('short', 'jm', CONTRACT, 'SHORT', at+TICK, freq, at, at.date()))
    manager.receive(_receipt('short', at+MINUTE, action='OPEN', quantity=4))
    return manager, elapsed


def _bar(at, freq, close, high, *, ema=110):
    return candidate.original.CompletedBar('jm', CONTRACT, freq, at.date(), at, at+TICK,
                                            D(close), D(90), D(high), D(ema), D(1), D(2), 'completed-root')


def _to_second(freq='15m', *, strict_clear=False):
    manager, elapsed = _open(freq)
    signal = _bar(START+elapsed, freq, 100, 101)
    first = _bar(signal.end+elapsed, freq, 102, 103)
    first_exit = manager.completed(signal, first)['exit']
    manager.receive(_receipt(first_exit.intent_id, first.end+MINUTE, action='REDUCE', quantity=1))
    second = _bar(first.end+elapsed, freq, 111 if strict_clear else 104, 112 if strict_clear else 105)
    return manager, elapsed, second, manager.completed(first, second)


def test_15m_hypothesis_needs_second_actual_fill_and_clears_two():
    manager, elapsed, second, result = _to_second()
    assert result['exit'].reasons == (candidate.SECOND,)
    assert manager.state.quantity == 3 and manager.pending.remaining == 1
    manager.receive(_receipt(result['exit'].intent_id, second.end+MINUTE, action='REDUCE', quantity=1))
    third = _bar(second.end+elapsed, '15m', 106, 107)
    action = manager.completed(second, third)['exit']
    assert action.action == 'CLEAR' and action.quantity == 2 and action.reasons == (candidate.THIRD,)
    assert manager.state.quantity == 2
    manager.receive(_receipt(action.intent_id, third.end+MINUTE, action='CLEAR', quantity=2))
    assert manager.state.quantity == 0


def test_three_breaks_before_fill_do_not_renumber_fourth_as_third():
    manager, elapsed, second, pending = _to_second()
    third = _bar(second.end+elapsed, '15m', 106, 107)
    outcome = manager.completed(second, third)
    assert candidate.THIRD_PENDING in outcome['reasons']
    assert manager.pending == pending['exit'] and manager.state.quantity == 3
    manager.receive(_receipt(pending['exit'].intent_id, third.end+MINUTE, action='REDUCE', quantity=1))
    fourth = _bar(third.end+elapsed, '15m', 108, 109)
    assert manager.completed(third, fourth)['exit'] is None


def test_strict_ema_full_clear_still_has_precedence():
    manager, _, _, result = _to_second(strict_clear=True)
    assert result['exit'].action == 'CLEAR' and result['exit'].quantity == 3
    assert candidate.original.rules.B19 in result['exit'].reasons
    assert manager.state.quantity == 3


@pytest.mark.parametrize(('frequency', 'second_rule', 'third_rule'),
                         [('30m', candidate.short.S5_SECOND, candidate.short.S5_THIRD),
                          ('60m', candidate.short.short27.S3, candidate.THIRD)])
def test_preserves_proven_30m_and_60m_actions(frequency, second_rule, third_rule):
    manager, elapsed, second, result = _to_second(frequency)
    assert result['exit'].reasons == (second_rule,)
    manager.receive(_receipt(result['exit'].intent_id, second.end+MINUTE, action='REDUCE', quantity=1))
    third = _bar(second.end+elapsed, frequency, 106, 107)
    final = manager.completed(second, third)['exit']
    assert final.reasons == (third_rule,) and final.quantity == 2


def test_archived_waits_distinguish_repeat_from_completed_handover_and_action_gap():
    report = candidate.report()
    earlier, later = (report['windows'][x] for x in ('2023', '2024q1'))
    assert report['original_rule_changed'] is False and report['independent_score'] is None
    assert (earlier['wait_count'], earlier['continuous_wait_rows'], earlier['observed_handover_checks'],
            earlier['distinct_price_or_action_roots']) == (86, 65, 7, 14)
    assert earlier['by_reason']['T5_TRANSFERRED'] == 5
    assert (earlier['rounds_with_wait'], earlier['affected_rounds']) == (11, 7)
    assert (later['wait_count'], later['continuous_wait_rows'], later['observed_handover_checks'],
            later['distinct_price_or_action_roots']) == (22, 20, 1, 1)
    assert later['by_reason']['T5_NEXT_COMPLETE_UPPER_SESSION_UNPROVEN'] == 1
    assert D(later['affected_rounds_net']) == D('12605.997')
    round_, = later['episodes']
    assert D(round_['remaining_mark_to_exit_gross']) == 270
    assert D(round_['later_exit_fees']) == D('31.05')
