from copy import copy
from dataclasses import replace

import pytest

from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from guiyi_quant.subing_original_risk27 import ManagementHandover
from scripts.research import subing_original_short91 as candidate
from tests.unit.subing_original.test_adaptive_management47 import (
    CONTRACT, DAY, D, ONE, START, TICK, _bar, _fill, _minute, _session,
)


def at(minute):
    return START+minute*ONE


def setup(arm, frequency='30m', *, earlier_receipts=()):
    manager = candidate.ManagementReplay('jm',CONTRACT,(_session(DAY,START,at(720)),),arm)
    manager.state = replace(manager.state,fill_ids=frozenset(earlier_receipts))
    manager.queue(EntryIntent('entry','jm',CONTRACT,'SHORT',at(15)+TICK,'15m',at(15),DAY))
    manager.receive(_fill(at(16),price='107'))
    previous = _bar(at(15),'100',high='101')
    first = _bar(at(30),'102',high='103')
    old_order = manager.completed(previous,first)['exit']
    manager.receive(_fill(at(31),quantity=1,kind='REDUCE',decision=old_order.intent_id))
    steps = [('15m',range(45,121,15),'30m',at(90))]
    if frequency=='60m':
        steps.append(('30m',range(150,301,30),'60m',at(240)))
    previous = first
    for old, sequence, upper_frequency, stamp in steps:
        if old=='30m':
            previous = _bar(at(120),'100',high='103',frequency=old)
        upper = HoldingObservation('jm',CONTRACT,upper_frequency,stamp,stamp+TICK,True)
        for number in sequence:
            current = _bar(at(number),'100',high='103',frequency=old)
            decision = manager.completed(previous,current,gross_floating=D(1260),
                                         upper=upper if upper.confirmed_at<current.end else None)
            previous = current
        period = decision['handover']
        assert period.active_frequency == upper_frequency
        manager.short_handover = ManagementHandover(HandoverApproval(period.handover_evidence_id,'entry','jm',CONTRACT,
                    old,upper_frequency,stamp,period.active_since),upper)
    return manager, _bar(previous.end,'100',high='103',frequency=frequency)


def complete(manager, previous, current, *, gross=D(540)):
    manager.short_minute = _minute(current.end,START,at(720),str(current.close))
    return manager.completed(previous,current,gross_floating=gross)


@pytest.mark.parametrize('arm,reason,lots', [('zero',candidate.ZERO,0),('one',candidate.REDUCE,1)])
@pytest.mark.parametrize('frequency', ['30m','60m'])
def test_only_shared_new_basis_first_high_fires_and_restarts(arm, reason, lots, frequency):
    manager,previous = setup(arm,frequency,earlier_receipts=('previous-round-opening','previous-round-clear'))
    resumed = copy(manager)
    minute = 150 if frequency=='30m' else 360
    current = _bar(at(minute),'104',high='105',frequency=frequency)
    step = complete(manager,previous,current)
    assert step == complete(resumed,previous,current)
    assert manager.short_review == resumed.short_review
    assert step['reasons']==(reason,) and manager.short_review['requested']==lots
    assert manager.short_review['prior_s1']['receipts'] == (('fill-'+at(31).isoformat(),at(31),1),)
    assert manager.state.quantity==3 and manager.cursor.first_high_seen
    assert not manager.cursor.unresolved_high_protection and not manager.cursor.first_high_fills
    if order := step['exit']:
        assert manager.pending==order and order.quantity==1
        manager.receive(_fill(at(minute+1),quantity=1,kind='REDUCE',decision=order.intent_id))
        assert manager.state.quantity==2 and not manager.cursor.first_high_fills
    else:
        assert manager.pending is None and manager.short_review['order'] is None
    later = _bar(at(minute+int(frequency[:-1])),'106',high='107',frequency=frequency)
    following = complete(manager,current,later)
    assert not following['exit'] and manager.short_review is None
    assert manager.cursor.second_high_seen and not manager.cursor.first_high_fills
    assert not any(reason.startswith(('S3_', 'S5_')) for reason in following['reasons'])


def test_a20_b19_missing_p9_and_unrelated_fill_remain_unmodified():
    for conflict in ('GOLDEN','B19','P9','OTHER_FILL'):
        manager,previous = setup('one')
        current = _bar(at(150),'104',high='105',frequency='30m')
        if conflict=='GOLDEN':
            current = replace(current,dif=D(3))
        elif conflict=='B19':
            current = replace(current,ema=D(103))
        elif conflict=='P9':
            manager.short_handover = None
        else:
            unrelated = replace(manager.state,fill_ids=manager.state.fill_ids | {'wrong-basis-receipt'})
            manager.state = unrelated
            manager.cursor = replace(manager.cursor,position=replace(manager.cursor.position,decision=unrelated))
        step = complete(manager,previous,current)
        assert manager.short_review is None and candidate.REDUCE not in step['reasons']
        if conflict=='B19':
            assert step['exit'].action=='CLEAR' and step['exit'].quantity==3
        else:
            assert manager.cursor.first_high_seen and candidate.FIRST_WAIT in step['reasons']


def test_same_clock_t6_keeps_first_clock_and_has_no_candidate_order():
    manager,previous = setup('one','60m')
    for minute in (360,420,480,540,600):
        current = _bar(at(minute),'100',high='105',frequency='60m')
        assert complete(manager,previous,current,gross=D(1260))['exit'] is None
        previous = current
    current = _bar(at(660),'108',high='109',frequency='60m')
    result = complete(manager,previous,current,gross=D(-180))
    assert result['exit'] is None and manager.cursor.first_high_seen and manager.short_review is None
    timed = manager.minute_mark(manager.short_minute)
    assert timed is not None and timed.quantity==3 and timed.reasons==(candidate.physical.timing.HANDOVER_REASON,)
    assert manager.state.quantity==3
