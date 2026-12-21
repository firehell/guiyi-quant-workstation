from dataclasses import replace
from datetime import timedelta

import pytest

from scripts.research import subing_adaptive_long54 as study
from test_adaptive_management47 import _fill, _bar, _session, START, DAY, CONTRACT, ONE, TICK


def test_compare_keeps_timing_size_cost_and_handover_and_classifies_status():
    initial = dict(fills=[dict(fill_id='a', decision_id='old', quantity=1, gross='3', fee='1', fill_at='09:31')],
                   attempts=[], management=[dict(at='09:30', contract=CONTRACT, frequency='15m', handover=None,
                                                 quantity=1, status='HOLD',reasons=[])],order_events=[],daily=[],
                   gross='3',fees='1',minute_drawdown='0',settled_net='2',ending_lots=1,pending_orders=0)
    after = dict(initial, fills=[dict(initial['fills'][0],fill_id='b',decision_id='new')],
                 management=[dict(initial['management'][0], status='WAIT_EVIDENCE',reasons=['LAST'])])
    changed, labels = study.differences(initial,after)
    assert not changed and labels[0]['statuses']==('HOLD','WAIT_EVIDENCE')
    for change in (dict(quantity=2),dict(fee='2'),dict(fill_at='09:32')):
        assert study.differences(initial,dict(after,fills=[dict(after['fills'][0],**change)]))[0]==['fills']
    after['management'][0]['handover']='30m'
    assert study.differences(initial,after)[0]==['management']


def _opened():
    m = study.Management('jm',CONTRACT,(_session(DAY,START,START+timedelta(hours=3)),),
                         require_p9_handover=True)
    at = START+15*ONE
    m.queue(study.management.EntryIntent('entry','jm',CONTRACT,'LONG',at+TICK,'15m',at,DAY))
    m.receive(replace(_fill(at+ONE),side='LONG'))
    return m,at


def test_b16_requires_receipts_before_b20_and_third_break_clears():
    m,at = _opened()
    bars = [_bar(at+i*15*ONE,price,'90',low=low) for i,(price,low) in
            enumerate([('106','105'),('104','103'),('105','104'),('103','102'),('101','100')])]
    for previous, bar, lots, action, qty in zip(bars[:-1],bars[1:],(4,3,3,2),
                                               ('REDUCE',None,'REDUCE','CLEAR'),(1,0,1,2),strict=True):
        intent = m.completed(previous,bar)['exit']
        assert m.state.quantity==lots
        if not action:
            assert intent is None
            continue
        assert (intent.action,intent.quantity)==(action,qty)
        fill = replace(_fill(bar.end+ONE,quantity=qty,decision=intent.intent_id,kind=action),side='LONG')
        m.receive(fill)
        assert m.state.quantity==lots-qty
        with pytest.raises(ValueError,match='DUPLICATE_RECEIPT'):
            m.receive(fill)


def test_strict_ema_overrides_first_break():
    m,at = _opened()
    result = m.completed(_bar(at,'105','101',low='103'),_bar(at+15*ONE,'100','100.01',low='99'))
    assert result['exit'].quantity==4 and result['exit'].action=='CLEAR'
