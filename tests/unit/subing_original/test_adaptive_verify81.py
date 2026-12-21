from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_verify81 as audit


AT = datetime(2024,9,26,6,0,tzinfo=timezone.utc)


def point(index, close, vol=20):
    time = AT+timedelta(minutes=15*index)
    return dict(at=time,known=time+audit.TICK,close=D(close),volume=D(vol),low=D(100),high=D(110),
                canonical_source=f'jm-market-{index}')


def test_close_at_box_edge_is_a_return_but_does_not_establish_initial_breakout():
    points = [point(0,105),point(1,110),point(2,111),point(3,100)]
    assert audit.reentry(points[:2]) is None
    assert audit.reentry(points[:3]) is None
    r = audit.reentry(points)
    assert r['on_edge'] and r['first_out']==points[2] and r['last_return']==points[3]
    assert audit.reentry([*points,point(4,99)]) is None
    assert audit.reentry([*points,point(4,99),point(5,110)])['last_return']==point(5,110)


def test_equal_volume_preserves_opening_in_shrink_group():
    x,y,z = point(0,105),point(1,111,20),point(2,104,20)
    key = 'JM2501','SHORT',z['at']
    original = dict(contract=key[0],side=key[1],at=key[2].isoformat(),action='OPEN_SHORT',
                    before_range='OPEN_SHORT',reason='original',evidence='original')
    proof = dict(audit.reentry([x,y,z]),shrinking=False)
    assert audit.candidate_audit({key:original},{key:proof},[original],'shrink','policy')==set()
    with pytest.raises(ValueError,match='UNRELATED_CHANGE'):
        audit.candidate_audit({key:original},{key:proof},[dict(original,action='OBSERVE')],'shrink','policy')


def test_first_size_difference_is_an_executed_minute_not_the_signal_or_pending_order():
    shared = dict(fill_at=AT.isoformat(),action='OPEN',quantity=4)
    clock = AT+timedelta(minutes=3)
    before = dict(fills=[shared,dict(fill_at=clock.isoformat(),action='REDUCE',quantity=1)])
    after = dict(fills=[shared,dict(fill_at=(clock+timedelta(minutes=1)).isoformat(),action='CLEAR',quantity=4)])
    result = audit.quantity_difference(before,after)
    assert (result['at'],result['before'],result['after'])==(clock,3,4)
    assert audit.quantity_difference(before,before) is None


def test_first_actual_pause_keeps_all_three_closed_loss_sources():
    loss, rounds = [], {}
    for i in range(3):
        known = AT+timedelta(minutes=i)
        signal = AT-timedelta(hours=1)+timedelta(minutes=i)
        loss.append(dict(at=known,signal=signal.isoformat(),contract='JM2501',side='LONG',net=D(-10)))
        rounds['JM2501','LONG',signal] = SimpleNamespace(
            path=SimpleNamespace(closed=True),legs=[dict(fill_at=known.isoformat())],realized=D(-10))
    reached = dict(risk=dict(halts=[dict(at=loss[-1]['at'],day=AT.date(),losses=loss)],recoveries=[]),rounds=rounds)
    missing = dict(risk=dict(halts=[],recoveries=[]),rounds={})
    actual = audit.actual_pause_difference(reached,missing)
    assert (actual['at'],actual['active'])==(loss[-1]['at'],[AT.date(),None])
    assert [a['paused_net'] for a in actual['antecedents']]==[D(-10)]*3
    assert all(a['opposite_net_at_clock'] is None for a in actual['antecedents'])
