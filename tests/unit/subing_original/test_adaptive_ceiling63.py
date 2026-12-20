from fractions import Fraction
from itertools import product

import pytest

from scripts.research import subing_adaptive_ceiling63 as c


def test_strict_cut_and_repeated_values():
    assert c.projection(Fraction(3,4),Fraction(3,4))=='FAR'
    assert c.projection(Fraction(0),Fraction(1,100))=='NEAR'
    assert c.projection(Fraction(1),Fraction(1))=='FAR'
    with pytest.raises(ValueError,match='DOMAIN'):
        c.projection(Fraction(1),Fraction(0))


def test_exhaustive_small_orders_and_nonattainable_equality():
    ranks = [Fraction(x,4) for x in (0,1,1,2,3,4)]
    for answers in product(('NEAR','FAR'),repeat=len(ranks)):
        group = [dict(rank=str(rank),options={v:dict(scores=dict.fromkeys(c.NAMES,int(v==answer)))
                    for v in ('NEAR','FAR')}) for rank,answer in zip(ranks,answers,strict=True)]
        expected = max(sum(('NEAR' if count<k else 'FAR')==label
                        for count,label in zip((0,1,1,2,3,4),answers,strict=True)) for k in range(1,5))
        assert set(c.maximum(group).values())=={expected}


def test_counterfactual_volume_cannot_pick_another_geometry():
    item = dict(key=['jm','JM2501','15m','2024-08-01','x','LONG'],case_ids=['example'],human='NEAR')
    facts = dict(gate=c.p.decisions.GEOMETRY,base='WAIT_EVIDENCE',range_reason='P17_RANGE_EXIT_CONFIRMED')
    row = dict(key=item['key'],answers=dict(original=dict(actual='OPEN_LONG',equal='DO_NOT_OPEN')),facts=facts)
    x = c.chart(item,dict(rank='1/2',sign=1),row,'original')
    result = c.bounds([x])['free']
    assert result['actual']==result['equal']==result['both_lanes']==1
    assert result['whole_chart']==0


def test_opening_unproven_wait_is_not_explicit():
    row = dict(key=['LONG'],answers=dict(original=dict(actual='OBSERVE',equal=None)),
               facts=dict(gate=c.p.decisions.GEOMETRY,base='WAIT_EVIDENCE',range_reason='P18_UNPROVEN'))
    y = c.actions(row,'NEAR','original')
    assert y['hits']=={'actual':1} and not y['explicit']


@pytest.mark.skipif(not c.OUTPUT.is_dir(),reason='Requires the opened local development archive')
def test_case_explorer_preserves_prior_answers_and_floor():
    import json
    from scripts.research import subing_adaptive_report63 as report
    result = json.loads(report.data())
    for name,ceiling in [('original',44),('revised',45)]:
        rows = result[name]['rows']
        assert len(rows)==35 and sum(bool(x['loss']) for x in rows)==14
        assert result[name]['cap']==ceiling and sum(x['loss'] for x in rows)==67-ceiling
        assert sum(x['equal']=='未答' for x in rows)==3
    assert [r['title'] for r,s in zip(result['original']['rows'],result['revised']['rows'],strict=True)
            if r['actual']!=s['actual']]==['U01']
