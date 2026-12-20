from dataclasses import replace

import pytest

from scripts.research import subing_original_transfer95 as m
from tests.unit.subing_original.test_original_distance86 import facts, witness


def donor(contract,name,day,height='-5',label='NEAR'):
    value = witness(name,day,height,label=label)
    old = value.anchor
    return replace(value,anchor=replace(old,market=replace(old.market,contract=contract)))


def classify(target,donors):
    proof = m.distance.wire(m.distance.explain(target,donors))
    return m.stability(target,donors,proof)


def test_many_charts_on_one_month_are_not_independent_months():
    a,b = donor('JM2401','a',-5),donor('JM2401','b',-4)
    target = facts()
    assert classify(target,(a,b))==dict(geometry='NEAR',contracts=['JM2401'],status='SINGLE')
    assert classify(target,(a,donor('JM2401.DCE','alias',-6)))['status']=='SINGLE'
    with pytest.raises(ValueError,match='DONORS'):
        classify(target,(donor('JM2605.DCE','self',-6),))
    assert classify(target,(a,b,donor('JM2509','c',-3)))['status']=='MULTIPLE'
    assert classify(target,(a,b,donor('JM2509','c',-3,'-1')))['status']=='SINGLE'


def test_preserve_far_unknown_and_same_month_exclusions():
    target = facts()
    assert classify(target,())['status']=='UNPROVEN'
    assert classify(target,(donor('JM2509','a',-2,'-2','FAR'),))['geometry']=='FAR'
    with pytest.raises(ValueError,match='DONORS'):
        classify(target,(donor(target.market.contract,'self',-3),))
    with pytest.raises(ValueError,match='CONFLICT'):
        classify(target,(donor('JM2509','a',-2,'-2','FAR'),donor('JM2401','b',-1)))


def test_later_chart_does_not_count_as_earlier_evidence():
    target = facts()
    donors = donor('JM2401','before',-2),donor('JM2509','after',2)
    all_other = m.distance.selection(target,donors,m.distance.OTHER)
    earlier = m.distance.selection(target,donors,m.distance.BOTH)
    assert classify(target,all_other)['status']=='MULTIPLE'
    assert classify(target,earlier)['contracts']==['JM2401']
    wrong = m.distance.wire(m.distance.explain(target,all_other))
    with pytest.raises(ValueError,match='GEOMETRY'):
        m.stability(target,earlier,wrong)
