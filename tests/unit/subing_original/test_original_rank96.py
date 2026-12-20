from datetime import datetime,timedelta,timezone
from decimal import Decimal as D
from math import comb

import pytest

from scripts.research import subing_original_rank96 as m


@pytest.mark.parametrize('n',[19,20,21,37,88,300])
def test_integer_tail_minimum(n):
    k = m.required(n)
    if n<20:
        assert k is None
        return
    tail = sum(comb(n,j) for j in range(k,n+1))
    assert tail*20 <= 2**n < 20*(tail+comb(n,k-1))
    assert k*2>n


def test_partial_order_tie_and_incomparable():
    # A larger point height with a smaller relative distance must not vote.
    refs = [(D(4),D(100))]*14+[(D(4),D(300))]*4+[(D(2),D(100))]*2
    p = m.classify(D(2),D(100),refs)
    assert p['verdict']=='UNPROVEN' and p['required']==15
    assert (p['larger'],p['smaller'],p['other'])==(14,0,6)
    refs[14] = D(4),D(200)
    assert m.classify(D(2),D(100),refs)['verdict']=='NEAR'
    assert m.classify(D(5),D(100),refs)['verdict']=='FAR'
    assert m.classify(D(0),D(100),[])['reason']=='SIGNED96_AXIS'
    assert m.classify(D(-2),D(100),[(D(-4),D(100))]*19)['reason']=='SIGNED96_SPARSE'
    with pytest.raises(ValueError,match='SIGN'):
        m.classify(D(-2),D(100),refs)
    with pytest.raises(ValueError,match='DISTANCE'):
        m.classify(D(2),D(0),refs)


def candles():
    for i in range(49):
        t = datetime(2024,1,1,tzinfo=timezone.utc)+timedelta(minutes=15*i)
        yield dict(trading_day=str(t.date()),contract='JM2405',frequency='15m',bar_end=t,
                   confirmed_at=t+timedelta(microseconds=1),source=str(i),quality='VERIFIED',
                   epoch=1,completed=True,close=100,dif=(4 if i%2 else 2),dea=3)


def snapshot(bars):
    return m.Prefix(bars,'JM2405','15m').points[bars[45]['bar_end']]


def test_only_matching_direction_and_axis_including_strict_prefix():
    rows = list(candles())
    p = snapshot(rows)
    assert p['side']=='LONG' and p['last']==rows[43]['confirmed_at'] and p['count']==22
    assert p['other']==22 and p['verdict']=='UNPROVEN'
    rows[46]['close'] = 1
    assert snapshot(rows)==p==snapshot(rows[:46])
    for i in range(4):
        rows[i]['dif'] -= 6
        rows[i]['dea'] -= 6
    assert snapshot(rows)['count']==20


@pytest.mark.parametrize('k,v',[('epoch',2),('completed',False),('quality','GAP')])
def test_no_cross_segment_carry(k,v):
    rows = list(candles())
    rows[42][k] = v
    assert snapshot(rows)['count']==0
    rows[13]['contract']='JM2409'
    with pytest.raises(ValueError,match='PHYSICAL_ORDER'):
        snapshot(rows)


def test_delayed_confirmation_and_source_binding():
    rows = list(candles())
    rows[42]['confirmed_at']=rows[43]['bar_end']
    a = m.Prefix(rows,'JM2405','15m')
    r = rows[45]
    target = dict(r,at=r['bar_end'],day=r['trading_day'],side='LONG',height='3',previous_source='44')
    assert a.bind(target,truncate=True)['count']==0
    with pytest.raises(ValueError,match='TARGET'):
        a.bind(dict(target,previous_source='43'))
