from copy import copy
from dataclasses import replace

import pytest

from scripts.research import subing_original_management84 as active
from tests.unit.subing_original.test_adaptive_management47 import (
    CONTRACT, DAY, D, ONE, START, TICK, _bar, _fill, _minute, _session,
)

ENTRY = active.original.physical.EntryIntent


def setup(*, split=False, transfer=True):
    engine = active.ManagementReplay('jm',CONTRACT,(_session(DAY,START,START+360*ONE),),
                                     require_p9_handover=True)
    anchor = START+15*ONE
    engine.queue(ENTRY('entry','jm',CONTRACT,'SHORT',anchor+TICK,'15m',anchor,DAY))
    engine.receive(_fill(anchor+ONE))
    prior = _bar(anchor,'100',high='101')
    first = _bar(START+30*ONE,'102',high='103')
    action = engine.completed(prior,first)['exit']
    assert engine.state.quantity==4 and action.quantity==1
    engine.receive(_fill(first.end+ONE,quantity=1,decision=action.intent_id,kind='REDUCE'))
    fall = _bar(START+45*ONE,'100',high='101')
    engine.completed(first,fall)
    second = _bar(START+60*ONE,'104',high='105')
    action = engine.completed(fall,second)['exit']
    assert engine.state.quantity==3 and action.quantity==2
    if split:
        fill = _fill(second.end+ONE,quantity=1,decision=action.intent_id,kind='REDUCE')
        engine.receive(fill)
        assert engine.pending.remaining==1 and engine._s1_second.quantity==1
        with pytest.raises(ValueError,match='DUPLICATE_RECEIPT'):
            engine.receive(fill)
        engine.receive(_fill(second.end+2*ONE,quantity=1,decision=action.intent_id,kind='REDUCE'))
    else:
        engine.receive(_fill(second.end+ONE,quantity=2,decision=action.intent_id,kind='REDUCE'))
    assert engine.state.quantity==1 and engine.pending is None and engine._s1_second.quantity==2
    if not transfer:
        return engine,second
    prior = second
    upper_end = START+120*ONE
    upper = active.original.physical.HoldingObservation('jm',CONTRACT,'30m',upper_end,upper_end+TICK,True)
    for m in (75,90,105,120,135,150):
        current = _bar(START+m*ONE,'100',high='103')
        decision = engine.completed(prior,current,gross_floating=D('300'),upper=upper if m==150 else None)
        prior = current
    assert decision['handover'].active_frequency=='30m'
    assert engine.cursor.first_high_seen is False and engine.cursor.first_high_fills==()
    previous = _bar(START+150*ONE,'100',high='103',frequency='30m')
    return engine,previous


def test_partial_receipts_restore_transferred_last_lot_and_remove_false_cursor_wait():
    engine, previous = setup(split=True)
    rebuilt, rebuilt_prev = setup(split=True)
    assert rebuilt.cursor==engine.cursor and rebuilt._s1_second==engine._s1_second
    resumed = copy(engine)
    current = _bar(START+180*ONE,'104',high='105',frequency='30m')
    result = engine.completed(previous,current)
    assert result==rebuilt.completed(rebuilt_prev,current)
    assert result==resumed.completed(previous,current)
    assert resumed.cursor==engine.cursor
    assert result['status']=='HOLD' and result['reasons']==(active.HOLD,) and result['exit'] is None
    assert engine.state.quantity==1 and engine.pending is None
    assert engine.cursor.first_high_seen and not engine.cursor.second_high_seen
    assert engine.cursor.unresolved_high_protection is False and engine.cursor.safe_handover_run==0
    guard = _bar(START+210*ONE,'102',high='105',frequency='30m')
    assert engine.completed(current,guard)['status']=='HOLD'
    assert engine.cursor.safe_handover_run==1


def test_absent_receipt_and_no_transfer_do_not_relabel_original_decisions():
    engine,previous = setup()
    missing = copy(engine)
    missing._s1_second = None
    candidate = _bar(START+180*ONE,'104',high='105',frequency='30m')
    result = missing.completed(previous,candidate)
    assert result['status']=='WAIT_EVIDENCE' and result['exit'] is None
    assert active.HOLD not in result['reasons']
    old, prev15 = setup(transfer=False)
    candidate = _bar(START+75*ONE,'106',high='108')
    result15 = old.completed(prev15,candidate)
    assert active.HOLD not in result15['reasons']


def test_strict_ema_existing_exit_and_timed_clear_are_preserved():
    engine,previous = setup()
    at = START+180*ONE
    crossed = _bar(at,'111',high='112',frequency='30m')
    pending = engine.completed(previous,crossed)['exit']
    assert pending.quantity==1 and active.original.rules.B19 in pending.reasons
    assert engine.state.quantity==1 and engine.pending==pending
    next_bar = _bar(START+210*ONE,'102',high='104',frequency='30m')
    existing = engine.completed(crossed,next_bar)
    assert existing['status']=='EXIT_PENDING' and existing['exit']==pending

    engine,previous = setup()
    equals = _bar(at,'110',high='111',frequency='30m')
    step = engine.completed(previous,equals)
    assert step['status']=='HOLD' and step['reasons']==(active.HOLD,)
    day_close = START+360*ONE
    minute = _minute(day_close-10*ONE,START,day_close,'108')
    timed = engine.minute_mark(minute)
    assert timed is not None and timed.quantity==1 and 'P14_CURRENT_15M_OR_30M_LOSS_AT_1450' in timed.reasons


def test_holding_last_lot_preserves_unproven_reverse_distance_and_a20():
    engine,previous = setup()
    current = _bar(START+180*ONE,'104',high='105',frequency='30m')
    result = engine.completed(replace(previous,dif=D(-4),dea=D(-3)),
                              replace(current,dif=D(-1),dea=D(-2)))
    assert result['status']=='HOLD' and result['exit'] is None
    assert result['reasons']==(active.HOLD,'OWNER_REVIEW12_ADVERSE_CROSS_DISTANCE_UNCONFIRMED',
                               'A20_LAST_LOT_WAIT_MANAGING_EMA')
