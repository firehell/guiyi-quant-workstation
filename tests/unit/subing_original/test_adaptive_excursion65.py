from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json

import pytest

from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_excursion65 as e


def _bars(n):
    origin = datetime(2025,1,2,1,tzinfo=timezone.utc)
    times = [origin+i*timedelta(minutes=15) for i in range(n)]
    return [dict(bar_end=at,confirmed_at=at+timedelta(microseconds=1),epoch=0,quality='VERIFIED',completed=True,
                 source=f'bar-{i}',dif='6' if i%2 else '4',dea='5') for i,at in enumerate(times)]


def _target(bars,index):
    a,b = bars[index-1:index+1]
    point = cross_point((float(a['dif']),float(a['dea'])),float(b['dif']),float(b['dea']))
    return dict(physical_contract='JM2505',frequency='15m',bar_end=b['bar_end'],confirmed_at=b['confirmed_at'],
                source=b['source'],height=str(point.height),direction={'GOLDEN':'LONG','DEATH':'SHORT'}[point.cross])


def _model(rows):
    return e.ExcursionTape(rows,contract='JM2505',frequency='15m')


def test_peak_between_endpoints_and_earliest_equal_witness():
    bars = _bars(5)
    for b in bars[1:3]:
        b['dif'] = '-17'
    a,b = ({'at':x['bar_end'],'known_at':x['confirmed_at'],'source':x['source']} for x in (bars[0],bars[-1]))
    peak = e._interval(a,b,bars)
    assert peak['peak']==17 and peak['peak_source']==bars[1]['source']
    assert peak['peak_known_at']<peak['known_at']


def test_closed_span_count_target_cannot_complete_own_reference():
    bars = _bars(70)
    bars[22].update(dif='99',dea='100')
    model = _model(bars)
    waiting = model.evaluate(_target(bars,21))
    assert waiting['count']==19 and waiting['reason']=='EXCURSION65_FEWER_THAN_20_CLOSED_EXCURSIONS'
    cross = _target(bars,22)
    result = model.evaluate(cross)
    assert result['count']==20 and result['scale']==D(6) and result['verdict']=='FAR'
    assert result['last_reference']==bars[21]['confirmed_at']<cross['bar_end']
    assert result['first_reference_at']==bars[2]['bar_end']
    assert result==_model(bars[:23]).evaluate(cross)
    assert model.evaluate(cross,as_of=cross['bar_end'])['reason']=='EXCURSION65_TARGET_NOT_YET_CONFIRMED'
    assert model.evaluate(dict(cross,source='other'))['verdict']=='UNPROVEN'


@pytest.mark.parametrize('broken', ['quality','epoch','same-time'])
def test_excursions_do_not_use_bars_across_quality_segments(broken):
    bars = _bars(69)
    if broken=='quality':
        bars[39]['quality'] = 'UNKNOWN'
    elif broken=='epoch':
        for bar in bars[40:]:
            bar['epoch'] = 1
    else:
        bars[39]['confirmed_at'] = bars[40]['bar_end']
    model = _model(bars)
    finding = model.evaluate(_target(bars,61))
    assert finding['count']==19 and finding['verdict']=='UNPROVEN'
    assert finding['first_reference_at']==bars[42]['bar_end']
    finding = model.evaluate(_target(bars,62))
    assert finding['count']==20 and finding['verdict']=='NEAR'


def test_market_seal_and_frozen_geometry_action_review(tmp_path):
    pin = e.seal_market(tmp_path)
    market = json.loads(pin.read_bytes())
    assert market['summary']['count']==1379 and len(market['cuts'])==30
    assert market['summary']['geometry']=={'NEAR':918,'FAR':461}
    assert market['summary']['action']['OPEN_SHORT']==191
    assert all(x['scale']['last_reference']<x['technical']['at'] and 'human' not in x for x in market['rows'])
    review = json.loads(e.review(pin.stem,tmp_path).read_bytes())
    assert review['a33']['target']['scale']=='5.3557035' and review['a33']['target']['max_reference']['peak']=='21.608202'
    assert review['geometry']['all']['excursion65']=={'NEAR/NEAR':32,'NEAR/FAR':9,'FAR/FAR':13}
    assert len(review['geometry']['jm15_far'])==5 and all(x['excursion65']=='FAR' for x in review['geometry']['jm15_far'])
    assert all(x['rank59']['action']==x['excursion65']['action']==x['percentile63']['action'] for x in review['actions']['rows'])
