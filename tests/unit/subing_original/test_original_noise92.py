from datetime import datetime, timedelta, timezone
from fractions import Fraction as F

import pytest

from scripts.research import subing_original_noise92 as m


@pytest.mark.parametrize('u',[F(0), F(1,3), F(1,2), F(1)])
def test_interpolation_energy_includes_innovation_and_lag(u):
    # Unit step passed through both EMA recurrences, independently of the closed form.
    fast = slow = prev = total = 0.
    for _ in range(450):
        fast += 2/13*(1-fast)
        slow += 2/27*(1-slow)
        dif = fast-slow
        total += ((1-float(u))*prev+float(u)*dif)**2
        prev = dif
    assert abs(total-float(m.energy(u))) < 1e-13
    assert 0 < m.C < m.V


def sample():
    start = datetime(2024,1,1,tzinfo=timezone.utc)
    rows = []
    for i in range(31):
        stamp = start+timedelta(minutes=15*i)
        rows.append(dict(source=str(i),bar_end=stamp,confirmed_at=stamp+timedelta(microseconds=1),
                         completed=True,quality='VERIFIED',epoch=1,dif=-1 if i<27 else 1,dea=0,
                         close=100+i,contract='JM2405',frequency='15m'))
    return rows


def run(bars):
    return m.measure(bars,27,'JM2405','15m','LONG','0')


def test_prebar_volatility_and_no_future():
    bars = sample()
    item = run(bars)
    assert item['verdict']=='NEAR' and F(item['variance'])==m.energy(F(1,2))
    assert item['mean_square']=='1' and item['count']==27
    bars[27]['close'] = 50000
    bars[28]['quality'] = 'TEST'
    assert run(bars)==item==run(bars[:28])
    assert m.measure(bars[1:],26,'JM2405','15m','LONG','0')['reason']=='SHORT_HISTORY'
    for b in bars[:27]:
        b['close'] = 100
    assert run(bars)['reason']=='ZERO_VARIATION'


@pytest.mark.parametrize('field,value',[('epoch',2),('completed',False),('quality','GAP')])
def test_no_bridging(field,value):
    bars = sample()
    bars[3][field]=value
    assert run(bars)['verdict']=='UNPROVEN'


def test_late_bar_contract_and_mismatched_cross():
    bars = sample()
    bars[5]['confirmed_at']=bars[6]['bar_end']
    assert run(bars)['reason']=='BROKEN_PREFIX'
    bars[4]['contract']='JM2409'
    with pytest.raises(ValueError,match='PHYSICAL'):
        run(bars)
    with pytest.raises(ValueError,match='CROSS'):
        m.measure(sample(),27,'JM2405','15m','SHORT','0')
    with pytest.raises(ValueError,match='FRACTION'):
        m.energy(F(101,100))


def test_changing_line_height_does_not_change_scale():
    bars = sample()
    expected = run(bars)
    for b in bars:
        b['dea'] += 12
        b['dif'] += 12
    result = m.measure(bars,27,'JM2405','15m','LONG','12')
    assert result['verdict']=='FAR' and result['variance']==expected['variance']
