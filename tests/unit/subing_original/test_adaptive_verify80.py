from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from scripts.research import subing_adaptive_verify80 as audit


AT = datetime(2024,3,27,6,0,tzinfo=timezone.utc)


def test_strict_a27_requires_two_price_sides_local_fall_and_previous_confirmation():
    earlier = AT-timedelta(minutes=15)
    assert audit.above_to_below(D(99),D(94),D(95),D(100),D(101),earlier,AT)
    assert not audit.above_to_below(D(100),D(94),D(95),D(100),D(101),earlier,AT)
    assert not audit.above_to_below(D(99),D(94),D(95),D(100),D(100),earlier,AT)
    assert not audit.above_to_below(D(99),D(95),D(95),D(100),D(101),earlier,AT)
    assert not audit.above_to_below(D(99),D(94),D(95),D(100),D(101),AT,AT)


def test_volume_only_further_restricts_a_p17_qualified_added_short():
    point = dict(strict_reclaim=True,volume=D(98),previous_volume=D(99))
    old = dict(action='DO_NOT_OPEN',range_reason=audit.P17)
    assert audit.admission(old,point)=='OPEN_SHORT'
    assert audit.admission(old,point,volume_filter=True)=='OBSERVE'
    assert audit.admission(old,dict(point,volume=D(99)),volume_filter=True)=='OPEN_SHORT'
    assert audit.admission(dict(old,range_reason='P18_SCOPE_UNPROVEN'),point,volume_filter=True)=='WAIT_OPENING_RANGE'
    assert audit.admission(dict(old,action='OPEN_LONG'),dict(point,strict_reclaim=False),volume_filter=True)=='OPEN_LONG'


def test_same_clock_long_clear_and_held_long_are_different_dispositions():
    state = dict(fills=[],events=[],inventory=[(('JM2405','LONG',AT),3)],pending=())
    blocked = audit.chain.pause.OCCUPIED
    assert audit.clock_gate(blocked,state)=='ALREADY_LONG'
    fill = dict(leg=dict(side='LONG',action='CLEAR'))
    assert audit.clock_gate(blocked,dict(state,fills=[fill],inventory=[]))=='LONG_CLEAR_ON_SIGNAL_MINUTE'
