from datetime import datetime
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_reclaim66 as s


BASE = dict(side='SHORT',reason=s.prior.VETO,action='DO_NOT_OPEN',geometry='NEAR',
            range_reason='P17_RANGE_EXIT_CONFIRMED')
WITNESS = dict(previous_gap=D('1'),current_gap=D('-1'),local_slope=D('-0.1'),prior_slope=D('0.2'))


@pytest.mark.parametrize('field',['local_slope','previous_gap','current_gap'])
def test_strict_gap_and_slope(field):
    assert s.eligible(BASE,WITNESS)
    for v in (0,-WITNESS[field]):
        assert not s.eligible(BASE,dict(WITNESS,**{field:v}))


@pytest.mark.parametrize('change',[dict(side='LONG'),dict(action='WAIT_EVIDENCE'),dict(reason='A16'),
    dict(geometry='FAR'),dict(range_reason='P18_UNPROVEN')])
def test_only_specific_rejection_can_change(change):
    assert not s.eligible(dict(BASE,**change),WITNESS)


def test_grouping_does_not_credit_joint_wait_or_missed_orders():
    at = '2025-01-02T02:00:00+00:00'
    additions = [dict(contract=k,at=at,also64=k=='A') for k in ('A','B','C')]
    def row(k,before,after,value):
        return dict(key=(k,'SHORT',datetime.fromisoformat(at)),before=before,after=after,delta=D(value))
    changes = dict(paths=[row('A','NO_SIGNAL','FILLED','2.1'),row('B','NO_SIGNAL','REJECTED','0'),
                          row('D','FILLED','IN_POSITION','-23')],added=2,direct=D('2.1'))
    result = s.attribution(additions,changes,'joint')
    assert result['overlap']==dict(requests=1,filled=1,net=D('2.1'))
    assert result['increment']==dict(requests=1,filled=0,net=0)
    with pytest.raises(ValueError,match='ADDITIONS'):
        s.attribution(additions,changes,'plain')
    with pytest.raises(ValueError,match='DIRECT'):
        s.attribution(additions,dict(changes,direct=D('-20.9')),'joint')
