from datetime import timedelta
from fractions import Fraction as F

import pytest

from scripts.research import subing_adaptive_bracket74 as b


def test_all_feasible_thresholds_respect_open_and_closed_ends():
    near,far = [(F(2),'n')],[(F(4),'f')]
    low, inside, high = (b.bracket(F(x),near,far) for x in (2,3,4))
    assert low['verdict']=='NEAR' and high['verdict']=='FAR'
    assert inside['verdict']=='UNPROVEN' and inside['reason']=='SENSITIVE_TO_THRESHOLD'
    assert inside['possible']=={'NEAR':b.interval(F(3),F(4)),'FAR':b.interval(F(2),F(3))}
    assert inside['minimum_compatible_anchors']=={'NEAR':1,'FAR':1}
    assert inside['near_witnesses']==['n'] and inside['far_witnesses']==['f']
    assert inside['width']=='2' and inside['target_position']=='1/2'
    tied=b.bracket(F(2),near,[(F(2),'equal_far')])
    assert tied['reason']=='INFEASIBLE_THRESHOLDS' and tied['feasible'] is None
    assert tied['minimum_compatible_anchors']=={'NEAR':None,'FAR':None}


def test_two_class_policy_retains_one_sided_theory_and_minimum_evidence():
    only_near=[(F(2),'near')]
    supported=b.bracket(F(2),only_near,[])
    assert supported['reason']=='MISSING_FAR_CLASS' and supported['verdict']=='UNPROVEN'
    assert list(supported['possible'])==['NEAR']
    assert supported['minimum_compatible_anchors']=={'NEAR':1,'FAR':None}
    unknown=b.bracket(F(3),only_near,[])
    assert unknown['minimum_compatible_anchors']=={'NEAR':2,'FAR':1}
    only_far=b.bracket(F(2),[],[(F(3),'far')])
    assert only_far['minimum_compatible_anchors']=={'NEAR':1,'FAR':2}
    assert b.bracket(F(3),[],[])['minimum_compatible_anchors']=={'NEAR':2,'FAR':2}
    assert b.bracket(None,only_near,[])['reason']=='TARGET_SCALE_MISSING'


def point(contract, stamp, side='LONG', sign=1):
    return b.Point(('jm',contract,'15m',stamp[:10],stamp,side),b.AT(stamp)+timedelta(microseconds=1),sign,F(1),F(1))


def test_leave_month_expiry_and_actual_receipt_are_independent_gates():
    target=point('JM2509','2025-07-24T00:00:00+08:00')
    early=point('JM2505','2025-02-04T14:15:00+08:00')
    old=b.AT('2025-07-22T00:00:00+08:00')
    day_tie=target.at-timedelta(days=1)
    confirmed='CALIBRATION_RECEIPT_CLOCK'
    Anchor=b.anchor67.Anchor
    donors=[
        Anchor(point('JM2509','2025-03-01T14:15:00+08:00'),('same_month',),'NEAR',old,old,confirmed),
        Anchor(early,('expiry_equal',),'NEAR',day_tie,old,confirmed),
        Anchor(early,('late_answer',),'FAR',old,target.at,confirmed),
        Anchor(early,('proxy_answer',),'FAR',old,old,'FILE_MTIME_PROXY'),
        Anchor(early,('early_answer',),'NEAR',old,old,confirmed),
        Anchor(point('JM2601','2025-11-05T14:15:00+08:00'),('future_market',),'NEAR',None,None,'UNPROVEN'),
    ]
    def selected(mode):
        return [item.ids[0] for item in b.eligible(target,donors,mode)]
    assert selected('leave_month')==['expiry_equal','late_answer','proxy_answer','early_answer','future_market']
    assert selected('retired_prior')==['late_answer','proxy_answer','early_answer']
    assert selected('received_prior')==['early_answer']


@pytest.mark.skipif(not (b.visible.owned.OUTPUT/(b.visible.GEOMETRY69+'.json')).is_file(),
                    reason='Requires the fixed local answered and physical market archives')
def test_recompute_fixed_54_charts_without_target_month(tmp_path):
    result=b.study(tmp_path)
    assert result.stem=='7355c2b00abbf225af3356d96ce6a32d91ae112918cb5cc7b31f545e04c1c6f0'
    scored=b.anchor67.read(result.parent,result.stem)
    assert scored['market']=='cb9b74d9961b8470ece8f6d272e24749092e1dc77e4f9ce5c02fbc24b32d7937'
    market=b.anchor67.read(result.parent/'market',scored['market'])
    assert all('human' not in row for row in market['rows'])
    assert len(scored['rows'])==54
    for row in scored['rows']:
        for mode,scales in row['modes'].items():
            for result in scales.values():
                assert all(donor['contract']!=row['key'][1] for donor in result['donors'])
                if mode!='leave_month':
                    assert all(b.AT(donor['known_at'])<b.AT(row['key'][4]) for donor in result['donors'])
                if mode=='received_prior':
                    assert not result['donors']


def test_supply_uses_distinct_values_across_a_closed_interval():
    pool = [(F(n,10),k,'time') for n,k in ((8,'A'),(9,'A'),(9,'B'),(10,'C'),(11,'C'))]
    x = b.supply_bounds(pool,F(9,10),F(1))
    assert x['distinct']==2 and len(x['inside'])==3
    assert (x['below'],x['above'])==('4/5','11/10')
    assert b.supply_bounds(pool,F(89,100),F(91,100))['distinct']==1
    with pytest.raises(ValueError,match='EDGE_ORDER'):
        b.supply_bounds(pool,F(1),F(1))
