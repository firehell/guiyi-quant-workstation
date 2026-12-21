from fractions import Fraction

from scripts.research import subing_adaptive_margin70 as m


def test_synchronous_order_can_survive_without_one_common_boundary():
    a, b = ('JM2509','day1'), ('JM2509','day2')
    near = {None:2, a:1, b:3}
    far = {None:3, a:2, b:4}
    result = m.margin(near,far)
    assert result['inversions']==0 and result['total']==2 and result['minimum']=='1'
    assert result['shared_boundary_margin']=='-1'
    assert m.margin(near,{None:3,a:2,('JM2605','day2'):4})['inversions']==1


def test_missing_scale_after_deletion_is_not_ranked():
    rows = [dict(day=i//2, at=i, height=m.v.D(i+1)) for i in range(21)]
    assert m.ratios('JM2509',rows,11,'at')[None]==Fraction(1)
    daily = m.ratios('JM2509',rows,11,'day')
    assert daily['JM2509',0] is None and daily['JM2509',10] == Fraction(22,21)
    assert m.margin(daily,daily)['unproven']==10


def test_leave_month_cannot_use_later_case_or_own_month_answer():
    def point(name, contract, ratio, label, day):
        t = f'2025-03-{day:02d}T06:00:00+00:00'
        return dict(contract=contract, name=name, rank_ratio=str(ratio), direction='LONG', sign=1,
                    human=label, visible={'known':t}, key=['jm',contract,'15m',t[:10],t,'LONG'])
    target = point('X','JM2509',1,'NEAR',5)
    rows = [target,point('A','JM2505',2,'NEAR',2),point('B','JM2509',5,'FAR',3),
            point('C','JM2601',4,'FAR',6)]
    assert m.leave_month(target, rows)['covered']=='NEAR'
    assert m.leave_month(dict(target,human='FAR'), rows)['covered']=='NEAR'
    assert m.leave_month(target,rows,earlier_market=True)==dict(near=['A'],far=[],covered='UNPROVEN')
