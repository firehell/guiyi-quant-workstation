from decimal import Decimal as D

import pytest

from scripts.research import subing_original_compare100 as report
from scripts.research import subing_original_fence100 as f
from tests.unit.subing_original.test_adaptive_rank59 import _cross, _model, _rows


@pytest.mark.parametrize('middle',[[], [5]])
def test_exact_upper_fence_and_excluded_middle(middle):
    values = [2,-2]*5 + middle + [8,-8]*5
    assert f.fence(-17,values)==dict(q1='2',q3='8',limit='17',verdict='NEAR',reason='FENCE100_NEAR')
    assert f.fence(D('17.00000000000000000001'),values)['verdict']=='FAR'


def test_insufficient_and_constant_samples_do_not_license():
    assert f.fence(0,range(19))['verdict']=='UNPROVEN'
    assert f.fence(0,[1,-1]*10)['verdict']=='UNPROVEN'


def test_target_and_later_values_never_contribute_to_scale():
    rows = list(_rows(list(range(25))+[500]*6))
    cross = _cross(rows,25)
    result = f.decide(_model(rows),cross)
    assert result==f.decide(_model(rows[:26]),cross)
    assert result['count']==24 and result['last_reference']==rows[24]['confirmed_at']
    assert (result['q1'],result['q3'],result['limit'])==('6','18','36')
    assert result['verdict']=='FAR'
    with pytest.raises(ValueError):
        f.decide(_model(rows),dict(cross, source='different'))


def test_break_resets_segment():
    rows = list(_rows(range(50)))
    rows[25] = dict(rows[25],quality='MISSING')
    r = f.decide(_model(rows),_cross(rows,43))
    assert r['count']==16 and r['verdict']=='UNPROVEN'


def test_equal_weight_recall_includes_abstention():
    rows = [dict(human='NEAR',predicted='NEAR')]*4+[dict(human='FAR',predicted='UNPROVEN')]
    actual = f.score(rows,'predicted')
    assert actual['correct']==4 and actual['unproven']==1 and actual['balanced']=='1/2'
    assert f.score(rows[:4],'predicted')['balanced'] is None


def test_overlap_is_transitive_but_touching_fills_stay_separate():
    sequence = [dict(start=a,end=b) for a,b in [(1,5),(7,11),(4,9),(11,14)]]
    assert [[r['start'] for r in block] for block in report.components(sequence)]==[[1,4,7],[11]]
    with pytest.raises(ValueError,match='INTERVAL'):
        list(report.components([dict(start=3,end=3)]))


def test_matching_net_alone_is_not_the_same_cross():
    old = dict(arm='rank59',key='a',net=D(5))
    new = dict(old,arm='fence')
    assert report.classify([old,new])=='same'
    assert report.classify([old,dict(new,key='b')])=='mixed'
    assert report.classify([old])=='rank59'
