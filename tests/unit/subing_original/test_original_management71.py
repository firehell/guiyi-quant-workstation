from dataclasses import replace

import pytest

from scripts.research import subing_adaptive_walk51 as walk
from scripts.research import subing_original_holding30 as legacy
from scripts.research import subing_original_management71 as current
from tests.unit.subing_original.test_adaptive_management47 import (
    AFTERNOON, CONTRACT, DAY, D, ONE, START, TICK, _bar, _fill, _minute, _session,
)

EntryIntent = current.physical.EntryIntent


def _open(side='LONG', *, qty=4, start=START, width=180*ONE):
    window = _session(DAY,start,start+width)
    engine = current.ManagementReplay('jm',CONTRACT,(window,),require_p9_handover=True)
    anchor = start+15*ONE
    engine.queue(EntryIntent('entry','jm',CONTRACT,side,anchor+TICK,'15m',anchor,DAY))
    engine.receive(replace(_fill(anchor+ONE,quantity=qty),side=side))
    return engine,anchor


def test_short_second_has_no_unconfirmed_candidate_and_p14_is_retained():
    engine,start = _open('SHORT')
    prev = _bar(start,'100',high='101')
    first = _bar(start+15*ONE,'102',high='103')
    signal = engine.completed(prev,first)
    assert signal['exit'].reasons == ('S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH',)
    engine.receive(_fill(first.end+ONE,quantity=1,decision=signal['exit'].intent_id,kind='REDUCE'))
    second = _bar(start+30*ONE,'104')
    result = engine.completed(first,second)
    assert result['exit'] is None and engine.state.quantity==3
    assert 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED' in result['reasons']

    timed,_ = _open(start=AFTERNOON,width=90*ONE)
    close = AFTERNOON+90*ONE
    minute = _minute(close-10*ONE,AFTERNOON,close,'100')
    pending = timed.minute_mark(minute)
    assert pending.quantity==4 and pending.confirmed_at==minute.received_at+TICK
    assert pending.reasons==('P14_CURRENT_15M_OR_30M_LOSS_AT_1450',)


def test_confirmed_death_cross_and_strict_ema_keep_pending_and_actual_quantity():
    engine,start = _open()
    prior = replace(_bar(start,'110',ema='100',high='112'),dif=D(2),dea=D(1))
    current_bar = _bar(start+15*ONE,'109',ema='100',high='112')
    reduce = engine.completed(prior,current_bar)['exit']
    assert reduce.reasons == (current.rules.longs.DEATH_REDUCE,)
    assert reduce.quantity==1 and engine.state.quantity==4
    crossed = _bar(start+30*ONE,'100',ema='100.000001')
    action = engine.completed(current_bar,crossed)['exit']
    assert current.rules.B19 in action.reasons and action.quantity==4
    assert engine.state.quantity==4 and engine.pending==action


def test_unreviewed_one_guarded_root_stays_unproven_even_if_entire_bar_is_above_ema():
    engine,start = _open()
    prev = _bar(start,'108',ema='100',low='106')
    first = _bar(start+15*ONE,'105',ema='100',low='104')
    action = engine.completed(prev,first)['exit']
    engine.receive(replace(_fill(first.end+ONE,quantity=1,decision=action.intent_id,kind='REDUCE'),side='LONG'))
    guard = _bar(start+30*ONE,'107',ema='100',low='105')
    engine.completed(first,guard)
    second = _bar(start+45*ONE,'104',ema='100',low='103')
    result = engine.completed(guard,second)
    assert result['exit'] is None and engine.state.quantity==3
    assert current.later_long.B16_UNPROVEN in result['reasons']


def test_p9_remains_on_the_existing_basis_until_verified_profitable_recheck():
    engine,start = _open()
    previous = _bar(start,'106',ema='100',low='100')
    upper_at = START+90*ONE
    upper = current.physical.HoldingObservation('jm',CONTRACT,'30m',upper_at,upper_at+TICK,True)
    for offset in range(1,7):
        observed = _bar(start+offset*15*ONE,'106',ema='100',low='100')
        result = engine.completed(previous,observed,gross_floating=D('-10'),upper=upper if offset==6 else None)
        previous = observed
    assert result['reasons']==('P9_HANDOVER_NONPOSITIVE_FLOATING',)
    assert result['handover'] is None and engine.state.period.active_frequency=='15m'
    next_bar = _bar(observed.end+15*ONE,'106',ema='100',low='100')
    result = engine.completed(observed,next_bar,gross_floating=D(10),upper=upper)
    assert result['handover'].active_frequency=='30m'
    assert result['handover'].active_since==next_bar.known_at


@pytest.fixture(scope='module')
def sealed_training():
    return legacy.longs._prepared()


def _given(data, fold, origin, stop, *, allow=False):
    old = legacy.GivenLong(data,origin,'given71',b16=allow).drive(through=stop)
    ex, market = walk.prepare(fold)
    key = 'JM2605'
    manager = current.ManagementReplay('jm',key,tuple(s for book in ex.calendar if book.contract==key
                                                      for s in book.sessions),
                                       require_p9_handover=True,allow_reviewed_b16=allow)
    opening = old.account.fills[0]
    manager.queue(EntryIntent(opening.decision_id,'jm',key,'LONG',origin+TICK,'15m',origin,opening.trading_day))
    marked = {}
    receipts = {x.fill_at:x for x in old.account.fills}
    for minute in ex.minutes:
        raw = minute.execution.bar
        t = raw.bar_end
        if not (minute.active_rank1 and raw.physical_contract==key and opening.fill_at<=t<=stop):
            continue
        if t in receipts:
            fill = receipts[t]
            if fill.action!='OPEN':
                assert manager.pending is not None and manager.pending.action==fill.action
                assert manager.pending.remaining==fill.quantity and manager.pending.confirmed_at<t
                fill = replace(fill,decision_id=manager.pending.intent_id)
            assert raw.low<=fill.price<=raw.high
            before = manager.state.quantity
            manager.receive(fill)
            assert manager.state.quantity == (fill.quantity if fill.action=='OPEN' else before-fill.quantity)
        if manager.expects(t,raw.trading_day):
            previous, now = market[key].pair('15m',t)
            assert now.close == raw.close
            marked[t] = manager.completed(previous,now)
    return manager, marked


def test_frozen_b15_and_given_b16_b20_use_real_minute_receipts(sealed_training):
    b15 = legacy.prior.prior
    manager, marks = _given(sealed_training,9,b15.B15_START,b15.B15_TRIGGER+ONE)
    assert legacy.rule.old.B15_CLEAR in marks[b15.B15_TRIGGER]['exit'].reasons
    assert manager.state.quantity==0

    origin = current.B16_OPEN_FILL-ONE
    manager, marks = _given(sealed_training,8,origin,current.B16_AT,allow=False)
    assert marks[current.B16_AT]['exit'] is None and manager.state.quantity==3

    manager, marks = _given(sealed_training,8,origin,legacy.B20_TRIGGER+ONE,allow=True)
    assert marks[current.B16_AT]['exit'].reasons==(current.later_long.B16,)
    assert marks[legacy.B20_TRIGGER]['exit'].reasons==(legacy.rule.B20_CLEAR,)
    assert manager.state.quantity==0
