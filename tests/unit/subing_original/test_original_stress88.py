from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_stress88 as subject


CLOCK = datetime(2024,10,8,2,15,tzinfo=timezone.utc)


def bars(close):
    def point(t):
        return SimpleNamespace(contract='JM2501',frequency='60m',end=t,known_at=t+subject.TICK,
                               close=D(close),low=D(10),high=D(20),source=t.isoformat())
    return (dict(contract='JM2501',frequency='60m',at=CLOCK,status='WAIT_EVIDENCE'),
            point(CLOCK-timedelta(minutes=15)),point(CLOCK))


@pytest.mark.parametrize('side,close,answer',[
    ('LONG',9,True),('LONG',10,False),('LONG',21,False),
    ('SHORT',21,True),('SHORT',20,False),('SHORT',9,False)])
def test_unresolved_break_strict_with_no_outstanding_obligation(side,close,answer):
    row,prev,now = bars(close)
    assert subject.trigger(row,side,prev,now,None) is answer
    assert not subject.trigger(row,side,prev,now,'CLEAR')
    assert not subject.trigger(dict(row,handover='approved'),side,prev,now,None)
    assert not subject.trigger(dict(row,status='HOLD'),side,prev,now,None)
    prev.known_at = CLOCK
    with pytest.raises(ValueError,match='BAR'):
        subject.trigger(row,side,prev,now,None)


def test_booked_fees_and_same_minute_reduction_precede_mark():
    legs = [dict(fill_id='f1',fill_at=(CLOCK-timedelta(minutes=15)).isoformat(),quantity=4,
                 price='100',action='OPEN',gross='0',fee='2'),
            dict(fill_id='f2',fill_at=CLOCK.isoformat(),quantity=1,action='REDUCE',gross='20',fee='1'),
            dict(fill_id='f3',fill_at=(CLOCK+timedelta(minutes=1)).isoformat(),
                 quantity=3,action='CLEAR',gross='300',fee='4')]
    partial = subject.inventory(legs,'SHORT',CLOCK,D('95'),D(10))
    assert partial==dict(prior_fills=['f1','f2'],quantity=3,booked=17,floating=150,marked=167)
    assert partial==subject.inventory(legs[:2],'SHORT',CLOCK,D('95'),D(10))
    with pytest.raises(ValueError,match='QUANTITY'):
        subject.inventory(legs,'SHORT',CLOCK+timedelta(minutes=1),D('95'),D(10))


def test_mark_bridge_cannot_credit_whole_round_to_later_action():
    rows = [dict(net=10,cut=None),dict(net=25,cut=dict(marked=35,after=-10))]
    result = subject.summarize(rows)
    assert (result['total'],result['untouched'],result['at_first'],result['after'])==(35,10,35,-10)
    rows[-1]['cut']['after'] = 25
    with pytest.raises(ValueError,match='DECOMPOSITION'):
        subject.summarize(rows)


def test_prefix_normalization_checks_run_bound_approval_signature():
    subject.protocol()
    left,right = subject.pair(1)
    assert subject.prefix(left,right)['commands']==140
    right['dif_overrides'][0]['upper']['source']='altered'
    with pytest.raises(ValueError,match='HANDOVER_ID'):
        subject.prefix(left,right)


def test_prefix_disallows_a_different_earlier_fill():
    left,right = subject.pair(2)
    assert subject.prefix(left,right)['commands']==124
    right['fills'][0]['price']='0'
    with pytest.raises(ValueError,match='PREFIX_FILLS'):
        subject.prefix(left,right)
